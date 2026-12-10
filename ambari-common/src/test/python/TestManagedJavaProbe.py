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
"""Run the dependency-free probe on a real local JVM and reject bad evidence."""
import copy
import importlib.util
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[4]
SOURCE = REPO / "ambari-common/src/main/python/resource_management/libraries/functions/managed_java_runtime.py"
spec = importlib.util.spec_from_file_location("managed_java_runtime", SOURCE)
runtime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runtime)


@unittest.skipUnless(shutil.which("javac") and shutil.which("jar"), "JDK tools are required")
class TestManagedJavaProbe(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    cls.temp = tempfile.TemporaryDirectory()
    cls.addClassCleanup(cls.temp.cleanup)
    root = Path(cls.temp.name)
    cls.home = Path(shutil.which("javac")).resolve().parents[1]
    source = REPO / "ambari-agent/src/main/java8/org/apache/ambari/tools/java/JavaRuntimeProbe.java"
    subprocess.run([str(cls.home / "bin/javac"), "-source", "8", "-target", "8",
                    "-encoding", "UTF-8", "-d", str(root), str(source)],
                   check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    cls.class_file = root / "org/apache/ambari/tools/java/JavaRuntimeProbe.class"
    cls.jar = root / "probe.jar"
    subprocess.run([str(cls.home / "bin/jar"), "cf", str(cls.jar), "-C", str(root), "org"],
                   check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    cls.token = "a" * 32
    output = subprocess.run([str(cls.home / "bin/java"), "-cp", str(cls.jar),
                             "org.apache.ambari.tools.java.JavaRuntimeProbe", cls.token],
                            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
    cls.observed = json.loads(output.stdout.decode("utf-8"))
    cls.expected = {"feature_version": cls.observed["feature_version"],
                    "vendors": [cls.observed["vendor"]], "releases": [cls.observed["release"]],
                    "architecture": cls.observed["architecture"]}

  def error(self, code, operation):
    with self.assertRaises(runtime.JavaRuntimeValidationError) as caught:
      operation()
    self.assertEqual(code, caught.exception.code)

  def validate(self, value):
    return runtime.validate_runtime_observation(value, self.token, self.home, self.expected)

  def test_real_probe_and_java8_bytecode(self):
    self.assertEqual(52, struct.unpack(">H", self.class_file.read_bytes()[6:8])[0])
    observation = runtime.probe_java_home(self.home, self.jar, self.expected)
    self.assertEqual(self.observed["release"], observation["release"])
    self.assertEqual(str(self.home), observation["resolved_home"])

  def test_noise_cannot_become_success(self):
    self.error("RUNTIME_MISMATCH", lambda: self.validate("diagnostic noise\n" + json.dumps(self.observed)))
    self.error("RESULT_IDENTITY_MISMATCH", lambda: self.validate({"schema_version": 1}))

  def test_foreign_identity_is_rejected(self):
    value = dict(self.observed, probe_id="b" * 32)
    self.error("RESULT_IDENTITY_MISMATCH", lambda: self.validate(value))

  def test_runtime_mismatch_and_another_home_are_rejected(self):
    for field, value in (("feature_version", True), ("feature_version", 999),
                         ("vendor", "another vendor"), ("release", "another release"),
                         ("java_home", str(Path(self.temp.name) / "other-home"))):
      with self.subTest(field=field):
        self.error("RUNTIME_MISMATCH", lambda: self.validate(dict(self.observed, **{field: value})))

  def test_different_architecture_is_rejected(self):
    other = "aarch64" if runtime.normalize_architecture(self.observed["architecture"]) == "x86_64" else "x86_64"
    self.error("RUNTIME_MISMATCH", lambda: self.validate(dict(self.observed, architecture=other)))

  def test_cancelled_probe_does_not_start_java(self):
    event = threading.Event()
    event.set()
    with patch.object(runtime.subprocess, "Popen") as spawn:
      self.error("PREPARATION_CANCELLED", lambda: runtime.probe_java_home(
        self.home, self.jar, self.expected, cancel_event=event))
      spawn.assert_not_called()

  def test_timeout_kills_probe(self):
    with patch.object(runtime.subprocess, "Popen") as spawn:
      process = spawn.return_value
      process.poll.return_value = None
      process.communicate.side_effect = [subprocess.TimeoutExpired("java", 1), (b"", b"")]
      with patch.object(runtime.time, "monotonic", side_effect=[0, 0, 2]):
        self.error("PREPARATION_TIMEOUT", lambda: runtime.probe_java_home(self.home, self.jar, self.expected, timeout=1))
      process.kill.assert_called_once()

  def test_reuse_and_no_matching_installation(self):
    observation = runtime.find_existing_runtime([self.home], [self.home], self.jar, self.expected)
    self.assertEqual("EXISTING", observation["source"])
    bad = copy.deepcopy(self.expected)
    bad["feature_version"] = 999
    result = runtime.find_existing_runtime([self.home], [self.home], self.jar, bad)
    self.assertIsNone(result["observation"])
    self.assertEqual("RUNTIME_MISMATCH", result["rejected"][0]["error_code"])

  def test_untrusted_candidate_is_not_executed(self):
    with patch.object(runtime, "probe_java_home") as probe:
      result = runtime.find_existing_runtime([self.home], [self.temp.name], self.jar, self.expected)
      self.assertIsNone(result["source"])
      probe.assert_not_called()

  def test_java_tool_environment_does_not_override_probe(self):
    with patch.dict(os.environ, {"JAVA_TOOL_OPTIONS": "-Djava.vendor=untrusted"}):
      value = runtime.probe_java_home(self.home, self.jar, self.expected)
    self.assertEqual(self.observed["vendor"], value["vendor"])


if __name__ == "__main__":
  unittest.main()
