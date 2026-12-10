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

import java.net.URI;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;

/** Validated immutable catalog used for both API validation and host commands. */
public final class ManagedJavaRuntimeCatalog {
  public static final String POLICY_PROPERTY = "java_runtime_policy";
  public static final String COMMAND_PARAMETER = "managed_java_runtime";

  public static final class InvalidRuntime extends IllegalArgumentException {
    private final String code;

    public InvalidRuntime(String code, String message) {
      super(code + ": " + message);
      this.code = code;
    }

    public String getCode() {
      return code;
    }
  }

  private final JsonObject catalog;
  private final Map<String, JsonObject> runtimes = new HashMap<>();
  private final Map<List<String>, JsonObject> artifacts = new HashMap<>();
  private final Set<List<String>> compatibility = new HashSet<>();

  public ManagedJavaRuntimeCatalog(String json) {
    catalog = document(json, "CATALOG_INVALID");
    text(catalog, "catalog_revision", "CATALOG_INVALID");
    for (JsonElement entry : array(catalog, "runtimes")) {
      JsonObject runtime = object(entry, "CATALOG_INVALID");
      String id = text(runtime, "runtime_id", "CATALOG_INVALID");
      positiveInteger(runtime.get("feature_version"), "CATALOG_INVALID");
      stringList(runtime, "vendors");
      stringList(runtime, "releases");
      if (runtimes.put(id, runtime) != null) {
        fail("CATALOG_INVALID", "Duplicate runtime identity");
      }
    }
    Set<String> identities = new HashSet<>();
    for (JsonElement entry : array(catalog, "artifacts")) {
      JsonObject artifact = object(entry, "CATALOG_INVALID");
      String id = text(artifact, "artifact_id", "CATALOG_INVALID");
      String runtimeId = text(artifact, "runtime_id", "CATALOG_INVALID");
      if (!id.matches("[A-Za-z0-9][A-Za-z0-9._-]{0,127}") || !identities.add(id)) {
        fail("CATALOG_INVALID", "Invalid or duplicate artifact identity");
      }
      JsonObject runtime = runtimes.get(runtimeId);
      if (runtime == null) {
        fail("CATALOG_INVALID", "Artifact references unknown runtime");
      }
      String os = text(artifact, "os_family", "CATALOG_INVALID");
      String arch = architecture(text(artifact, "architecture", "CATALOG_INVALID"));
      artifact.addProperty("architecture", arch);
      if (!stringList(runtime, "vendors").contains(text(artifact, "vendor", "CATALOG_INVALID"))
          || !stringList(runtime, "releases").contains(text(artifact, "release", "CATALOG_INVALID"))) {
        fail("CATALOG_INVALID", "Artifact does not satisfy runtime policy");
      }
      String checksum = text(artifact, "sha256", "CATALOG_INVALID");
      if (!checksum.matches("[0-9a-fA-F]{64}")) {
        fail("CATALOG_INVALID", "Invalid archive checksum");
      }
      artifact.addProperty("sha256", checksum.toLowerCase(Locale.ROOT));
      archivePath(text(artifact, "archive_root", "CATALOG_INVALID"));
      String archiveName = text(artifact, "archive_name", "CATALOG_INVALID");
      archivePath(archiveName);
      if (archiveName.contains("/")) {
        fail("CATALOG_INVALID", "Archive name must be a basename");
      }
      try {
        URI uri = URI.create(text(artifact, "download_url", "CATALOG_INVALID"));
        if (!Set.of("https", "http", "file").contains(uri.getScheme())
            || uri.getUserInfo() != null || uri.getFragment() != null
            || ("file".equals(uri.getScheme())
                ? uri.getAuthority() != null || uri.getPath() == null || !uri.getPath().startsWith("/")
                : uri.getHost() == null)) {
          fail("CATALOG_INVALID", "Unsupported archive URL");
        }
      } catch (IllegalArgumentException exception) {
        fail("CATALOG_INVALID", "Invalid archive URL");
      }
      if (artifacts.put(List.of(runtimeId, os, arch), artifact) != null) {
        fail("CATALOG_INVALID", "Ambiguous artifact target");
      }
    }
    for (JsonElement entry : array(catalog, "compatibility")) {
      JsonObject rule = object(entry, "CATALOG_INVALID");
      String runtimeId = text(rule, "runtime_id", "CATALOG_INVALID");
      if (!runtimes.containsKey(runtimeId)) {
        fail("CATALOG_INVALID", "Compatibility references unknown runtime");
      }
      compatibility.add(List.of(text(rule, "stack_name", "CATALOG_INVALID"),
          text(rule, "stack_version", "CATALOG_INVALID"), text(rule, "service", "CATALOG_INVALID"),
          text(rule, "service_version", "CATALOG_INVALID"), runtimeId,
          text(rule, "os_family", "CATALOG_INVALID"), architecture(text(rule, "architecture", "CATALOG_INVALID"))));
    }
  }

