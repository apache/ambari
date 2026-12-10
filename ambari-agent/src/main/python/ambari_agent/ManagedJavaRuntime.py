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
"""Prepare the effective Java for one final Agent command, never shared caches."""
import json
from pathlib import Path
import time

from resource_management.libraries.functions.managed_java_runtime import (
  JavaRuntimeValidationError, find_existing_runtime, normalize_architecture,
  prepare_managed_runtime, validate_catalog,
)


def _fail(code, message):
  raise JavaRuntimeValidationError(code, message)


def _identifier(value):
  if isinstance(value, bool) or not isinstance(value, (str, int)) or str(value) == "":
    _fail("RESULT_IDENTITY_MISMATCH", "Missing managed Java task identity")
  return str(value)


def managed_java_failure(command, code):
  """Report bounded task-bound diagnostics without copying package URLs or logs."""
  failure = {"schema_version": 1, "status": "FAILED", "error_code": code}
  try:
    payload = json.loads(command.get("commandParams", {}).get("managed_java_runtime"))
    if not isinstance(payload, dict):
      return failure
    for key in ("cluster_id", "request_id", "task_id", "service", "component", "hostname",
                "runtime_id", "catalog_revision", "policy_tag", "operation"):
      value = payload.get(key)
      if (value is None and key == "service") or (isinstance(value, (str, int))
          and not isinstance(value, bool) and len(str(value)) <= 256):
        failure[key] = value
    artifact = payload.get("artifact")
    if isinstance(artifact, dict):
      value = artifact.get("artifact_id")
      if isinstance(value, str) and len(value) <= 256:
        failure["artifact_id"] = value
  except (TypeError, ValueError):
    pass
  return failure


def managed_java_report(command, structured_out, cancelled=False):
  """Normalize managed output and acknowledge a returned default preparation routine."""
  raw = command.get("commandParams", {}).get("managed_java_runtime")
  if raw is None:
    return structured_out
  structured = structured_out
  if isinstance(structured, str):
    try:
      decoded = json.loads(structured)
      if isinstance(decoded, dict):
        structured = decoded
    except (TypeError, ValueError):
      pass
  if (command.get("role") != ManagedJavaRuntimePreparer.DEFAULT_PREPARATION_ROLE
      or command.get("roleCommand") != "ACTIONEXECUTE"
      or command.get("serviceName") is not None
      or command.get("commandType") != "EXECUTION_COMMAND"):
    return structured
  try:
    payload = json.loads(raw)
    if (not isinstance(payload, dict) or type(payload.get("schema_version")) is not int
        or payload["schema_version"] != 1 or "service" not in payload or payload.get("service") is not None
        or payload.get("component") != command["role"]
        or payload.get("operation") != "prepare_cluster_default"):
      return structured
    for key, header in (("cluster_id", "clusterId"), ("request_id", "requestId"), ("task_id", "taskId")):
      if _identifier(payload.get(key)) != _identifier(command.get(header)):
        return structured
    for key in ("hostname", "runtime_id", "catalog_revision", "policy_tag"):
      if not isinstance(payload.get(key), str) or not payload[key]:
        return structured
  except (TypeError, ValueError, JavaRuntimeValidationError):
    return structured
  result = dict(structured) if isinstance(structured, dict) else {}
  completion = {key: payload[key] for key in ("cluster_id", "request_id", "task_id", "service", "component",
    "hostname", "runtime_id", "catalog_revision", "policy_tag", "operation")}
  completion.update(schema_version=1, preparation_finished=True, status="CANCELLED" if cancelled else "FINISHED")
  result["managed_java_execution"] = completion
  return result


