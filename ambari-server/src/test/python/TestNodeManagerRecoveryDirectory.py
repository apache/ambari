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

from pathlib import Path
import pwd
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

from resource_management.core.environment import Environment
from resource_management.core.exceptions import Fail
from TestYarnBigtopWorkflows import YARN_CONFIG, SCRIPTS, params_module


class TestNodeManagerRecoveryDirectory(unittest.TestCase):
  def setUp(self):
    temporary = tempfile.TemporaryDirectory()
    self.addCleanup(temporary.cleanup)
    self.root = Path(temporary.name)
    self.recovery = self.root / "recovery-state"
    self.recovery.mkdir()
    self.database = self.recovery / "yarn-nm-state"
    self.database.mkdir()
    (self.database / "CURRENT").write_text("old-security-state")
    self.params = params_module(
      nm_security_marker_dir=str(self.root / "markers"),
      nm_security_marker=str(self.root / "markers/secure"),
      legacy_nm_security_marker=str(self.root / "legacy"),
      security_enabled=True,
      nm_local_dirs_list=[],
      nm_log_dirs_list=[],
      yarn_nodemanager_recovery_dir="{{recovery_path}}",
      recovery_path=str(self.recovery),
      yarn_user=pwd.getpwuid(os.getuid()).pw_name,
      user_group="hadoop",
      nm_log_dir_to_mount_file=str(self.root / "log-mounts"),
      nm_local_dir_to_mount_file=str(self.root / "local-mounts"),
    )
    environment = Environment(str(SCRIPTS.parent), test_mode=True)
    environment.__enter__()
    environment.set_params(self.params)
    self.addCleanup(environment.__exit__, None, None, None)
    for context in (
      patch.dict(sys.modules, {"params": self.params}),
      patch.object(YARN_CONFIG, "Directory"),
      patch.object(YARN_CONFIG, "File"),
      patch.object(YARN_CONFIG, "handle_mounted_dirs", return_value=""),
    ):
      context.start()
      self.addCleanup(context.stop)

  def recreate_as_daemon(self, path, label, owner, group):
    self.assertFalse(Path(path).exists())
    self.assertEqual("yarn.nodemanager.recovery.dir", label)
    self.assertEqual((self.params.yarn_user, "hadoop"), (owner, group))
    Path(path).mkdir(mode=0o755)

  def test_both_security_transitions_remove_old_state_and_restore_empty_directory(self):
    for secure in (True, False):
      with self.subTest(secure=secure):
        self.params.security_enabled = secure
        self.database.mkdir(exist_ok=True)
        (self.database / "CURRENT").write_text("old-security-state")
        with patch.object(YARN_CONFIG, "_current_nm_security_state", return_value=(not secure, False)), \
          patch.object(YARN_CONFIG, "_daemon_owned_directory", side_effect=self.recreate_as_daemon):
          YARN_CONFIG.setup_nodemanager()
        self.assertTrue(self.recovery.is_dir())
        self.assertEqual([], list(self.recovery.iterdir()))

  def test_normal_secure_restart_preserves_existing_database(self):
    with patch.object(YARN_CONFIG, "_current_nm_security_state", return_value=(True, False)), \
      patch.object(YARN_CONFIG, "_daemon_owned_directory") as create:
      YARN_CONFIG.setup_nodemanager()
    create.assert_not_called()
    self.assertEqual("old-security-state", (self.database / "CURRENT").read_text())

  def test_failed_cleanup_never_creates_a_replacement(self):
    with patch.object(YARN_CONFIG, "_current_nm_security_state", return_value=(False, False)), \
      patch.object(YARN_CONFIG, "_remove_local_tree_safely", side_effect=Fail("unsafe cleanup")), \
      patch.object(YARN_CONFIG, "_daemon_owned_directory") as create:
      with self.assertRaises(Fail):
        YARN_CONFIG.setup_nodemanager()
    create.assert_not_called()
    self.assertEqual("old-security-state", (self.database / "CURRENT").read_text())

  def test_failed_recreation_leaves_security_transition_retryable(self):
    with patch.object(YARN_CONFIG, "_current_nm_security_state", return_value=(False, False)), \
      patch.object(YARN_CONFIG, "_daemon_owned_directory", side_effect=Fail("mkdir failed")):
      with self.assertRaises(Fail):
        YARN_CONFIG.setup_nodemanager()
    self.assertFalse(self.recovery.exists())
    self.assertFalse(Path(self.params.nm_security_marker).exists())
    with patch.object(YARN_CONFIG, "_current_nm_security_state", return_value=(False, False)), \
      patch.object(YARN_CONFIG, "_daemon_owned_directory", side_effect=self.recreate_as_daemon):
      YARN_CONFIG.setup_nodemanager()
    self.assertTrue(self.recovery.is_dir())