  public JsonObject validatePolicy(String json) {
    if (json == null || json.isBlank()) {
      return null;
    }
    JsonObject policy = document(json, "POLICY_INVALID");
    JsonObject clusterDefault = object(policy.get("cluster_default"), "POLICY_INVALID");
    requireRuntime(text(clusterDefault, "runtime_id", "POLICY_INVALID"));
    JsonObject services = object(policy.get("services"), "POLICY_INVALID");
    for (Map.Entry<String, JsonElement> entry : services.entrySet()) {
      if (entry.getKey().isBlank()) {
        fail("POLICY_INVALID", "Empty service identity");
      }
      JsonObject selection = object(entry.getValue(), "POLICY_INVALID");
      String mode = text(selection, "mode", "POLICY_INVALID");
      if ("runtime".equals(mode)) {
        requireRuntime(text(selection, "runtime_id", "POLICY_INVALID"));
      } else if (!"cluster_default".equals(mode)) {
        fail("POLICY_INVALID", "Unknown runtime selection mode");
      }
    }
    return policy;
  }

  public JsonObject resolve(String policyJson, String stackName, String stackVersion,
      String service, String serviceVersion, String osFamily, String hostArchitecture,
      String component, String overrideJson) {
    JsonObject policy = validatePolicy(policyJson);
    if (policy == null) {
      return null;
    }
    if (osFamily == null || osFamily.isBlank()) {
      fail("PLATFORM_UNSUPPORTED", "Target operating system family is missing");
    }
    String arch = architecture(hostArchitecture);
    String runtimeId = selectedRuntime(policy, service);
    if (overrideJson != null && !overrideJson.isBlank()) {
      JsonObject overrides;
      try {
        overrides = object(JsonParser.parseString(overrideJson), "OVERRIDE_CONFLICT");
      } catch (RuntimeException exception) {
        throw new InvalidRuntime("OVERRIDE_CONFLICT", "Invalid existing Java override mapping");
      }
      for (String name : overrides.keySet()) {
        if (name.equalsIgnoreCase(service) || name.equalsIgnoreCase(component)) {
          fail("OVERRIDE_CONFLICT", "Resolve manual Java override before managed selection");
        }
      }
    }
    if (!compatibility.contains(List.of(stackName, stackVersion, service, serviceVersion,
        runtimeId, osFamily, arch))) {
      fail("PLATFORM_UNSUPPORTED", "No compatible service/runtime/platform declaration");
    }
    return resolveClusterDefault(runtimeId, osFamily, arch);
  }

  /** Resolves preparation of the cluster default without starting any service. */
  public JsonObject resolveClusterDefault(String runtimeId, String osFamily, String hostArchitecture) {
    requireRuntime(runtimeId);
    if (osFamily == null || osFamily.isBlank()) {
      fail("PLATFORM_UNSUPPORTED", "Target operating system family is missing");
    }
    String arch = architecture(hostArchitecture);
    JsonObject artifact = artifacts.get(List.of(runtimeId, osFamily, arch));
    if (artifact == null) {
      fail("ARTIFACT_MISSING", "No approved artifact for target host");
    }
    JsonObject result = new JsonObject();
    result.addProperty("schema_version", 1);
    result.addProperty("catalog_revision", getRevision());
    result.addProperty("runtime_id", runtimeId);
    result.addProperty("os_family", osFamily);
    result.addProperty("architecture", arch);
    result.add("runtime", runtimes.get(runtimeId).deepCopy());
    result.add("artifact", artifact.deepCopy());
    return result;
  }

  /** A service/runtime selection must be compatible even before hosts are assigned. */
  public void validateServiceSelection(String policyJson, String stackName, String stackVersion,
      String service, String serviceVersion) {
    JsonObject policy = validatePolicy(policyJson);
    if (policy == null) {
      return;
    }
    String runtimeId = selectedRuntime(policy, service);
    if (compatibility.stream().noneMatch(rule -> rule.get(0).equals(stackName)
        && rule.get(1).equals(stackVersion) && rule.get(2).equals(service)
        && rule.get(3).equals(serviceVersion) && rule.get(4).equals(runtimeId))) {
      fail("PLATFORM_UNSUPPORTED", "No compatible service/runtime declaration");
    }
  }