class ManagedJavaRuntimePreparer:
  DEFAULT_PREPARATION_ROLE = "PREPARE_CLUSTER_DEFAULT_JAVA"
  def __init__(self, host, install_root, probe_jar, candidate_roots=(), candidate_homes=()):
    self.host = host
    self.install_root = Path(install_root)
    self.probe_jar = Path(probe_jar)
    self.candidate_roots = tuple(Path(p) for p in candidate_roots)
    self.candidate_homes = tuple(Path(p) for p in candidate_homes)

  def _candidates(self, command):
    homes = list(self.candidate_homes)
    configured = command.get("ambariLevelParams", {}).get("java_home")
    if configured:
      homes.append(Path(configured))
    roots = list(self.candidate_roots) + [self.install_root]
    for root in roots:
      if root.is_dir():
        for child in sorted(root.iterdir()):
          if child.is_dir() and not child.name.startswith("."):
            homes.append(child)
          if len(homes) > 128:
            _fail("POLICY_INVALID", "Too many candidate Java homes")
    return homes, roots

  def prepare(self, command, operation, timeout, cancel_event=None):
    deadline = time.monotonic() + timeout
    raw = command.get("commandParams", {}).get("managed_java_runtime")
    if raw is None or raw == "" or operation in (None, "STOP", "STATUS"):
      return None
    effective_operation = (command["commandParams"].get("custom_command")
                           if operation == "CUSTOM_COMMAND" else operation)
    default_preparation = (operation == "ACTIONEXECUTE"
                           and command.get("role") == self.DEFAULT_PREPARATION_ROLE)
    if default_preparation:
      if command.get("serviceName") is not None:
        _fail("RESULT_IDENTITY_MISMATCH", "Default Java preparation must not target a service")
      effective_operation = "prepare_cluster_default"
    if effective_operation not in ("INSTALL", "START", "RESTART", "SERVICE_CHECK", "prepare_cluster_default"):
      _fail("POLICY_INVALID", "Managed Java is not authorized for this operation")
    if effective_operation == "prepare_cluster_default" and not default_preparation:
      _fail("POLICY_INVALID", "Default Java preparation needs its dedicated action")
    if command.get("commandType") == "BACKGROUND_EXECUTION_COMMAND":
      _fail("POLICY_INVALID", "Managed Java preparation does not support background execution")
    try:
      payload = json.loads(raw)
    except (TypeError, ValueError):
      _fail("POLICY_INVALID", "Invalid managed Java command JSON")
    if not isinstance(payload, dict) or type(payload.get("schema_version")) is not int or payload["schema_version"] != 1:
      _fail("POLICY_INVALID", "Unsupported managed Java command schema")
    identity = {"cluster_id": command.get("clusterId"), "request_id": command.get("requestId"),
                "task_id": command.get("taskId"), "service": command.get("serviceName"),
                "component": command.get("role"), "hostname": self.host}
    for key, actual in identity.items():
      if default_preparation and key == "service" and actual is None and payload.get(key) is None:
        continue
      if _identifier(payload.get(key)) != _identifier(actual):
        _fail("RESULT_IDENTITY_MISMATCH", "Managed Java " + key + " does not match task")
    if payload.get("operation") != effective_operation:
      _fail("RESULT_IDENTITY_MISMATCH", "Managed Java operation does not match task")
    for key in ("catalog_revision", "policy_tag", "runtime_id", "os_family", "architecture"):
      if not isinstance(payload.get(key), str) or not payload[key]:
        _fail("POLICY_INVALID", "Managed Java command is missing " + key)
    catalog = validate_catalog({"schema_version": 1, "catalog_revision": payload["catalog_revision"],
                                "runtimes": [payload.get("runtime")],
                                "artifacts": [payload.get("artifact")], "compatibility": []})
    runtime, artifact = catalog["runtimes"][0], catalog["artifacts"][0]
    if (runtime["runtime_id"] != payload["runtime_id"]
        or artifact["runtime_id"] != payload["runtime_id"]
        or artifact["os_family"] != payload["os_family"]
        or artifact["architecture"] != normalize_architecture(payload["architecture"])):
      _fail("RESULT_IDENTITY_MISMATCH", "Managed Java artifact does not match selection")
    overrides = ("{}" if default_preparation else
                 command.get("configurations", {}).get("cluster-env", {}).get("java_home_overrides", "{}"))
    try:
      overrides = json.loads(overrides) if isinstance(overrides, str) else overrides
    except ValueError:
      _fail("OVERRIDE_CONFLICT", "Legacy Java mapping is invalid")
    if not isinstance(overrides, dict):
      _fail("OVERRIDE_CONFLICT", "Legacy Java mapping must be an object")
    if any(str(key).upper() in (str(identity["service"]).upper(), str(identity["component"]).upper())
           for key in overrides):
      _fail("OVERRIDE_CONFLICT", "Resolve manual Java override before managed selection")
    homes, roots = self._candidates(command)
    expected = dict(runtime, architecture=artifact["architecture"])
    result = find_existing_runtime(homes, roots, self.probe_jar, expected, timeout, cancel_event)
    if result["observation"] is None:
      if effective_operation == "SERVICE_CHECK":
        _fail("JAVA_NOT_EXECUTABLE", "Service check needs an existing prepared Java")
      result = prepare_managed_runtime({"catalog_revision": payload["catalog_revision"],
                                        "runtime": runtime, "artifact": artifact},
                                       self.install_root, self.probe_jar,
                                       max(0.001, deadline - time.monotonic()), cancel_event)
    observation = result["observation"]
    if (not isinstance(observation, dict) or observation.get("feature_version") != runtime["feature_version"]
        or not isinstance(observation.get("resolved_home"), str)):
      _fail("RUNTIME_MISMATCH", "Java preparation did not return a verified runtime")
    effective = dict(command.get("ambariLevelParams", {}))
    effective.update({"java_home": observation["resolved_home"],
                      "java_version": str(runtime["feature_version"]), "jdk_name": None, "jce_name": None})
    command["ambariLevelParams"] = effective
    return dict(identity, schema_version=1, status="READY", source=result["source"],
                operation=effective_operation,
                artifact_id=artifact["artifact_id"] if result["source"] == "MANAGED_INSTALL" else None,
                runtime_id=payload["runtime_id"], catalog_revision=payload["catalog_revision"],
                policy_tag=payload["policy_tag"], resolved_home=observation["resolved_home"],
                observed_runtime=observation)
