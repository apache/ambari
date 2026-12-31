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

from resource_management.core.environment import Environment


class TestResourceConditions(TestCase):
  def setUp(self):
    self.environment = object.__new__(Environment)

  def test_command_arguments_are_not_interpreted_as_shell_source(self):
    with tempfile.TemporaryDirectory() as directory:
      path = Path(directory) / "Hadoop config [test] $HOME"
      condition = ("test", "-d", str(path))
      self.assertFalse(self.environment._check_condition(condition))
      path.mkdir()
      self.assertTrue(self.environment._check_condition(condition))
      self.assertTrue(self.environment._check_condition(list(condition)))

  def test_empty_and_non_string_command_arguments_are_rejected(self):
    for invalid in ((), [], ("",), ("test", None), (False,)):
      with self.subTest(invalid=invalid), self.assertRaises(ValueError):
        self.environment._check_condition(invalid)

  def test_existing_conditions_keep_their_semantics(self):
    self.assertFalse(self.environment._check_condition(False))
    self.assertTrue(self.environment._check_condition(lambda: True))
    self.assertTrue(self.environment._check_condition("test -d /"))
