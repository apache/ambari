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
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from resource_management.libraries.script.script import Script
from stacks.utils.RMFTestCase import RMFTestCase
import unitTests
from unitTests import discover_tests, get_base_test_directories, get_stack_name


SERVER_ROOT = Path(__file__).resolve().parents[2]
BIGTOP_PROPERTIES = SERVER_ROOT / "main/resources/stacks/BIGTOP/3.2.0/properties"
STACK_CONFIGS = SERVER_ROOT / "test/python/stacks/configs"
STACK_HOOKS = SERVER_ROOT / "main/resources/stack-hooks"


class TestBigtopStackTestInfrastructure(TestCase):
  def test_resource_management_defaults_to_bigtop(self):
    with patch.object(Script, "get_config", return_value={}):
      self.assertEqual("BIGTOP", Script.get_stack_name())
      self.assertEqual("/usr/bigtop", Script.get_stack_root())

  def test_stack_root_tests_are_discovered(self):
    test_directories = {
      Path(path): message
      for path, message in get_base_test_directories(
        SERVER_ROOT.parent.parent / "ambari-common", SERVER_ROOT / "test/python"
      )
    }
    stack_tests = SERVER_ROOT / "test/python/stacks"

    self.assertIn(stack_tests, test_directories)
    suite = discover_tests(str(stack_tests), "[Tt]est*.py", recursive=False)
    self.assertGreater(suite.countTestCases(), 0)

  def test_runner_and_stack_properties_use_bigtop(self):
    self.assertEqual("BIGTOP", get_stack_name())

    for name, reader in (
      ("stack_tools.json", RMFTestCase.get_stack_tools),
      ("stack_features.json", RMFTestCase.get_stack_features),
      ("stack_packages.json", RMFTestCase.get_stack_packages),
    ):
      expected = (BIGTOP_PROPERTIES / name).read_text(encoding="utf-8")
      self.assertEqual(expected, reader())
      self.assertFalse((STACK_CONFIGS / name).exists())

  def test_stack_hook_fixtures_only_reference_bigtop_repositories(self):
    for name in ("default.json", "repository_file.json", "secured.json"):
      payload = json.loads((STACK_CONFIGS / name).read_text(encoding="utf-8"))
      self.assertEqual("BIGTOP", payload["clusterLevelParams"]["stack_name"])
      self.assertEqual("3.3.0", payload["clusterLevelParams"]["stack_version"])

      repository_files = [payload["repositoryFile"]]
      repository_files.extend(
        payload["hostLevelParams"]["hostRepositories"]["commandRepos"].values()
      )
      for repository_file in repository_files:
        self.assertEqual("BIGTOP", repository_file["stackName"])
        self.assertEqual("3.3.0", repository_file["repoVersion"])
        self.assertEqual(1, len(repository_file["repositories"]))
        repository = repository_file["repositories"][0]
        self.assertEqual("BIGTOP-3.3.0", repository["repoId"])
        self.assertTrue(repository["baseUrl"].startswith("https://"))

  def test_stack_hook_sources_and_fixtures_do_not_reference_hdp(self):
    files = list(STACK_CONFIGS.glob("*.json"))
    files.extend(STACK_HOOKS.rglob("*.py"))
    for path in files:
      self.assertNotIn("hdp", path.read_text(encoding="utf-8").lower(), path)

  def test_imported_runner_does_not_nest_temporary_directory(self):
    temporary_directory = Path(tempfile.gettempdir())
    self.assertFalse(
      temporary_directory.name == "ambari-test"
      and temporary_directory.parent.name == "ambari-test"
    )

  def test_runner_restores_temporary_directory_after_an_exception(self):
    previous_tempdir = tempfile.tempdir
    directories = []

    def fail():
      directories.append(Path(tempfile.gettempdir()))
      raise RuntimeError("test discovery failed")

    with patch.object(unitTests, "run_tests", side_effect=fail):
      with self.assertRaisesRegex(RuntimeError, "test discovery failed"):
        unitTests.main()

    self.assertEqual(previous_tempdir, tempfile.tempdir)
    self.assertEqual(1, len(directories))
    self.assertFalse(directories[0].exists())

  def test_concurrent_runners_do_not_remove_each_others_temporary_files(self):
    script = """
import sys
from pathlib import Path
import tempfile
sys.path.insert(0, sys.argv[1])
import unitTests

def probe():
    directory = Path(tempfile.gettempdir())
    print(str(directory), flush=True)
    if sys.argv[2] == 'wait':
        sys.stdin.readline()
    (directory / 'probe').write_text('still available')
    return 0

unitTests.run_tests = probe
sys.exit(unitTests.main())
"""
    with tempfile.TemporaryDirectory() as parent:
      environment = {**os.environ, "TMPDIR": parent, "TEMP": parent, "TMP": parent}
      command = [sys.executable, "-c", script, str(Path(__file__).parent)]
      first = subprocess.Popen(
        command + ["wait"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True, env=environment,
      )
      try:
        first_path = first.stdout.readline().strip()
        self.assertTrue(first_path)
        second = subprocess.run(
          command + ["exit"], capture_output=True, text=True,
          env=environment, timeout=15, check=True,
        )
        second_path = second.stdout.strip()
        self.assertTrue(second_path)
        self.assertNotEqual(first_path, second_path)
        self.assertEqual(Path(parent), Path(first_path).parent)
        self.assertEqual(Path(parent), Path(second_path).parent)
        self.assertFalse(Path(second_path).exists())
        self.assertTrue(Path(first_path).is_dir())
        _, stderr = first.communicate("continue\n", timeout=15)
        self.assertEqual(0, first.returncode, stderr)
        self.assertFalse(Path(first_path).exists())
      finally:
        if first.poll() is None:
          first.kill()
        first.communicate(timeout=15)
