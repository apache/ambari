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

import hashlib
import json
import stat
import tempfile
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch, Mock

import jdk_provider
import jdk_yum_helper as helper
from jdk_query import JdkQuery
from jdk_install import JdkInstall
from resource_management.core.exceptions import Fail


def command(role, params):
  return {"role": role, "roleCommand": "ACTIONEXECUTE", "clusterId": 11, "taskId": "42",
          "commandParams": {"script": role + ".py"}, "roleParams": params}


class TestJdkYum(unittest.TestCase):
  def setUp(self):
    constants = SimpleNamespace(TS_INSTALL=20, TS_TRUEINSTALL=30)
    modules = patch.dict(sys.modules, {"yum.constants": constants})
    modules.start()
    self.addCleanup(modules.stop)
    self.pkg = SimpleNamespace(repoid="internal", name="java-11-openjdk-devel",
      epoch="0", version="11", release="1", arch="x86_64",
      repo=SimpleNamespace(gpgcheck=True), returnIdSum=lambda: ("sha256", "a" * 64))
    self.item = SimpleNamespace(po=self.pkg, output_state=20)
    self.allowed = {"a" * 64}
    config = patch("jdk_provider.CONFIG", "/nonexistent/ambari-agent/test-jdk-provider.conf")
    config.start()
    self.addCleanup(config.stop)

  def test_repo_and_dependencies_bind_confirmation(self):
    old = helper.transaction("11", [self.item], self.allowed)
    self.pkg.repoid = "other"
    self.assertNotEqual(old["plan"], helper.transaction("11", [self.item], self.allowed)["plan"])
    dep = SimpleNamespace(po=SimpleNamespace(name="dep", repo=self.pkg.repo,
      returnIdSum=lambda: ("sha256", "b" * 64)), output_state=20)
    with self.assertRaises(ValueError):
      helper.transaction("11", [self.item, dep], self.allowed)

  def test_reject_changes_and_unsigned_sources(self):
    for state in (10, 40, 50):
      self.item.output_state = state
      with self.assertRaises(ValueError):
        helper.transaction("11", [self.item], self.allowed)
    self.item.output_state = 20
    self.pkg.repo.gpgcheck = False
    with self.assertRaises(ValueError):
      helper.transaction("11", [self.item], self.allowed)

  @patch("jdk_provider.subprocess.run")
  def test_query_never_installs(self, run):
    action = JdkQuery()
    action.get_config = Mock(return_value=command("jdk_query", {"jdk_major": "11", "jdk_provider": "yum"}))
    action.put_structured_out = Mock()
    row = ["internal", self.pkg.name, "0", "11", "1", "x86_64", "a" * 64]
    plan = helper.plan_digest("11", [row])
    response = {"schema": 1, "major": "11", "selection": "query",
                "state": "available", "plan": plan, "packages": [row]}
    run.return_value.stdout = json.dumps(response)
    action.actionexecute(None)
    self.assertEqual(run.call_args[0][0][-1], "query")
    result = action.put_structured_out.call_args[0][0]["jdk"]
    self.assertEqual(result, dict(schema=2, major="11", provider="yum", selection="query",
                                  state="available", plan=plan, details=[" ".join(row)]))
    for invalid in (b'{}', b'noise', json.dumps(dict(response, major="17")),
                    json.dumps(dict(response, schema=True)),
                    json.dumps(dict(response, selection="foreign")),
                    json.dumps(dict(response, plan=helper.plan_digest("17", [row]))),
                    json.dumps(dict(response, packages=[["foreign"] + row[1:]])),
                    json.dumps(dict(response, packages=[["internal"]]))):
      run.return_value.stdout = invalid
      with self.assertRaises(Fail):
        action.actionexecute(None)

  @patch("jdk_provider.subprocess.run")
  def test_invalid_install_and_broken_home(self, run):
    action = JdkInstall()
    params = {"jdk_major": "11", "jdk_provider": "yum"}
    action.get_config = Mock(return_value=command("jdk_install", params))
    action.put_structured_out = Mock()
    with self.assertRaises(Fail):
      action.actionexecute(None)
    run.assert_not_called()
    params["jdk_plan"] = "a" * 64
    run.return_value.stdout = json.dumps({"schema": 1, "major": "11", "selection": "a" * 64,
      "state": "installed", "rpm": "test", "home": "/nonexistent"})
    with self.assertRaises(Fail):
      action.actionexecute(None)
    self.assertEqual(action.put_structured_out.call_args[0][0]["jdk"]["state"], "failed")

  @patch("jdk_provider.subprocess.run")
  def test_install_requires_a_cluster_scoped_install_task(self, run):
    action = JdkInstall()
    action.put_structured_out = Mock()
    params = {"jdk_major": "11", "jdk_provider": "yum", "jdk_plan": "a" * 64}
    header = command("jdk_install", params)
    for invalid in (dict(header, clusterId="-1"), dict(header, taskId=None),
                    dict(header, role="jdk_query"), dict(header, roleCommand="START"),
                    dict(header, commandParams={"script": "jdk_query.py"}),
                    dict(header, roleParams=None, commandParams=dict(params, script="jdk_install.py"))):
      action.get_config = Mock(return_value=invalid)
      with self.assertRaises(Fail):
        action.actionexecute(None)
    run.assert_not_called()

  @patch("jdk_yum_helper.approved", return_value={"a" * 64})
  def test_discover_only_approved_versions(self, policy):
    base = Mock()
    base.rpmdb.searchNevra.return_value = []
    base.pkgSack.searchNevra.side_effect = lambda name, arch: [self.pkg] if name == self.pkg.name else []
    self.assertEqual(helper.execute(base, "discover", "query")["versions"], ["11"])
    self.pkg.repo.gpgcheck = False
    self.assertEqual(helper.execute(base, "discover", "query")["versions"], [])
    base.install.assert_not_called()

  @patch("jdk_yum_helper.approved", return_value={"a" * 64})
  def test_yum_rechecks_plan_for_selected_tool_before_install(self, policy):
    base = Mock()
    base.rpmdb.searchNevra.return_value = []
    base.pkgSack.searchNevra.return_value = [self.pkg]
    base.buildTransaction.return_value = (2,)
    base.tsInfo.getMembers.return_value = [self.item]
    preview = helper.execute(base, "11", "query")
    plan = preview["plan"]
    foreign = hashlib.sha256(json.dumps(["fixture", "11", preview["packages"]],
                                        separators=(",", ":")).encode("ascii")).hexdigest()
    with self.assertRaises(ValueError):
      helper.execute(base, "11", foreign)
    with self.assertRaises(ValueError):
      helper.execute(base, "11", helper.plan_digest("17", preview["packages"]))
    self.pkg.repoid = "changed"
    with self.assertRaises(ValueError):
      helper.execute(base, "11", plan)
    base.processTransaction.assert_not_called()

  @patch("jdk_yum_helper.approved", return_value={"a" * 64})
  @patch("jdk_yum_helper.defaults")
  def test_changed_defaults_or_wrong_installed_package_fail_verification(self, defaults, policy):
    base = Mock()
    base.rpmdb.searchNevra.return_value = []
    base.pkgSack.searchNevra.return_value = [self.pkg]
    base.buildTransaction.return_value = (2,)
    base.tsInfo.getMembers.return_value = [self.item]
    self.pkg.pkgtup = (self.pkg.name, self.pkg.arch, "0", "11", "1")
    plan = helper.execute(base, "11", "query")["plan"]
    defaults.side_effect = [["/java8"], ["/java11"], ["/java8"], ["/java8"]]
    with self.assertRaises(ValueError):
      helper.execute(base, "11", plan)
    base.processTransaction.assert_called_once()
    base.rpmdb.searchPkgTuple.assert_not_called()
    base.rpmdb.searchPkgTuple.return_value = []
    with self.assertRaises(ValueError):
      helper.execute(base, "11", plan)
    base.rpmdb.searchPkgTuple.assert_called_once_with(self.pkg.pkgtup)