  private String selectedRuntime(JsonObject policy, String service) {
    JsonObject selection = policy.getAsJsonObject("services").has(service)
        ? policy.getAsJsonObject("services").getAsJsonObject(service) : null;
    return selection != null && "runtime".equals(text(selection, "mode", "POLICY_INVALID"))
        ? text(selection, "runtime_id", "POLICY_INVALID")
        : text(policy.getAsJsonObject("cluster_default"), "runtime_id", "POLICY_INVALID");
  }

  public String getRevision() {
    return catalog.get("catalog_revision").getAsString();
  }

  public boolean supportsService(String stackName, String stackVersion, String service, String version) {
    return compatibility.stream().anyMatch(rule -> rule.get(0).equals(stackName)
        && rule.get(1).equals(stackVersion) && rule.get(2).equals(service) && rule.get(3).equals(version));
  }

  public JsonObject getCatalog() {
    return catalog.deepCopy();
  }

  private void requireRuntime(String id) {
    if (!runtimes.containsKey(id)) {
      fail("POLICY_INVALID", "Unknown selected Java runtime");
    }
  }

  public static String architecture(String value) {
    if ("x86_64".equals(value) || "amd64".equals(value)) {
      return "x86_64";
    }
    if ("aarch64".equals(value) || "arm64".equals(value)) {
      return "aarch64";
    }
    throw new InvalidRuntime("PLATFORM_UNSUPPORTED", "Unknown Java architecture");
  }

  private static JsonObject document(String json, String code) {
    try {
      JsonObject value = object(JsonParser.parseString(json), code);
      if (positiveInteger(value.get("schema_version"), code) != 1) {
        fail(code, "Unsupported schema version");
      }
      return value;
    } catch (InvalidRuntime exception) {
      throw exception;
    } catch (RuntimeException exception) {
      throw new InvalidRuntime(code, "Invalid JSON object");
    }
  }

  private static int positiveInteger(JsonElement value, String code) {
    if (value == null || !value.isJsonPrimitive() || !value.getAsJsonPrimitive().isNumber()
        || !value.getAsString().matches("[1-9][0-9]*")) {
      fail(code, "Expected positive integer");
    }
    try {
      return Integer.parseInt(value.getAsString());
    } catch (NumberFormatException exception) {
      throw new InvalidRuntime(code, "Integer is out of range");
    }
  }

  private static JsonObject object(JsonElement value, String code) {
    if (value == null || !value.isJsonObject()) {
      fail(code, "Expected JSON object");
    }
    return value.getAsJsonObject();
  }

  private static String text(JsonObject value, String field, String code) {
    JsonElement item = value.get(field);
    if (item == null || !item.isJsonPrimitive() || !item.getAsJsonPrimitive().isString()
        || item.getAsString().isBlank() || !item.getAsString().equals(item.getAsString().trim())) {
      fail(code, "Expected nonempty string for " + field);
    }
    return item.getAsString();
  }

  private static JsonArray array(JsonObject value, String field) {
    if (!value.has(field) || !value.get(field).isJsonArray()) {
      fail("CATALOG_INVALID", "Expected catalog collection " + field);
    }
    return value.getAsJsonArray(field);
  }

  private static List<String> stringList(JsonObject value, String field) {
    List<String> result = new ArrayList<>();
    for (JsonElement item : array(value, field)) {
      if (!item.isJsonPrimitive() || !item.getAsJsonPrimitive().isString() || item.getAsString().isBlank()) {
        fail("CATALOG_INVALID", "Expected runtime string list");
      }
      result.add(item.getAsString());
    }
    if (result.isEmpty()) {
      fail("CATALOG_INVALID", "Runtime list must not be empty");
    }
    return result;
  }

  private static void archivePath(String path) {
    if (path.startsWith("/") || path.contains("\\") || path.contains(":")) {
      fail("CATALOG_INVALID", "Unsafe archive path");
    }
    for (String part : path.split("/", -1)) {
      if (part.isEmpty() || ".".equals(part) || "..".equals(part)) {
        fail("CATALOG_INVALID", "Unsafe archive path component");
      }
    }
  }

  private static void fail(String code, String message) {
    throw new InvalidRuntime(code, message);
  }
}
