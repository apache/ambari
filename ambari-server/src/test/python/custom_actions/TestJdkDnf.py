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
from unittest.mock import patch

import jdk_dnf_helper as helper
import jdk_provider
from jdk_yum_helper import plan_digest


class TestJdkDnf(unittest.TestCase):
  def setUp(self):
    modules = patch.dict(sys.modules, {"dnf.transaction": SimpleNamespace(PKG_INSTALL=1),
                                       "hawkey": SimpleNamespace(CHKSUM_SHA256=2)})
    modules.start()
    self.addCleanup(modules.stop)
    self.pkg = SimpleNamespace(reponame="lab", name="java-11-openjdk-devel",
      repo=SimpleNamespace(gpgcheck=True), epoch=1, version="11", release="1",
      arch="x86_64", chksum=(2, bytes.fromhex("a" * 64)))
    self.member = SimpleNamespace(pkg=self.pkg, action=1)
    self.allowed = {"a" * 64}

  def test_tool_specific_confirmation(self):
    plan = helper.transaction("11", [self.member], self.allowed)
    self.assertNotEqual(plan["plan"], plan_digest("11", plan["packages"]))
    self.pkg.reponame = "other"
    self.assertNotEqual(plan, helper.transaction("11", [self.member], self.allowed))

  def test_reject_non_install_unsigned_and_unapproved(self):
    for action in (2, 3, 4):
      self.member.action = action
      with self.assertRaises(ValueError):
        helper.transaction("11", [self.member], self.allowed)
    self.member.action = 1
    with self.assertRaises(ValueError):
      helper.transaction("11", [self.member], set())
    self.pkg.repo.gpgcheck = False
    with self.assertRaises(ValueError):
      helper.transaction("11", [self.member], self.allowed)

  @patch("jdk_provider.subprocess.run")
  def test_registered_provider_and_wrong_tool_plan(self, run):
    provider = jdk_provider.PROVIDERS["dnf"]()
    result = helper.transaction("11", [self.member], self.allowed)
    result.update(state="available", major="11", selection="query", schema=1)
    run.return_value.stdout = json.dumps(result)
    preview = provider.preview("11")
    self.assertEqual(preview["plan"], result["plan"])
    self.assertNotIn("packages", preview)
    self.assertEqual(run.call_args[0][0][0], "/usr/libexec/platform-python")
    result["plan"] = plan_digest("11", result["packages"])
    run.return_value.stdout = json.dumps(result)
    with self.assertRaises(ValueError):
      provider.preview("11")
