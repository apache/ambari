/*
 * Licensed to the Apache Software Foundation (ASF) under one or more
 * contributor license agreements. See the NOTICE file distributed with
 * this work for additional information regarding copyright ownership.
 * The ASF licenses this file to You under the Apache License, Version 2.0
 * (the "License"); you may not use this file except in compliance with
 * the License. You may obtain a copy of the License at
 * http://www.apache.org/licenses/LICENSE-2.0
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */
package org.apache.ambari.server.agent;

import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.util.List;
import java.util.Set;

import org.apache.ambari.server.actionmanager.HostRoleStatus;

import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;

/** Confirms one persisted task's structured observation, never stdout or exit code alone. */
public final class ManagedJavaRuntimeResult {
  private static final Set<HostRoleStatus> FAILED_STATES = Set.of(HostRoleStatus.FAILED, HostRoleStatus.TIMEDOUT,
      HostRoleStatus.HOLDING_FAILED, HostRoleStatus.HOLDING_TIMEDOUT, HostRoleStatus.ABORTED, HostRoleStatus.SKIPPED_FAILED);
  private static final Set<String> FAILURE_CODES = Set.of("ARCHIVE_UNSAFE", "ARTIFACT_MISSING", "CATALOG_INVALID",
      "CHECKSUM_MISMATCH", "DOWNLOAD_FAILED", "JAVA_NOT_EXECUTABLE", "OVERRIDE_CONFLICT", "PLATFORM_UNSUPPORTED",
      "POLICY_INVALID", "PREPARATION_CANCELLED", "PREPARATION_TIMEOUT", "RESULT_IDENTITY_MISMATCH", "RUNTIME_MISMATCH");
  private ManagedJavaRuntimeResult() {
  }

  /** A failure diagnosis never provides readiness or execution-completion evidence. */
  public static String verifyFailure(JsonObject expected, HostRoleStatus taskStatus, String structuredOutput) {
    try {
      if (!FAILED_STATES.contains(taskStatus) || structuredOutput == null
          || structuredOutput.getBytes(StandardCharsets.UTF_8).length > 65536) mismatch();
      JsonObject failure = JsonParser.parseString(structuredOutput).getAsJsonObject().getAsJsonObject("managed_java_runtime");
      if (failure == null || !integer(failure.get("schema_version"), 1)
          || !"FAILED".equals(text(failure.get("status")))) mismatch();
      for (String field : List.of("cluster_id", "request_id", "task_id", "service", "component",
          "hostname", "runtime_id", "catalog_revision", "policy_tag", "operation")) {
        if (!failure.has(field) || !expected.has(field) || !identity(expected.get(field), failure.get(field))) mismatch();
      }
      if (!text(expected.getAsJsonObject("artifact").get("artifact_id")).equals(text(failure.get("artifact_id")))) mismatch();
      String code = text(failure.get("error_code"));
      if (!FAILURE_CODES.contains(code)) mismatch();
      return code;
    } catch (RuntimeException error) {
      throw new ManagedJavaRuntimeCatalog.InvalidRuntime("RESULT_IDENTITY_MISMATCH", "Missing, invalid or foreign Java failure result");
    }
  }

  /** Completion is separate from a successful runtime observation. */
  public static JsonObject verifyExecution(JsonObject expected, String structuredOutput) {
    try {
      if (structuredOutput == null || structuredOutput.getBytes(StandardCharsets.UTF_8).length > 65536
          || !ManagedJavaRuntimeService.DEFAULT_PREPARATION_ROLE.equals(text(expected.get("component")))
          || !"prepare_cluster_default".equals(text(expected.get("operation")))
          || !expected.get("service").isJsonNull()) mismatch();
      JsonObject result = JsonParser.parseString(structuredOutput).getAsJsonObject().getAsJsonObject("managed_java_execution");
      if (result == null || !integer(result.get("schema_version"), 1)
          || !result.has("preparation_finished") || !result.get("preparation_finished").isJsonPrimitive()
          || !result.get("preparation_finished").getAsJsonPrimitive().isBoolean()
          || !result.get("preparation_finished").getAsBoolean()
          || !Set.of("FINISHED", "CANCELLED").contains(text(result.get("status")))) mismatch();
      for (String field : List.of("cluster_id", "request_id", "task_id", "service", "component",
          "hostname", "runtime_id", "catalog_revision", "policy_tag", "operation")) {
        if (!result.has(field) || !expected.has(field) || !identity(expected.get(field), result.get(field))) mismatch();
      }
      JsonObject safe = new JsonObject();
      for (String field : List.of("schema_version", "preparation_finished", "status", "cluster_id", "request_id",
          "task_id", "service", "component", "hostname", "runtime_id", "catalog_revision", "policy_tag", "operation")) {
        safe.add(field, result.get(field).deepCopy());
      }
      return safe;
    } catch (RuntimeException error) {
      throw new ManagedJavaRuntimeCatalog.InvalidRuntime("RESULT_IDENTITY_MISMATCH", "Missing, invalid or foreign Java execution completion");
    }
  }

