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
"""Selection contract tests, independent of installed JDKs and network access."""
import copy
import importlib.util
import json
from pathlib import Path
import unittest

SOURCE = Path(__file__).resolve().parents[2] / "main/python/resource_management/libraries/functions/managed_java_runtime.py"
spec = importlib.util.spec_from_file_location("managed_java_runtime", SOURCE)
runtime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runtime)


class TestManagedJavaRuntime(unittest.TestCase):
  def setUp(self):
    self.catalog = {"schema_version": 1, "catalog_revision": "test-v1", "runtimes": [],
                    "artifacts": [], "compatibility": []}
    for major in (8, 11):
      identity = "java" + str(major)
      self.catalog["runtimes"].append({"runtime_id": identity, "feature_version": major,
                                       "vendors": ["test-vendor"], "releases": [str(major) + ".test"]})
      for arch in ("x86_64", "aarch64"):
        self.catalog["artifacts"].append({"runtime_id": identity,
          "artifact_id": identity + "-" + arch, "os_family": "redhat7", "architecture": arch,
          "release": str(major) + ".test", "vendor": "test-vendor", "sha256": "a" * 64,
          "archive_name": "jdk.tar.gz", "archive_root": "jdk",
          "download_url": "http://repo.example.invalid/jdk.tar.gz"})
        for service in ("HDFS", "ZOOKEEPER"):
          self.catalog["compatibility"].append({"stack_name": "BIGTOP", "stack_version": "3.3.0",
            "service": service, "service_version": "test-service", "runtime_id": identity,
            "os_family": "redhat7", "architecture": arch})
    self.policy = {"schema_version": 1, "cluster_default": {"runtime_id": "java11"},
                   "services": {"ZOOKEEPER": {"mode": "runtime", "runtime_id": "java8"}}}
    self.context = {"stack_name": "BIGTOP", "stack_version": "3.3.0", "service": "HDFS",
                    "component": "NAMENODE", "service_version": "test-service",
                    "os_family": "redhat7", "architecture": "x86_64"}

  def resolve(self, overrides=None):
    return runtime.resolve_service_runtime(self.catalog, self.policy, self.context, overrides)

  def error(self, code, operation):
    with self.assertRaises(runtime.JavaRuntimeValidationError) as caught:
      operation()
    self.assertEqual(code, caught.exception.code)

  def test_legacy_does_not_require_catalog(self):
    for policy in (None, ""):
      self.assertIsNone(runtime.resolve_service_runtime(None, policy, {}))

  def test_cluster_default_and_service_override_are_independent(self):
    self.assertEqual("java11", self.resolve()["runtime"]["runtime_id"])
    self.context["service"] = "ZOOKEEPER"
    self.context["component"] = "ZOOKEEPER_SERVER"
    self.assertEqual("java8", self.resolve()["runtime"]["runtime_id"])

  def test_each_host_resolves_its_own_artifact(self):
    self.context["architecture"] = "arm64"
    self.assertEqual("java11-aarch64", self.resolve()["artifact"]["artifact_id"])
    self.context["architecture"] = "amd64"
    self.assertEqual("java11-x86_64", self.resolve()["artifact"]["artifact_id"])

  def test_result_and_normalization_do_not_mutate_inputs(self):
    before = copy.deepcopy((self.catalog, self.policy, self.context))
    result = self.resolve()
    result["runtime"]["vendors"].clear()
    result["artifact"]["sha256"] = "bad"
    self.assertEqual(before, (self.catalog, self.policy, self.context))
    self.assertEqual(["test-vendor"], self.resolve()["runtime"]["vendors"])

  def test_unknown_architecture_is_rejected(self):
    for arch in ("unknown", [], None):
      with self.subTest(arch=arch):
        self.context["architecture"] = arch
        self.error("POLICY_INVALID" if not isinstance(arch, str) else "PLATFORM_UNSUPPORTED", self.resolve)

  def test_missing_artifact_is_not_default_fallback(self):
    self.catalog["artifacts"] = [a for a in self.catalog["artifacts"] if a["runtime_id"] != "java11"]
    self.error("ARTIFACT_MISSING", self.resolve)

  def test_exact_service_version_requires_compatibility(self):
    self.context["service_version"] = "another-service-version"
    self.error("PLATFORM_UNSUPPORTED", self.resolve)

  def test_unknown_mode_runtime_or_schema_is_rejected(self):
    for value in ({"mode": "guess"}, {"mode": "runtime", "runtime_id": "missing"}):
      self.policy["services"]["HDFS"] = value
      self.error("POLICY_INVALID", self.resolve)
    self.policy["schema_version"] = True
    self.error("POLICY_INVALID", self.resolve)

  def test_legacy_overrides_are_not_silently_overwritten(self):
    for name in ("hdfs", "NAMENODE"):
      self.error("OVERRIDE_CONFLICT", lambda: self.resolve({name: {"home": "/existing", "version": 11}}))
    self.assertEqual("java11", self.resolve({"HIVE": {"home": "/other", "version": 8}})["runtime"]["runtime_id"])

  def test_boolean_feature_version_and_duplicate_target_are_rejected(self):
    self.catalog["runtimes"][0]["feature_version"] = True
    self.error("CATALOG_INVALID", self.resolve)
    self.catalog["runtimes"][0]["feature_version"] = 8
    duplicate = copy.deepcopy(self.catalog["artifacts"][0])
    duplicate["artifact_id"] = "another-id"
    self.catalog["artifacts"].append(duplicate)
    self.error("CATALOG_INVALID", self.resolve)

  def test_archive_and_artifact_identity_validation(self):
    valid = copy.deepcopy(self.catalog)
    for field, value in (("archive_root", "../jdk"), ("archive_root", "/jdk"),
                         ("archive_name", "dir/jdk.tar.gz"), ("sha256", "not-a-hash"),
                         ("vendor", "unexpected-vendor"), ("release", "unapproved-release"),
                         ("download_url", "https://user:secret@repo.example/jdk")):
      with self.subTest(field=field, value=value):
        self.catalog = copy.deepcopy(valid)
        self.catalog["artifacts"][0][field] = value
        self.error("CATALOG_INVALID", self.resolve)

  def test_json_configuration_is_supported(self):
    result = runtime.resolve_service_runtime(json.dumps(self.catalog), json.dumps(self.policy), self.context, "{}")
    self.assertEqual("test-v1", result["catalog_revision"])
    self.policy = "invalid-json"
    self.error("POLICY_INVALID", self.resolve)


if __name__ == "__main__":
  unittest.main()
