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
import static org.junit.Assert.assertThrows;
import static org.junit.Assert.assertTrue;
import static org.mockito.Mockito.any;
import static org.mockito.Mockito.anyInt;
import static org.mockito.Mockito.anyLong;
import static org.mockito.Mockito.anyString;
import static org.mockito.Mockito.clearInvocations;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.doCallRealMethod;
import static org.mockito.Mockito.eq;
import static org.mockito.Mockito.isNull;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.mockStatic;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

import java.util.List;
import java.util.Map;
import java.util.OptionalLong;
import java.util.Set;
import java.util.UUID;

import org.apache.ambari.server.actionmanager.ActionManager;
import org.apache.ambari.server.actionmanager.ExecutionCommandWrapper;
import org.apache.ambari.server.actionmanager.HostRoleCommand;
import org.apache.ambari.server.actionmanager.HostRoleStatus;
import org.apache.ambari.server.actionmanager.Request;
import org.apache.ambari.server.actionmanager.RequestFactory;
import org.apache.ambari.server.actionmanager.Stage;
import org.apache.ambari.server.actionmanager.StageFactory;
import org.apache.ambari.server.security.authorization.AuthorizationException;
import org.apache.ambari.server.security.authorization.AuthorizationHelper;
import org.apache.ambari.server.security.authorization.ResourceType;
import org.apache.ambari.server.security.authorization.RoleAuthorization;
import org.apache.ambari.server.state.Cluster;
import org.apache.ambari.server.state.Clusters;
import org.apache.ambari.server.state.Config;
import org.apache.ambari.server.state.Host;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import org.mockito.MockedStatic;

import com.google.gson.JsonNull;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;

