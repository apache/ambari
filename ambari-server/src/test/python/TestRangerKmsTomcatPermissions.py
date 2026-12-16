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

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
"""

import ast
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock

from resource_management.core.exceptions import Fail


SOURCE = Path(__file__).resolve().parents[2] / "main/resources/stacks/BIGTOP/3.3.0/services/RANGER_KMS/package/scripts/kms.py"


class TestRangerKmsTomcatPermissions(unittest.TestCase):
  def load_helper(self, file_resource, directory_resource):
    tree = ast.parse(SOURCE.read_text())
    helper = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "prepare_tomcat_runtime")
    namespace = {"os": os, "File": file_resource, "Directory": directory_resource, "Fail": Fail}
    exec(compile(ast.Module(body=[helper], type_ignores=[]), str(SOURCE), "exec"), namespace)
    return namespace[helper.name]

  def test_private_descriptor_content_and_mode_are_preserved(self):
    with tempfile.TemporaryDirectory() as root:
      params = SimpleNamespace(kms_home=root, kms_user="kms", kms_group="hadoop")
      context = Path(root) / "ews/webapp/META-INF/context.xml"
      context.parent.mkdir(parents=True)
      content = b"<Context allowLinking='true'/>\n"
      context.write_bytes(content)
      context.chmod(0o600)
      web_xml = Path(root) / "ews/webapp/WEB-INF/web.xml"
      web_xml.parent.mkdir(parents=True)
      web_content = b"<web-app/>\n"
      web_xml.write_bytes(web_content)
      web_xml.chmod(0o600)
      work = Path(root) / "ews/work"
      file_calls = []
      directory_calls = []

      def file_resource(path, **options):
        self.assertIn(Path(path), (context, web_xml))
        file_calls.append((Path(path), options))
        Path(path).chmod(options["mode"])

      def directory_resource(path, **options):
        self.assertEqual(work, Path(path))
        directory_calls.append(options)
        work.mkdir(mode=options["mode"], parents=True)

      self.load_helper(file_resource, directory_resource)(params)
      self.assertEqual(content, context.read_bytes())
      self.assertEqual(0o600, stat.S_IMODE(context.stat().st_mode))
      self.assertEqual(web_content, web_xml.read_bytes())
      self.assertEqual(0o600, stat.S_IMODE(web_xml.stat().st_mode))
      expected = {"owner": "kms", "group": "hadoop", "mode": 0o600}
      self.assertEqual([(context, expected), (web_xml, expected)], file_calls)
      self.assertEqual([{"owner": "kms", "group": "hadoop", "mode": 0o750, "create_parents": True}], directory_calls)
      self.assertEqual(0o750, stat.S_IMODE(work.stat().st_mode))

  def test_missing_packaged_context_fails_before_mutation(self):
    with tempfile.TemporaryDirectory() as root:
      file_resource, directory_resource = MagicMock(), MagicMock()
      with self.assertRaisesRegex(Fail, "regular file"):
        self.load_helper(file_resource, directory_resource)(SimpleNamespace(kms_home=root))
      file_resource.assert_not_called()
      directory_resource.assert_not_called()

  def test_context_symlink_fails_before_mutation(self):
    with tempfile.TemporaryDirectory() as root:
      target = Path(root) / "outside-context.xml"
      target.write_text("<Context/>")
      context = Path(root) / "ews/webapp/META-INF/context.xml"
      context.parent.mkdir(parents=True)
      context.symlink_to(target)
      file_resource, directory_resource = MagicMock(), MagicMock()
      with self.assertRaisesRegex(Fail, "regular file"):
        self.load_helper(file_resource, directory_resource)(SimpleNamespace(kms_home=root))
      file_resource.assert_not_called()
      directory_resource.assert_not_called()


if __name__ == "__main__":
  unittest.main()
