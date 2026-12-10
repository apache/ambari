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
package org.apache.ambari.server.api.services;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.mockStatic;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

import java.util.HashMap;
import java.util.List;
import java.util.Map;

import jakarta.ws.rs.core.Response;

import org.apache.ambari.server.agent.ManagedJavaRuntimeCatalog;
import org.apache.ambari.server.agent.ManagedJavaRuntimeService;
import org.apache.ambari.server.security.authorization.AuthorizationHelper;
import org.apache.ambari.server.security.authorization.ResourceType;
import org.apache.ambari.server.security.authorization.RoleAuthorization;
import org.apache.ambari.server.state.Cluster;
import org.apache.ambari.server.state.Clusters;
import org.apache.ambari.server.state.ComponentInfo;
import org.apache.ambari.server.state.Config;
import org.apache.ambari.server.state.Host;
import org.apache.ambari.server.state.Service;
import org.apache.ambari.server.state.ServiceInfo;
import org.apache.ambari.server.state.StackId;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import org.mockito.MockedStatic;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;

public class JavaRuntimeServiceTest {
  private final ManagedJavaRuntimeService runtime = mock(ManagedJavaRuntimeService.class);
  private final Clusters clusters = mock(Clusters.class);
  private final Cluster cluster = mock(Cluster.class);
  private final AmbariMetaInfo metadata = mock(AmbariMetaInfo.class);
  private final ServiceInfo info = mock(ServiceInfo.class);
  private final Host x64 = mock(Host.class);
  private final Host arm = mock(Host.class);
  private final Config config = mock(Config.class);
  private final Map<String, String> properties = new HashMap<>();
  private MockedStatic<AuthorizationHelper> authorization;
  private JavaRuntimeService endpoint;
  private JsonObject catalog;

  @Before
  public void setup() throws Exception {
    authorization = mockStatic(AuthorizationHelper.class);
    authorization.when(() -> AuthorizationHelper.isAuthorized(ResourceType.CLUSTER, 42L,
        RoleAuthorization.CLUSTER_VIEW_CONFIGS)).thenReturn(true);
    authorization.when(() -> AuthorizationHelper.isAuthorized(ResourceType.AMBARI, null,
        RoleAuthorization.AMBARI_ADD_DELETE_CLUSTERS)).thenReturn(true);
    when(clusters.getCluster("cluster")).thenReturn(cluster);
    when(cluster.getResourceId()).thenReturn(42L);
    when(cluster.getDesiredStackVersion()).thenReturn(new StackId("BIGTOP", "3.3.0"));
    when(cluster.getServices()).thenReturn(Map.of());
    when(cluster.getHost("x64")).thenReturn(x64);
    when(cluster.getHost("arm")).thenReturn(arm);
    when(clusters.getHost("x64")).thenReturn(x64);
    when(clusters.getHost("arm")).thenReturn(arm);
    when(x64.getHostName()).thenReturn("x64");
    when(x64.getOsFamily()).thenReturn("redhat7");
    when(x64.getOsArch()).thenReturn("amd64");
    when(arm.getHostName()).thenReturn("arm");
    when(arm.getOsFamily()).thenReturn("redhat7");
    when(arm.getOsArch()).thenReturn("aarch64");
    org.apache.ambari.server.agent.AgentEnv environment = new org.apache.ambari.server.agent.AgentEnv();
    environment.setResourceProtocols(new String[]{ManagedJavaRuntimeService.AGENT_PROTOCOL});
    when(x64.getLastAgentEnv()).thenReturn(environment);
    when(arm.getLastAgentEnv()).thenReturn(environment);
    when(config.getTag()).thenReturn("policy-7");
    when(config.getProperties()).thenReturn(properties);
    when(cluster.getDesiredConfigByType("cluster-env")).thenReturn(config);
    ComponentInfo component = mock(ComponentInfo.class);
    when(component.getName()).thenReturn("NAMENODE");
    when(info.getComponents()).thenReturn(List.of(component));
    when(info.getVersion()).thenReturn("3.3.4-1");
    when(metadata.getService("BIGTOP", "3.3.0", "HDFS")).thenReturn(info);
    catalog = JsonParser.parseString("""
        {"schema_version":1,"catalog_revision":"fixture-1","runtimes":[],"artifacts":[],"compatibility":[]}
        """).getAsJsonObject();
    for (int feature : new int[] {8, 11}) {
      String id = "java" + feature;
      JsonObject entry = JsonParser.parseString("""
          {"runtime_id":"%s","feature_version":%d,"vendors":["fixture"],"releases":["fixture-release"]}
          """.formatted(id, feature)).getAsJsonObject();
      catalog.getAsJsonArray("runtimes").add(entry);
      catalog.getAsJsonArray("artifacts").add(JsonParser.parseString("""
          {"artifact_id":"%s-x64","runtime_id":"%s","os_family":"redhat7","architecture":"x86_64",
           "vendor":"fixture","release":"fixture-release","archive_root":"jdk","archive_name":"jdk.tar.gz",
           "download_url":"https://private.example.invalid/internal-jdk.tar.gz","sha256":"%s"}
          """.formatted(id, id, "a".repeat(64))));
    }
    catalog.getAsJsonArray("compatibility").add(JsonParser.parseString("""
        {"stack_name":"BIGTOP","stack_version":"3.3.0","service":"HDFS","service_version":"3.3.4-1",
         "runtime_id":"java11","os_family":"redhat7","architecture":"x86_64"}
        """));
    refreshCatalog();
    endpoint = new JavaRuntimeService(runtime, clusters, metadata);
  }

