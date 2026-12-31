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

import ast
import importlib.util
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree

from jinja2 import Template

from resource_management.core.exceptions import Fail


KMS = (
  Path(__file__).resolve().parents[2]
  / "main/resources/stacks/BIGTOP/3.3.0/services/RANGER_KMS"
)


def load_module(name, path):
  spec = importlib.util.spec_from_file_location(name, path)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


class TestRangerKmsBigtopRuntime(unittest.TestCase):
  def test_jersey_in_the_parent_loader_can_see_the_packaged_jaxb_runtime(self):
    template = Template((KMS / "properties/kms-env.sh.j2").read_text())
    with tempfile.TemporaryDirectory() as directory:
      home = Path(directory)
      parent = home / "ews/lib"
      web = home / "ews/webapp/WEB-INF/lib"
      for path in (parent, web):
        path.mkdir(parents=True)
      jars = [web / name for name in ("jaxb-api-2.3.1.jar", "jaxb-impl-2.3.3.jar", "activation-1.1.jar")]
      for path in jars:
        path.touch()

      def runtime(classpath="/existing", options="-Xmx512m", repeats=1):
        script = template.render(kms_home=str(home), security_enabled=False)
        result = subprocess.check_output(
          ["bash", "-ec", (script + '\n') * repeats + 'printf "%s\\n%s" "$CLASSPATH" "$JAVA_OPTS"'],
          env={"CLASSPATH": classpath, "JAVA_OPTS": options},
          text=True,
        )
        return result.splitlines()

      self.assertEqual(["/existing", "-Xmx512m"], runtime())
      (parent / "jersey-bundle-1.19.4.jar").touch()
      classpath, options = runtime()
      self.assertEqual(["/existing", *map(str, jars)], classpath.split(":"))
      self.assertIn("-Djavax.xml.bind.JAXBContextFactory=com.sun.xml.bind.v2.ContextFactory", options)
      self.assertEqual([classpath, options], runtime(repeats=2))
      self.assertEqual([classpath, options], runtime(classpath="/existing:" + str(jars[0])))
      for name in ("JAXBContextFactory", "context.factory"):
        override = f"-Djavax.xml.bind.{name}=custom.Factory"
        self.assertEqual(["/existing", override], runtime(options=override))
      second = parent / "jersey-bundle-1.18.jar"
      second.touch()
      self.assertEqual(["/existing", "-Xmx512m"], runtime())
      second.unlink()
      (parent / "jaxb-api-2.3.0.jar").touch()
      self.assertEqual(["/existing", "-Xmx512m"], runtime())
      (parent / "jaxb-api-2.3.0.jar").unlink()
      jars[-1].unlink()
      self.assertEqual(["/existing", "-Xmx512m"], runtime())

  def test_jaxb_factory_only_for_shared_jaxb2_libraries(self):
    option = "-Djavax.xml.bind.JAXBContextFactory=com.sun.xml.bind.v2.ContextFactory"
    override = "-Djavax.xml.bind.JAXBContextFactory=custom.Factory"
    template = Template((KMS / "properties/kms-env.sh.j2").read_text())
    with tempfile.TemporaryDirectory() as directory:
      home = Path(directory) / "test kms"
      parent = home / "ews/lib"
      child = home / "ews/webapp/WEB-INF/lib"
      for folder in (parent, child):
        folder.mkdir(parents=True)

      def options(initial=""):
        script = template.render(kms_home=str(home), security_enabled=False)
        value = subprocess.check_output(
          ["bash", "-ec", script + '\n' + 'printf "%s" "$JAVA_OPTS"'],
          env={"JAVA_OPTS": initial},
          text=True,
        )
        return shlex.split(value)

      self.assertEqual([], options())
      for name in ("jaxb-impl-2.3.3.jar", "jaxb-api-2.3.1.jar"):
        (child / name).touch()
        (parent / name).symlink_to(child / name)
      self.assertEqual([option], options())
      self.assertEqual([override], options(override))
      self.assertEqual([option], options(option))

  def test_synchronous_execute_calls_are_bounded_and_kill_process_groups(self):
    failures = []
    for path in sorted((KMS / "package").rglob("*.py")):
      tree = ast.parse(path.read_text(), filename=str(path))
      for node in ast.walk(tree):
        if not (
          isinstance(node, ast.Call)
          and isinstance(node.func, ast.Name)
          and node.func.id == "Execute"
        ):
          continue
        keywords = {keyword.arg: keyword.value for keyword in node.keywords}
        wait_for_finish = keywords.get("wait_for_finish")
        if (
          isinstance(wait_for_finish, ast.Constant)
          and wait_for_finish.value is False
        ):
          continue
        strategy = keywords.get("timeout_kill_strategy")
        if "timeout" not in keywords or not (
          isinstance(strategy, ast.Attribute)
          and strategy.attr == "KILL_PROCESS_GROUP"
        ):
          failures.append(f"{path.relative_to(KMS)}:{node.lineno}")

    self.assertEqual([], failures)

  def test_runtime_boolean_contract_is_strict(self):
    module = load_module("kms_utils_test", KMS / "package/scripts/kms_utils.py")
    self.assertTrue(module.strict_bool(" true ", "value"))
    self.assertFalse(module.strict_bool("FALSE", "value"))
    for invalid in ("yes", "1", "", None, 1):
      with self.assertRaises(Fail):
        module.strict_bool(invalid, "value")

  def test_ranger_service_url_is_validated_and_query_encoded(self):
    module = load_module("kms_url_test", KMS / "package/scripts/kms_utils.py")
    self.assertEqual(
      "https://ranger.example.com:6182/service/public/v2/api/service?"
      "serviceName=kms%26isEnabled%3Dfalse&serviceType=kms&isEnabled=true",
      module.ranger_service_api_url(
        "https://ranger.example.com:6182/",
        serviceName="kms&isEnabled=false",
        serviceType="kms",
        isEnabled="true",
      ),
    )
    for invalid_url in (
      "file:///etc/passwd",
      "https://user:password@ranger.example.com",
      "https://ranger.example.com/path?override=true",
    ):
      with self.subTest(invalid_url=invalid_url):
        with self.assertRaises(Fail):
          module.ranger_service_api_url(invalid_url)

  def test_lifecycle_uses_exact_process_identity(self):
    process_source = (KMS / "package/scripts/kms_process.py").read_text()
    self.assertIn("-Dproc_rangerkms", process_source)
    self.assertIn("safe_process.terminate_process", process_source)
    self.assertIn("safe_process.publish_pid_file_for_identity", process_source)
    self.assertIn("PID directory ownership or permissions are unsafe", process_source)

    lifecycle_sources = "\n".join(
      path.read_text() for path in (KMS / "package/scripts").glob("*.py")
    )
    for obsolete in ("ps -ef", "grep proc_ranger", "check_process_status"):
      self.assertNotIn(obsolete, lifecycle_sources)
    self.assertIn("rollback_started_process", lifecycle_sources)

  def test_lifecycle_reuses_only_an_exact_pid_identity(self):
    module = load_module(
      "kms_process_existing_test", KMS / "package/scripts/kms_process.py"
    )
    identity = SimpleNamespace(pid=4217)
    with patch.object(module, "_validate_pid_file"), \
      patch.object(module, "_validate_pid_directory"), \
      patch.object(module, "_validate_pid_directory"), \
      patch.object(
        module.safe_process,
        "read_running_process",
        return_value=identity,
      ) as read_running_process, \
      patch.object(
        module.safe_process,
        "publish_pid_file_for_identity",
        return_value=identity,
      ) as publish_pid, \
      patch.object(module.safe_process, "discover_running_process") as discover:
      self.assertIs(
        identity,
        module.find_process(
          "/run/ranger_kms/rangerkms.pid", "kms", "kms"
        ),
      )

    read_running_process.assert_called_once_with(
      "/run/ranger_kms/rangerkms.pid",
      "kms",
      ("-Dproc_rangerkms",),
    )
    publish_pid.assert_called_once_with(
      "/run/ranger_kms/rangerkms.pid",
      identity,
      "kms",
      ("-Dproc_rangerkms",),
      "kms",
      "kms",
    )
    discover.assert_not_called()

  def test_lifecycle_rejects_a_launcher_pid_mismatch(self):
    module = load_module(
      "kms_process_launcher_test", KMS / "package/scripts/kms_process.py"
    )
    identity = SimpleNamespace(pid=4217)
    with patch.object(module, "_validate_pid_file"), \
      patch.object(module, "_validate_pid_directory"), \
      patch.object(
        module.safe_process,
        "wait_for_discovered_process",
        return_value=identity,
      ), \
      patch.object(
        module.safe_process,
        "publish_pid_file_for_identity",
        side_effect=Fail("PID file identifies process 4218, expected 4217"),
      ) as publish_pid, \
      patch.object(module, "rollback_started_process") as rollback, \
      self.assertRaisesRegex(Fail, "identifies process"):
      module.secure_started_process(
        "/run/ranger_kms/rangerkms.pid", "kms", "kms"
      )
    publish_pid.assert_called_once_with(
      "/run/ranger_kms/rangerkms.pid",
      identity,
      "kms",
      ("-Dproc_rangerkms",),
      "kms",
      "kms",
    )
    rollback.assert_called_once_with(
      "/run/ranger_kms/rangerkms.pid", identity, "kms"
    )

  def test_start_timeout_terminates_the_process_group(self):
    source = (KMS / "package/scripts/kms_service.py").read_text()
    self.assertIn("timeout=60", source)
    self.assertIn(
      "timeout_kill_strategy=TerminateStrategy.KILL_PROCESS_GROUP", source
    )

  def test_start_rollback_uses_only_the_pinned_identity(self):
    module = load_module(
      "kms_process_rollback_test", KMS / "package/scripts/kms_process.py"
    )
    identity = SimpleNamespace(pid=4217)
    with patch.object(module, "_validate_pid_file"), \
      patch.object(module, "_validate_pid_directory"), \
      patch.object(module.safe_process, "terminate_process") as terminate, \
      patch.object(module.safe_process, "read_pid", return_value=4217), \
      patch.object(module.safe_process, "remove_pid_file_if_stopped") as remove, \
      patch.object(module.safe_process, "discover_running_process") as discover:
      module.rollback_started_process(
        "/run/ranger_kms/rangerkms.pid", identity, "kms"
      )

    discover.assert_not_called()
    terminate.assert_called_once_with(identity, "kms", ("-Dproc_rangerkms",))
    remove.assert_called_once_with(
      "/run/ranger_kms/rangerkms.pid",
      4217,
      "kms",
      ("-Dproc_rangerkms",),
    )

  def test_lifecycle_stops_and_removes_only_the_matching_pid(self):
    module = load_module(
      "kms_process_stop_test", KMS / "package/scripts/kms_process.py"
    )
    identity = SimpleNamespace(pid=4217)
    with patch.object(module, "find_process", return_value=identity), \
      patch.object(module.safe_process, "terminate_process") as terminate, \
      patch.object(module.safe_process, "read_pid", return_value=4217), \
      patch.object(module.safe_process, "remove_pid_file_if_stopped") as remove:
      module.stop_process(
        "/run/ranger_kms/rangerkms.pid", "kms", "kms"
      )

    terminate.assert_called_once_with(
      identity,
      "kms",
      ("-Dproc_rangerkms",),
    )
    remove.assert_called_once_with(
      "/run/ranger_kms/rangerkms.pid",
      4217,
      "kms",
      ("-Dproc_rangerkms",),
    )

  def test_service_check_url_rejects_invalid_network_values(self):
    with patch.dict(
      sys.modules, {"kms_process": SimpleNamespace(check_process=MagicMock())}
    ):
      module = load_module(
        "kms_service_check_url_test", KMS / "package/scripts/service_check.py"
      )

    self.assertEqual(
      "https://kms.example.com:9393/kms/v1/keys/names",
      module.kms_service_url("https", "kms.example.com", "9393"),
    )
    self.assertEqual(
      "http://[2001:db8::1]:9292/kms/v1/keys/names",
      module.kms_service_url("http", "2001:db8::1", 9292),
    )
    for values in (
      ("file", "kms.example.com", 9292),
      ("http", "kms.example.com/path", 9292),
      ("http", "kms.example.com", 0),
      ("http", "kms.example.com", "9292;id"),
    ):
      with self.subTest(values=values), self.assertRaises(Fail):
        module.kms_service_url(*values)

  def test_secure_service_check_keeps_pid_check_and_propagates_http_failure(self):
    with patch.dict(
      sys.modules, {"kms_process": SimpleNamespace(check_process=MagicMock())}
    ):
      module = load_module(
        "kms_service_check_secure_test", KMS / "package/scripts/service_check.py"
      )
    params = SimpleNamespace(
      ranger_kms_pid_file="/var/run/ranger_kms/rangerkms.pid",
      kms_user="kms",
      kms_group="kms",
      security_enabled=True,
      tmp_dir="/var/run/ambari-agent/tmp",
      kinit_path_local="/usr/bin/kinit",
      rangerkms_keytab="/etc/security/keytabs/rangerkms.service.keytab",
      rangerkms_principal="rangerkms/kms.example.com@EXAMPLE.COM",
      url_scheme="https",
      current_host="kms.example.com",
      kms_port="9393",
    )
    cache = MagicMock()
    cache.environment = {"KRB5CCNAME": "FILE:/private/kms/krb5cc"}
    cache.__enter__.return_value = cache
    cache.__exit__.return_value = False
    execute_error = Fail("Ranger KMS endpoint failed")

    with patch.dict(sys.modules, {"params": params}), \
      patch.object(module, "check_process") as check_process, \
      patch.object(module, "PrivateKerberosCache", return_value=cache) as factory, \
      patch.object(module, "Execute", side_effect=execute_error) as execute, \
      self.assertRaisesRegex(Fail, "endpoint failed"):
      module.KmsServiceCheck().service_check(SimpleNamespace(set_params=MagicMock()))

    check_process.assert_called_once_with(
      "/var/run/ranger_kms/rangerkms.pid", "kms", "kms"
    )
    factory.assert_called_once_with(
      "kms",
      "kms",
      temp_dir="/var/run/ambari-agent/tmp",
      prefix="ambari-ranger-kms-check-",
    )
    cache.kinit.assert_called_once_with(
      "/usr/bin/kinit",
      "/etc/security/keytabs/rangerkms.service.keytab",
      "rangerkms/kms.example.com@EXAMPLE.COM",
      timeout=30,
    )
    command = execute.call_args.args[0]
    self.assertIn("--negotiate", command)
    self.assertEqual("https://kms.example.com:9393/kms/v1/keys/names", command[-1])
    self.assertEqual(
      {"KRB5CCNAME": "FILE:/private/kms/krb5cc"},
      execute.call_args.kwargs["environment"],
    )
    self.assertEqual("kms", execute.call_args.kwargs["user"])
    self.assertIs(Fail, cache.__exit__.call_args.args[0])
    self.assertIs(execute_error, cache.__exit__.call_args.args[1])

  def test_nonsecure_service_check_sends_encoded_repository_identity(self):
    with patch.dict(
      sys.modules, {"kms_process": SimpleNamespace(check_process=MagicMock())}
    ):
      module = load_module(
        "kms_service_check_simple_test", KMS / "package/scripts/service_check.py"
      )
    params = SimpleNamespace(
      ranger_kms_pid_file="/var/run/ranger_kms/rangerkms.pid",
      kms_user="kms",
      kms_group="kms",
      security_enabled=False,
      repo_config_username="keyadmin&user.name=other",
      url_scheme="http",
      current_host="kms.example.com",
      kms_port="9292",
    )
    with patch.dict(sys.modules, {"params": params}), \
      patch.object(module, "check_process"), \
      patch.object(module, "PrivateKerberosCache") as cache, \
      patch.object(module, "Execute") as execute:
      module.KmsServiceCheck().service_check(SimpleNamespace(set_params=MagicMock()))

    command = execute.call_args.args[0]
    endpoint = urlsplit(command[-1])
    self.assertEqual("/kms/v1/keys/names", endpoint.path)
    self.assertEqual(
      {"user.name": [params.repo_config_username]}, parse_qs(endpoint.query)
    )
    self.assertNotIn("--negotiate", command)
    self.assertNotIn("--user", command)
    cache.assert_not_called()

  def test_nonsecure_service_check_rejects_missing_identity(self):
    with patch.dict(
      sys.modules, {"kms_process": SimpleNamespace(check_process=MagicMock())}
    ):
      module = load_module(
        "kms_service_check_simple_credentials_test", KMS / "package/scripts/service_check.py"
      )
    for username in (None, "", " ", False):
      params = SimpleNamespace(
        ranger_kms_pid_file="/var/run/ranger_kms/rangerkms.pid",
        kms_user="kms",
        kms_group="kms",
        security_enabled=False,
        repo_config_username=username,
        url_scheme="http",
        current_host="kms.example.com",
        kms_port="9292",
      )
      with self.subTest(username=username), \
        patch.dict(sys.modules, {"params": params}), \
        patch.object(module, "check_process"), \
        patch.object(module, "Execute") as execute, \
        self.assertRaisesRegex(Fail, "repository username"):
        module.KmsServiceCheck().service_check(SimpleNamespace(set_params=MagicMock()))
      execute.assert_not_called()

  def test_secure_service_check_rejects_missing_credentials_before_request(self):
    with patch.dict(
      sys.modules, {"kms_process": SimpleNamespace(check_process=MagicMock())}
    ):
      module = load_module(
        "kms_service_check_credentials_test", KMS / "package/scripts/service_check.py"
      )
    params = SimpleNamespace(
      ranger_kms_pid_file="/var/run/ranger_kms/rangerkms.pid",
      kms_user="kms",
      kms_group="kms",
      security_enabled=True,
      tmp_dir="/var/run/ambari-agent/tmp",
      kinit_path_local="/usr/bin/kinit",
      rangerkms_keytab="/etc/security/keytabs/rangerkms.service.keytab",
      url_scheme="https",
      current_host="kms.example.com",
      kms_port="9393",
    )

    with patch.dict(sys.modules, {"params": params}), \
      patch.object(module, "check_process") as check_process, \
      patch.object(module, "PrivateKerberosCache") as factory, \
      patch.object(module, "Execute") as execute, \
      self.assertRaisesRegex(Fail, "service principal and keytab"):
      module.KmsServiceCheck().service_check(SimpleNamespace(set_params=MagicMock()))

    check_process.assert_called_once_with(
      "/var/run/ranger_kms/rangerkms.pid", "kms", "kms"
    )
    factory.assert_not_called()
    execute.assert_not_called()

  def test_metadata_matches_bigtop_ranger_2_6_contract(self):
    root = ElementTree.parse(KMS / "metainfo.xml").getroot()
    self.assertEqual("2.6.0-1", root.findtext("./services/service/version"))
    os_families = {
      item.text
      for item in root.findall("./services/service/osSpecifics/osSpecific/osFamily")
    }
    self.assertIn("ubuntu22", os_families)
    self.assertTrue(any("redhat8" in item for item in os_families))
    self.assertFalse(any("redhat7" in item for item in os_families))

    override_root = ElementTree.parse(
      KMS.parents[2] / "3.4.0/services/RANGER_KMS/metainfo.xml"
    ).getroot()
    self.assertEqual("2.6.0-1", override_root.findtext("./services/service/version"))

  def test_required_setup_failures_are_propagated(self):
    source = (KMS / "package/scripts/kms.py").read_text()
    self.assertIn("Could not create Ranger KMS HDFS audit directories", source)
    self.assertIn("Could not get or create the Ranger KMS policy service", source)
    self.assertNotIn("/etc/init.d", source)

  def test_java_patch_keeps_database_and_package_ownership_boundaries(self):
    source = (KMS / "package/scripts/kms.py").read_text()
    java_patch = source[
      source.index("def setup_java_patch") : source.index("def do_keystore_setup")
    ]
    self.assertIn("user=params.kms_user", java_patch)
    self.assertIn('owner="root", group="root"', java_patch)

  def test_runtime_configuration_directories_are_private(self):
    source = (KMS / "package/scripts/kms.py").read_text()
    self.assertGreaterEqual(source.count("mode=0o750"), 3)

  def test_fixed_runtime_credentials_are_removed_and_validated_when_used(self):
    config_expectations = {
      "configuration/kms-properties.xml": "REPOSITORY_CONFIG_PASSWORD",
      "configuration/ranger-kms-site.xml": (
        "ranger.service.https.attrib.keystore.pass"
      ),
    }
    for relative_path, property_name in config_expectations.items():
      with self.subTest(property_name=property_name):
        root = ElementTree.parse(KMS / relative_path).getroot()
        properties = {
          item.findtext("name"): item for item in root.findall("property")
        }
        credential = properties[property_name]
        self.assertEqual("true", credential.attrib.get("require-input"))
        self.assertEqual("", credential.findtext("value", default=""))

    source = (KMS / "package/scripts/kms.py").read_text()
    self.assertIn(
      'params.ranger_kms_ssl_passwd, "Ranger KMS HTTPS keystore"', source
    )
    self.assertIn(
      'params.repo_config_password, "Ranger KMS repository config"', source
    )

  def test_advisor_requires_credentials_only_for_active_features(self):
    module = load_module("kms_credential_advisor_test", KMS / "service_advisor.py")
    validator = object.__new__(module.RangerKMSValidator)
    validator.getErrorItem = lambda message: message
    validator.toConfigurationValidationProblems = lambda items, _: items
    ssl_property = "ranger.service.https.attrib.ssl.enabled"
    password_property = "ranger.service.https.attrib.keystore.pass"
    runtime_properties = {
      "ranger.service.http.port": "9292",
      "ranger.service.https.port": "9393",
      "ranger.service.shutdown.port": "7085",
      "ranger.service.https.attrib.keystore.file": (
        "/etc/security/serverKeys/ranger-kms-keystore.jks"
      ),
      password_property: "",
    }

    self.assertEqual(
      [],
      validator.validateRuntimeSite(
        dict(runtime_properties, **{ssl_property: "false"}), {}, {}, {}, {}
      ),
    )
    validation = validator.validateRuntimeSite(
      dict(runtime_properties, **{ssl_property: "true"}), {}, {}, {}, {}
    )
    self.assertIn(password_property, [item["config-name"] for item in validation])

    repository_password = "REPOSITORY_CONFIG_PASSWORD"
    self.assertEqual(
      [],
      validator.validateRepositoryCredentials(
        {repository_password: ""}, {}, {}, {"services": []}, {}
      ),
    )
    validation = validator.validateRepositoryCredentials(
      {repository_password: " "},
      {},
      {},
      {
        "services": [
          {"StackServices": {"service_name": "RANGER"}},
        ]
      },
      {},
    )
    self.assertEqual(
      [repository_password], [item["config-name"] for item in validation]
    )

  def test_advisor_has_no_distribution_specific_legacy_names(self):
    advisor = (KMS / "service_advisor.py").read_text()
    for obsolete in ("HDP", "SPARK2", "livy2-env", "livy2_user", "OOZIE", "oozie-env"):
      with self.subTest(obsolete=obsolete):
        self.assertNotIn(obsolete, advisor)
    for current_mapping in (
      '"service": "YARN",\n        "config-type": "yarn-env"',
      '"service": "HIVE",\n        "config-type": "hive-env"',
      '"service": "LIVY",\n        "config-type": "livy-env"',
      '"service": "RANGER",\n        "config-type": "ranger-env"',
    ):
      with self.subTest(current_mapping=current_mapping):
        self.assertIn(current_mapping, advisor)

  def test_advisor_rejects_invalid_runtime_contract_values(self):
    module = load_module("kms_advisor_test", KMS / "service_advisor.py")
    self.assertTrue(module._valid_port("9292"))
    for invalid_port in (None, "", "0", "65536", "9292;shutdown"):
      with self.subTest(invalid_port=invalid_port):
        self.assertFalse(module._valid_port(invalid_port))
    self.assertTrue(module._valid_identity("kms"))
    for invalid_identity in (None, "", "root", "KMS User", "kms;id"):
      with self.subTest(invalid_identity=invalid_identity):
        self.assertFalse(module._valid_identity(invalid_identity))
    self.assertTrue(module._safe_pid_directory("/var/run/ranger_kms"))
    for invalid_directory in (
      "/tmp/ranger_kms",
      "/var/run/../tmp/ranger_kms",
      "var/run/ranger_kms",
      "/",
    ):
      with self.subTest(invalid_directory=invalid_directory):
        self.assertFalse(module._safe_pid_directory(invalid_directory))

  def test_missing_jdbc_driver_fails_before_download(self):
    source = (KMS / "package/scripts/kms.py").read_text()
    connector = source[
      source.index("def copy_jdbc_connector") : source.index("def enable_kms_plugin")
    ]
    self.assertLess(
      connector.index("JDBC driver cannot be downloaded"),
      connector.index("DownloadSource(params.driver_curl_source)"),
    )
    self.assertNotIn("Logger.error(error_message)", connector)


if __name__ == "__main__":
  unittest.main()
