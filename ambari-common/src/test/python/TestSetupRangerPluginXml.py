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

from unittest import TestCase
from unittest.mock import call, patch

from resource_management.core.exceptions import Fail
from resource_management.core.environment import Environment
from resource_management.libraries.functions import setup_ranger_plugin_xml


class TestSetupRangerPluginXml(TestCase):
  def plugin_options(self):
    return dict(
      component_select_name="hive-server2",
      service_name="hive",
      previous_jdbc_jar=None,
      component_downloaded_custom_connector=None,
      component_driver_curl_source=None,
      component_driver_curl_target=None,
      ambari_java_home="/ambari/java",
      repo_name="cluster_hive",
      plugin_repo_dict={},
      ranger_env_properties={},
      plugin_properties={},
      policy_user="hive",
      policymgr_mgr_url="http://ranger.example.com:6080",
      plugin_enabled=True,
      conf_dict="/etc/hive/conf",
      component_user="hive",
      component_group="hadoop",
      cache_service_list=["hiveServer2"],
      plugin_audit_properties={"audit.enabled": "true"},
      plugin_audit_attributes={},
      plugin_security_properties={"ranger.plugin.hive.service.name": "cluster_hive"},
      plugin_security_attributes={},
      plugin_policymgr_ssl_properties={},
      plugin_policymgr_ssl_attributes={},
      component_list=["hive-client"],
      audit_db_is_enabled=False,
      credential_file="/etc/ranger/cluster_hive/cred.jceks",
      xa_audit_db_password=None,
      ssl_truststore_password="",
      ssl_keystore_password="",
      stack_version_override="3.6.0",
      is_security_enabled=True,
      is_stack_supports_ranger_kerberos=True,
      plugin_home="/usr/bigtop/current/ranger-hive-plugin",
    )

  def test_client_configuration_without_policy_cache_skips_repository_registration(self):
    for api_version in (None, "v2"):
      options = self.plugin_options()
      options["ssl_truststore_password"] = "test-truststore-value"
      with self.subTest(api_version=api_version), \
        Environment(test_mode=True) as env, \
        patch.object(setup_ranger_plugin_xml, "create_password_in_credential_store") as credential, \
        patch.object(setup_ranger_plugin_xml, "get_policycache_service_name", return_value=False) as cache, \
        patch.object(setup_ranger_plugin_xml, "Rangeradmin", side_effect=Fail("Server identity unavailable")) as admin, \
        patch.object(setup_ranger_plugin_xml, "RangeradminV2", side_effect=Fail("Server identity unavailable")) as admin_v2:
        setup_ranger_plugin_xml.setup_ranger_plugin(
          **options, api_version=api_version, register_repository=False
        )
        self.assertEqual(
          ["ranger-hive-audit.xml", "ranger-hive-security.xml", "ranger-policymgr-ssl.xml"],
          list(env.resources["XmlConfig"]),
        )
        self.assertEqual(
          options["plugin_security_properties"],
          env.resources["XmlConfig"]["ranger-hive-security.xml"].configurations,
        )
        self.assertEqual(
          "/etc/hive/conf",
          env.resources["XmlConfig"]["ranger-hive-security.xml"].conf_dir,
        )
        self.assertEqual(0o640, env.resources["File"][options["credential_file"]].mode)
        self.assertEqual("sslTrustStore", credential.call_args.args[0])
        cache.assert_not_called()
        admin.assert_not_called()
        admin_v2.assert_not_called()

  def test_repository_registration_remains_enabled_by_default(self):
    options = self.plugin_options()
    options["ranger_env_properties"] = dict.fromkeys(
      ("ranger_admin_username", "ranger_admin_password", "admin_username", "admin_password"),
      "test-value",
    )
    with Environment(test_mode=True), \
      patch.object(setup_ranger_plugin_xml, "get_policycache_service_name", return_value=False), \
      patch.object(setup_ranger_plugin_xml, "RangeradminV2") as admin:
      setup_ranger_plugin_xml.setup_ranger_plugin(
        **options, api_version="v2",
        component_user_principal="hive/server@EXAMPLE.COM",
        component_user_keytab="/etc/security/keytabs/hive.service.keytab",
      )
      registration = admin.return_value.create_ranger_repository
      registration.assert_called_once()
      self.assertEqual("cluster_hive", registration.call_args.args[1])
      self.assertEqual("hive/server@EXAMPLE.COM", registration.call_args.args[-2])
      self.assertEqual("/etc/security/keytabs/hive.service.keytab", registration.call_args.args[-1])

  def test_client_configuration_propagates_local_credential_failure(self):
    options = self.plugin_options()
    options["ssl_truststore_password"] = "test-truststore-value"
    with Environment(test_mode=True) as env, \
      patch.object(setup_ranger_plugin_xml, "create_password_in_credential_store", side_effect=Fail("Credential write failed")), \
      patch.object(setup_ranger_plugin_xml, "RangeradminV2") as admin:
      with self.assertRaisesRegex(Fail, "Credential write failed"):
        setup_ranger_plugin_xml.setup_ranger_plugin(
          **options, api_version="v2", register_repository=False
        )
      self.assertNotIn(options["credential_file"], env.resources["File"])
      admin.assert_not_called()

  def test_external_ranger_credentials_must_be_explicit_and_nonempty(self):
    credentials = {
      "external_admin_username": "external-admin",
      "external_admin_password": "secret-one",
      "external_ranger_admin_username": "service-account",
      "external_ranger_admin_password": "secret-two",
    }
    self.assertEqual(
      credentials,
      setup_ranger_plugin_xml.require_external_ranger_credentials(credentials),
    )
    for property_name in credentials:
      for invalid_value in (None, "", "   ", 1):
        with self.subTest(
          property_name=property_name, invalid_value=invalid_value
        ):
          invalid = dict(credentials)
          invalid[property_name] = invalid_value
          with self.assertRaisesRegex(Fail, property_name):
            setup_ranger_plugin_xml.require_external_ranger_credentials(invalid)

    for invalid_properties in (None, (), []):
      with self.subTest(invalid_properties=invalid_properties):
        with self.assertRaisesRegex(Fail, "must be a mapping"):
          setup_ranger_plugin_xml.require_external_ranger_credentials(
            invalid_properties
          )

  def test_ranger_repository_and_connector_paths_fail_closed(self):
    self.assertEqual(
      "service-1",
      setup_ranger_plugin_xml._require_safe_segment(
        "service-1", "Ranger repository name"
      ),
    )
    for value in ("../service", "/service", "service name", "service;run", ""):
      with self.subTest(segment=value):
        with self.assertRaises(Fail):
          setup_ranger_plugin_xml._require_safe_segment(
            value, "Ranger repository name"
          )

    self.assertEqual(
      "/tmp/driver.jar",
      setup_ranger_plugin_xml._require_safe_jar_path(
        "/tmp/driver.jar", "Ranger JDBC connector"
      ),
    )
    for path in (
      "relative.jar",
      "/tmp/../etc/driver.jar",
      "/tmp/driver;run.jar",
      "/tmp/driver.zip",
    ):
      with self.subTest(path=path):
        with self.assertRaises(Fail):
          setup_ranger_plugin_xml._require_safe_jar_path(
            path, "Ranger JDBC connector"
          )

  def test_keystore_uses_ambari_java_and_stdin_credential_helper(self):
    with patch.object(
      setup_ranger_plugin_xml, "create_password_in_credential_store"
    ) as create_mock, patch.object(setup_ranger_plugin_xml, "File") as file_mock:
      setup_ranger_plugin_xml.setup_ranger_plugin_keystore(
        True,
        "/etc/ranger/service/cred.jceks",
        "audit-secret",
        "trust-secret",
        "key-secret",
        "service-user",
        "service-group",
        "/ambari/java",
        cred_lib_path_override="/plugin/install/lib/*",
      )

    self.assertEqual(
      [
        call(
          "auditDBCred",
          "jceks://file/etc/ranger/service/cred.jceks",
          "/plugin/install/lib/*",
          "/ambari/java",
          None,
          "audit-secret",
        ),
        call(
          "sslKeyStore",
          "jceks://file/etc/ranger/service/cred.jceks",
          "/plugin/install/lib/*",
          "/ambari/java",
          None,
          "key-secret",
        ),
        call(
          "sslTrustStore",
          "jceks://file/etc/ranger/service/cred.jceks",
          "/plugin/install/lib/*",
          "/ambari/java",
          None,
          "trust-secret",
        ),
      ],
      create_mock.call_args_list,
    )
    self.assertEqual(2, file_mock.call_count)

  def test_http_plugin_does_not_write_an_empty_optional_ssl_key(self):
    with patch.object(setup_ranger_plugin_xml, "create_password_in_credential_store") as create_mock, patch.object(setup_ranger_plugin_xml, "File") as file_mock:
      setup_ranger_plugin_xml.setup_ranger_plugin_keystore(
        False, "/etc/ranger/service/cred.jceks", None, "trust-secret", "",
        "service-user", "service-group", "/ambari/java", plugin_home="/plugin",
      )
    create_mock.assert_called_once_with(
      "sslTrustStore", "jceks://file/etc/ranger/service/cred.jceks",
      "/plugin/install/lib/*", "/ambari/java", None, "trust-secret",
    )
    self.assertEqual(2, file_mock.call_count)

  def test_no_credentials_do_not_create_an_invalid_empty_jceks_file(self):
    with patch.object(setup_ranger_plugin_xml, "create_password_in_credential_store") as create_mock, patch.object(setup_ranger_plugin_xml, "File") as file_mock:
      setup_ranger_plugin_xml.setup_ranger_plugin_keystore(
        False, "/etc/ranger/service/cred.jceks", None, "", None,
        "service-user", "service-group", "/ambari/java", plugin_home="/plugin",
      )
    create_mock.assert_not_called()
    file_mock.assert_not_called()

  def test_keystore_failure_does_not_apply_file_permissions(self):
    with patch.object(
      setup_ranger_plugin_xml,
      "create_password_in_credential_store",
      side_effect=[None, Fail("write failed")],
    ) as create_mock, patch.object(setup_ranger_plugin_xml, "File") as file_mock:
      with self.assertRaisesRegex(Fail, "write failed"):
        setup_ranger_plugin_xml.setup_ranger_plugin_keystore(
          False,
          "/etc/ranger/service/cred.jceks",
          "unused-audit-secret",
          "trust-secret",
          "key-secret",
          "service-user",
          "service-group",
          "/ambari/java",
          plugin_home="/plugin",
        )

    self.assertEqual(2, create_mock.call_count)
    file_mock.assert_not_called()
