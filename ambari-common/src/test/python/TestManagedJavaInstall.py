# Licensed to the Apache Software Foundation (ASF) under one or more
# contributor license agreements. See the NOTICE file distributed with
# this work for additional information regarding copyright ownership.
# The ASF licenses this file to You under the Apache License, Version 2.0
# (the "License"); you may not use this file except in compliance with
# the License. You may obtain a copy of the License at
# http://www.apache.org/licenses/LICENSE-2.0
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Real archives, filesystem and locks; JVM verification is isolated here."""
import copy
from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[2] / "main/python/resource_management/libraries/functions/managed_java_runtime.py"
spec = importlib.util.spec_from_file_location("managed_java_runtime", SOURCE)
runtime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runtime)


@unittest.skipUnless(os.name == "posix", "Installer uses POSIX installation locks")
class TestManagedJavaInstall(unittest.TestCase):
  def setUp(self):
    self.temp = tempfile.TemporaryDirectory()
    self.addCleanup(self.temp.cleanup)
    self.base = Path(self.temp.name)
    self.root = self.base / "installed"
    self.archive = self.base / "jdk.tar.gz"
    self.resolution = {"catalog_revision": "fixture-1",
      "runtime": {"runtime_id": "java11", "feature_version": 11,
                  "vendors": ["fixture-vendor"], "releases": ["11.fixture"]},
      "artifact": {"runtime_id": "java11", "artifact_id": "fixture-java11", "os_family": "redhat7",
                   "architecture": "x86_64", "release": "11.fixture", "vendor": "fixture-vendor",
                   "archive_name": "jdk.tar.gz", "archive_root": "jdk",
                   "download_url": self.archive.as_uri(), "sha256": "0" * 64}}
    self.write_archive()

  def write_archive(self, extra=None):
    with tarfile.open(str(self.archive), "w:gz") as archive:
      item = tarfile.TarInfo("jdk/bin/java")
      item.mode, item.size = 0o755, 7
      archive.addfile(item, io.BytesIO(b"fixture"))
      if extra is not None:
        archive.addfile(extra, io.BytesIO(b"x" * extra.size) if extra.isfile() else None)
    self.resolution["artifact"]["sha256"] = hashlib.sha256(self.archive.read_bytes()).hexdigest()

  def fake_probe(self, home, *args):
    self.assertEqual(b"fixture", (Path(home) / "bin/java").read_bytes())
    return {"resolved_home": str(home), "feature_version": 11}

  def prepare(self, **kwargs):
    return runtime.prepare_managed_runtime(self.resolution, self.root, self.base / "probe.jar", **kwargs)

  def error(self, code, operation):
    with self.assertRaises(runtime.JavaRuntimeValidationError) as caught:
      operation()
    self.assertEqual(code, caught.exception.code)

  def assert_no_partial_install(self):
    self.assertEqual([], list(self.root.glob(".java-stage-*")))
    self.assertEqual([], [p for p in self.root.iterdir() if p.is_dir()])

  def test_publish_and_reuse_without_download(self):
    with patch.object(runtime, "probe_java_home", side_effect=self.fake_probe):
      first = self.prepare()
      self.assertEqual("MANAGED_INSTALL", first["source"])
      home = Path(first["observation"]["resolved_home"])
      self.assertTrue((home / ".ambari-java-runtime.json").is_file())
      with patch.object(runtime, "_download_archive") as download:
        self.assertEqual("EXISTING", self.prepare()["source"])
        download.assert_not_called()
      self.assertEqual([], list(self.root.glob(".java-stage-*")))

  def test_checksum_failure_preserves_other_installation(self):
    other = self.root / "existing-other-java"
    other.mkdir(parents=True)
    (other / "keep").write_text("unchanged")
    self.resolution["artifact"]["sha256"] = "f" * 64
    self.error("CHECKSUM_MISMATCH", self.prepare)
    self.assertEqual("unchanged", (other / "keep").read_text())
    self.assertEqual([], list(self.root.glob(".java-stage-*")))

  def test_path_traversal_absolute_and_special_files_are_rejected(self):
    for name, kind in (("../escape", tarfile.REGTYPE), ("/absolute", tarfile.REGTYPE),
                       ("jdk/device", tarfile.CHRTYPE)):
      with self.subTest(name=name):
        item = tarfile.TarInfo(name)
        item.type = kind
        self.write_archive(item)
        self.error("ARCHIVE_UNSAFE", self.prepare)
        self.assert_no_partial_install()
    self.assertFalse((self.base / "escape").exists())

  def test_escaping_link_and_write_through_link_are_rejected(self):
    for name, link in (("jdk/link", "../../escape"), ("jdk/bin", "lib")):
      item = tarfile.TarInfo(name)
      item.type, item.linkname = tarfile.SYMTYPE, link
      self.write_archive(item)
      self.error("ARCHIVE_UNSAFE", self.prepare)
      self.assert_no_partial_install()

  def test_safe_internal_symlink_is_preserved(self):
    item = tarfile.TarInfo("jdk/java-link")
    item.type, item.linkname = tarfile.SYMTYPE, "bin/java"
    self.write_archive(item)
    with patch.object(runtime, "probe_java_home", side_effect=self.fake_probe):
      result = self.prepare()
    self.assertEqual(b"fixture", (Path(result["observation"]["resolved_home"]) / "java-link").read_bytes())

  def test_probe_failure_and_retry(self):
    failure = runtime.JavaRuntimeValidationError("RUNTIME_MISMATCH", "fixture mismatch")
    with patch.object(runtime, "probe_java_home", side_effect=failure):
      self.error("RUNTIME_MISMATCH", self.prepare)
    self.assert_no_partial_install()
    with patch.object(runtime, "probe_java_home", side_effect=self.fake_probe):
      self.assertEqual("MANAGED_INSTALL", self.prepare()["source"])

  def test_failure_after_publication_cleans_only_own_target(self):
    count = [0]
    def probe(home, *args):
      count[0] += 1
      if count[0] == 2:
        raise runtime.JavaRuntimeValidationError("RUNTIME_MISMATCH", "relocation failed")
      return self.fake_probe(home)
    with patch.object(runtime, "probe_java_home", side_effect=probe):
      self.error("RUNTIME_MISMATCH", self.prepare)
    self.assert_no_partial_install()

  def test_concurrent_preparation_publishes_once(self):
    with patch.object(runtime, "probe_java_home", side_effect=self.fake_probe):
      with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: self.prepare(), range(2)))
    self.assertEqual(["EXISTING", "MANAGED_INSTALL"], sorted(r["source"] for r in results))
    self.assertEqual(1, len([p for p in self.root.iterdir() if p.is_dir()]))

  def test_existing_invalid_target_is_not_removed(self):
    target = self.root / (self.resolution["artifact"]["artifact_id"] + "-" + self.resolution["artifact"]["sha256"])
    target.mkdir(parents=True)
    (target / "keep").write_text("external")
    self.error("RUNTIME_MISMATCH", self.prepare)
    self.assertEqual("external", (target / "keep").read_text())

  def test_cancellation_and_limits(self):
    event = threading.Event()
    event.set()
    self.error("PREPARATION_CANCELLED", lambda: self.prepare(cancel_event=event))
    self.error("DOWNLOAD_FAILED", lambda: self.prepare(max_download_bytes=1))
    self.assert_no_partial_install()
    self.error("ARCHIVE_UNSAFE", lambda: self.prepare(max_expanded_bytes=1))
    self.assert_no_partial_install()

  def test_lock_wait_obeys_deadline(self):
    self.root.mkdir()
    artifact = self.resolution["artifact"]
    lock = self.root / (artifact["artifact_id"] + "-" + artifact["sha256"] + ".lock")
    with runtime._installation_lock(lock, time.monotonic() + 5, None):
      with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(lambda: self.prepare(timeout=0.1))
        self.error("PREPARATION_TIMEOUT", lambda: future.result(timeout=2))
    self.assert_no_partial_install()

  def test_cancelled_partial_download_cleans_own_staging(self):
    event = threading.Event()
    def interrupted(artifact, destination, deadline, cancel, limit):
      destination.write_bytes(b"partial archive")
      event.set()
      runtime._check_deadline(deadline, cancel)
    with patch.object(runtime, "_download_archive", side_effect=interrupted):
      self.error("PREPARATION_CANCELLED", lambda: self.prepare(cancel_event=event))
    self.assert_no_partial_install()

  def test_new_artifact_bytes_do_not_replace_previous_installation(self):
    with patch.object(runtime, "probe_java_home", side_effect=self.fake_probe):
      first = self.prepare()
      old_home = Path(first["observation"]["resolved_home"])
      item = tarfile.TarInfo("jdk/extra")
      item.size = 1
      self.write_archive(item)
      second = self.prepare()
    new_home = Path(second["observation"]["resolved_home"])
    self.assertNotEqual(old_home, new_home)
    self.assertTrue((old_home / "bin/java").is_file())
    self.assertTrue((new_home / "extra").is_file())

  def test_wrong_architecture_is_rejected_before_download(self):
    with patch.object(runtime.platform, "machine", return_value="aarch64"):
      with patch.object(runtime, "_download_archive") as download:
        self.error("PLATFORM_UNSUPPORTED", self.prepare)
        download.assert_not_called()


if __name__ == "__main__":
  unittest.main()
