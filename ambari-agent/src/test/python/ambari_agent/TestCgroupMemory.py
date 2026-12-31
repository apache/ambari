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

import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from ambari_agent.Facter import Facter, FacterLinux


class TestCgroupMemory(TestCase):
  def setUp(self):
    directory = tempfile.TemporaryDirectory()
    self.addCleanup(directory.cleanup)
    self.root = Path(directory.name)
    self.facts = {"memorytotal": 65536000, "memorysize": 65536000, "memoryfree": 32768000}

  def test_namespace_limit_caps_memory_in_kib(self):
    (self.root / "memory.max").write_text("8589934592\n")
    (self.root / "memory.current").write_text("3221225472\n")
    FacterLinux._apply_memory_limit(self.facts, self.root)
    self.assertEqual(self.facts["memorysize"], 8388608)
    self.assertEqual(self.facts["memorytotal"], 8388608)
    self.assertEqual(self.facts["memoryfree"], 5242880)

  def test_v1_limit_and_temporarily_excess_usage(self):
    memory = self.root / "memory"
    memory.mkdir()
    (memory / "memory.limit_in_bytes").write_text("1073741824")
    (memory / "memory.usage_in_bytes").write_text("1073741825")
    FacterLinux._apply_memory_limit(self.facts, self.root)
    self.assertEqual(self.facts["memorysize"], 1048576)
    self.assertEqual(self.facts["memoryfree"], 0)

  def test_invalid_or_unlimited_limits_preserve_physical_memory(self):
    expected = self.facts.copy()
    FacterLinux._apply_memory_limit(self.facts, self.root)
    self.assertEqual(expected, self.facts)
    for value in ("max", "", "-1", "0", "NaN", "4096 KB", "9223372036854771712"):
      with self.subTest(value=value):
        (self.root / "memory.max").write_text(value)
        FacterLinux._apply_memory_limit(self.facts, self.root)
        self.assertEqual(expected, self.facts)

  def test_does_not_use_the_agents_own_systemd_slice(self):
    unit = self.root / "system.slice/ambari-agent.service"
    unit.mkdir(parents=True)
    (unit / "memory.max").write_text("1073741824")
    expected = self.facts.copy()
    FacterLinux._apply_memory_limit(self.facts, self.root)
    self.assertEqual(self.facts, expected)

  def test_explicit_inventory_overrides_still_take_precedence(self):
    agent = object.__new__(FacterLinux)
    (self.root / "memory.max").write_text("1073741824")
    original = FacterLinux._apply_memory_limit
    with patch.object(Facter, "facterInfo", return_value=self.facts), patch.object(
      FacterLinux, "_apply_memory_limit", side_effect=lambda f: original(f, self.root)
    ), patch.object(
      FacterLinux, "getSystemResourceOverrides", return_value={"memorytotal": 12345}
    ), patch.object(FacterLinux, "isSeLinux", return_value=False), patch.object(
      FacterLinux, "getSwapFree", return_value=0
    ), patch.object(FacterLinux, "getSwapSize", return_value=0):
      result = agent.facterInfo()
    self.assertEqual(result["memorysize"], 1048576)
    self.assertEqual(result["memorytotal"], 12345)
