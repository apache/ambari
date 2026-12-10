# Licensed to the Apache Software Foundation (ASF) under one or more
# contributor license agreements. See the NOTICE file distributed with
# this work for additional information regarding copyright ownership.
# The ASF licenses this file to You under the Apache License, Version 2.0
# (the "License"); you may not use this file except in compliance with
# the License. You may obtain a copy of the License at
# http://www.apache.org/licenses/LICENSE-2.0
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
import copy
from collections import defaultdict
import json
import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from ambari_agent.CustomServiceOrchestrator import CustomServiceOrchestrator
from ambari_agent.ManagedJavaRuntime import ManagedJavaRuntimePreparer, managed_java_report, managed_java_failure
from ambari_agent.ActionQueue import ActionQueue
from ambari_agent.AmbariConfig import AmbariConfig
from ambari_agent.ConfigurationBuilder import ConfigurationBuilder
from resource_management.libraries.functions.managed_java_runtime import JavaRuntimeValidationError


class TestManagedJavaRuntime(unittest.TestCase):
  """Agent preparation tests, distinct from the shared policy test module."""
  def setUp(self):
    self.temp = tempfile.TemporaryDirectory()
    self.addCleanup(self.temp.cleanup)
    self.root = Path(self.temp.name)
    self.payload = {"schema_version": 1, "cluster_id": "1", "request_id": "2", "task_id": "3",
      "service": "HDFS", "component": "NAMENODE", "hostname": "n1", "operation": "START",
      "catalog_revision": "fixture-1", "policy_tag": "fixture-policy", "runtime_id": "java11",
      "os_family": "redhat7", "architecture": "x86_64",
      "runtime": {"runtime_id": "java11", "feature_version": 11,
                  "vendors": ["fixture"], "releases": ["11.fixture"]},
      "artifact": {"runtime_id": "java11", "artifact_id": "java11-x64", "os_family": "redhat7",
                   "architecture": "x86_64", "vendor": "fixture", "release": "11.fixture",
                   "archive_name": "jdk.tar.gz", "archive_root": "jdk", "sha256": "a" * 64,
                   "download_url": "http://repo.example.invalid/jdk.tar.gz"}}
    self.params = {"java_home": "/default17", "java_version": "17",
                   "ambari_java_home": "/ambari17", "jdk_name": "default.tar.gz"}
    self.command = {"clusterId": 1, "requestId": 2, "taskId": 3, "serviceName": "HDFS",
                    "role": "NAMENODE", "roleCommand": "START", "commandType": "EXECUTION_COMMAND",
                    "ambariLevelParams": self.params,
                    "configurations": {"cluster-env": {"java_home_overrides": "{}"}},
                    "commandParams": {"script_type": "PYTHON", "script": "namenode.py",
                                      "command_timeout": "30", "managed_java_runtime": json.dumps(self.payload)}}
    self.preparer = ManagedJavaRuntimePreparer("n1", self.root / "installed", self.root / "probe.jar", [self.root])
    self.observation = {"feature_version": 11, "resolved_home": str(self.root / "existing11")}
    self.existing = {"source": "EXISTING", "observation": self.observation}

  def error(self, code, operation):
    with self.assertRaises(JavaRuntimeValidationError) as caught:
      operation()
    self.assertEqual(code, caught.exception.code)

  def test_existing_runtime_binds_only_current_task(self):
    before = copy.deepcopy(self.params)
    with patch("ambari_agent.ManagedJavaRuntime.find_existing_runtime", return_value=self.existing):
      with patch("ambari_agent.ManagedJavaRuntime.prepare_managed_runtime") as install:
        result = self.preparer.prepare(self.command, "START", 30)
    install.assert_not_called()
    self.assertEqual("READY", result["status"])
    self.assertEqual(3, result["task_id"])
    self.assertEqual(str(self.root / "existing11"), self.command["ambariLevelParams"]["java_home"])
    self.assertEqual("/ambari17", self.command["ambariLevelParams"]["ambari_java_home"])
    self.assertIsNone(self.command["ambariLevelParams"]["jdk_name"])
    self.assertEqual(before, self.params)

  def test_missing_runtime_is_installed_before_binding(self):
    result = dict(self.existing, source="MANAGED_INSTALL")
    with patch("ambari_agent.ManagedJavaRuntime.find_existing_runtime", return_value={"observation": None}):
      with patch("ambari_agent.ManagedJavaRuntime.prepare_managed_runtime", return_value=result) as install:
        prepared = self.preparer.prepare(self.command, "START", 30)
    install.assert_called_once()
    self.assertEqual("MANAGED_INSTALL", prepared["source"])

  def test_failed_preparation_never_changes_default(self):
    before = copy.deepcopy(self.command)
    with patch("ambari_agent.ManagedJavaRuntime.find_existing_runtime", return_value={"observation": None}):
      with patch("ambari_agent.ManagedJavaRuntime.prepare_managed_runtime",
                 side_effect=JavaRuntimeValidationError("CHECKSUM_MISMATCH", "fixture")):
        self.error("CHECKSUM_MISMATCH", lambda: self.preparer.prepare(self.command, "START", 30))
    self.assertEqual(before, self.command)

  def test_identity_mismatches_never_probe_or_install(self):
    for key in ("task_id", "request_id", "cluster_id", "hostname", "service", "component", "operation"):
      with self.subTest(key=key):
        payload = dict(self.payload, **{key: "foreign"})
        self.command["commandParams"]["managed_java_runtime"] = json.dumps(payload)
        with patch("ambari_agent.ManagedJavaRuntime.find_existing_runtime") as probe:
          self.error("RESULT_IDENTITY_MISMATCH", lambda: self.preparer.prepare(self.command, "START", 30))
          probe.assert_not_called()

  def test_stop_status_and_legacy_have_no_side_effects(self):
    for operation in (None, "STATUS", "STOP"):
      self.command["commandParams"]["managed_java_runtime"] = "malformed"
      with patch("ambari_agent.ManagedJavaRuntime.find_existing_runtime") as probe:
        self.assertIsNone(self.preparer.prepare(self.command, operation, 30))
        probe.assert_not_called()
    del self.command["commandParams"]["managed_java_runtime"]
    self.assertIsNone(self.preparer.prepare(self.command, "START", 30))

  def test_manual_override_is_not_overwritten(self):
    self.command["configurations"]["cluster-env"]["java_home_overrides"] = '{"namenode":{"home":"/manual","version":8}}'
    self.error("OVERRIDE_CONFLICT", lambda: self.preparer.prepare(self.command, "START", 30))

  def test_service_check_cannot_install(self):
    self.payload["operation"] = "SERVICE_CHECK"
    self.command["commandParams"]["managed_java_runtime"] = json.dumps(self.payload)
    with patch("ambari_agent.ManagedJavaRuntime.find_existing_runtime", return_value={"observation": None}):
      with patch("ambari_agent.ManagedJavaRuntime.prepare_managed_runtime") as install:
        self.error("JAVA_NOT_EXECUTABLE", lambda: self.preparer.prepare(self.command, "SERVICE_CHECK", 30))
        install.assert_not_called()

  def test_automatic_candidates_are_bounded_to_direct_children(self):
    child = self.root / "existing11"
    child.mkdir()
    (child / "nested").mkdir()
    homes, roots = self.preparer._candidates(self.command)
    self.assertIn(child, homes)
    self.assertNotIn(child / "nested", homes)

  def orchestrator(self):
    orchestrator = CustomServiceOrchestrator.__new__(CustomServiceOrchestrator)
    orchestrator.generate_command = lambda _: copy.deepcopy(self.command)
    orchestrator.commands_in_progress_lock = threading.RLock()
    orchestrator.commands_in_progress = {}
    orchestrator.commands_for_component_in_progress = defaultdict(lambda: defaultdict(int))
    statuses = {"1": {"HDFS/NAMENODE": {"STATUS": None}}}
    orchestrator.initializer_module = SimpleNamespace(component_status_executor=SimpleNamespace(reported_component_status=statuses))
    orchestrator.file_cache = MagicMock()
    orchestrator.file_cache.get_service_base_dir.return_value = self.temp.name
    orchestrator.resolve_script_path = lambda base, script: str(self.root / script)
    orchestrator.tmp_dir = self.temp.name
    orchestrator.exec_tmp_dir = self.temp.name
    orchestrator.force_https_protocol = None
    orchestrator.ca_cert_file_path = None
    orchestrator.encryption_key = None
    orchestrator.hooks_orchestrator = MagicMock()
    orchestrator.hooks_orchestrator.resolve_hooks.return_value = None
    orchestrator.config = MagicMock()
    orchestrator.config.get.return_value = None
    orchestrator.command_canceled_reason = lambda _: None
    orchestrator.conditionally_remove_command_file = MagicMock()
    orchestrator.dump_command_to_json = MagicMock(return_value=str(self.root / "command.json"))
    executor = SimpleNamespace(run_file=MagicMock(return_value={"exitcode": 0, "stdout": "", "stderr": "", "structuredOut": "{}"}))
    orchestrator.get_py_executor = lambda _: executor
    return orchestrator, executor

  def test_run_command_failure_never_executes_service(self):
    orchestrator, executor = self.orchestrator()
    with patch.object(orchestrator, "_prepare_managed_java",
                      side_effect=JavaRuntimeValidationError("CHECKSUM_MISMATCH", "fixture")):
      result = orchestrator.runCommand(self.command, str(self.root / "out"), str(self.root / "err"))
    self.assertEqual(1, result["exitcode"])
    failure = json.loads(result["structuredOut"])["managed_java_runtime"]
    self.assertEqual("CHECKSUM_MISMATCH", failure["error_code"])
    for key in ("cluster_id", "request_id", "task_id", "service", "component", "hostname", "operation",
                "runtime_id", "catalog_revision", "policy_tag"):
      self.assertEqual(self.payload[key], failure[key])
    self.assertEqual("java11-x64", failure["artifact_id"])
    self.assertNotIn("artifact", failure)
    executor.run_file.assert_not_called()
    orchestrator.dump_command_to_json.assert_not_called()
    orchestrator.file_cache.get_service_base_dir.assert_not_called()

  def test_failure_projection_does_not_copy_package_urls_or_unbounded_fields(self):
    self.payload["hostname"] = {"untrusted": "object"}
    self.payload["policy_tag"] = "x" * 257
    self.command["commandParams"]["managed_java_runtime"] = json.dumps(self.payload)
    failure = managed_java_failure(self.command, "POLICY_INVALID")
    self.assertNotIn("hostname", failure)
    self.assertNotIn("policy_tag", failure)
    self.assertNotIn("download_url", failure)
    self.assertNotIn("artifact", failure)
    self.command["commandParams"]["managed_java_runtime"] = "malformed"
    self.assertEqual({"schema_version": 1, "status": "FAILED", "error_code": "POLICY_INVALID"},
                     managed_java_failure(self.command, "POLICY_INVALID"))

  def test_run_command_serializes_prepared_runtime_before_service(self):
    orchestrator, executor = self.orchestrator()
    def prepare(command, operation, timeout, cancel):
      with patch("ambari_agent.ManagedJavaRuntime.find_existing_runtime", return_value=self.existing):
        return self.preparer.prepare(command, operation, timeout, cancel)
    with patch.object(orchestrator, "_prepare_managed_java", side_effect=prepare):
      result = orchestrator.runCommand(self.command, str(self.root / "out"), str(self.root / "err"))
    self.assertEqual(0, result["exitcode"])
    serialized = orchestrator.dump_command_to_json.call_args[0][0]
    self.assertEqual(str(self.root / "existing11"), serialized["ambariLevelParams"]["java_home"])
    executor.run_file.assert_called_once()
    self.assertEqual("READY", json.loads(result["structuredOut"])["managed_java_runtime"]["status"])

  def default_command(self):
    self.command["roleCommand"] = "ACTIONEXECUTE"
    self.command["role"] = "PREPARE_CLUSTER_DEFAULT_JAVA"
    self.command.pop("serviceName")
    self.payload.update(service=None, component=self.command["role"], operation="prepare_cluster_default")
    self.command["commandParams"]["managed_java_runtime"] = json.dumps(self.payload)
    self.command["commandParams"].pop("script")
    self.command["commandParams"].pop("script_type")
    return self.command

  def test_default_preparation_needs_no_service_or_script(self):
    self.default_command()
    orchestrator, executor = self.orchestrator()
    def prepare(command, operation, timeout, cancel):
      with patch("ambari_agent.ManagedJavaRuntime.find_existing_runtime", return_value=self.existing):
        return self.preparer.prepare(command, operation, timeout, cancel)
    with patch.object(orchestrator, "_prepare_managed_java", side_effect=prepare):
      result = orchestrator.runCommand(self.command, str(self.root / "out"), str(self.root / "err"))
    self.assertEqual(0, result["exitcode"])
    ready = json.loads(result["structuredOut"])["managed_java_runtime"]
    self.assertEqual("prepare_cluster_default", ready["operation"])
    self.assertIsNone(ready["service"])
    executor.run_file.assert_not_called()
    orchestrator.file_cache.get_service_base_dir.assert_not_called()
    orchestrator.file_cache.get_custom_actions_base_dir.assert_not_called()

  def test_default_preparation_rejects_missing_authorization(self):
    self.default_command()
    del self.command["commandParams"]["managed_java_runtime"]
    orchestrator, executor = self.orchestrator()
    result = orchestrator.runCommand(self.command, str(self.root / "out"), str(self.root / "err"))
    self.assertEqual(1, result["exitcode"])
    executor.run_file.assert_not_called()

  def test_default_preparation_rejects_foreign_service_identity(self):
    self.default_command()
    self.payload["service"] = "HDFS"
    self.command["commandParams"]["managed_java_runtime"] = json.dumps(self.payload)
    self.error("RESULT_IDENTITY_MISMATCH", lambda: self.preparer.prepare(self.command, "ACTIONEXECUTE", 30))

  def test_default_preparation_installs_before_reporting_ready(self):
    self.default_command()
    with patch("ambari_agent.ManagedJavaRuntime.find_existing_runtime", return_value={"observation": None}):
      with patch("ambari_agent.ManagedJavaRuntime.prepare_managed_runtime", return_value=dict(self.existing, source="MANAGED_INSTALL")) as install:
        result = self.preparer.prepare(self.command, "ACTIONEXECUTE", 30)
    install.assert_called_once()
    self.assertEqual("READY", result["status"])
    self.assertEqual("java11-x64", result["artifact_id"])

  def test_default_preparation_cannot_be_disguised_as_service_command(self):
    self.default_command()
    self.command["commandParams"]["custom_command"] = "prepare_cluster_default"
    self.error("POLICY_INVALID", lambda: self.preparer.prepare(self.command, "CUSTOM_COMMAND", 30))

  def real_global_orchestrator(self):
    self.default_command()
    self.command["clusterId"] = -1
    self.payload["cluster_id"] = "-1"
    self.command["commandParams"]["managed_java_runtime"] = json.dumps(self.payload)
    orchestrator, executor = self.orchestrator()
    del orchestrator.generate_command
    global_parameters = copy.deepcopy(self.params)
    class GlobalOnlyMetadata:
      def __getitem__(self, key):
        raise AssertionError("Default preparation must not read a cluster cache")
      def get_cluster_indepedent_data(self):
        return SimpleNamespace(clusterLevelParams=global_parameters)
    builder = ConfigurationBuilder.__new__(ConfigurationBuilder)
    builder.metadata_cache = GlobalOnlyMetadata()
    builder.config = SimpleNamespace(get=lambda *args: self.temp.name,
      get_parallel_exec_option=lambda: 0, use_system_proxy_setting=lambda: False)
    public_hostname = patch("ambari_agent.hostname.public_hostname", return_value="n1")
    public_hostname.start()
    self.addCleanup(public_hostname.stop)
    orchestrator.configuration_builder = builder
    return orchestrator, executor, global_parameters

  def test_default_preparation_uses_real_global_command_builder(self):
    orchestrator, executor, parameters = self.real_global_orchestrator()
    before = copy.deepcopy(parameters)
    def prepare(command, operation, timeout, cancel):
      with patch("ambari_agent.ManagedJavaRuntime.find_existing_runtime", return_value=self.existing):
        return self.preparer.prepare(command, operation, timeout, cancel)
    with patch.object(orchestrator, "_prepare_managed_java", side_effect=prepare):
      result = orchestrator.runCommand(self.command, str(self.root / "out"), str(self.root / "err"))
    self.assertEqual(0, result["exitcode"])
    ready = json.loads(result["structuredOut"])["managed_java_runtime"]
    self.assertEqual("READY", ready["status"])
    self.assertEqual(-1, ready["cluster_id"])
    self.assertEqual(before, parameters)
    executor.run_file.assert_not_called()

  def queue_for_default(self):
    orchestrator, executor, parameters = self.real_global_orchestrator()
    self.command["commandId"] = "2-0"
    queue, initializer = self.agent_queue(orchestrator)
    queue.put([self.command])
    return queue, initializer, orchestrator, executor, parameters, queue.commandQueue.get_nowait()

  def agent_queue(self, orchestrator):
    initializer = MagicMock()
    initializer.config = AmbariConfig()
    initializer.stop_event = threading.Event()
    initializer.customServiceOrchestrator = orchestrator
    initializer.recovery_manager.enabled.return_value = False
    initializer.recovery_manager.has_active_command.return_value = False
    initializer.commandStatuses.generate_report_template.side_effect = lambda command: {}
    queue = ActionQueue(initializer)
    return queue, initializer

  def run_default_queue(self, orchestrator, command):
    queue, initializer = self.agent_queue(orchestrator)
    command.setdefault("commandId", "2-0")
    queue.put([command])
    queue.process_command(queue.commandQueue.get_nowait())
    report = initializer.commandStatuses.put_command_status.call_args_list[-1].args[1]
    completion = json.loads(report["structuredOut"])["managed_java_execution"]
    self.assertIs(completion["preparation_finished"], True)
    self.assertEqual("FINISHED", completion["status"])
    self.assertEqual(str(command["taskId"]), str(completion["task_id"]))
    self.assertFalse(queue.tasks_in_progress_or_pending())
    return {"exitcode": report["exitCode"], "structuredOut": report["structuredOut"]}

  def test_actual_queue_preserves_default_identity_and_single_json_encoding(self):
    queue, initializer, orchestrator, executor, parameters, command = self.queue_for_default()
    self.assertIsNone(command["serviceName"])
    before = copy.deepcopy(parameters)
    def prepare(merged, operation, timeout, cancel):
      with patch("ambari_agent.ManagedJavaRuntime.find_existing_runtime", return_value=self.existing):
        return self.preparer.prepare(merged, operation, timeout, cancel)
    with patch.object(orchestrator, "_prepare_managed_java", side_effect=prepare):
      queue.process_command(command)
    report = initializer.commandStatuses.put_command_status.call_args_list[-1].args[1]
    structured = json.loads(report["structuredOut"])
    self.assertIsInstance(structured, dict)
    self.assertEqual("READY", structured["managed_java_runtime"]["status"])
    self.assertEqual("FINISHED", structured["managed_java_execution"]["status"])
    self.assertIs(structured["managed_java_execution"]["preparation_finished"], True)
    self.assertEqual(before, parameters)
    executor.run_file.assert_not_called()
    self.assertFalse(queue.tasks_in_progress_or_pending())

  def test_actual_queue_acknowledges_unstarted_cancellation_without_preparing(self):
    queue, initializer, orchestrator, executor, _, command = self.queue_for_default()
    with patch.object(orchestrator, "_prepare_managed_java") as prepare:
      queue.cancel([{"target_task_id": command["taskId"], "reason": "operator cancelled"}])
      queue.process_command(command)
    report = initializer.commandStatuses.put_command_status.call_args_list[-1].args[1]
    structured = json.loads(report["structuredOut"])
    self.assertEqual("CANCELLED", structured["managed_java_execution"]["status"])
    self.assertNotIn("managed_java_runtime", structured)
    self.assertEqual("FAILED", report["status"])
    prepare.assert_not_called()
    executor.run_file.assert_not_called()
    self.assertFalse(queue.tasks_in_progress_or_pending())

  def test_actual_queue_acknowledges_cancellation_only_after_preparer_returns(self):
    queue, initializer, orchestrator, executor, _, command = self.queue_for_default()
    started = threading.Event()
    returned = threading.Event()
    def prepare(merged, operation, timeout, cancel):
      started.set()
      if not cancel.wait(5):
        raise AssertionError("Cancellation was not delivered")
      returned.set()
      raise JavaRuntimeValidationError("PREPARATION_CANCELLED", "fixture")
    with patch.object(orchestrator, "_prepare_managed_java", side_effect=prepare):
      worker = threading.Thread(target=queue.process_command, args=(command,))
      worker.start()
      try:
        self.assertTrue(started.wait(5))
        self.assertFalse(returned.is_set())
        self.assertEqual(1, initializer.commandStatuses.put_command_status.call_count)
        queue.cancel([{"target_task_id": command["taskId"], "reason": "operator cancelled"}])
      finally:
        queue._control_for(command)["cancel_event"].set()
        worker.join(5)
    self.assertFalse(worker.is_alive())
    self.assertTrue(returned.is_set())
    report = initializer.commandStatuses.put_command_status.call_args_list[-1].args[1]
    structured = json.loads(report["structuredOut"])
    self.assertEqual("CANCELLED", structured["managed_java_execution"]["status"])
    self.assertEqual("PREPARATION_CANCELLED", structured["managed_java_runtime"]["error_code"])
    executor.run_file.assert_not_called()

  def test_finish_acknowledgement_rejects_foreign_and_incomplete_identity(self):
    self.real_global_orchestrator()
    for key in ("task_id", "request_id", "cluster_id", "component", "operation", "service", "schema_version"):
      with self.subTest(key=key):
        payload = dict(self.payload, **{key: "foreign"})
        self.command["commandParams"]["managed_java_runtime"] = json.dumps(payload)
        result = managed_java_report(self.command, "{}", True)
        self.assertNotIn("managed_java_execution", result)
    payload = dict(self.payload)
    del payload["service"]
    self.command["commandParams"]["managed_java_runtime"] = json.dumps(payload)
    self.assertNotIn("managed_java_execution", managed_java_report(self.command, "{}", True))

  @unittest.skipUnless(os.environ.get("MANAGED_JAVA_TEST_ARCHIVE") and os.environ.get("MANAGED_JAVA_TEST_PROBE"),
                       "Requires the approved offline JDK fixture and probe JAR")
  def test_default_preparation_real_archive_then_verified_reuse(self):
    import tarfile
    archive = Path(os.environ["MANAGED_JAVA_TEST_ARCHIVE"])
    with tarfile.open(archive, "r:gz") as source:
      archive_root = source.next().name.split("/")[0]
    orchestrator, executor, parameters = self.real_global_orchestrator()
    before = copy.deepcopy(parameters)
    self.payload["runtime_id"] = "java17"
    self.payload["runtime"] = {"runtime_id": "java17", "feature_version": 17,
      "vendors": ["Azul Systems, Inc."], "releases": ["17.0.21.1"]}
    self.payload["artifact"].update(runtime_id="java17", artifact_id="approved-zulu17-x64",
      vendor="Azul Systems, Inc.", release="17.0.21.1", archive_root=archive_root,
      sha256="2837aee74267e02106ee6006809bb0de23ccfa43bf5005621517194b79975695",
      download_url=archive.as_uri())
    self.command["commandParams"]["managed_java_runtime"] = json.dumps(self.payload)
    self.command["commandParams"]["command_timeout"] = "300"
    settings = {"install_root": str(self.root / "installed"),
      "probe_jar": os.environ["MANAGED_JAVA_TEST_PROBE"], "candidate_roots": json.dumps([str(self.root)]),
      "candidate_homes": "[]"}
    orchestrator.config.get.side_effect = lambda section, name, default=None: settings.get(name, default)
    results = []
    exchanges = []
    with patch("ambari_agent.hostname.hostname", return_value="n1"):
      approved_digest = self.payload["artifact"]["sha256"]
      self.payload["artifact"]["sha256"] = "0" * 64
      self.command["taskId"] = 1
      self.payload["task_id"] = "1"
      self.command["commandParams"]["managed_java_runtime"] = json.dumps(self.payload)
      failed = self.run_default_queue(orchestrator, self.command)
      exchanges.append({"expected": copy.deepcopy(self.payload), "exit_code": failed["exitcode"],
                        "structured_output": json.loads(failed["structuredOut"])})
      self.assertEqual(1, failed["exitcode"], failed)
      failure = json.loads(failed["structuredOut"])["managed_java_runtime"]
      self.assertEqual("CHECKSUM_MISMATCH", failure["error_code"])
      for key in ("cluster_id", "request_id", "task_id", "service", "component", "hostname", "operation",
                  "runtime_id", "catalog_revision", "policy_tag"):
        self.assertEqual(self.payload[key], failure[key])
      self.assertNotEqual("READY", failure.get("status"))
      self.assertFalse(list((self.root / "installed").glob("*/bin/java")))
      self.assertEqual(before, parameters)
      executor.run_file.assert_not_called()
      orchestrator.dump_command_to_json.assert_not_called()
      self.payload["artifact"]["sha256"] = approved_digest
      self.command["taskId"] = 3
      self.payload["task_id"] = "3"
      self.command["commandParams"]["managed_java_runtime"] = json.dumps(self.payload)
      result = self.run_default_queue(orchestrator, self.command)
      self.assertEqual(0, result["exitcode"], result)
      ready = json.loads(result["structuredOut"])["managed_java_runtime"]
      self.assertEqual("MANAGED_INSTALL", ready["source"])
      self.assertEqual(17, ready["observed_runtime"]["feature_version"])
      self.assertTrue((Path(ready["resolved_home"]) / "bin/java").is_file())
      results.append(ready)
      exchanges.append({"expected": copy.deepcopy(self.payload), "exit_code": result["exitcode"],
                        "structured_output": json.loads(result["structuredOut"])})
      self.command["taskId"] = 4
      self.command["requestId"] = 5
      self.payload.update(task_id="4", request_id="5")
      self.payload["artifact"]["download_url"] = (self.root / "does-not-exist.tar.gz").as_uri()
      self.command["commandParams"]["managed_java_runtime"] = json.dumps(self.payload)
      result = self.run_default_queue(orchestrator, self.command)
      self.assertEqual(0, result["exitcode"], result)
      reused = json.loads(result["structuredOut"])["managed_java_runtime"]
      self.assertEqual("EXISTING", reused["source"])
      self.assertEqual(ready["resolved_home"], reused["resolved_home"])
      results.append(reused)
      exchanges.append({"expected": copy.deepcopy(self.payload), "exit_code": result["exitcode"],
                        "structured_output": json.loads(result["structuredOut"])})
    self.assertEqual(before, parameters)
    executor.run_file.assert_not_called()
    orchestrator.file_cache.get_service_base_dir.assert_not_called()
    if os.environ.get("MANAGED_JAVA_TEST_REPORT"):
      Path(os.environ["MANAGED_JAVA_TEST_REPORT"]).write_text(json.dumps({"schema_version": 1,
        "failure": failure, "results": results, "exchanges": exchanges, "service_script_executed": False,
        "global_parameters_unchanged": True, "agent_queue_verified": True}))


if __name__ == "__main__":
  unittest.main()