  @After
  public void cleanup() {
    authorization.close();
  }

  private void refreshCatalog() {
    when(runtime.loadCatalog()).thenReturn(new ManagedJavaRuntimeCatalog(catalog.toString()));
  }

  private JsonObject body(Response response) {
    assertEquals(200, response.getStatus());
    return JsonParser.parseString((String) response.getEntity()).getAsJsonObject();
  }

  private JsonArray options(String service, List<String> hosts) {
    return body(endpoint.options("cluster", null, null, service, hosts)).getAsJsonArray("items");
  }
  @Test public void defaultReadinessIsAnAuthorizedWholeClusterObservation() {
    authorization.when(() -> AuthorizationHelper.isAuthorized(ResourceType.CLUSTER, 42L,
        RoleAuthorization.HOST_ADD_DELETE_HOSTS)).thenReturn(true);
    properties.put("java_runtime_policy", "{\"schema_version\":1,\"cluster_default\":{\"runtime_id\":\"java11\"},\"services\":{}}");
    when(runtime.defaultPreparationReady(org.mockito.ArgumentMatchers.eq(cluster),
        org.mockito.ArgumentMatchers.eq(properties), org.mockito.ArgumentMatchers.any())).thenReturn(true, false);
    assertTrue(body(endpoint.options("cluster", null, null, null, List.of("x64")))
        .get("default_preparation_ready").getAsBoolean());
    assertFalse(body(endpoint.options("cluster", null, null, null, List.of("x64")))
        .get("default_preparation_ready").getAsBoolean());
    assertFalse(body(endpoint.options("cluster", null, null, "HDFS", List.of("x64"))).has("default_preparation_ready"));
    assertFalse(body(endpoint.options("cluster", null, null, null, List.of("x64"), true)).has("default_preparation_ready"));
    properties.clear();
    assertFalse(body(endpoint.options("cluster", null, null, null, List.of("x64"))).has("default_preparation_ready"));
  }
  @Test public void oldAgentMakesRuntimeChoicesIneligibleWithHostSpecificReason() {
    when(x64.getLastAgentEnv()).thenReturn(null);
    for (var entry : options(null, List.of("x64"))) {
      JsonObject item = entry.getAsJsonObject();
      assertFalse(item.get("eligible").getAsBoolean());
      assertTrue(item.getAsJsonArray("issues").asList().stream().anyMatch(issue ->
          "AGENT_UPGRADE_REQUIRED".equals(issue.getAsJsonObject().get("error_code").getAsString())
          && "x64".equals(issue.getAsJsonObject().get("hostname").getAsString())));
    }
  }

  @Test
  public void exactServiceVersionAndPlatformDetermineSelectableOptions() {
    JsonArray items = options("HDFS", List.of("x64"));
    assertFalse(items.get(0).getAsJsonObject().get("eligible").getAsBoolean());
    assertTrue(items.get(1).getAsJsonObject().get("eligible").getAsBoolean());
    when(info.getVersion()).thenReturn("3.3.6-1");
    assertFalse(options("HDFS", List.of("x64")).get(1).getAsJsonObject().get("eligible").getAsBoolean());
  }

