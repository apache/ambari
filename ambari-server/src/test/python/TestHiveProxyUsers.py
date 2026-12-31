#!/usr/bin/env python3
"""
Licensed to the Apache Software Foundation (ASF) under one
or more contributor license agreements.  See the NOTICE file
distributed with this work for additional information
regarding copyright ownership.  The ASF licenses this file
to you under the Apache License, Version 2.0 (the
"License"); you may not use this file except in compliance
with the License.  You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
"""

import os
from unittest import TestCase

from ambari_commons import import_utils


class TestHiveProxyUsers(TestCase):
  def setUp(self):
    stacks = os.path.abspath(
      os.path.join(os.path.dirname(__file__), "../../main/resources/stacks")
    )
    for name in ("ambari_configuration", "stack_advisor"):
      path = os.path.join(stacks, name + ".py")
      with open(path, "rb") as source:
        module = import_utils.load_module(
          name, source, path, (".py", "rb", import_utils.PY_SOURCE)
        )
    self.advisor = module.DefaultStackAdvisor()
    self.hosts = {
      "items": [{"Hosts": {"host_name": h}} for h in ("a", "b", "c", "client")]
    }

  def services(self, web_user="hive", web_hosts=None):
    roles = {
      "HIVE_SERVER": ["b"],
      "HIVE_SERVER_INTERACTIVE": ["c"],
      "WEBHCAT_SERVER": ["a"] if web_hosts is None else web_hosts,
      "HIVE_CLIENT": ["client"],
    }
    return {
      "services": [
        {
          "StackServices": {"service_name": "HIVE"},
          "components": [
            {"StackServiceComponents": {"component_name": n, "hostnames": hosts}}
            for n, hosts in roles.items()
          ],
        }
      ],
      "configurations": {
        "hive-env": {"properties": {"hive_user": "hive", "webhcat_user": web_user}}
      },
    }

  def test_shared_user_includes_all_assigned_servers_once(self):
    for hosts, expected in ((["a"], "a,b,c"), (["b"], "b,c"), ([], "b,c")):
      with self.subTest(hosts=hosts):
        users = self.advisor.getHadoopProxyUsers(
          self.services(web_hosts=hosts), self.hosts, {}
        )
        self.assertEqual(expected, users["hive"]["propertyHosts"])

  def test_distinct_users_do_not_share_hosts(self):
    users = self.advisor.getHadoopProxyUsers(self.services("web"), self.hosts, {})
    self.assertEqual("b,c", users["hive"]["propertyHosts"])
    self.assertEqual("a", users["web"]["propertyHosts"])

  def test_preserves_custom_host_and_group_constraints(self):
    services = self.services()
    services["configurations"]["core-site"] = {
      "properties": {
        "hadoop.proxyuser.hive.hosts": "extra",
        "hadoop.proxyuser.hive.groups": "analysts",
      }
    }
    changed = {}
    self.advisor.recommendHadoopProxyUsers(changed, services, self.hosts)
    props = changed["core-site"]["properties"]
    self.assertEqual("a,b,c,extra", props["hadoop.proxyuser.hive.hosts"])
    self.assertEqual("analysts", props["hadoop.proxyuser.hive.groups"])

  def test_splitting_the_account_keeps_the_still_active_user(self):
    services = self.services("web")
    services["changed-configurations"] = [
      {"type": "hive-env", "name": "webhcat_user", "old_value": "hive"}
    ]
    changed = {}
    self.advisor.recommendHadoopProxyUsers(changed, services, self.hosts)
    core = changed["core-site"]
    self.assertEqual("b,c", core["properties"]["hadoop.proxyuser.hive.hosts"])
    for key in ("hadoop.proxyuser.hive.hosts", "hadoop.proxyuser.hive.groups"):
      self.assertNotIn("delete", core.get("property_attributes", {}).get(key, {}))
