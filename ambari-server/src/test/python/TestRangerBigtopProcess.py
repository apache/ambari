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

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from resource_management.core.exceptions import Fail


RANGER = (
  Path(__file__).resolve().parents[2]
  / "main/resources/stacks/BIGTOP/3.3.0/services/RANGER"
)


def load_module(name, path):
  spec = importlib.util.spec_from_file_location(name, path)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


class TestRangerBigtopProcess(unittest.TestCase):
  def test_lifecycle_uses_exact_process_identity(self):
    path = RANGER / "package/scripts/ranger_process.py"
    source = path.read_text()
    for token in (
      "-Dproc_rangeradmin",
      "-Dproc_rangerusersync",
      "-Dproc_rangertagsync",
    ):
      self.assertIn(token, source)
    self.assertIn("safe_process.terminate_process", source)
    self.assertIn("safe_process.publish_pid_file_for_identity", source)
    self.assertIn("PID directory ownership or permissions are unsafe", source)

    lifecycle_sources = "\n".join(
      path.read_text() for path in (RANGER / "package/scripts").glob("*.py")
    )
    for obsolete in ("ps -ef", "grep proc_ranger", "check_process_status"):
      self.assertNotIn(obsolete, lifecycle_sources)
    self.assertIn("rollback_started_process", lifecycle_sources)

  def test_lifecycle_reuses_only_an_exact_pid_identity(self):
    module = load_module(
      "ranger_process_existing_test",
      RANGER / "package/scripts/ranger_process.py",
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
          "ranger_admin",
          "/run/ranger/rangeradmin.pid",
          "ranger",
          "ranger",
        ),
      )

    read_running_process.assert_called_once_with(
      "/run/ranger/rangeradmin.pid",
      "ranger",
      ("-Dproc_rangeradmin",),
    )
    publish_pid.assert_called_once_with(
      "/run/ranger/rangeradmin.pid",
      identity,
      "ranger",
      ("-Dproc_rangeradmin",),
      "ranger",
      "ranger",
    )
    discover.assert_not_called()

  def test_lifecycle_rejects_a_launcher_pid_mismatch(self):
    module = load_module(
      "ranger_process_launcher_test",
      RANGER / "package/scripts/ranger_process.py",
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
        "ranger_admin",
        "/run/ranger/rangeradmin.pid",
        "ranger",
        "ranger",
      )
    publish_pid.assert_called_once_with(
      "/run/ranger/rangeradmin.pid",
      identity,
      "ranger",
      ("-Dproc_rangeradmin",),
      "ranger",
      "ranger",
    )
    rollback.assert_called_once_with(
      "ranger_admin",
      "/run/ranger/rangeradmin.pid",
      identity,
      "ranger",
    )

  def test_start_timeout_terminates_the_process_group(self):
    source = (RANGER / "package/scripts/ranger_service.py").read_text()
    self.assertIn("timeout=60", source)
    self.assertIn(
      "timeout_kill_strategy=TerminateStrategy.KILL_PROCESS_GROUP", source
    )

  def test_start_reads_a_trusted_launcher_without_execute_permission(self):
    with tempfile.TemporaryDirectory() as temporary:
      launcher = Path(temporary) / "ranger-kms"
      result = Path(temporary) / "result.json"
      launcher.write_text(
        '#!/bin/bash\n'
        'printf \'{"operation":"%s","action":"%s"}\\n\' '
        '"$TASK_ID" "$1" > "$RESULT_PATH"\n'
      )
      launcher.chmod(0o444)
      with self.assertRaises(PermissionError):
        subprocess.run((str(launcher), "start"), check=True)
      params = SimpleNamespace(
        java_home="/java", java_version=17, db_flavor="postgres", unix_user="ranger",
        unix_group="ranger", stack_supports_ranger_tagsync=True,
        ranger_admin_services_file=str(launcher), ranger_admin_pid_file="/admin.pid",
        admin_log_dir=temporary, usersync_services_file=str(launcher),
        ranger_usersync_pid_file="/usersync.pid", usersync_log_dir=temporary,
        tagsync_services_file=str(launcher), tagsync_pid_file="/tagsync.pid",
        tagsync_log_dir=temporary,
        kms_home=temporary, ranger_kms_pid_file="/kms.pid", kms_user="kms",
        kms_group="kms", kms_log_dir=temporary,
      )
      process = SimpleNamespace(
        find_process=lambda *args: None,
        secure_started_process=lambda *args: SimpleNamespace(pid=4217),
        rollback_started_process=lambda *args: None,
        stop_process=lambda *args: None,
      )
      with patch.dict(
        sys.modules, {"ranger_process": process, "kms_process": process, "params": params}
      ):
        module = load_module(
          "ranger_service_readable_launcher_test",
          RANGER / "package/scripts/ranger_service.py",
        )
        for component, java_version in (
          ("ranger_admin", 8), ("ranger_admin", 17),
          ("ranger_usersync", 17), ("ranger_tagsync", 17),
        ):
          params.java_version = java_version
          def execute(command, **options):
            environment = dict(os.environ, **options["environment"])
            if component == "ranger_admin" and java_version >= 9:
              self.assertIn(
                "--add-opens=java.base/java.lang=ALL-UNNAMED",
                environment["JAVA_OPTS"],
              )
            elif component == "ranger_kms" and java_version >= 9:
              self.assertIn(
                "--add-exports=java.xml.crypto/com.sun.org.apache.xml.internal.security.utils=ALL-UNNAMED",
                environment["JAVA_OPTS"],
              )
            else:
              self.assertNotIn("JAVA_OPTS", options["environment"])
            environment.update(RESULT_PATH=str(result), TASK_ID=component)
            subprocess.run(command, env=environment, check=True)

          with self.subTest(component=component, java_version=java_version), \
            patch.object(module, "Execute", execute):
            module.ranger_service(component)
            self.assertEqual(
              {"operation": component, "action": "start"}, json.loads(result.read_text())
            )
            self.assertEqual(0o444, launcher.stat().st_mode & 0o777)
        component = "ranger_kms"
        module = load_module(
          "kms_service_readable_launcher_test",
          RANGER.parent / "RANGER_KMS/package/scripts/kms_service.py",
        )
        for java_version in (8, 17):
          params.java_version = java_version
          with self.subTest(component=component, java_version=java_version), \
            patch.object(module, "Execute", execute):
            module.kms_service()
            self.assertEqual(
              {"operation": component, "action": "start"}, json.loads(result.read_text())
            )
        self.assertEqual(0o444, launcher.stat().st_mode & 0o777)

  def test_start_rollback_uses_only_the_pinned_identity(self):
    module = load_module(
      "ranger_process_rollback_test",
      RANGER / "package/scripts/ranger_process.py",
    )
    identity = SimpleNamespace(pid=4217)
    with patch.object(module, "_validate_pid_file"), \
      patch.object(module, "_validate_pid_directory"), \
      patch.object(module.safe_process, "terminate_process") as terminate, \
      patch.object(module.safe_process, "read_pid", return_value=4217), \
      patch.object(module.safe_process, "remove_pid_file_if_stopped") as remove, \
      patch.object(module.safe_process, "discover_running_process") as discover:
      module.rollback_started_process(
        "ranger_admin",
        "/run/ranger/rangeradmin.pid",
        identity,
        "ranger",
      )

    discover.assert_not_called()
    terminate.assert_called_once_with(identity, "ranger", ("-Dproc_rangeradmin",))
    remove.assert_called_once_with(
      "/run/ranger/rangeradmin.pid",
      4217,
      "ranger",
      ("-Dproc_rangeradmin",),
    )

  def test_lifecycle_stops_and_removes_only_the_matching_pid(self):
    module = load_module(
      "ranger_process_stop_test",
      RANGER / "package/scripts/ranger_process.py",
    )
    identity = SimpleNamespace(pid=4217)
    with patch.object(module, "find_process", return_value=identity), \
      patch.object(module.safe_process, "terminate_process") as terminate, \
      patch.object(module.safe_process, "read_pid", return_value=4217), \
      patch.object(module.safe_process, "remove_pid_file_if_stopped") as remove:
      module.stop_process(
        "ranger_usersync",
        "/run/ranger/usersync.pid",
        "ranger",
        "ranger",
      )

    terminate.assert_called_once_with(
      identity,
      "ranger",
      ("-Dproc_rangerusersync",),
    )
    remove.assert_called_once_with(
      "/run/ranger/usersync.pid",
      4217,
      "ranger",
      ("-Dproc_rangerusersync",),
    )

  def test_password_setup_failure_rolls_back_only_a_newly_started_admin(self):
    setup = SimpleNamespace(
      validate_user_password=MagicMock(), update_password_configs=MagicMock()
    )
    params = SimpleNamespace(
      stack_supports_ranger_setup_db_on_start=True,
      stack_supports_infra_client=False,
      ranger_admin_pid_file="/run/ranger/admin.pid", unix_user="ranger",
    )
    for identity in (SimpleNamespace(pid=4217), None):
      rollback = MagicMock()
      with self.subTest(new_process=identity is not None), patch.dict(sys.modules, {
        "setup_ranger_xml": setup, "params": params, "upgrade": SimpleNamespace(),
        "ranger_service": SimpleNamespace(ranger_service=lambda *args: identity),
        "ranger_process": SimpleNamespace(check_process=MagicMock(), rollback_started_process=rollback),
      }):
        module = load_module(
          "ranger_admin_password_rollback_test", RANGER / "package/scripts/ranger_admin.py"
        )
        script = module.RangerAdmin()
        with patch.object(script, "configure"), patch.object(
          script, "change_bootstrap_passwords", side_effect=Fail("password setup failed")
        ), self.assertRaisesRegex(Fail, "password setup failed"):
          script.start(SimpleNamespace(set_params=MagicMock()))
      if identity is None:
        rollback.assert_not_called()
      else:
        rollback.assert_called_once_with(
          "ranger_admin", "/run/ranger/admin.pid", identity, "ranger"
        )

if __name__ == "__main__":
  unittest.main()