  @Test
  public void everySelectedHostMustHaveCompatibleArtifact() {
    JsonObject item = options("HDFS", List.of("x64", "arm")).get(1).getAsJsonObject();
    assertFalse(item.get("eligible").getAsBoolean());
    JsonObject issue = item.getAsJsonArray("issues").get(0).getAsJsonObject();
    assertEquals("arm", issue.get("hostname").getAsString());
    assertEquals("PLATFORM_UNSUPPORTED", issue.get("error_code").getAsString());
    JsonObject defaultItem = options(null, List.of("x64", "arm")).get(1).getAsJsonObject();
    assertEquals("ARTIFACT_MISSING", defaultItem.getAsJsonArray("issues").get(0).getAsJsonObject().get("error_code").getAsString());
  }

  @Test
  public void noHostsAndUnknownArchitectureDoNotProduceSelectableOptions() {
    JsonObject empty = options("HDFS", List.of()).get(1).getAsJsonObject();
    assertFalse(empty.get("eligible").getAsBoolean());
    assertEquals("TARGETS_REQUIRED", empty.getAsJsonArray("issues").get(0).getAsJsonObject().get("error_code").getAsString());
    when(x64.getOsArch()).thenReturn("unknown");
    assertFalse(options(null, List.of("x64")).get(1).getAsJsonObject().get("eligible").getAsBoolean());
  }

  @Test
  public void defaultAndSavedSelectionAreReturnedWithCurrentBaseTag() {
    properties.put("java_runtime_policy", """
        {"schema_version":1,"cluster_default":{"runtime_id":"java11"},
         "services":{"HDFS":{"mode":"runtime","runtime_id":"java11"}}}
        """);
    JsonObject result = body(endpoint.options("cluster", null, null, "HDFS", List.of("x64", "x64")));
    assertEquals("policy-7", result.get("base_config_tag").getAsString());
    assertEquals("runtime", result.getAsJsonObject("current_selection").get("mode").getAsString());
    assertEquals("java11", result.getAsJsonObject("cluster_default").get("runtime_id").getAsString());
    assertEquals(1, result.getAsJsonArray("target_hosts").size());
  }

  @Test
  public void manualComponentOverrideIsVisibleAndBlocksSelectionWithoutLeakingOtherEntries() {
    properties.put("java_home_overrides", """
        {"namenode":{"home":"/existing-java","version":8,"secret":"must-not-return"},
         "HIVE":{"home":"/other-private-home"}}
        """);
    JsonObject result = body(endpoint.options("cluster", null, null, "HDFS", List.of("x64")));
    assertEquals("/existing-java", result.getAsJsonArray("manual_overrides").get(0).getAsJsonObject().get("home").getAsString());
    assertEquals("OVERRIDE_CONFLICT", result.getAsJsonArray("items").get(1).getAsJsonObject()
        .getAsJsonArray("issues").get(0).getAsJsonObject().get("error_code").getAsString());
    assertFalse(result.toString().contains("must-not-return"));
    assertFalse(result.toString().contains("/other-private-home"));
  }

  @Test
  public void archiveUrlsAndChecksumsNeverAppearInReadModel() {
    String result = body(endpoint.options("cluster", null, null, "HDFS", List.of("x64"))).toString();
    assertFalse(result.contains("private.example.invalid"));
    assertFalse(result.contains("download_url"));
    assertFalse(result.contains("sha256"));
  }

  @Test
  public void newClusterPreparationUsesGlobalPermissionAndRegisteredHosts() {
    JsonObject result = body(endpoint.options(null, "BIGTOP", "3.3.0", null, List.of("x64")));
    assertEquals("", result.get("base_config_tag").getAsString());
    assertEquals("legacy", result.getAsJsonObject("current_selection").get("mode").getAsString());
    assertTrue(result.getAsJsonArray("items").get(0).getAsJsonObject().get("eligible").getAsBoolean());
  }

