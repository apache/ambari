#!/usr/bin/env python3
"""
Licensed to the Apache Software Foundation (ASF) under one
or more contributor license agreements. See the NOTICE file
distributed with this work for additional information
regarding copyright ownership. The ASF licenses this file
to you under the Apache License, Version 2.0 (the
"License"); you may not use this file except in compliance
with the License. You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing,
software distributed under the License is distributed on an
"AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY
KIND, either express or implied. See the License for the
specific language governing permissions and limitations
under the License.
"""

import json
from pathlib import Path
import tempfile
from types import ModuleType, SimpleNamespace
import sys
import unittest
from xml.etree import ElementTree
from unittest.mock import MagicMock, patch

from TestZeppelinLifecycleBigtop import SERVER, params_module
from resource_management.core.exceptions import Fail


class TestZeppelinLocalStateBigtop(unittest.TestCase):
  def setUp(self):
    temporary = tempfile.TemporaryDirectory()
    self.addCleanup(temporary.cleanup)
    self.root = Path(temporary.name)
    self.managed = self.root / "managed"
    self.managed.mkdir()
    self.state = self.root / "state"
    self.document = {"interpreterSettings": {
      "spark2": {"id": "spark2", "name": "spark2", "group": "spark", "properties": {}},
      "livy2": {"id": "livy2", "name": "livy2", "group": "livy", "properties": {}},
    }, "interpreterBindings": {}}
    self.params = params_module(
      config={"configurations": {"zeppelin-site": {"zeppelin.config.fs.dir": self.state.as_uri()}, "spark-env": {}}},
      zeppelin_conf_dir=str(self.managed), zeppelin_user="zeppelin", zeppelin_group="zeppelin",
      conf_stored_in_hdfs=False, HdfsResource=MagicMock(), exclude_interpreter_autoconfig="",
      zeppelin_interpreter=["spark", "livy"], spark_home="/usr/bigtop/current/spark-client",
      livy2_livyserver_protocol="http", livy2_livyserver_host="livy.example.test",
      livy2_livyserver_port="8999", security_enabled=False,
      local_notebook_dir=str(self.root / "notebook"), zeppelin_interpreter_config_upgrade=True,
      zeppelin_daemon="/usr/bigtop/current/zeppelin-server/bin/zeppelin-daemon.sh",
      zeppelin_pid_file=str(self.root / "zeppelin.pid"), java64_home="/java17",
    )
    template = ModuleType("interpreter_json_template")
    template.template = json.dumps(self.document)
    self.modules = patch.dict(sys.modules, {"params": self.params, "interpreter_json_template": template})
    self.modules.start()
    self.addCleanup(self.modules.stop)
    self.directories, self.files = [], []
    for target, replacement in [("Directory", self.make_directory), ("File", self.write_file)]:
      patcher = patch.object(SERVER, target, side_effect=replacement)
      patcher.start()
      self.addCleanup(patcher.stop)
    patcher = patch.object(SERVER.sudo, "read_file", side_effect=lambda path: Path(path).read_text())
    patcher.start()
    self.addCleanup(patcher.stop)
    self.server = object.__new__(SERVER.ZeppelinServer)

  def make_directory(self, path, **options):
    self.directories.append((str(path), options))
    Path(path).mkdir(parents=True, exist_ok=True)
    Path(path).chmod(options["mode"])

  def test_only_bigtop_36_declares_the_repository_for_fresh_installs(self):
    stack = Path(__file__).resolve().parents[2] / "main/resources/stacks/BIGTOP"
    for version in ("3.2.0", "3.3.0", "3.6.0"):
      site = stack / version / "services/ZEPPELIN/configuration/zeppelin-site.xml"
      entries = ElementTree.parse(site).findall(
        "./property[name='zeppelin.interpreter.localRepo']"
      ) if site.exists() else []
      if version == "3.6.0":
        entry, = entries
        self.assertEqual("/var/lib/zeppelin/local-repo", entry.findtext("value"))
        self.assertEqual("false", entry.find("on-ambari-upgrade").get("add"))
      else:
        self.assertEqual([], entries)

  def test_repository_preserves_custom_values_and_older_stacks(self):
    site = self.params.config["configurations"]["zeppelin-site"]
    self.params.stack_version_formatted = "3.6.0"
    SERVER.prepare_interpreter_repository(self.params)
    site["zeppelin.interpreter.localRepo"] = "/srv/admin/repository"
    SERVER.prepare_interpreter_repository(self.params)
    self.assertEqual("/srv/admin/repository", site["zeppelin.interpreter.localRepo"])
    site["zeppelin.interpreter.localRepo"] = "/var/lib/zeppelin/local-repo"
    for version in ("3.2.0", "3.3.0"):
      self.params.stack_version_formatted = version
      SERVER.prepare_interpreter_repository(self.params)
    self.assertEqual([], self.directories)

  def test_repository_is_created_once_and_preserves_existing_contents(self):
    path = self.root / "local-repo"
    self.params.stack_version_formatted = "3.6.0"
    self.params.config["configurations"]["zeppelin-site"]["zeppelin.interpreter.localRepo"] = str(path)
    with patch.object(SERVER, "DEFAULT_INTERPRETER_REPOSITORY", str(path)):
      SERVER.prepare_interpreter_repository(self.params)
      marker = path / "retained"
      marker.write_text("original")
      SERVER.prepare_interpreter_repository(self.params)
    self.assertEqual("original", marker.read_text())
    self.assertEqual((str(path), dict(owner="zeppelin", group="zeppelin", mode=0o750, create_parents=True)), self.directories[-1])

  def test_repository_rejects_symlink_without_changing_target(self):
    path = self.root / "local-repo"
    path.symlink_to(self.managed, target_is_directory=True)
    self.params.stack_version_formatted = "3.6.0"
    self.params.config["configurations"]["zeppelin-site"]["zeppelin.interpreter.localRepo"] = str(path)
    with patch.object(SERVER, "DEFAULT_INTERPRETER_REPOSITORY", str(path)):
      with self.assertRaises(Fail):
        SERVER.prepare_interpreter_repository(self.params)
    self.assertEqual([], self.directories)

  def write_file(self, path, **options):
    self.files.append((str(path), options))
    Path(path).write_text(options["content"])
    Path(path).chmod(options["mode"])

  def assert_managed_state(self):
    result = json.loads((self.state / "interpreter.json").read_text())
    settings = result["interpreterSettings"]
    self.assertEqual("yarn-client", settings["spark2"]["properties"]["master"]["value"])
    self.assertEqual(self.params.spark_home, settings["spark2"]["properties"]["SPARK_HOME"]["value"])
    self.assertEqual("http://livy.example.test:8999", settings["livy2"]["properties"]["zeppelin.livy.url"]["value"])
    state_calls = [options for path, options in self.directories if path == str(self.state)]
    self.assertTrue(state_calls)
    self.assertTrue(all(options == {"owner": "zeppelin", "group": "zeppelin", "mode": 0o750, "create_parents": True} for options in state_calls))
    self.assertTrue(all(path != str(self.managed) for path, _ in self.directories))
    self.assertTrue(all(options["owner"] == "zeppelin" and options["group"] == "zeppelin" and options["mode"] == 0o640 for _, options in self.files))
    self.params.HdfsResource.assert_not_called()

  def test_fresh_state_contains_the_managed_spark_and_livy_settings(self):
    self.server.create_interpreter_json()
    self.server.update_zeppelin_interpreter()
    self.assert_managed_state()
    self.assertFalse((self.managed / "interpreter.json").exists())

  def test_start_migrates_legacy_json_into_the_selected_fresh_directory(self):
    original = json.dumps(self.document)
    (self.managed / "interpreter.json").write_text(original)
    self.server.configure = MagicMock()
    self.server.create_zeppelin_dir = MagicMock()
    self.server.reset_interpreter_settings = MagicMock()
    with patch.object(SERVER, "start_zeppelin", return_value=SimpleNamespace(pid=4123)):
      self.server.start(MagicMock())
    self.assert_managed_state()
    self.assertEqual(original, (self.managed / "interpreter.json").read_text())

  def test_unset_local_storage_preserves_the_legacy_configuration_target(self):
    self.params.config["configurations"]["zeppelin-site"] = {}
    self.server.set_interpreter_settings(self.document)
    self.assertEqual(self.document, json.loads((self.managed / "interpreter.json").read_text()))
    self.assertEqual([], self.directories)

  def test_hdfs_storage_preserves_legacy_staging_and_upload(self):
    self.params.config["configurations"]["zeppelin-site"]["zeppelin.config.fs.dir"] = "hdfs://namenode.example.test/user/zeppelin/conf"
    self.params.conf_stored_in_hdfs = True
    self.server.set_interpreter_settings(self.document)
    self.assertEqual(self.document, json.loads((self.managed / "interpreter.json").read_text()))
    upload = self.params.HdfsResource.call_args_list[1]
    self.assertEqual(str(self.managed / "interpreter.json"), upload.kwargs["source"])
    self.assertEqual("create_on_execute", upload.kwargs["action"])
    self.assertEqual([], self.directories)

  def test_unsafe_local_uris_fail_before_any_state_write(self):
    for uri in ["file://remote.example.test/state", "file://[invalid/state", "file:relative", "file:///", "file:///var/lib", self.managed.as_uri(), self.state.as_uri() + "?query=true", "file:///tmp/bad%00state"]:
      with self.subTest(uri=uri):
        self.params.config["configurations"]["zeppelin-site"]["zeppelin.config.fs.dir"] = uri
        with self.assertRaises(Fail):
          self.server.set_interpreter_settings(self.document)
    self.assertEqual([], self.directories)
    self.assertEqual([], self.files)

  def test_invalid_existing_state_is_not_silently_replaced(self):
    self.state.mkdir()
    target = self.state / "interpreter.json"
    target.write_text("null")
    with self.assertRaises(Fail):
      self.server.get_interpreter_settings()
    self.assertEqual("null", target.read_text())
    self.assertEqual([], self.files)

  def test_symlinked_state_file_is_not_followed(self):
    self.state.mkdir()
    other = self.root / "other.json"
    other.write_text("unchanged")
    (self.state / "interpreter.json").symlink_to(other)
    with self.assertRaises(Fail):
      self.server.set_interpreter_settings(self.document)
    self.assertEqual("unchanged", other.read_text())
    self.assertEqual([], self.files)


if __name__ == "__main__":
  unittest.main()
