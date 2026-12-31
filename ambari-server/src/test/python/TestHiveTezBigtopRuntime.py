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

from pathlib import Path
from functools import partial
import os
import pwd
from resource_management.libraries.providers.hdfs_resource import WebHDFSCallException
import runpy
import shlex
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from xml.etree import ElementTree

BASE = Path(__file__).resolve().parents[2] / "main/resources/stacks/BIGTOP"


def properties(version, service, name):
  path = BASE / version / "services" / service / "configuration" / (name + ".xml")
  return {
    item.findtext("name"): item.findtext("value")
    for item in ElementTree.parse(path).findall("property")
  }


class TestHiveTezBigtopRuntime(unittest.TestCase):
  def setUp(self):
    scripts = BASE / "3.2.0/services/HIVE/package/scripts"
    self.stage = runpy.run_path(str(scripts / "hive_tez_runtime.py"))["stage_tez_runtime"]
    directory = tempfile.TemporaryDirectory()
    self.addCleanup(directory.cleanup)
    self.archive = Path(directory.name) / "current/tez-client/lib/tez.tar.gz"
    self.archive.parent.mkdir(parents=True)
    self.archive.write_bytes(b"fixture")
    self.tez = {"tez.lib.uris": "{{tez_lib_uris}}"}
    self.jar = Path(directory.name) / "current/hive-client/lib/commons-collections-3.2.2.jar"
    self.jar.parent.mkdir(parents=True)
    self.jar.write_bytes(b"jar")
    self.params = SimpleNamespace(
      stack_version_formatted_major="3.6.0",
      stack_root=directory.name,
      default_fs="hdfs://cluster",
      config={"configurations": {"tez-site": self.tez, "hiveserver2-site": {}}},
      sysprep_skip_copy_tarballs_hdfs=False,
    )
    self.files = {}
    self.web = Mock()
    self.web.run_command.side_effect = self.request
    self.dfs = Mock(side_effect=self.upload)
    self.stage = partial(self.stage, web=lambda: self.web)
    self.base = "/bigtop/apps/3.6.0/tez/"
    self.params.hdfs_user = pwd.getpwuid(os.getuid()).pw_name

  def upload(self, command, *args):
    if command == "-put":
      source, target = args
      self.files[target] = Path(source).read_bytes()
    return 0

  def request(self, target, operation, **kwargs):
    if target not in self.files:
      raise WebHDFSCallException(
        "diagnostic only", {"RemoteException": {"exception": "FileNotFoundException"}},
        status_code="404",
      )
    if operation == "OPEN":
      Path(kwargs["file_to_put"]).write_bytes(self.files[target])
      return ""
    self.assertEqual("GETFILESTATUS", operation)
    return {"FileStatus": {
      "type": "FILE", "fileId": 42, "modificationTime": 17,
      "length": len(self.files[target]), "owner": self.params.hdfs_user,
      "permission": "644", "pathSuffix": "",
    }}

  def test_publication_and_repeat(self):
    server = self.stage(self.params, self.dfs)
    self.assertEqual({"tez.aux.uris": self.base + self.jar.name}, server)
    self.assertEqual({}, self.params.config["configurations"]["hiveserver2-site"])
    self.assertEqual(b"fixture", self.files[self.base + "tez.tar.gz"])
    self.dfs.reset_mock()
    self.stage(self.params, self.dfs)
    self.dfs.assert_not_called()

  def test_same_length_wrong_content_rejected_before_and_after_upload(self):
    self.files[self.base + "tez.tar.gz"] = b"altered"
    with self.assertRaisesRegex(ValueError, "digest"):
      self.stage(self.params, self.dfs)
    self.dfs.assert_not_called()
    self.files.clear()
    def corrupt(command, *args):
      if command == "-put":
        self.files[args[1]] = b"altered"
      return 0
    self.dfs.side_effect = corrupt
    with self.assertRaisesRegex(ValueError, "digest"):
      self.stage(self.params, self.dfs)

  def test_permission_and_transport_errors_do_not_upload(self):
    for error in (
      WebHDFSCallException("404", {"RemoteException": {"exception": "FileNotFoundException"}}, status_code="403"),
      WebHDFSCallException("404", {"RemoteException": {"exception": "AccessControlException"}}, status_code="404"),
      TimeoutError("FileNotFoundException"),
    ):
      self.web.run_command.side_effect = error
      with self.assertRaises(type(error)):
        self.stage(self.params, self.dfs)
    self.dfs.assert_not_called()

  def test_stale_foreign_or_malformed_status_is_rejected(self):
    target = self.base + "tez.tar.gz"
    self.files[target] = b"fixture"
    real = self.request(target, "GETFILESTATUS")
    for bad in ({}, {"fileId": True}, {"owner": "other"}, {"permission": "666"}, {"length": 99}):
      self.web.run_command.side_effect = [{"FileStatus": bad if not bad else {**real["FileStatus"], **bad}}]
      with self.assertRaises(ValueError):
        self.stage(self.params, self.dfs)
    self.dfs.assert_not_called()
    def stale(path, op, **args):
      if op == "OPEN":
        self.request(path, op, **args)
        self.files[path] = b"changed"
        return ""
      result = self.request(path, op, **args)
      if op == "GETFILESTATUS" and self.files[path] == b"changed":
        result["FileStatus"]["fileId"] += 1
      return result
    self.web.run_command.side_effect = stale
    with self.assertRaisesRegex(ValueError, "changed"):
      self.stage(self.params, self.dfs)

  def test_successful_transfer_without_remote_file_is_not_success(self):
    self.dfs.side_effect = lambda *args: 0
    with patch("time.sleep"), self.assertRaises(RuntimeError):
      self.stage(self.params, self.dfs)

  def test_concurrent_publication_requires_identical_readback(self):
    def peer(command, *args):
      self.upload(command, *args)
      return int(command == "-put")
    self.dfs.side_effect = peer
    self.stage(self.params, self.dfs)
    self.assertEqual(2, len(self.files))

  def test_admin_uris_are_preserved(self):
    self.jar.unlink()
    custom = {"tez.aux.uris": "hdfs:///admin.jar"}
    self.params.config["configurations"]["hiveserver2-site"] = custom
    self.files[self.base + "tez.tar.gz"] = b"fixture"
    self.assertEqual(custom, self.stage(self.params, self.dfs))
    self.dfs.assert_not_called()

  def test_custom_runtime_sysprep_and_unrelated_versions_are_untouched(self):
    self.archive.unlink()
    self.tez["tez.lib.uris"] = "hdfs:///custom/tez.tar.gz"
    self.stage(self.params, self.dfs)
    self.tez["tez.lib.uris"] = "{{tez_lib_uris}}"
    self.params.sysprep_skip_copy_tarballs_hdfs = True
    self.stage(self.params, self.dfs)
    self.params.sysprep_skip_copy_tarballs_hdfs = False
    self.params.stack_version_formatted_major = "3.3.0"
    self.stage(self.params, self.dfs)
    self.dfs.assert_not_called()

  def test_managed_runtime_requires_local_archive(self):
    self.archive.unlink()
    with self.assertRaises(FileNotFoundError):
      self.stage(self.params, self.dfs)
    self.dfs.assert_not_called()

  def test_hive_runtime_override_and_non_hdfs_filesystem_are_not_managed(self):
    self.archive.unlink()
    configs = self.params.config["configurations"]
    for service in ("hive-site", "hiveserver2-site"):
      configs[service] = {"tez.lib.uris": "hdfs:///external/runtime.tar.gz"}
      self.stage(self.params, self.dfs)
      configs[service] = {}
    self.params.default_fs = "file:///"
    self.stage(self.params, self.dfs)
    self.dfs.assert_not_called()

  def test_failed_publish_does_not_silently_start_hive(self):
    self.dfs.side_effect = None
    self.dfs.return_value = 1
    with self.assertRaisesRegex(RuntimeError, "Cannot prepare"):
      self.stage(self.params, self.dfs)

  def test_hive_server_and_tez_tasks_share_serialization_opens(self):
    env = properties("3.2.0", "HIVE", "hive-env")["content"]
    atomic = "--add-opens=java.base/java.util.concurrent.atomic=ALL-UNNAMED"
    self.assertIn(atomic, env.split('= "hiveserver2" ]; then', 1)[1])
    tez = properties("3.3.0", "TEZ", "tez-site")
    for role in ("am", "task"):
      options = shlex.split(tez[f"tez.{role}.launch.cluster-default.cmd-opts"])
      self.assertIn(atomic, options)
      self.assertIn("--add-opens=java.base/java.net=ALL-UNNAMED", options)
      self.assertIn("-XX:+IgnoreUnrecognizedVMOptions", options)

  def test_hive_does_not_select_a_second_tez_collector(self):
    for version in ("3.3.0", "3.6.0"):
      hive = properties(version, "HIVE", "hive-site")
      options = shlex.split(hive["hive.tez.java.opts"])
      self.assertFalse(any(arg.startswith("-XX:+Use") and "GC" in arg for arg in options))

  def test_hive3_explicit_java8_propagates_to_its_tez_containers_only(self):
    self.params.stack_version_formatted_major = "3.3.0"
    self.params.hive_java_override = {"home": "/opt/custom/jdk8", "version": 8}
    self.params.hadoop_home = "/opt/hadoop"
    env = "LD_LIBRARY_PATH={{hadoop_home}}/lib/native,LANG=C"
    original = {f"tez.{role}.launch.env": env for role in ("am", "task")}
    self.tez.update(original)
    result = self.stage(self.params, self.dfs)
    for name in original:
      self.assertEqual("JAVA_HOME=/opt/custom/jdk8,LD_LIBRARY_PATH=/opt/hadoop/lib/native,LANG=C", result[name])
      self.assertEqual(env, self.tez[name])
    self.assertEqual({}, self.params.config["configurations"]["hiveserver2-site"])
    self.dfs.assert_not_called()

  def test_hive3_retains_custom_launch_env_and_non_java8_defaults(self):
    self.params.stack_version_formatted_major = "3.3.0"
    self.params.hadoop_home = "/opt/hadoop"
    self.params.hive_java_override = {"home": "/custom/jdk", "version": 17}
    self.assertEqual({}, self.stage(self.params, self.dfs))
    self.params.hive_java_override["version"] = 8
    am, task = "tez.am.launch.env", "tez.task.launch.env"
    self.tez[am] = "LANG=C,JAVA_HOME=/admin"
    self.params.config["configurations"]["hive-site"] = {task: "LANG=C"}
    self.assertEqual({}, self.stage(self.params, self.dfs))
    self.params.config["configurations"]["hiveserver2-site"][am] = "JAVA_HOME=/other"
    self.assertEqual({am: "JAVA_HOME=/other"}, self.stage(self.params, self.dfs))
    self.params.stack_version_formatted_major = "3.6.0"
    self.params.config["configurations"]["hive-site"] = {}
    result = self.stage(self.params, self.dfs)
    self.assertEqual("JAVA_HOME=/other", result[am])
    self.assertNotIn(task, result)
    self.assertIn("tez.aux.uris", result)