  @Test
  public void permissionIsCheckedBeforeCatalogAndHostQueries() {
    authorization.when(() -> AuthorizationHelper.isAuthorized(ResourceType.CLUSTER, 42L,
        RoleAuthorization.CLUSTER_VIEW_CONFIGS)).thenReturn(false);
    assertEquals(403, endpoint.options("cluster", null, null, "HDFS", List.of("x64")).getStatus());
    verifyNoInteractions(runtime, x64, metadata);
    authorization.when(() -> AuthorizationHelper.isAuthorized(ResourceType.AMBARI, null,
        RoleAuthorization.AMBARI_ADD_DELETE_CLUSTERS)).thenReturn(false);
    assertEquals(403, endpoint.options(null, "BIGTOP", "3.3.0", "HDFS", List.of("x64")).getStatus());
  }

  @Test
  public void targetAndStackForgeryAreRejected() {
    assertEquals(404, endpoint.options("cluster", null, null, "HDFS", List.of("foreign-host")).getStatus());
    assertEquals(400, endpoint.options("cluster", "OTHER", "3.3.0", "HDFS", List.of("x64")).getStatus());
    assertEquals(400, endpoint.options(null, null, null, "HDFS", List.of("x64")).getStatus());
  }
  @Test public void newHostOptionsRequireExplicitModeAndAdditionPermission() throws Exception {
    Host registered = mock(Host.class); when(registered.getHostName()).thenReturn("new-node");
    when(registered.getOsFamily()).thenReturn("redhat7"); when(registered.getOsArch()).thenReturn("x86_64");
    when(clusters.getHost("new-node")).thenReturn(registered);
    properties.put("java_runtime_policy", "{\"schema_version\":1,\"cluster_default\":{\"runtime_id\":\"java11\"},\"services\":{}}");
    assertEquals(404, endpoint.options("cluster", null, null, null, List.of("new-node")).getStatus());
    assertEquals(403, endpoint.options("cluster", null, null, null, List.of("new-node"), true).getStatus());
    authorization.when(() -> AuthorizationHelper.isAuthorized(ResourceType.CLUSTER, 42L,
        RoleAuthorization.HOST_ADD_DELETE_HOSTS)).thenReturn(true);
    JsonObject result = body(endpoint.options("cluster", null, null, null, List.of("new-node"), true));
    assertTrue(result.get("new_hosts").getAsBoolean());
    assertEquals("new-node", result.getAsJsonArray("target_hosts").get(0).getAsJsonObject().get("hostname").getAsString());
    assertEquals("java11", result.getAsJsonObject("cluster_default").get("runtime_id").getAsString());
    assertEquals(400, endpoint.options("cluster", null, null, "HDFS", List.of("new-node"), true).getStatus());
    assertEquals(400, endpoint.options(null, "BIGTOP", "3.3.0", null, List.of("new-node"), true).getStatus());
  }

  @Test
  public void missingAdministratorCatalogIsExplicitFailureNotLegacySuccess() {
    when(runtime.loadCatalog()).thenThrow(new ManagedJavaRuntimeCatalog.InvalidRuntime("CATALOG_INVALID", "private path"));
    Response result = endpoint.options("cluster", null, null, "HDFS", List.of("x64"));
    assertEquals(503, result.getStatus());
    assertEquals("CATALOG_INVALID", JsonParser.parseString((String) result.getEntity()).getAsJsonObject().get("error_code").getAsString());
    assertFalse(result.getEntity().toString().contains("private path"));
  }

  @Test
  public void installedServiceVersionTakesPrecedenceOverStackDefaults() throws Exception {
    Service installed = mock(Service.class);
    ServiceInfo installedInfo = mock(ServiceInfo.class);
    when(installed.getDesiredStackId()).thenReturn(new StackId("BIGTOP", "3.3.0"));
    when(installedInfo.getVersion()).thenReturn("different-installed-version");
    List<ComponentInfo> components = info.getComponents();
    when(installedInfo.getComponents()).thenReturn(components);
    when(cluster.getServices()).thenReturn(Map.of("HDFS", installed));
    when(metadata.getService(installed)).thenReturn(installedInfo);
    JsonObject result = body(endpoint.options("cluster", null, null, "HDFS", List.of("x64")));
    assertEquals("different-installed-version", result.get("service_version").getAsString());
    assertFalse(result.getAsJsonArray("items").get(1).getAsJsonObject().get("eligible").getAsBoolean());
  }

