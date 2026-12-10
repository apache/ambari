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
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertSame;
import static org.junit.Assert.assertThrows;
import static org.mockito.Mockito.CALLS_REAL_METHODS;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

import java.lang.reflect.Field;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Properties;

import org.apache.ambari.server.RoleCommand;
import org.apache.ambari.server.api.services.AmbariMetaInfo;
import org.apache.ambari.server.configuration.Configuration;
import org.apache.ambari.server.controller.AmbariManagementControllerImpl;
import org.apache.ambari.server.state.Cluster;
import org.apache.ambari.server.state.Config;
import org.apache.ambari.server.state.ConfigFactory;
import org.apache.ambari.server.state.Host;
import org.apache.ambari.server.state.Service;
import org.apache.ambari.server.state.ServiceComponent;
import org.apache.ambari.server.state.ServiceComponentHost;
import org.apache.ambari.server.state.ServiceInfo;
import org.apache.ambari.server.state.StackId;
import org.junit.Before;
import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;

public class ManagedJavaRuntimeServiceTest {
  @Rule
  public TemporaryFolder temporary = new TemporaryFolder();

  private final Configuration configuration = mock(Configuration.class);
  private final AmbariMetaInfo metadata = mock(AmbariMetaInfo.class);
  private final Cluster cluster = mock(Cluster.class);
  private final Config config = mock(Config.class);
  private final Service service = mock(Service.class);
  private final Host host = mock(Host.class);
  private final ServiceInfo info = mock(ServiceInfo.class);
  private final Properties settings = new Properties();
  private final Map<String, String> properties = new HashMap<>();
  private ManagedJavaRuntimeService manager;
  private final ManagedJavaRuntimeDeploymentGate deploymentGate = mock(ManagedJavaRuntimeDeploymentGate.class);
  private Path catalogFile;
  private String catalog;

  @Before
  public void setup() throws Exception {
    catalog = """
        {"schema_version":1,"catalog_revision":"fixture-1",
         "runtimes":[{"runtime_id":"java11","feature_version":11,
                      "vendors":["fixture"],"releases":["11.fixture"]}],
         "artifacts":[{"artifact_id":"java11-x64","runtime_id":"java11",
           "os_family":"redhat7","architecture":"x86_64","vendor":"fixture",
           "release":"11.fixture","archive_name":"jdk.tar.gz","archive_root":"jdk",
           "sha256":"%s","download_url":"https://repo.example.invalid/jdk.tar.gz"}],
         "compatibility":[{"stack_name":"BIGTOP","stack_version":"3.3.0",
           "service":"HDFS","service_version":"3.3.4-1","runtime_id":"java11",
           "os_family":"redhat7","architecture":"x86_64"}]}
        """.formatted("a".repeat(64));
    catalogFile = temporary.newFile("catalog.json").toPath();
    Files.writeString(catalogFile, catalog);
    settings.setProperty(ManagedJavaRuntimeService.CATALOG_PATH_PROPERTY, catalogFile.toString());
    when(configuration.getProperties()).thenReturn(settings);
    manager = new ManagedJavaRuntimeService(configuration, metadata);
    Field gate = ManagedJavaRuntimeService.class.getDeclaredField("deploymentGate");
    gate.setAccessible(true);
    gate.set(manager, (com.google.inject.Provider<ManagedJavaRuntimeDeploymentGate>) () -> deploymentGate);
    properties.put("java_runtime_policy", """
        {"schema_version":1,"cluster_default":{"runtime_id":"java11"},"services":{}}
        """);
    properties.put("java_home_overrides", "{}");
    when(config.getProperties()).thenReturn(properties);
    when(config.getTag()).thenReturn("policy-7");
    when(cluster.getDesiredConfigByType("cluster-env")).thenReturn(config);
    when(cluster.getClusterId()).thenReturn(42L);
    StackId stack = new StackId("BIGTOP", "3.3.0");
    when(cluster.getDesiredStackVersion()).thenReturn(stack);
    when(cluster.getServices()).thenReturn(Map.of("HDFS", service));
    when(cluster.getService("HDFS")).thenReturn(service);
    when(cluster.getHost("host-1")).thenReturn(host);
    when(service.getName()).thenReturn("HDFS");
    when(service.getDesiredStackId()).thenReturn(stack);
    when(metadata.getService(service)).thenReturn(info);
    when(metadata.getService("BIGTOP", "3.3.0", "HDFS")).thenReturn(info);
    when(info.getVersion()).thenReturn("3.3.4-1");
    when(host.getOsFamily()).thenReturn("redhat7");
    when(host.getOsArch()).thenReturn("amd64");
    AgentEnv environment = new AgentEnv(); environment.setResourceProtocols(new String[]{ManagedJavaRuntimeService.AGENT_PROTOCOL});
    when(host.getLastAgentEnv()).thenReturn(environment);
    ServiceComponent component = mock(ServiceComponent.class);
    ServiceComponentHost sch = mock(ServiceComponentHost.class);
    when(service.getServiceComponents()).thenReturn(Map.of("NAMENODE", component));
    when(component.getName()).thenReturn("NAMENODE");
    when(component.getServiceComponentHosts()).thenReturn(Map.of("host-1", sch));
    when(sch.getHost()).thenReturn(host);
  }

