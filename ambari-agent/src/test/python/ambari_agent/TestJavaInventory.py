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


from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from ambari_agent.JavaInventory import _el7_openjdk8, feature, installed_jdks


class TestJavaInventory(TestCase):
  def setUp(self):
    temp = TemporaryDirectory()
    self.addCleanup(temp.cleanup)
    self.root = Path(temp.name)
    self.home = self.root / "jdk-11"
    (self.home / "bin").mkdir(parents=True)
    self.java = self.home / "bin/java"
    self.java.touch(mode=0o755)
    self.javac = self.home / "bin/javac"
    self.javac.touch(mode=0o755)
    self.release = self.home / "release"
    self.release.write_text('JAVA_VERSION="11.0.21"')

  @patch("ambari_agent.JavaInventory.subprocess.check_output")
  def test_el7_requires_both_rpm_owners(self, query):
    home = "/usr/lib/jvm/java-1.8.0-openjdk-1.8.0.412.el7.x86_64"
    self.assertIsNone(_el7_openjdk8("/tmp/jdk"))
    query.assert_not_called()
    with patch("os.lstat") as info, patch("os.path.realpath", side_effect=lambda p: p), patch("os.access", return_value=True):
      info.return_value.st_mode = 0o100755
      info.return_value.st_uid = 0
      query.return_value = b"java-1.8.0-openjdk-devel\n" * 2
      self.assertEqual(_el7_openjdk8(home), 8)
      query.return_value = b"java-1.8.0-openjdk-devel\nother\n"
      self.assertIsNone(_el7_openjdk8(home))

  def test_inventory_includes_release_metadata_without_running_java(self):
    self.release.write_text('IMPLEMENTOR="Eclipse Adoptium"\nJAVA_VERSION="11.0.21"\n')
    with patch("ambari_agent.JavaInventory.subprocess.Popen") as process:
      self.assertEqual([{
        "unsafePath": True, "home": str(self.home), "major": 11, "version": "11.0.21", "vendor": "Eclipse Adoptium"
      }], installed_jdks([], [str(self.home)]))
      self.assertEqual(feature(str(self.home)), 11)
      process.assert_not_called()

  def test_stable_paths_and_duplicates(self):
    alias = self.root / "custom"
    alias.symlink_to(self.home)
    records = installed_jdks([self.root], [str(self.home)])
    self.assertEqual([str(alias), str(self.home)], [item["home"] for item in records])
    self.assertEqual([11, 11], [item["major"] for item in records])

  def test_crlf_and_duplicate_versions(self):
    line = b'JAVA_VERSION="17.0.12"\r\n'
    self.release.write_bytes(line * 2)
    self.assertEqual(feature(str(self.home)), 17)
    for other in (b'JAVA_VERSION="17.0.13"', b'JAVA_VERSION="11"', b'JAVA_VERSION=invalid', b'x' * 65536):
      self.release.write_bytes(line + other)
      self.assertIsNone(feature(str(self.home)))
      self.assertEqual([], installed_jdks([], [str(self.home)]))

  def test_legacy_version_without_vendor(self):
    self.release.write_text('JAVA_VERSION="1.8.0_392"')
    self.assertEqual([{"home": str(self.home), "major": 8, "version": "1.8.0_392", "unsafePath": True}],
                     installed_jdks([self.root]))

  def test_release_missing_on_verified_el7_jdk(self):
    self.release.unlink()
    with patch("ambari_agent.JavaInventory._el7_openjdk8", return_value=8):
      self.assertEqual([{"home": str(self.home), "major": 8, "unsafePath": True}], installed_jdks([self.root]))

  def test_unsafe_or_unknown_release(self):
    self.release.chmod(0o666)
    self.assertEqual([], installed_jdks([self.root]))
    self.release.chmod(0o644)
    self.release.write_text('JAVA_VERSION="unknown"')
    self.assertEqual([], installed_jdks([self.root]))
    self.release.unlink()
    self.assertIsNone(feature(str(self.home)))

  def test_reject_jre_and_non_executable_tools(self):
    self.java.chmod(0o644)
    self.assertEqual([], installed_jdks([self.root]))
    self.java.chmod(0o755)
    self.javac.unlink()
    self.assertEqual([], installed_jdks([self.root]))
    self.assertIsNone(feature(str(self.home)))

  def test_missing_and_empty_roots_are_not_scan_errors(self):
    empty = self.root / "empty"
    empty.mkdir()
    self.assertEqual([], installed_jdks([empty, self.root / "missing"]))

  def test_unreadable_root_makes_inventory_unknown(self):
    with patch("os.scandir", side_effect=PermissionError("denied")):
      with self.assertLogs("ambari_agent.JavaInventory", level="WARNING") as logs:
        self.assertIsNone(installed_jdks([self.root]))
      self.assertIn(str(self.root), logs.output[0])

  def test_limit_is_stable_and_keeps_configured_homes(self):
    from types import SimpleNamespace
    paths = [SimpleNamespace(path="/jdk-%02d" % i) for i in range(64)]
    paths.append(SimpleNamespace(path="/preferred"))
    def record(home, fallback):
      return {"home": home, "major": 17 if home == "/preferred" else 11}

    with patch("ambari_agent.JavaInventory._installation", side_effect=record), patch("os.scandir") as scan:
      def inventory(order, extra=()):
        scan.return_value.__enter__.return_value = order
        return installed_jdks(["/"], extra)

      self.assertEqual(inventory(paths), inventory(paths[::-1]))
      preferred = inventory(paths, ["/preferred"])
      self.assertEqual(64, len(preferred))
      self.assertIn("/preferred", [item["home"] for item in preferred])

  def test_rpm_timeout_is_limited_to_one_attempt_per_scan(self):
    import subprocess
    self.release.unlink()
    (self.root / "second").symlink_to(self.home)
    with patch("ambari_agent.JavaInventory._el7_openjdk8",
               side_effect=subprocess.TimeoutExpired("rpm", 3)) as rpm:
      for count in (1, 2):
        with self.assertLogs("ambari_agent.JavaInventory", level="WARNING"):
          self.assertEqual([], installed_jdks([self.root], [str(self.home)]))
        self.assertEqual(count, rpm.call_count)
