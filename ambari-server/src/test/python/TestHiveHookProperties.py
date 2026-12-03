# Licensed to the Apache Software Foundation (ASF) under one
# or more contributor license agreements. See the NOTICE file
# distributed with this work for additional information
# regarding copyright ownership. The ASF licenses this file
# to you under the Apache License, Version 2.0 (the
# "License"); you may not use this file except in compliance
# with the License. You may obtain a copy of the License at
#
# http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing,
# software distributed under the License is distributed on an
# "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY
# KIND, either express or implied. See the License for the
# specific language governing permissions and limitations
# under the License.

import ast
from pathlib import Path
import unittest


HIVE = (
  Path(__file__).resolve().parents[2]
  / "main/resources/stacks/BIGTOP/3.2.0/services/HIVE/package/scripts/hive.py"
)


class TestHiveHookProperties(unittest.TestCase):
  def normalize(self, properties):
    module = ast.parse(HIVE.read_text())
    function = next(node for node in module.body if isinstance(node, ast.FunctionDef) and node.name == "normalize_hive_hook_properties")
    context = {}
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(HIVE), "exec"), context)
    return context["normalize_hive_hook_properties"](properties)

  def test_whitespace_hook_does_not_become_an_empty_class_name(self):
    for value in (" ", "\t\n", " , , ", "", None):
      with self.subTest(value=value):
        result = self.normalize({"hive.exec.post.hooks": value})
        self.assertEqual("", result["hive.exec.post.hooks"])

  def test_valid_hooks_keep_their_order_and_other_properties_are_untouched(self):
    properties = {"hive.exec.post.hooks": " org.example.First, , org.example.Second ", "hive.exec.pre.hooks": "org.example.Pre", "other": " keep whitespace "}
    result = self.normalize(properties)
    self.assertEqual("org.example.First,org.example.Second", result["hive.exec.post.hooks"])
    self.assertEqual("org.example.Pre", result["hive.exec.pre.hooks"])
    self.assertEqual(properties["other"], result["other"])
    self.assertEqual(" org.example.First, , org.example.Second ", properties["hive.exec.post.hooks"])

  def test_absent_hooks_remain_absent(self):
    self.assertEqual({"other": "value"}, self.normalize({"other": "value"}))
