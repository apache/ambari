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

import json
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch, Mock

import jdk_yum_helper as helper
from jdk_yum_query import JdkQuery
from jdk_yum_install import JdkInstall
from resource_management.core.exceptions import Fail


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

  def test_repo_and_dependencies_bind_confirmation(self):
    old = helper.transaction([self.item], self.allowed)
    self.pkg.repoid = "other"
    self.assertNotEqual(old["plan"], helper.transaction([self.item], self.allowed)["plan"])
    dep = SimpleNamespace(po=SimpleNamespace(name="dep", repo=self.pkg.repo,
      returnIdSum=lambda: ("sha256", "b" * 64)), output_state=20)
    with self.assertRaises(ValueError):
      helper.transaction([self.item, dep], self.allowed)

  def test_reject_changes_and_unsigned_sources(self):
    for state in (10, 40, 50):
      self.item.output_state = state
      with self.assertRaises(ValueError):
        helper.transaction([self.item], self.allowed)
    self.item.output_state = 20
    self.pkg.repo.gpgcheck = False
    with self.assertRaises(ValueError):
      helper.transaction([self.item], self.allowed)

  @patch("jdk_yum_query.subprocess.run")
  def test_query_never_installs(self, run):
    action = JdkQuery()
    action.get_config = Mock(return_value={"roleParams": {"jdk_major": "11", "jdk_plan": "a" * 64}})
    action.put_structured_out = Mock()
    run.return_value.stdout = json.dumps({"schema": 1, "major": "11", "selection": "query",
      "state": "available", "plan": "a" * 64, "packages": [["internal"]]})
    action.actionexecute(None)
    self.assertEqual(run.call_args[0][0][-1], "query")
    for response in (b'{}', b'noise', b'{"schema":1,"selection":"query","major":"17"}'):
      run.return_value.stdout = response
      with self.assertRaises(Fail):
        action.actionexecute(None)

  @patch("jdk_yum_query.subprocess.run")
  def test_invalid_install_and_broken_home(self, run):
    action = JdkInstall()
    params = {"jdk_major": "11"}
    action.get_config = Mock(return_value={"roleParams": params})
    action.put_structured_out = Mock()
    with self.assertRaises(Fail):
      action.actionexecute(None)
    run.assert_not_called()
    params["jdk_plan"] = "a" * 64
    run.return_value.stdout = json.dumps({"schema": 1, "major": "11", "selection": "a" * 64,
      "state": "installed", "rpm": "test", "home": "/nonexistent"})
    with self.assertRaises(Fail):
      action.actionexecute(None)
    self.assertEqual(action.put_structured_out.call_args[0][0]["jdk_yum"]["state"], "failed")