  private ExecutionCommand command(RoleCommand operation) {
    ExecutionCommand command = new ExecutionCommand();
    command.setHostname("host-1");
    command.setServiceName("HDFS");
    command.setRole("NAMENODE");
    command.setTaskId(73);
    command.setRoleCommand(operation);
    command.setCommandParams(new HashMap<>(Map.of("unrelated", "preserved")));
    return command;
  }

  private void error(String code, org.junit.function.ThrowingRunnable action) {
    assertEquals(code, assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class, action).getCode());
  }

  private JsonObject payload(ExecutionCommand command) {
    return JsonParser.parseString(command.getCommandParams().get("managed_java_runtime")).getAsJsonObject();
  }

  @Test
  public void pinsHostArtifactAndPersistentTaskWithoutChangingSharedParameters() throws Exception {
    ExecutionCommand command = command(RoleCommand.START);
    Map<String, String> original = command.getCommandParams();
    Map<String, String> before = new HashMap<>(properties);
    manager.bindTask(cluster, command, 61, 2);
    JsonObject value = payload(command);
    assertEquals("42", value.get("cluster_id").getAsString());
    assertEquals("61", value.get("request_id").getAsString());
    assertEquals("73", value.get("task_id").getAsString());
    assertEquals("HDFS", value.get("service").getAsString());
    assertEquals("NAMENODE", value.get("component").getAsString());
    assertEquals("host-1", value.get("hostname").getAsString());
    assertEquals("START", value.get("operation").getAsString());
    assertEquals("policy-7", value.get("policy_tag").getAsString());
    assertEquals("fixture-1", value.get("catalog_revision").getAsString());
    assertEquals("java11-x64", value.getAsJsonObject("artifact").get("artifact_id").getAsString());
    assertEquals("x86_64", value.get("architecture").getAsString());
    assertEquals("preserved", command.getCommandParams().get("unrelated"));
    assertEquals(Map.of("unrelated", "preserved"), original);
    assertEquals(before, properties);
  }
  @Test public void oldOrDowngradedAgentCannotReceiveManagedServiceStart() throws Exception {
    when(host.getLastAgentEnv()).thenReturn(null);
    error("AGENT_UPGRADE_REQUIRED", () -> manager.bindTask(cluster, command(RoleCommand.START), 61, 2));
    AgentEnv legacy = new AgentEnv(); legacy.setResourceProtocols(new String[]{"MPACK_RESOURCES_V1"});
    when(host.getLastAgentEnv()).thenReturn(legacy);
    error("AGENT_UPGRADE_REQUIRED", () -> manager.bindTask(cluster, command(RoleCommand.START), 61, 2));
    manager.bindTask(cluster, command(RoleCommand.STOP), 61, 2);
  }
  @Test public void schedulerRechecksCapabilityBeforeRecordingAnAttempt() throws Exception {
    ExecutionCommand managed = command(RoleCommand.START);
    manager.bindTask(cluster, managed, 61, 2);
    var clusters = mock(org.apache.ambari.server.state.Clusters.class);
    when(clusters.getHost("host-1")).thenReturn(host);
    Class<?> schedulerType = Class.forName("org.apache.ambari.server.actionmanager.ActionScheduler");
    Object scheduler = mock(schedulerType, org.mockito.Mockito.CALLS_REAL_METHODS);
    var hostsField = schedulerType.getDeclaredField("clusters"); hostsField.setAccessible(true); hostsField.set(scheduler, clusters);
    var filter = schedulerType.getDeclaredMethod("filterManagedJavaAgents", List.class, Map.class); filter.setAccessible(true);
    Map<ExecutionCommand, String> rejected = new HashMap<>();
    assertEquals(List.of(managed), filter.invoke(scheduler, List.of(managed), rejected));
    when(host.getLastAgentEnv()).thenReturn(null);
    ExecutionCommand stop = command(RoleCommand.STOP);
    assertEquals(List.of(stop), filter.invoke(scheduler, List.of(managed, stop), rejected));
    assertEquals("AGENT_UPGRADE_REQUIRED", rejected.get(managed));
    assertEquals(1, rejected.size());
  }

  @Test
  public void legacyDoesNotRequireAdministratorCatalog() throws Exception {
    settings.clear();
    properties.remove("java_runtime_policy");
    ExecutionCommand command = command(RoleCommand.START);
    Map<String, String> original = command.getCommandParams();
    manager.validateConfiguration(cluster, "cluster-env", properties);
    manager.validateConfiguration(cluster, "hdfs-site", Map.of());
    manager.bindTask(cluster, command, 61, 2);
    assertSame(original, command.getCommandParams());
    verifyNoInteractions(deploymentGate);
  }

  @Test public void unpreparedDefaultPreventsManagedTaskBinding() {
    org.mockito.Mockito.doThrow(new ManagedJavaRuntimeCatalog.InvalidRuntime("DEFAULT_JAVA_NOT_READY", "not prepared"))
        .when(deploymentGate).verify(org.mockito.ArgumentMatchers.eq(cluster), org.mockito.ArgumentMatchers.eq(properties), org.mockito.ArgumentMatchers.any());
    ExecutionCommand command = command(RoleCommand.INSTALL);
    error("DEFAULT_JAVA_NOT_READY", () -> manager.bindTask(cluster, command, 61, 2));
    assertFalse(command.getCommandParams().containsKey("managed_java_runtime"));
  }

  @Test
  public void reservedParameterCannotEnableUnselectedLegacyTask() {
    properties.clear();
    ExecutionCommand command = command(RoleCommand.START);
    command.getCommandParams().put("managed_java_runtime", "{}");
    error("POLICY_INVALID", () -> manager.bindTask(cluster, command, 61, 2));
  }

  @Test
  public void stopAndUnsupportedCustomActionsHaveNoInstallationAuthorization() throws Exception {
    settings.clear();
    for (RoleCommand operation : new RoleCommand[] {RoleCommand.STOP, RoleCommand.CUSTOM_COMMAND}) {
      ExecutionCommand command = command(operation);
      command.getCommandParams().put("managed_java_runtime", "untrusted");
      command.getCommandParams().put("custom_command", "REBALANCE");
      manager.bindTask(cluster, command, 61, 2);
      assertFalse(command.getCommandParams().containsKey("managed_java_runtime"));
      assertEquals("preserved", command.getCommandParams().get("unrelated"));
    }
    verifyNoInteractions(deploymentGate);
  }

  @Test
  public void customRestartCarriesEffectiveOperation() throws Exception {
    ExecutionCommand command = command(RoleCommand.CUSTOM_COMMAND);
    command.getCommandParams().put("custom_command", "RESTART");
    manager.bindTask(cluster, command, 61, 2);
    assertEquals("RESTART", payload(command).get("operation").getAsString());
  }

  @Test
  public void missingPersistentIdentityOrHostIsRejected() {
    ExecutionCommand command = command(RoleCommand.START);
    command.setTaskId(0);
    error("RESULT_IDENTITY_MISMATCH", () -> manager.bindTask(cluster, command, 61, 2));
    command.setTaskId(73);
    error("RESULT_IDENTITY_MISMATCH", () -> manager.bindTask(cluster, command, 0, 2));
    when(cluster.getHost("host-1")).thenReturn(null);
    error("RESULT_IDENTITY_MISMATCH", () -> manager.bindTask(cluster, command, 61, 2));
  }

  @Test
  public void savedPolicyChecksHostPlatformAndPreservesPropertiesOnFailure() {
    when(host.getOsArch()).thenReturn("unknown");
    Map<String, String> before = new HashMap<>(properties);
    error("PLATFORM_UNSUPPORTED", () -> manager.validateConfiguration(cluster, "cluster-env", properties));
    assertEquals(before, properties);
  }

  @Test
  public void missingArtifactFailsBeforeBinding() throws Exception {
    JsonObject changed = JsonParser.parseString(catalog).getAsJsonObject();
    changed.getAsJsonArray("artifacts").remove(0);
    Files.writeString(catalogFile, changed.toString());
    ExecutionCommand command = command(RoleCommand.INSTALL);
    error("ARTIFACT_MISSING", () -> manager.bindTask(cluster, command, 61, 2));
    assertFalse(command.getCommandParams().containsKey("managed_java_runtime"));
  }

  @Test
  public void manualComponentOverrideIsRejectedOnSaveAndAtExecution() {
    properties.put("java_home_overrides", "{\"namenode\":{\"home\":\"/existing\"}}");
    error("OVERRIDE_CONFLICT", () -> manager.validateConfiguration(cluster, "cluster-env", properties));
    error("OVERRIDE_CONFLICT", () -> manager.bindTask(cluster, command(RoleCommand.START), 61, 2));
  }

  @Test
  public void explicitSelectionCannotSilentlyFallbackAfterCompatibilityChanges() {
    properties.put("java_runtime_policy", """
        {"schema_version":1,"cluster_default":{"runtime_id":"java11"},
         "services":{"HDFS":{"mode":"cluster_default"}}}
        """);
    when(info.getVersion()).thenReturn("different-service-version");
    error("POLICY_INVALID", () -> manager.validateConfiguration(cluster, "cluster-env", properties));
    error("PLATFORM_UNSUPPORTED", () -> manager.bindTask(cluster, command(RoleCommand.START), 61, 2));
  }

  @Test
  public void unrelatedUnsupportedServiceRemainsLegacyButCannotSupplyReservedPayload() throws Exception {
    when(info.getVersion()).thenReturn("different-service-version");
    ExecutionCommand command = command(RoleCommand.START);
    manager.bindTask(cluster, command, 61, 2);
    assertFalse(command.getCommandParams().containsKey("managed_java_runtime"));
    command.getCommandParams().put("managed_java_runtime", "{}");
    error("PLATFORM_UNSUPPORTED", () -> manager.bindTask(cluster, command, 61, 2));
  }

  @Test
  public void malformedPolicyDoesNotBecomeLegacyWhenServiceIsUnsupported() {
    properties.put("java_runtime_policy", "{}");
    when(info.getVersion()).thenReturn("different-service-version");
    error("POLICY_INVALID", () -> manager.bindTask(cluster, command(RoleCommand.START), 61, 2));
  }

  @Test
  public void savingAnIncompatibleSelectionWithoutComponentHostsIsRejected() throws Exception {
    JsonObject changed = JsonParser.parseString(catalog).getAsJsonObject();
    JsonObject another = changed.getAsJsonArray("runtimes").get(0).getAsJsonObject().deepCopy();
    another.addProperty("runtime_id", "another-java11");
    changed.getAsJsonArray("runtimes").add(another);
    Files.writeString(catalogFile, changed.toString());
    properties.put("java_runtime_policy", properties.get("java_runtime_policy").replace("java11", "another-java11"));
    when(service.getServiceComponents()).thenReturn(Map.of());
    error("PLATFORM_UNSUPPORTED", () -> manager.validateConfiguration(cluster, "cluster-env", properties));
  }

  @Test
  public void savedSelectionUsesInstalledServiceMetadataRatherThanNewStackDefaults() throws Exception {
    ServiceInfo newerDefault = mock(ServiceInfo.class);
    when(newerDefault.getVersion()).thenReturn("3.3.6-1");
    when(metadata.getService("BIGTOP", "3.3.0", "HDFS")).thenReturn(newerDefault);
    properties.put("java_runtime_policy", """
        {"schema_version":1,"cluster_default":{"runtime_id":"java11"},
         "services":{"HDFS":{"mode":"cluster_default"}}}
        """);
    manager.validateConfiguration(cluster, "cluster-env", properties);
  }

  private ExecutionCommand defaultPreparation() {
    ExecutionCommand command = command(RoleCommand.ACTIONEXECUTE);
    command.setRole(ManagedJavaRuntimeService.DEFAULT_PREPARATION_ROLE);
    command.setServiceName(null);
    command.setClusterId("-1");
    JsonObject selected = manager.loadCatalog().resolveClusterDefault("java11", "redhat7", "amd64");
    command.getCommandParams().put("managed_java_runtime", selected.toString());
    command.getCommandParams().put("java_policy_tag", "draft-policy-1");
    return command;
  }

  @Test
  public void defaultPreparationBindsRealTaskWithoutServiceOrCluster() throws Exception {
    ExecutionCommand command = defaultPreparation();
    manager.bindTask(null, command, 61, 2);
    JsonObject value = payload(command);
    assertEquals("-1", value.get("cluster_id").getAsString());
    assertEquals("61", value.get("request_id").getAsString());
    assertEquals("73", value.get("task_id").getAsString());
    assertEquals("draft-policy-1", value.get("policy_tag").getAsString());
    assertEquals("prepare_cluster_default", value.get("operation").getAsString());
    assertEquals("host-1", value.get("hostname").getAsString());
    org.junit.Assert.assertTrue(value.get("service").isJsonNull());
  }

  @Test
  public void defaultPreparationCannotUseAnUnpersistedTaskOrServiceCommand() {
    ExecutionCommand command = defaultPreparation();
    command.setTaskId(0);
    error("RESULT_IDENTITY_MISMATCH", () -> manager.bindTask(null, command, 61, 2));
    command.setTaskId(73);
    command.setRoleCommand(RoleCommand.START);
    error("RESULT_IDENTITY_MISMATCH", () -> manager.bindTask(null, command, 61, 2));
  }

  @Test
  public void catalogOrArtifactChangesInvalidateDefaultPreparationBeforePersistence() {
    ExecutionCommand command = defaultPreparation();
    JsonObject selected = payload(command);
    selected.getAsJsonObject("artifact").addProperty("download_url", "http://foreign.invalid/jdk.tar.gz");
    command.getCommandParams().put("managed_java_runtime", selected.toString());
    error("RESULT_IDENTITY_MISMATCH", () -> manager.bindTask(null, command, 61, 2));
    selected = payload(defaultPreparation());
    selected.addProperty("catalog_revision", "stale-catalog");
    command.getCommandParams().put("managed_java_runtime", selected.toString());
    error("RESULT_IDENTITY_MISMATCH", () -> manager.bindTask(null, command, 61, 2));
  }

  @Test
  public void administratorCatalogMustBeConfiguredAndValid() throws Exception {
    settings.clear();
    error("CATALOG_INVALID", manager::loadCatalog);
    settings.setProperty(ManagedJavaRuntimeService.CATALOG_PATH_PROPERTY, "relative.json");
    error("CATALOG_INVALID", manager::loadCatalog);
    settings.setProperty(ManagedJavaRuntimeService.CATALOG_PATH_PROPERTY, catalogFile.toString());
    Files.writeString(catalogFile, "not-json");
    error("CATALOG_INVALID", manager::loadCatalog);
  }

  private AmbariManagementControllerImpl controller(ConfigFactory factory) throws Exception {
    AmbariManagementControllerImpl controller = mock(AmbariManagementControllerImpl.class, CALLS_REAL_METHODS);
    for (Map.Entry<String, Object> value : Map.<String, Object>of(
        "managedJavaRuntimeService", manager, "configFactory", factory).entrySet()) {
      Field field = AmbariManagementControllerImpl.class.getDeclaredField(value.getKey());
      field.setAccessible(true);
      field.set(controller, value.getValue());
    }
    return controller;
  }

  @Test
  public void directConfigurationCreationRejectsInvalidPolicyBeforePersistence() throws Exception {
    ConfigFactory factory = mock(ConfigFactory.class);
    AmbariManagementControllerImpl controller = controller(factory);
    properties.put("java_runtime_policy", "{}");
    error("POLICY_INVALID", () -> controller.createConfig(cluster, new StackId("BIGTOP", "3.3.0"),
        "cluster-env", properties, "new-policy", Map.of(), true));
    verifyNoInteractions(factory);
    verify(cluster, org.mockito.Mockito.never()).addConfig(org.mockito.ArgumentMatchers.any());
  }

  @Test
  public void validPolicyUsesExistingConfigurationPersistence() throws Exception {
    ConfigFactory factory = mock(ConfigFactory.class);
    AmbariManagementControllerImpl controller = controller(factory);
    StackId stack = new StackId("BIGTOP", "3.3.0");
    when(factory.createNew(stack, "cluster-env", cluster, "new-policy", properties, Map.of(), true))
        .thenReturn(config);
    assertSame(config, controller.createConfig(cluster, stack, "cluster-env", properties, "new-policy", Map.of(), true));
    verify(cluster).addConfig(config);
  }
}