  public static JsonObject verify(JsonObject expected, HostRoleStatus taskStatus, String structuredOutput) {
    if (taskStatus != HostRoleStatus.COMPLETED) {
      throw new ManagedJavaRuntimeCatalog.InvalidRuntime("PREPARATION_NOT_READY", "Preparation task has not completed successfully");
    }
    try {
      if (structuredOutput == null || structuredOutput.getBytes(StandardCharsets.UTF_8).length > 65536) {
        mismatch();
      }
      JsonObject result = JsonParser.parseString(structuredOutput).getAsJsonObject()
          .getAsJsonObject("managed_java_runtime");
      if (result == null || !integer(result.get("schema_version"), 1)
          || !"READY".equals(text(result.get("status")))) mismatch();
      for (String field : List.of("cluster_id", "request_id", "task_id", "service", "component",
          "hostname", "runtime_id", "catalog_revision", "policy_tag", "operation")) {
        if (!result.has(field) || !expected.has(field) || !identity(expected.get(field), result.get(field))) mismatch();
      }
      String source = text(result.get("source"));
      if (!Set.of("EXISTING", "MANAGED_INSTALL").contains(source)) mismatch();
      String expectedArtifact = text(expected.getAsJsonObject("artifact").get("artifact_id"));
      JsonElement artifact = result.get("artifact_id");
      if (!result.has("artifact_id") || ("MANAGED_INSTALL".equals(source) && (artifact.isJsonNull()
          || !expectedArtifact.equals(text(artifact))))
          || (!artifact.isJsonNull() && !expectedArtifact.equals(text(artifact)))) mismatch();
      JsonObject observed = result.getAsJsonObject("observed_runtime");
      JsonObject runtime = expected.getAsJsonObject("runtime");
      int feature = runtime.get("feature_version").getAsInt();
      String home = text(result.get("resolved_home"));
      if (!Path.of(home).isAbsolute() || !home.equals(Path.of(home).normalize().toString())
          || observed == null || !integer(observed.get("schema_version"), 1)
          || !integer(observed.get("feature_version"), feature)
          || !text(observed.get("probe_id")).matches("[0-9a-f]{32}")
          || !home.equals(text(observed.get("resolved_home")))
          || !runtime.getAsJsonArray("vendors").contains(observed.get("vendor"))
          || !runtime.getAsJsonArray("releases").contains(observed.get("release"))
          || !ManagedJavaRuntimeCatalog.architecture(text(expected.get("architecture")))
              .equals(ManagedJavaRuntimeCatalog.architecture(text(observed.get("architecture"))))) mismatch();
      String javaHome = text(observed.get("java_home"));
      if (!home.equals(javaHome) && !(feature == 8 && (home + "/jre").equals(javaHome))) mismatch();
      return result.deepCopy();
    } catch (RuntimeException error) {
      throw new ManagedJavaRuntimeCatalog.InvalidRuntime("RESULT_IDENTITY_MISMATCH", "Missing, invalid or foreign Java preparation result");
    }
  }

  private static boolean integer(JsonElement value, int expected) {
    return value != null && value.isJsonPrimitive() && value.getAsJsonPrimitive().isNumber()
        && value.getAsString().equals(Integer.toString(expected));
  }

  private static boolean identity(JsonElement expected, JsonElement actual) {
    if (expected.isJsonNull()) return actual.isJsonNull();
    if (!expected.isJsonPrimitive() || !actual.isJsonPrimitive()
        || expected.getAsJsonPrimitive().isBoolean() || actual.getAsJsonPrimitive().isBoolean()) return false;
    return expected.getAsString().equals(actual.getAsString());
  }

  private static String text(JsonElement value) {
    if (value == null || !value.isJsonPrimitive() || !value.getAsJsonPrimitive().isString()
        || value.getAsString().isBlank()) mismatch();
    return value.getAsString();
  }

  private static void mismatch() {
    throw new IllegalArgumentException("Invalid Java preparation result");
  }
}