public class ManagedJavaRuntimePreparationTest {
  private final ManagedJavaRuntimeService runtime = mock(ManagedJavaRuntimeService.class);
  private final StageFactory stages = mock(StageFactory.class);
  private final ActionManager actions = mock(ActionManager.class);
  private final Clusters clusters = mock(Clusters.class);
  private final Host host = mock(Host.class);
  private final Stage stage = mock(Stage.class);
  private final ExecutionCommand command = new ExecutionCommand();
  private MockedStatic<AuthorizationHelper> auth;
  private ManagedJavaRuntimePreparation service;
  private String context;
  private String inputs;
  private final RequestFactory requests = mock(RequestFactory.class);
  private final ManagedJavaRuntimeOperationStore operations = mock(ManagedJavaRuntimeOperationStore.class);
  private final Request request = mock(Request.class);
  private final UUID operation = UUID.randomUUID();
  @Before public void setup() throws Exception {
    auth = mockStatic(AuthorizationHelper.class);
    auth.when(AuthorizationHelper::getAuthenticatedId).thenReturn(7);
    service = new ManagedJavaRuntimePreparation(runtime, stages, () -> actions, clusters, requests, operations);
    var completionField = ManagedJavaRuntimePreparation.class.getDeclaredField("completions");
    completionField.setAccessible(true);
    var completionStore = new ManagedJavaRuntimeCompletionStore(mock(org.apache.ambari.server.events.publishers.AmbariEventPublisher.class),
        () -> actions, mock(org.apache.ambari.server.orm.dao.KeyValueDAO.class));
    completionField.set(service, (com.google.inject.Provider<ManagedJavaRuntimeCompletionStore>) () -> completionStore);
    when(operations.publish(any(), anyInt(), anyString(), any())).thenAnswer(call ->
        ((ManagedJavaRuntimeOperationStore.Publisher) call.getArgument(3)).publish());
    when(requests.createNewFromStages(List.of(stage), "{}")).thenReturn(request);
    doAnswer(call -> { inputs = call.getArgument(0); return null; }).when(request).setInputs(anyString());
    when(request.getRequestId()).thenReturn(123L);
    when(request.getRequestContext()).thenAnswer(call -> context);
    when(request.getInputs()).thenAnswer(call -> inputs);
    when(clusters.getHost("n1")).thenReturn(host);
    when(host.getOsFamily()).thenReturn("redhat7"); when(host.getOsArch()).thenReturn("x86_64");
    AgentEnv environment = new AgentEnv(); environment.setResourceProtocols(new String[]{ManagedJavaRuntimeService.AGENT_PROTOCOL});
    when(host.getLastAgentEnv()).thenReturn(environment);
    ManagedJavaRuntimeCatalog catalog = mock(ManagedJavaRuntimeCatalog.class);
    when(runtime.loadCatalog()).thenReturn(catalog); when(catalog.getRevision()).thenReturn("catalog-1");
    JsonObject plan = new JsonObject(); plan.addProperty("runtime_id", "java11");
    when(catalog.resolveClusterDefault("java11", "redhat7", "x86_64")).thenReturn(plan);
    when(actions.getNextRequestId()).thenReturn(123L);
    when(stages.createNew(anyLong(), anyString(), isNull(), eq(-1L), anyString(), anyString(), anyString())).thenAnswer(call -> {
      context = call.getArgument(4); return stage;
    });
    ExecutionCommandWrapper wrapper = mock(ExecutionCommandWrapper.class);
    when(wrapper.getExecutionCommand()).thenReturn(command);
    when(stage.getExecutionCommandWrapper(anyString(), anyString())).thenReturn(wrapper);
  }
  @After public void close() { auth.close(); }
  private Cluster existingPreparationCluster() throws Exception {
    Cluster existing = mock(Cluster.class); when(clusters.getCluster("existing")).thenReturn(existing);
    when(existing.getClusterId()).thenReturn(42L); when(existing.getResourceId()).thenReturn(24L);
    Config current = mock(Config.class); when(current.getTag()).thenReturn("policy-7");
    String policy = "{\"schema_version\":1,\"cluster_default\":{\"runtime_id\":\"java11\"},\"services\":{}}";
    when(current.getProperties()).thenReturn(Map.of(ManagedJavaRuntimeCatalog.POLICY_PROPERTY, policy));
    when(existing.getDesiredConfigByType("cluster-env")).thenReturn(current);
    when(runtime.loadCatalog().validatePolicy(policy)).thenReturn(JsonParser.parseString(policy).getAsJsonObject());
    return existing;
  }
  @Test public void existingClusterPreparationUsesIndependentExecutionMetadata() throws Exception {
    Cluster existing = existingPreparationCluster(); when(existing.getHost("n1")).thenReturn(host);
    assertEquals(123L, service.create("existing", operation, "java11", "draft-policy", List.of("n1")));
    JsonObject intent = JsonParser.parseString(inputs).getAsJsonObject();
    assertEquals("existing", intent.get("cluster_name").getAsString());
    assertEquals("42", intent.get("cluster_id").getAsString());
    assertEquals("-1", intent.get("execution_cluster_id").getAsString());
    verify(stages).createNew(eq(123L), anyString(), isNull(), eq(-1L), anyString(), anyString(), anyString());
    var event = org.mockito.ArgumentCaptor.forClass(org.apache.ambari.server.state.ServiceComponentHostEvent.class);
    verify(stage).addHostRoleExecutionCommand(eq("n1"), any(), eq(org.apache.ambari.server.RoleCommand.ACTIONEXECUTE),
        event.capture(),
        isNull(), isNull(), eq(false), eq(false));
    assertEquals(org.apache.ambari.server.state.ServiceComponentHostEventType.HOST_SVCCOMP_OP_IN_PROGRESS,
        event.getValue().getType());
    assertEquals("n1", event.getValue().getHostName());
    assertEquals(ManagedJavaRuntimeService.DEFAULT_PREPARATION_ROLE, event.getValue().getServiceComponentName());
    assertTrue(event.getValue().getOpTimestamp() > 0);
  }
  @Test public void newHostsCanPrepareOnlyTheCurrentClusterDefaultBeforeMembership() throws Exception {
    existingPreparationCluster();
    assertThrows(IllegalArgumentException.class, () -> service.create("existing", operation, "java11", "policy-7", List.of("n1")));
    assertEquals(123L, service.create("existing", operation, "java11", "policy-7", List.of("n1"), true));
    assertTrue(JsonParser.parseString(inputs).getAsJsonObject().get("new_hosts").getAsBoolean());
    clearInvocations(actions);
    assertEquals("POLICY_CONFLICT", assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class,
        () -> service.create("existing", operation, "java17", "policy-7", List.of("n1"), true)).getCode());
    assertEquals("POLICY_CONFLICT", assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class,
        () -> service.create("existing", operation, "java11", "stale-policy", List.of("n1"), true)).getCode());
    verify(actions, never()).sendActions(any(Request.class), any());
  }
  @Test public void newHostModeRequiresAnExistingScopeAndHostAdditionPermission() throws Exception {
    assertThrows(IllegalArgumentException.class, () -> service.create(null, operation, "java11", "draft-policy", List.of("n1"), true));
    existingPreparationCluster();
    auth.when(() -> AuthorizationHelper.verifyAuthorization(ResourceType.CLUSTER, 24L,
        Set.of(RoleAuthorization.HOST_ADD_DELETE_HOSTS))).thenThrow(new AuthorizationException("denied"));
    assertThrows(AuthorizationException.class, () -> service.create("existing", operation, "java11", "policy-7", List.of("n1"), true));
    verify(actions, never()).sendActions(any(Request.class), any());
  }
  @Test public void recoveryUsesOriginalReceiptAndReauthorizesItsPersistedScope() throws Exception {
    service.create(null, operation, "java11", "draft-policy", List.of("n1"));
    when(operations.find(operation, 7)).thenReturn(OptionalLong.of(123L));
    when(actions.getRequests(List.of(123L))).thenReturn(List.of(request));
    when(actions.getRequestTasks(123L)).thenReturn(List.of());
    JsonObject receipt = service.recover(operation);
    assertEquals(123L, receipt.get("request_id").getAsLong());
    assertEquals(operation.toString(), receipt.get("operation_id").getAsString());
    auth.when(() -> AuthorizationHelper.verifyAuthorization(ResourceType.AMBARI, null,
        Set.of(RoleAuthorization.AMBARI_ADD_DELETE_CLUSTERS))).thenThrow(new AuthorizationException("denied"));
    assertThrows(AuthorizationException.class, () -> service.recover(operation));
  }
  @Test public void unknownRecoveryDoesNotCreateOrReplanAnOperation() {
    when(operations.find(operation, 7)).thenReturn(OptionalLong.empty());
    assertEquals("OPERATION_NOT_FOUND", assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class,
        () -> service.recover(operation)).getCode());
    verifyNoInteractions(runtime, stages, actions);
  }
  private void publishedCancellationScope() throws Exception {
    service.create(null, operation, "java11", "draft-policy", List.of("n1"));
    when(actions.getRequests(List.of(123L))).thenReturn(List.of(request));
    when(actions.getRequestTasks(123L)).thenReturn(List.of());
  }
  @Test public void cancellationSchedulesOnlyTheMatchingPreparationWithoutClaimingReadiness() throws Exception {
    publishedCancellationScope();
    JsonObject receipt = service.cancel(123L, operation);
    assertEquals(123L, receipt.get("request_id").getAsLong());
    assertEquals(operation.toString(), receipt.get("operation_id").getAsString());
    assertFalse(receipt.has("ready"));
    service.cancel(123L, operation);
    verify(actions, times(2)).cancelRequest(123L, "Default Java preparation cancelled by user");
    assertFalse(service.status(123L, operation).get("ready").getAsBoolean());
  }
  @Test public void cancellationRejectsForeignOperationsAndInsufficientWritePermission() throws Exception {
    publishedCancellationScope();
    assertThrows(IllegalArgumentException.class, () -> service.cancel(123L, UUID.randomUUID()));
    auth.when(() -> AuthorizationHelper.verifyAuthorization(ResourceType.AMBARI, null,
        Set.of(RoleAuthorization.AMBARI_ADD_DELETE_CLUSTERS))).thenThrow(new AuthorizationException("denied"));
    assertThrows(AuthorizationException.class, () -> service.cancel(123L, operation));
    verify(actions, never()).cancelRequest(anyLong(), anyString());
  }
  @Test public void cancellationChecksClusterIdentityAndConfigurationWritePermission() throws Exception {
    publishedCancellationScope();
    JsonObject intent = JsonParser.parseString(inputs).getAsJsonObject();
    intent.addProperty("cluster_name", "existing"); intent.addProperty("cluster_id", "42"); inputs = intent.toString();
    Cluster existing = mock(Cluster.class); when(existing.getClusterId()).thenReturn(42L);
    when(existing.getResourceId()).thenReturn(24L); when(clusters.getCluster("existing")).thenReturn(existing);
    auth.when(() -> AuthorizationHelper.verifyAuthorization(ResourceType.CLUSTER, 24L,
        Set.of(RoleAuthorization.CLUSTER_MODIFY_CONFIGS))).thenThrow(new AuthorizationException("denied"));
    assertThrows(AuthorizationException.class, () -> service.cancel(123L, operation));
    verify(actions, never()).cancelRequest(anyLong(), anyString());
    auth.when(() -> AuthorizationHelper.verifyAuthorization(ResourceType.CLUSTER, 24L,
        Set.of(RoleAuthorization.CLUSTER_MODIFY_CONFIGS))).thenAnswer(call -> null);
    when(existing.getClusterId()).thenReturn(43L);
    assertThrows(IllegalArgumentException.class, () -> service.cancel(123L, operation));
    verify(actions, never()).cancelRequest(anyLong(), anyString());
  }
  @Test public void realRequestConstructorRetainsPreClusterStageIdentity() {
    when(stage.getClusterId()).thenReturn(-1L);
    when(stage.getRequestId()).thenReturn(123L);
    Request actual = new Request(List.of(stage), "{}", clusters);
    assertEquals(-1L, actual.getClusterId().longValue());
    assertEquals(123L, actual.getRequestId());
    actual.setInputs("x".repeat(2000));
    assertEquals(2000, actual.constructNewPersistenceEntity().getInputs().length());
  }
  @Test public void existingClusterRequestsStillResolveTheirRegisteredCluster() throws Exception {
    when(stage.getClusterName()).thenReturn("existing-cluster");
    when(stage.getClusterId()).thenReturn(7L);
    Cluster registered = mock(Cluster.class);
    when(registered.getClusterId()).thenReturn(42L);
    when(clusters.getCluster("existing-cluster")).thenReturn(registered);
    Request actual = new Request(List.of(stage), "{}", clusters);
    assertEquals(42L, actual.getClusterId().longValue());
  }
  @Test public void publishesOnePreClusterStageThroughActionManager() throws Exception {
    assertEquals(123L, service.create(null, operation, "java11", "draft-policy", List.of("n1")));
    verify(actions).sendActions(request, null);
    verify(stage).setStageId(0);
    assertEquals("draft-policy", command.getCommandParams().get("java_policy_tag"));
    assertTrue(context.length() < 255);
    JsonObject intent = JsonParser.parseString(inputs).getAsJsonObject();
    assertEquals(operation.toString(), intent.get("operation_id").getAsString());
    assertEquals("n1", intent.getAsJsonArray("hosts").get(0).getAsString());
  }
  @Test public void validatesAllTargetsBeforePublishing() throws Exception {
    assertThrows(IllegalArgumentException.class, () -> service.create(null, operation, "java11", "draft-policy", List.of("n1", "unknown")));
    verify(actions, never()).sendActions(any(Request.class), any());
  }
  @Test public void globalPermissionIsRequiredBeforeReadingCatalog() throws Exception {
    auth.when(() -> AuthorizationHelper.verifyAuthorization(ResourceType.AMBARI, null, Set.of(RoleAuthorization.AMBARI_ADD_DELETE_CLUSTERS)))
      .thenThrow(new AuthorizationException("denied"));
    assertThrows(AuthorizationException.class, () -> service.create(null, operation, "java11", "draft-policy", List.of("n1")));
    verifyNoInteractions(runtime, stages, actions);
  }
  @Test public void oldAgentCannotPublishDefaultPreparation() throws Exception {
    when(host.getLastAgentEnv()).thenReturn(null);
    var error = assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class,
        () -> service.create(null, operation, "java11", "draft-policy", List.of("n1")));
    assertEquals("AGENT_UPGRADE_REQUIRED", error.getCode());
    verifyNoInteractions(stages, actions, operations);
  }
  @Test public void missingTasksAndForeignOperationCannotBecomeReady() throws Exception {
    service.create(null, operation, "java11", "draft-policy", List.of("n1"));
    when(actions.getRequests(List.of(123L))).thenReturn(List.of(request));
    when(actions.getRequestTasks(123L)).thenReturn(List.of());
    JsonObject status = service.status(123L, operation);
    assertFalse(status.get("ready").getAsBoolean());
    assertEquals("java11", status.get("runtime_id").getAsString());
    assertEquals("draft-policy", status.get("policy_tag").getAsString());
    assertTrue(status.get("cluster_name").isJsonNull());
    assertEquals(List.of("n1"), new com.google.gson.Gson().fromJson(status.get("target_hosts"), List.class));
    assertThrows(IllegalArgumentException.class, () -> service.status(123L, UUID.randomUUID()));
  }

  @Test public void deploymentGateConsumesActualBoundTaskObservationsAndRejectsChangedArtifacts() throws Exception {
    String source = """
      {"schema_version":1,"catalog_revision":"catalog-1",
       "runtimes":[{"runtime_id":"java11","feature_version":11,"vendors":["fixture"],"releases":["11.fixture"]}],
       "artifacts":[{"runtime_id":"java11","artifact_id":"java11-x64","os_family":"redhat7","architecture":"x86_64",
         "vendor":"fixture","release":"11.fixture","archive_name":"jdk.tar.gz","archive_root":"jdk",
         "sha256":"%s","download_url":"https://repo.example.invalid/jdk.tar.gz"}],"compatibility":[]}
      """.formatted("a".repeat(64));
    ManagedJavaRuntimeCatalog catalog = new ManagedJavaRuntimeCatalog(source);
    when(runtime.loadCatalog()).thenReturn(catalog);
    service.create(null, operation, "java11", "draft-policy", List.of("n1"));
    command.setClusterId("-1"); command.setHostname("n1"); command.setTaskId(400L);
    command.setRole(ManagedJavaRuntimeService.DEFAULT_PREPARATION_ROLE);
    command.setRoleCommand(org.apache.ambari.server.RoleCommand.ACTIONEXECUTE);
    doCallRealMethod().when(runtime).bindTask(null, command, 123L, 0L);
    runtime.bindTask(null, command, 123L, 0L);
    HostRoleCommand task = mock(HostRoleCommand.class);
    ExecutionCommandWrapper wrapper = mock(ExecutionCommandWrapper.class);
    when(wrapper.getExecutionCommand()).thenReturn(command);
    when(task.getExecutionCommandWrapper()).thenReturn(wrapper);
    when(task.getRequestId()).thenReturn(123L); when(task.getTaskId()).thenReturn(400L);
    when(task.getHostName()).thenReturn("n1"); when(task.getStatus()).thenReturn(HostRoleStatus.COMPLETED);
    JsonObject observation = JsonParser.parseString(command.getCommandParams().get(ManagedJavaRuntimeCatalog.COMMAND_PARAMETER)).getAsJsonObject();
    observation.addProperty("status", "READY"); observation.addProperty("source", "EXISTING");
    observation.add("artifact_id", JsonNull.INSTANCE); observation.addProperty("resolved_home", "/opt/java11");
    observation.add("observed_runtime", JsonParser.parseString("""
      {"schema_version":1,"probe_id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","feature_version":11,
       "release":"11.fixture","vendor":"fixture","architecture":"x86_64",
       "java_home":"/opt/java11","resolved_home":"/opt/java11"}
      """));
    JsonObject execution = observation.deepCopy(); execution.addProperty("schema_version", 1);
    execution.addProperty("preparation_finished", true); execution.addProperty("status", "FINISHED");
    JsonObject output = new JsonObject(); output.add("managed_java_runtime", observation); output.add("managed_java_execution", execution);
    when(task.getStructuredOut()).thenReturn(output.toString());
    when(actions.getRequests(List.of(123L))).thenReturn(List.of(request));
    when(actions.getRequestTasks(123L)).thenReturn(List.of(task));
    Cluster target = mock(Cluster.class); when(target.getHostNames()).thenReturn(Set.of("n1"));
    Map<String, String> properties = Map.of("java_runtime_policy",
      "{\"schema_version\":1,\"cluster_default\":{\"runtime_id\":\"java11\"},\"services\":{}}",
      ManagedJavaRuntimeDeploymentGate.PROPERTY, "[{\"request_id\":123,\"operation_id\":\"" + operation + "\"}]");
    ManagedJavaRuntimeDeploymentGate gate = new ManagedJavaRuntimeDeploymentGate(() -> service);
    gate.verify(target, properties, catalog);
    JsonObject failed = observation.deepCopy(); failed.addProperty("status", "FAILED");
    failed.addProperty("error_code", "CHECKSUM_MISMATCH"); failed.addProperty("artifact_id", "java11-x64");
    JsonObject failedOutput = new JsonObject(); failedOutput.add("managed_java_runtime", failed);
    when(task.getStatus()).thenReturn(HostRoleStatus.FAILED);
    when(task.getStructuredOut()).thenReturn(failedOutput.toString());
    JsonObject failedStatus = service.status(123L, operation);
    assertFalse(failedStatus.get("ready").getAsBoolean());
    assertEquals("CHECKSUM_MISMATCH", failedStatus.getAsJsonArray("hosts").get(0).getAsJsonObject().get("error_code").getAsString());
    assertFalse(failedStatus.getAsJsonArray("hosts").get(0).getAsJsonObject().has("result"));
    failed.addProperty("task_id", "foreign"); when(task.getStructuredOut()).thenReturn(failedOutput.toString());
    assertEquals("RESULT_IDENTITY_MISMATCH", service.status(123L, operation).getAsJsonArray("hosts").get(0)
        .getAsJsonObject().get("error_code").getAsString());
    when(task.getStatus()).thenReturn(HostRoleStatus.COMPLETED);
    observation.getAsJsonObject("observed_runtime").addProperty("feature_version", 17);
    when(task.getStructuredOut()).thenReturn(output.toString());
    assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class, () -> gate.verify(target, properties, catalog));
    observation.getAsJsonObject("observed_runtime").addProperty("feature_version", 11);
    when(task.getStructuredOut()).thenReturn(output.toString());
    ManagedJavaRuntimeCatalog changed = new ManagedJavaRuntimeCatalog(source.replace("a".repeat(64), "b".repeat(64)));
    assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class, () -> gate.verify(target, properties, changed));
    when(host.getOsArch()).thenReturn("aarch64");
    assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class, () -> gate.verify(target, properties, catalog));
  }
}