class TestJdkProvider(unittest.TestCase):
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.home = Path(tmp.name)
    self.config = self.home / "tools.conf"
    path = patch("jdk_provider.CONFIG", str(self.config))
    path.start()
    self.addCleanup(path.stop)
    # Test administrator ownership independently of the account running CI.
    self.info = patch("jdk_provider.fstat",
                      return_value=SimpleNamespace(st_uid=0, st_mode=stat.S_IFREG | 0o644))
    self.meta = self.info.start()
    self.addCleanup(self.info.stop)

  def run_action(self, major, provider=None, plan=None):
    action = JdkInstall() if plan else JdkQuery()
    params = {"jdk_major": major}
    if provider:
      params["jdk_provider"] = provider
    if plan:
      params["jdk_plan"] = plan
    action.get_config = Mock(return_value=command("jdk_install" if plan else "jdk_query", params))
    action.put_structured_out = Mock()
    action.actionexecute(None)
    return action.put_structured_out.call_args[0][0]["jdk"]

  def test_configuration_is_a_host_allowlist(self):
    self.assertEqual(self.run_action("providers")["providers"], ["yum"])
    self.config.write_text("")
    self.assertEqual(self.run_action("providers")["providers"], [])
    with self.assertRaises(Fail):
      self.run_action("discover", "yum")
    self.config.write_text("unknown")
    with self.assertRaises(Fail):
      self.run_action("providers")
    self.config.write_text("yum")
    self.meta.return_value.st_uid = 1
    with self.assertRaises(Fail):
      self.run_action("providers")
    self.meta.return_value.st_uid = 0
    self.meta.return_value.st_mode |= 0o020
    with self.assertRaises(Fail):
      self.run_action("providers")

  def test_dangling_configuration_link_does_not_enable_default(self):
    self.config.symlink_to(self.home / "missing")
    with self.assertRaises(Fail):
      self.run_action("providers")

  def test_reject_malformed_provider_responses(self):
    self.config.write_text("fixture")
    tool = Mock()
    with patch.dict(jdk_provider.PROVIDERS, {"fixture": lambda: tool}):
      for versions in (None, [23], ["23", "23"], ["1.8"]):
        tool.capabilities.return_value = versions
        with self.assertRaises(Fail):
          self.run_action("discover", "fixture")
      for invalid in (None, {"state": "available", "plan": "a" * 64, "details": []},
                      {"state": "available", "plan": "x", "details": ["preview"]},
                      {"state": "installed", "home": "/usr/lib/jvm/missing"}):
        tool.preview.return_value = invalid
        with self.assertRaises(Fail):
          self.run_action("23", "fixture")
      tool.install.assert_not_called()

  def test_capabilities_include_verified_local_jdks_for_both_tools(self):
    for provider in (jdk_provider.YumProvider(), jdk_provider.DnfProvider()):
      with patch.object(provider, "_run", return_value={
        "state": "supported", "versions": ["17"], "existing": {"11": "/opt/11", "8": "/broken"}
      }), patch("ambari_agent.JavaInventory.feature", side_effect=[11, None]):
        self.assertEqual(["11", "17"], provider.capabilities())

  def test_defaults_preserve_existing_tools_only(self):
    self.assertFalse(helper.defaults_changed([None, None], ["java", "javac"]))
    self.assertFalse(helper.defaults_changed(["java", None], ["java", "javac"]))
    self.assertTrue(helper.defaults_changed(["java", None], ["other", "javac"]))

  def test_non_rpm_tool_from_discovery_to_verified_install(self):
    home = self.home / "example"
    token = hashlib.sha256(b"fixture:23:example").hexdigest()

    class Fixture(jdk_provider.RuntimeProvider):
      def capabilities(self):
        return ["23"]

      def preview(self, major):
        if home.exists():
          return {"state": "present", "home": str(home)}
        return {"state": "available", "plan": token, "details": ["Example JDK 23"]}

      def install(self, major, plan):
        if major != "23" or plan != token:
          raise ValueError("Changed selection")
        if home.exists():
          return self.preview(major)
        (home / "bin").mkdir(parents=True)
        for tool in ("java", "javac"):
          path = home / "bin" / tool
          path.touch(mode=0o755)
        (home / "release").write_text('JAVA_VERSION="23.0.1"')
        return {"state": "installed", "home": str(home)}

    with patch.dict(jdk_provider.PROVIDERS, {"fixture": Fixture}):
      self.config.write_text("fixture\nyum\n")
      self.assertEqual(self.run_action("providers")["providers"], ["fixture", "yum"])
      self.assertEqual(self.run_action("discover", "fixture"), dict(schema=2, state="supported",
        major="discover", selection="query", provider="fixture", versions=["23"]))
      self.assertEqual(self.run_action("23", "fixture")["details"], ["Example JDK 23"])
      with self.assertRaises(Fail):
        self.run_action("23", "fixture", "f" * 64)
      self.config.write_text("yum")
      with self.assertRaises(Fail):
        self.run_action("23", "fixture", token)
      self.assertFalse(home.exists())
      self.config.write_text("fixture")
      self.assertEqual(self.run_action("23", "fixture", token), dict(schema=2, state="installed",
        major="23", selection=token, provider="fixture", home=str(home)))
      self.assertEqual(self.run_action("23", "fixture", token)["state"], "present")
    from ambari_agent.JavaInventory import installed_jdks
    self.assertEqual([], installed_jdks([]))
    self.assertEqual([str(home)], [j["home"] for j in installed_jdks([], [str(home)])])
    with patch.dict(jdk_provider.PROVIDERS, {"fixture": Fixture}):
      with self.assertRaises(Fail):
        self.run_action("11", "fixture")
