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
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


HOOK = (
  Path(__file__).resolve().parents[2]
  / "main/resources/stack-hooks/before-INSTALL/scripts/shared_initialization.py"
)


class TestBeforeInstallCurlPackage(unittest.TestCase):
  def helper(self, redhat, code, diagnostic):
    module = ast.parse(HOOK.read_text())
    function = next(node for node in module.body if isinstance(node, ast.FunctionDef) and node.name == "curl_package")
    shell = SimpleNamespace(call=Mock(return_value=(code, diagnostic)))
    context = {"OSCheck": SimpleNamespace(is_redhat_family=lambda: redhat), "shell": shell}
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(HOOK), "exec"), context)
    return context["curl_package"](), shell.call

  def test_installed_minimal_package_is_reused_using_rpm_status(self):
    package, call = self.helper(True, 0, "arbitrary diagnostic text")
    self.assertEqual("curl-minimal", package)
    call.assert_called_once_with(("rpm", "-q", "curl-minimal"), quiet=True, sudo=True)

  def test_missing_minimal_package_uses_full_curl_despite_misleading_text(self):
    package, _ = self.helper(True, 1, "curl-minimal is installed")
    self.assertEqual("curl", package)

  def test_non_rpm_platform_does_not_call_rpm(self):
    package, call = self.helper(False, 127, "command not found")
    self.assertEqual("curl", package)
    call.assert_not_called()
