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

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertThrows;

import org.junit.Before;
import org.junit.Test;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;

public class ManagedJavaRuntimeCatalogTest {
  @Test
  public void administratorExampleDoesNotDeclareUntestedServiceCompatibility() throws Exception {
    var path = java.nio.file.Path.of(System.getProperty("ambari.source.root", ".."),
        "docs/community/service-jdk-catalog.example.json");
    var example = new ManagedJavaRuntimeCatalog(java.nio.file.Files.readString(path));
    JsonObject prepared = example.resolveClusterDefault("java17-zulu-example", "redhat7", "amd64");
    assertEquals(17, prepared.getAsJsonObject("runtime").get("feature_version").getAsInt());
    assertEquals("2837aee74267e02106ee6006809bb0de23ccfa43bf5005621517194b79975695",
        prepared.getAsJsonObject("artifact").get("sha256").getAsString());
    String selection = "{\"schema_version\":1,\"cluster_default\":{\"runtime_id\":\"java17-zulu-example\"},\"services\":{}}";
    ManagedJavaRuntimeCatalog.InvalidRuntime error = assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class,
        () -> example.resolve(selection, "BIGTOP", "3.3.0", "HDFS", "3.3.6-1", "redhat7", "x86_64", "NAMENODE", "{}"));
    assertEquals("PLATFORM_UNSUPPORTED", error.getCode());
  }

  private JsonObject source;
  private String policy;

  @Before
  public void setup() {
    source = JsonParser.parseString("""
        {"schema_version":1,"catalog_revision":"fixture-1",
         "runtimes":[],"artifacts":[],"compatibility":[]}
        """).getAsJsonObject();
    for (int major : new int[] {8, 11}) {
      String id = "java" + major;
      JsonObject runtime = new JsonObject();
      runtime.addProperty("runtime_id", id);
      runtime.addProperty("feature_version", major);
      runtime.add("vendors", JsonParser.parseString("[\"fixture\"]"));
      runtime.add("releases", JsonParser.parseString("[\"" + major + ".fixture\"]"));
      source.getAsJsonArray("runtimes").add(runtime);
      for (String architecture : new String[] {"x86_64", "aarch64"}) {
        JsonObject artifact = new JsonObject();
        artifact.addProperty("artifact_id", id + "-" + architecture);
        artifact.addProperty("runtime_id", id);
        artifact.addProperty("os_family", "redhat7");
        artifact.addProperty("architecture", architecture);
        artifact.addProperty("release", major + ".fixture");
        artifact.addProperty("vendor", "fixture");
        artifact.addProperty("archive_name", "jdk.tar.gz");
        artifact.addProperty("archive_root", "jdk");
        artifact.addProperty("sha256", "a".repeat(64));
        artifact.addProperty("download_url", "http://repo.example.invalid/jdk.tar.gz");
        source.getAsJsonArray("artifacts").add(artifact);
        for (String service : new String[] {"HDFS", "ZOOKEEPER"}) {
          JsonObject rule = new JsonObject();
          rule.addProperty("stack_name", "BIGTOP");
          rule.addProperty("stack_version", "3.3.0");
          rule.addProperty("service", service);
          rule.addProperty("service_version", "fixture-service");
          rule.addProperty("runtime_id", id);
          rule.addProperty("os_family", "redhat7");
          rule.addProperty("architecture", architecture);
          source.getAsJsonArray("compatibility").add(rule);
        }
      }
    }
    policy = """
        {"schema_version":1,"cluster_default":{"runtime_id":"java11"},
         "services":{"ZOOKEEPER":{"mode":"runtime","runtime_id":"java8"}}}
        """;
  }

  private JsonObject resolve(String service, String arch, String overrides) {
    return new ManagedJavaRuntimeCatalog(source.toString()).resolve(policy, "BIGTOP", "3.3.0",
        service, "fixture-service", "redhat7", arch, service + "_COMPONENT", overrides);
  }

  private void error(String code, Runnable action) {
    assertEquals(code, assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class, action::run).getCode());
  }

  @Test
  public void defaultAndServiceSelectionAreIndependent() {
    assertEquals("java11", resolve("HDFS", "amd64", "{}").get("runtime_id").getAsString());
    assertEquals("java8", resolve("ZOOKEEPER", "arm64", "{}").get("runtime_id").getAsString());
    assertEquals("java8-aarch64", resolve("ZOOKEEPER", "arm64", "{}").getAsJsonObject("artifact").get("artifact_id").getAsString());
  }

  @Test
  public void absentPolicyKeepsLegacyBehavior() {
    ManagedJavaRuntimeCatalog catalog = new ManagedJavaRuntimeCatalog(source.toString());
    assertNull(catalog.validatePolicy(null));
    assertNull(catalog.resolve("", "BIGTOP", "3.3.0", "HDFS", "fixture-service", "redhat7", "x86_64", "NAMENODE", "{}"));
  }

  @Test
  public void exactCompatibilityAndArtifactAreRequired() {
    error("PLATFORM_UNSUPPORTED", () -> resolve("OTHER", "x86_64", "{}"));
    error("PLATFORM_UNSUPPORTED", () -> resolve("HDFS", "unknown", "{}"));
    source.add("artifacts", new JsonArray());
    error("ARTIFACT_MISSING", () -> resolve("HDFS", "x86_64", "{}"));
  }

  @Test
  public void manualOverridesCannotBeSilentlyReplaced() {
    error("OVERRIDE_CONFLICT", () -> resolve("HDFS", "x86_64", "{\"hdfs\":{\"home\":\"/existing\"}}"));
    error("OVERRIDE_CONFLICT", () -> resolve("HDFS", "x86_64", "{\"HDFS_COMPONENT\":{}}"));
    assertEquals("java11", resolve("HDFS", "x86_64", "{\"HIVE\":{}}").get("runtime_id").getAsString());
  }

  @Test
  public void unknownPolicyAndBooleanVersionsAreRejected() {
    policy = policy.replace("java11", "unknown");
    error("POLICY_INVALID", () -> resolve("HDFS", "x86_64", "{}"));
    source.getAsJsonArray("runtimes").get(0).getAsJsonObject().addProperty("feature_version", true);
    error("CATALOG_INVALID", () -> new ManagedJavaRuntimeCatalog(source.toString()));
  }

  @Test
  public void unsafeArchivesAndUrlsAreRejected() {
    JsonObject artifact = source.getAsJsonArray("artifacts").get(0).getAsJsonObject();
    artifact.addProperty("archive_root", "../outside");
    error("CATALOG_INVALID", () -> new ManagedJavaRuntimeCatalog(source.toString()));
    artifact.addProperty("archive_root", "jdk");
    artifact.addProperty("download_url", "https://user:secret@repo.example/jdk");
    error("CATALOG_INVALID", () -> new ManagedJavaRuntimeCatalog(source.toString()));
  }

  @Test
  public void ambiguousTargetsAreRejected() {
    JsonObject duplicate = source.getAsJsonArray("artifacts").get(0).getAsJsonObject().deepCopy();
    duplicate.addProperty("artifact_id", "another-identity");
    source.getAsJsonArray("artifacts").add(duplicate);
    error("CATALOG_INVALID", () -> new ManagedJavaRuntimeCatalog(source.toString()));
  }

  @Test
  public void returnedCatalogAndResolutionCannotMutateState() {
    ManagedJavaRuntimeCatalog catalog = new ManagedJavaRuntimeCatalog(source.toString());
    catalog.getCatalog().getAsJsonArray("runtimes").get(0).getAsJsonObject().addProperty("feature_version", 999);
    assertEquals(8, catalog.getCatalog().getAsJsonArray("runtimes").get(0).getAsJsonObject().get("feature_version").getAsInt());
    JsonObject result = catalog.resolve(policy, "BIGTOP", "3.3.0", "HDFS", "fixture-service", "redhat7", "x86_64", "NAMENODE", "{}");
    result.getAsJsonObject("artifact").addProperty("artifact_id", "changed");
    assertEquals("java11-x86_64", resolve("HDFS", "x86_64", "{}").getAsJsonObject("artifact").get("artifact_id").getAsString());
  }

  @Test
  public void serviceSelectionWithoutHostsStillRequiresSelectedRuntimeCompatibility() {
    ManagedJavaRuntimeCatalog original = new ManagedJavaRuntimeCatalog(source.toString());
    original.validateServiceSelection(policy, "BIGTOP", "3.3.0", "HDFS", "fixture-service");
    JsonArray remaining = new JsonArray();
    for (var value : source.getAsJsonArray("compatibility")) {
      JsonObject rule = value.getAsJsonObject();
      if (!"HDFS".equals(rule.get("service").getAsString()) || !"java11".equals(rule.get("runtime_id").getAsString())) {
        remaining.add(rule);
      }
    }
    source.add("compatibility", remaining);
    ManagedJavaRuntimeCatalog changed = new ManagedJavaRuntimeCatalog(source.toString());
    error("PLATFORM_UNSUPPORTED", () -> changed.validateServiceSelection(policy, "BIGTOP", "3.3.0", "HDFS", "fixture-service"));
  }
}
