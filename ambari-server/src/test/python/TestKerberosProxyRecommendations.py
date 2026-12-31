# Licensed to the Apache Software Foundation (ASF) under one or more
# contributor license agreements.  See the NOTICE file distributed with
# this work for additional information regarding copyright ownership.
# The ASF licenses this file to You under the Apache License, Version 2.0
# (the "License"); you may not use this file except in compliance with
# the License.  You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from stack_advisor import DefaultStackAdvisor


class TestKerberosProxyRecommendations(TestCase):
  def setUp(self):
    self.adv = DefaultStackAdvisor()
    self.hosts = {"items": [{"Hosts": {"host_name": "worker1"}}]}
    self.request = {
      "Versions": {"stack_name": "BIGTOP", "stack_version": "3.6.0"},
      "services": [{"StackServices": {"service_name": "HDFS"}, "components": []}],
      "ambari-server-properties": {"ambari-server.user": "localadmin"},
      "configurations": {
        "cluster-env": {"properties": {
          "security_enabled": "false",
          "ambari_principal_name": "ambari-server-demo@EXAMPLE.TEST",
        }},
        "hadoop-env": {"properties": {"hdfs_user": "storage"}},
        "kms-env": {"properties": {"kms_user": "keyservice"}},
        "core-site": {"properties": {}},
        "yarn-site": {"properties": {}},
      },
    }

  def recommend(self):
    def calculate(output, summary, services, hosts):
      self.adv.recommendHadoopProxyUsers(output, services, hosts)
      put_core = self.adv.putProperty(output, "core-site", services)
      self.adv.put_proxyuser_value(
        "keyservice", "*", is_groups=True, services=services,
        configurations=output, put_function=put_core
      )
      put_core("hadoop.proxyuser.hive.hosts", "hive1")
      put_yarn = self.adv.putProperty(output, "yarn-site", services)
      put_yarn("yarn.timeline-service.http-authentication.proxyuser.localadmin.groups", "*")
      put_yarn("yarn.timeline-service.http-authentication.proxyuser.localadmin.hosts", "worker1")
      put_yarn("yarn.acl.enable", "true")

    with patch.object(self.adv, "getConfigurationClusterSummary", return_value={}), \
        patch.object(self.adv, "getServiceConfigurationRecommenderForKerberosDict",
                     return_value={"HDFS": calculate}):
      result = self.adv.recommendConfigurationsForKerberos(self.request, self.hosts)
    return result["recommendations"]["blueprint"]["configurations"]

  def test_disable_does_not_create_unconfigured_proxy_grants(self):
    output = self.recommend()
    self.assertEqual({"hadoop.proxyuser.hive.hosts": "hive1"}, output["core-site"]["properties"])
    self.assertEqual({"yarn.acl.enable": "true"}, output["yarn-site"]["properties"])

  def test_enable_keeps_scoped_kerberos_identity_without_general_defaults(self):
    self.request["configurations"]["cluster-env"]["properties"]["security_enabled"] = "true"
    core = self.recommend()["core-site"]["properties"]
    self.assertIn("hadoop.proxyuser.ambari-server-demo.hosts", core)
    self.assertNotIn("hadoop.proxyuser.storage.hosts", core)
    self.assertNotIn("hadoop.proxyuser.keyservice.groups", core)

  def test_existing_or_subsequently_edited_limits_are_not_removed_or_changed(self):
    for enabled in ("true", "false"):
      conf = self.request["configurations"]
      conf["cluster-env"]["properties"]["security_enabled"] = enabled
      explicit = {
        "hadoop.proxyuser.localadmin.groups": "operators",
        "hadoop.proxyuser.localadmin.hosts": "worker2",
        "hadoop.proxyuser.storage.hosts": "worker3",
        "hadoop.proxyuser.keyservice.groups": "keyusers",
      }
      conf["core-site"]["properties"] = deepcopy(explicit)
      proposed = self.recommend()["core-site"]
      self.assertEqual(explicit, conf["core-site"]["properties"])
      for key, value in explicit.items():
        self.assertEqual(value, proposed["properties"].get(key, value))
        self.assertNotEqual("true", proposed.get("property_attributes", {}).get(key, {}).get("delete"))

  def test_unrelated_stack_and_ordinary_recommendation_unchanged(self):
    output = {}
    self.adv.recommendHadoopProxyUsers(output, self.request, self.hosts)
    self.request["Versions"]["stack_name"] = "OTHER"
    for config in (output, self.recommend()):
      self.assertEqual("*", config["core-site"]["properties"]["hadoop.proxyuser.storage.hosts"])

  def test_missing_identity_is_not_guessed(self):
    conf = self.request["configurations"]
    del conf["hadoop-env"]
    proposed = {"core-site": {"properties": {"hadoop.proxyuser.hdfs.hosts": "a"}}}
    original = deepcopy(proposed)
    self.adv._exclude_general_proxy_defaults(proposed, self.request)
    self.assertEqual(original, proposed)

  def test_operator_change_preserves_other_attributes(self):
    key = "yarn.timeline-service.http-authentication.proxyuser.localadmin.hosts"
    current = self.request["configurations"]["yarn-site"]["properties"]
    current[key] = "initial"
    self.recommend()
    current[key] = "operator-edited"
    proposed = {"yarn-site": {
      "properties": {key: "worker1"},
      "property_attributes": {
        key: {"delete": "true", "visible": "false"},
        "unrelated": {"delete": "true"},
      },
    }}
    self.adv._exclude_general_proxy_defaults(proposed, self.request)
    self.assertEqual("operator-edited", current[key])
    self.assertNotIn(key, proposed["yarn-site"]["properties"])
    attrs = proposed["yarn-site"]["property_attributes"]
    self.assertEqual({"visible": "false"}, attrs[key])
    self.assertEqual({"delete": "true"}, attrs["unrelated"])

  def test_security_change_does_not_grant_kms_impersonation(self):
    sites = self.request["configurations"]
    sites["yarn-env"] = {"properties": {"yarn_user": "scheduler"}}
    sites["kms-site"] = {"properties": {}}
    for enabled in ("true", "false"):
      sites["cluster-env"]["properties"]["security_enabled"] = enabled
      other = {"hadoop.kms.proxyuser.HTTP.hosts": "*",
               "hadoop.kms.authentication.type": "kerberos" if enabled == "true" else "simple"}
      out = {"kms-site": {"properties": dict(other)}}
      props = out["kms-site"]["properties"]
      for suffix in ("hosts", "users", "groups"):
        props[f"hadoop.kms.proxyuser.scheduler.{suffix}"] = "*"
      if enabled == "true":
        props["hadoop.kms.proxyuser.ambari-server-demo.hosts"] = "*"
        props["hadoop.kms.proxyuser.ambari-server-demo.users"] = "*"
      self.adv._exclude_general_proxy_defaults(out, self.request)
      self.assertEqual(other, props)

  def test_kms_proxy_scope_is_not_widened_or_deleted(self):
    sites = self.request["configurations"]
    sites["yarn-env"] = {"properties": {"yarn_user": "scheduler"}}
    existing = {"hadoop.kms.proxyuser.scheduler.groups": "appusers",
                "hadoop.kms.proxyuser.localadmin.hosts": "server",
                "hadoop.kms.proxyuser.ambari-server-demo.users": "reader"}
    sites["kms-site"] = {"properties": dict(existing)}
    for mode in ("true", "false"):
      sites["cluster-env"]["properties"]["security_enabled"] = mode
      out = {"kms-site": {"properties": dict.fromkeys(existing, "*"),
              "property_attributes": {key: {"delete": "true"} for key in existing}}}
      self.adv._exclude_general_proxy_defaults(out, self.request)
      self.assertEqual(existing, sites["kms-site"]["properties"])
      for key in existing:
        self.assertNotIn(key, out["kms-site"]["properties"])
        self.assertNotIn("delete", out["kms-site"]["property_attributes"][key])

  def test_scoped_kms_recommendation_is_not_a_wildcard_default(self):
    sites = self.request["configurations"]
    sites["kms-site"] = {"properties": {}}
    sites["yarn-env"] = {"properties": {"yarn_user": "scheduler"}}
    scoped = {"hadoop.kms.proxyuser.scheduler.hosts": "rm1,rm2",
              "hadoop.kms.proxyuser.ambari-server-demo.users": "viewer"}
    output = {"kms-site": {"properties": dict(scoped)}}
    self.adv._exclude_general_proxy_defaults(output, self.request)
    self.assertEqual(scoped, output["kms-site"]["properties"])