  @Test
  public void missingHostPlatformProducesTypedDisabledOptions() {
    when(x64.getOsFamily()).thenReturn(null);
    for (String service : new String[] {null, "HDFS"}) {
      JsonObject item = options(service, List.of("x64")).get(1).getAsJsonObject();
      assertFalse(item.get("eligible").getAsBoolean());
      assertEquals("PLATFORM_UNSUPPORTED",
          item.getAsJsonArray("issues").get(0).getAsJsonObject().get("error_code").getAsString());
    }
  }

  @Test
  public void preparationEndpointsPublishAndReadExactOperation() throws Exception {
    var preparation = mock(org.apache.ambari.server.agent.ManagedJavaRuntimePreparation.class);
    var field = JavaRuntimeService.class.getDeclaredField("preparations");
    field.setAccessible(true); field.set(endpoint, preparation);
    var operation = java.util.UUID.randomUUID();
    when(preparation.create(null, operation, "java11", "draft-1", List.of("x64"))).thenReturn(123L);
    Response accepted = endpoint.prepare("""
      {"schema_version":1,"operation_id":"%s","runtime_id":"java11","policy_tag":"draft-1","hosts":["x64"]}
      """.formatted(operation));
    assertEquals(202, accepted.getStatus());
    assertEquals(123L, JsonParser.parseString((String) accepted.getEntity()).getAsJsonObject().get("request_id").getAsLong());
    JsonObject state = new JsonObject(); state.addProperty("ready", false);
    when(preparation.status(123L, operation)).thenReturn(state);
    assertFalse(body(endpoint.preparation(123L, operation.toString())).get("ready").getAsBoolean());
    assertEquals(400, endpoint.prepare("{\"schema_version\":\"1\"}").getStatus());
    assertEquals(400, endpoint.prepare("{malformed").getStatus());
    JsonObject receipt = JsonParser.parseString((String) accepted.getEntity()).getAsJsonObject();
    when(preparation.recover(operation)).thenReturn(receipt);
    assertEquals(123L, body(endpoint.recoverPreparation(operation.toString())).get("request_id").getAsLong());
    org.mockito.Mockito.doThrow(new ManagedJavaRuntimeCatalog.InvalidRuntime("OPERATION_NOT_FOUND", "fixture")).when(preparation).recover(operation);
    assertEquals(404, endpoint.recoverPreparation(operation.toString()).getStatus());
    org.mockito.Mockito.doThrow(new ManagedJavaRuntimeCatalog.InvalidRuntime("OPERATION_CONFLICT", "fixture")).when(preparation).recover(operation);
    assertEquals(409, endpoint.recoverPreparation(operation.toString()).getStatus());
    assertEquals(400, endpoint.recoverPreparation("not-an-operation").getStatus());
    when(preparation.cancel(123L, operation)).thenReturn(receipt);
    assertEquals(202, endpoint.cancelPreparation(123L, operation.toString()).getStatus());
    when(preparation.cancel(123L, operation)).thenThrow(new org.apache.ambari.server.security.authorization.AuthorizationException("denied"));
    assertEquals(403, endpoint.cancelPreparation(123L, operation.toString()).getStatus());
    assertEquals(400, endpoint.cancelPreparation(123L, "invalid").getStatus());
    when(preparation.create("cluster", operation, "java11", "policy-7", List.of("new-node"), true)).thenReturn(124L);
    Response newHosts = endpoint.prepare("""
      {"schema_version":1,"operation_id":"%s","cluster_name":"cluster","runtime_id":"java11",
       "policy_tag":"policy-7","hosts":["new-node"],"new_hosts":true}
      """.formatted(operation));
    assertEquals(202, newHosts.getStatus());
    assertEquals(124L, JsonParser.parseString((String) newHosts.getEntity()).getAsJsonObject().get("request_id").getAsLong());
    assertEquals(400, endpoint.prepare("""
      {"schema_version":1,"operation_id":"%s","runtime_id":"java11","policy_tag":"policy-7","hosts":["new-node"],"new_hosts":"true"}
      """.formatted(operation)).getStatus());
  }
}
