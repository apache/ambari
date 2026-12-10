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
import static org.mockito.Mockito.CALLS_REAL_METHODS;
import static org.mockito.Mockito.any;
import static org.mockito.Mockito.anyList;
import static org.mockito.Mockito.anyString;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.inOrder;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.UnaryOperator;

import org.apache.ambari.server.Role;
import org.apache.ambari.server.actionmanager.ActionDBAccessor;
import org.apache.ambari.server.actionmanager.ActionManager;
import org.apache.ambari.server.actionmanager.ExecutionCommandWrapper;
import org.apache.ambari.server.actionmanager.HostRoleCommand;
import org.apache.ambari.server.actionmanager.HostRoleCommandFactory;
import org.apache.ambari.server.actionmanager.HostRoleStatus;
import org.apache.ambari.server.actionmanager.Stage;
import org.apache.ambari.server.events.ActionFinalReportReceivedEvent;
import org.apache.ambari.server.events.publishers.AmbariEventPublisher;
import org.apache.ambari.server.orm.dao.KeyValueDAO;
import org.apache.ambari.server.orm.entities.KeyValueEntity;
import org.junit.Before;
import org.junit.Test;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;

public class ManagedJavaRuntimeCompletionStoreTest {
  private final ActionManager actions = mock(ActionManager.class);
  private final KeyValueDAO values = mock(KeyValueDAO.class);
  private final AmbariEventPublisher publisher = mock(AmbariEventPublisher.class);
  private final ManagedJavaRuntimeCompletionStore store = new ManagedJavaRuntimeCompletionStore(publisher, () -> actions, values);
  private final Map<String, String> records = new HashMap<>();
  private final HostRoleCommand task = mock(HostRoleCommand.class);
  private final CommandReport report = new CommandReport();
  private JsonObject expected;
  private JsonObject completion;

  @Before public void setup() {
    expected = JsonParser.parseString("""
      {"cluster_id":"-1","request_id":"123","task_id":"400","service":null,
       "component":"PREPARE_CLUSTER_DEFAULT_JAVA","hostname":"n1","runtime_id":"java11",
       "catalog_revision":"catalog-1","policy_tag":"draft-1","operation":"prepare_cluster_default"}
      """).getAsJsonObject();
    completion = expected.deepCopy(); completion.addProperty("schema_version", 1);
    completion.addProperty("preparation_finished", true); completion.addProperty("status", "CANCELLED");
    report.setTaskId(400L); report.setRole(ManagedJavaRuntimeService.DEFAULT_PREPARATION_ROLE);
    report.setRoleCommand("ACTIONEXECUTE"); report.setStatus("FAILED");
    when(task.getTaskId()).thenReturn(400L); when(task.getRequestId()).thenReturn(123L);
    when(task.getHostName()).thenReturn("n1"); when(task.getRole()).thenReturn(Role.valueOf(ManagedJavaRuntimeService.DEFAULT_PREPARATION_ROLE));
    when(task.getRoleCommand()).thenReturn(org.apache.ambari.server.RoleCommand.ACTIONEXECUTE);
    when(task.getStatus()).thenReturn(HostRoleStatus.ABORTED);
    ExecutionCommand command = new ExecutionCommand();
    command.setCommandParams(Map.of(ManagedJavaRuntimeCatalog.COMMAND_PARAMETER, expected.toString()));
    ExecutionCommandWrapper wrapper = mock(ExecutionCommandWrapper.class); when(wrapper.getExecutionCommand()).thenReturn(command);
    when(task.getExecutionCommandWrapper()).thenReturn(wrapper); when(actions.getTaskById(400L)).thenReturn(task);
    when(values.updateValueWithLock(anyString(), any())).thenAnswer(call -> {
      String key = call.getArgument(0);
      UnaryOperator<String> update = call.getArgument(1);
      String result = update.apply(records.get(key)); records.put(key, result); return result;
    });
    when(values.findByKey(anyString())).thenAnswer(call -> {
      String key = call.getArgument(0); if (!records.containsKey(key)) return null;
      KeyValueEntity entity = new KeyValueEntity(); entity.setKey(key); entity.setValue(records.get(key)); return entity;
    });
  }
  private void receive(Boolean emulated, String hostname) {
    JsonObject output = new JsonObject(); output.add("managed_java_execution", completion);
    report.setStructuredOut(output.toString());
    store.onActionFinished(new ActionFinalReportReceivedEvent(null, hostname, report, emulated));
  }
  @Test public void retainsRealCompletionEvenForAnAlreadyAbortedTask() {
    receive(false, "n1");
    assertEquals(Set.of("ambari.internal.workflow:java-finished:123:400"), records.keySet());
    assertTrue(store.hasFinished(expected, "{}"));
    assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class,
        () -> ManagedJavaRuntimeResult.verify(expected, HostRoleStatus.COMPLETED, report.getStructuredOut()));
  }
  @Test public void simulatedOrAmbiguousEventsCannotConfirmCompletion() {
    receive(true, "n1"); receive(null, "n1");
    assertTrue(records.isEmpty()); verifyNoInteractions(actions);
  }
  @Test public void foreignTaskHostOrIdentityIsRejected() {
    receive(false, "n2");
    assertTrue(records.isEmpty());
    for (String field : List.of("cluster_id", "request_id", "task_id", "service", "component", "hostname",
        "runtime_id", "catalog_revision", "policy_tag", "operation")) {
      JsonObject original = completion.deepCopy(); completion.addProperty(field, "foreign");
      receive(false, "n1"); assertTrue(records.isEmpty()); completion = original;
    }
  }
  @Test public void statusOrRuntimeReadinessAloneDoesNotProveTermination() {
    assertFalse(store.hasFinished(expected, "{}"));
    assertFalse(store.hasFinished(expected, "{\"managed_java_runtime\":{\"status\":\"READY\"}}"));
    for (String field : List.of("schema_version", "preparation_finished", "status")) {
      JsonObject original = completion.deepCopy(); completion.addProperty(field, "true");
      receive(false, "n1"); assertTrue(records.isEmpty()); completion = original;
    }
  }
  @Test public void duplicateReceiptIsStableAndCannotBeRebound() {
    receive(false, "n1"); receive(false, "n1"); assertEquals(1, records.size());
    completion.addProperty("status", "FINISHED"); receive(false, "n1");
    assertEquals("CANCELLED", JsonParser.parseString(records.values().iterator().next()).getAsJsonObject()
        .getAsJsonObject("managed_java_execution").get("status").getAsString());
    JsonObject foreign = expected.deepCopy(); foreign.addProperty("policy_tag", "new-policy");
    assertFalse(store.hasFinished(foreign, "{}"));
  }
  @Test public void aNewStoreCanReadTheRetainedReceipt() {
    receive(false, "n1");
    ManagedJavaRuntimeCompletionStore another = new ManagedJavaRuntimeCompletionStore(publisher, () -> actions, values);
    assertTrue(another.hasFinished(expected, "{}"));
  }
  private void neverDispatched() {
    when(task.getStatus()).thenReturn(HostRoleStatus.ABORTED);
    when(task.getAttemptCount()).thenReturn((short) 0);
    when(task.getStartTime()).thenReturn(-1L); when(task.getOriginalStartTime()).thenReturn(-1L);
    when(task.getLastAttemptTime()).thenReturn(-1L);
  }
  @Test public void confirmsOnlyPersistentlyAbortedUnsentTasksWithoutAnAgentReport() {
    neverDispatched();
    assertTrue(store.confirmNeverDispatched(task));
    assertTrue(store.hasFinished(expected, "{}"));
    assertEquals("SERVER_NOT_DISPATCHED", JsonParser.parseString(records.values().iterator().next()).getAsJsonObject()
        .get("confirmation_source").getAsString());
    verifyNoInteractions(actions);
  }
  @Test public void queuedRunningOrPreviouslyAttemptedTasksStillNeedAnAgent() {
    for (HostRoleStatus status : List.of(HostRoleStatus.PENDING, HostRoleStatus.QUEUED, HostRoleStatus.IN_PROGRESS)) {
      neverDispatched(); when(task.getStatus()).thenReturn(status);
      assertFalse(store.confirmNeverDispatched(task));
    }
    neverDispatched(); when(task.getAttemptCount()).thenReturn((short) 1);
    assertFalse(store.confirmNeverDispatched(task));
    neverDispatched(); when(task.getStartTime()).thenReturn(1L);
    assertFalse(store.confirmNeverDispatched(task));
    neverDispatched(); when(task.getOriginalStartTime()).thenReturn(1L);
    assertFalse(store.confirmNeverDispatched(task));
    neverDispatched(); when(task.getLastAttemptTime()).thenReturn(1L);
    assertFalse(store.confirmNeverDispatched(task));
    assertTrue(records.isEmpty());
  }
  @Test public void unsentProofCannotBeBoundToAnotherPersistentTask() {
    neverDispatched(); when(task.getRequestId()).thenReturn(124L);
    assertFalse(store.confirmNeverDispatched(task)); assertTrue(records.isEmpty());
  }
  @Test public void schedulerRecordsTheProofOnlyAfterAbortPersistence() throws Exception {
    neverDispatched();
    Class<?> schedulerType = Class.forName("org.apache.ambari.server.actionmanager.ActionScheduler");
    Object scheduler = mock(schedulerType, CALLS_REAL_METHODS);
    ActionDBAccessor db = mock(ActionDBAccessor.class);
    HostRoleCommandFactory factory = mock(HostRoleCommandFactory.class);
    var entity = mock(org.apache.ambari.server.orm.entities.HostRoleCommandEntity.class);
    when(entity.getRole()).thenReturn(Role.valueOf(ManagedJavaRuntimeService.DEFAULT_PREPARATION_ROLE));
    when(entity.getRoleCommand()).thenReturn(org.apache.ambari.server.RoleCommand.ACTIONEXECUTE);
    when(entity.getHostName()).thenReturn("n1");
    when(factory.createExisting(entity)).thenReturn(task);
    when(db.abortOperation(123L)).thenReturn(List.of(entity));
    for (var binding : Map.<String, Object>of("db", db, "hostRoleCommandFactory", factory,
        "ambariEventPublisher", publisher, "javaCompletionStore", (com.google.inject.Provider<ManagedJavaRuntimeCompletionStore>) () -> store).entrySet()) {
      var field = schedulerType.getDeclaredField(binding.getKey()); field.setAccessible(true); field.set(scheduler, binding.getValue());
    }
    Stage stage = mock(Stage.class); when(stage.getHosts()).thenReturn(List.of()); when(stage.getRequestId()).thenReturn(123L);
    var abort = schedulerType.getDeclaredMethod("abortOperationsForStage", Stage.class); abort.setAccessible(true);
    abort.invoke(scheduler, stage);
    var order = inOrder(db, factory); order.verify(db).abortOperation(123L); order.verify(factory).createExisting(entity);
    assertTrue(store.hasFinished(expected, "{}"));
    records.clear(); doThrow(new IllegalStateException("fixture persistence failure")).when(db).abortOperation(123L);
    assertThrows(java.lang.reflect.InvocationTargetException.class, () -> abort.invoke(scheduler, stage));
    assertTrue(records.isEmpty());
  }
  @Test public void rejectedQueuedPreparationRequiresPersistedAbortBeforeCompletion() throws Exception {
    neverDispatched();
    Class<?> schedulerType = Class.forName("org.apache.ambari.server.actionmanager.ActionScheduler");
    Object scheduler = mock(schedulerType, CALLS_REAL_METHODS);
    ActionDBAccessor db = mock(ActionDBAccessor.class);
    for (var binding : Map.<String, Object>of("db", db, "ambariEventPublisher", publisher,
        "javaCompletionStore", (com.google.inject.Provider<ManagedJavaRuntimeCompletionStore>) () -> store).entrySet()) {
      var field = schedulerType.getDeclaredField(binding.getKey()); field.setAccessible(true); field.set(scheduler, binding.getValue());
    }
    Stage stage = mock(Stage.class);
    ExecutionCommand command = new ExecutionCommand(); command.setTaskId(400L);
    Map<ExecutionCommand, String> rejected = Map.of(command, "AGENT_UPGRADE_REQUIRED");
    when(db.getTasks(List.of(400L))).thenReturn(List.of(), List.of(task));
    var abort = schedulerType.getDeclaredMethod("abortRejectedCommands", Stage.class, Map.class); abort.setAccessible(true);
    abort.invoke(scheduler, stage, rejected);
    var order = inOrder(db); order.verify(db).getTasks(List.of(400L));
    order.verify(db).bulkAbortHostRole(stage, rejected); order.verify(db).getTasks(List.of(400L));
    assertTrue(store.hasFinished(expected, "{}"));

    records.clear(); when(db.getTasks(List.of(400L))).thenReturn(List.of());
    doThrow(new IllegalStateException("fixture persistence failure")).when(db).bulkAbortHostRole(stage, rejected);
    assertThrows(java.lang.reflect.InvocationTargetException.class, () -> abort.invoke(scheduler, stage, rejected));
    assertTrue(records.isEmpty());
  }

  @Test public void genericRetryCannotReuseDefaultPreparationTaskIdentity() throws Exception {
    ActionDBAccessor db = mock(ActionDBAccessor.class);
    ActionManager manager = mock(ActionManager.class, CALLS_REAL_METHODS);
    var field = ActionManager.class.getDeclaredField("db"); field.setAccessible(true); field.set(manager, db);
    when(db.getTask(400L)).thenReturn(task);
    assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class, () -> manager.resubmitTasks(List.of(399L, 400L)));
    verify(db, never()).resubmitTasks(anyList());
    HostRoleCommand legacy = mock(HostRoleCommand.class); when(legacy.getRole()).thenReturn(Role.NAMENODE);
    when(db.getTask(399L)).thenReturn(legacy);
    manager.resubmitTasks(List.of(399L)); verify(db).resubmitTasks(List.of(399L));
  }
  @Test public void injectorResolvesOneCompletionListenerWithoutControllerModule() {
    var injector = com.google.inject.Guice.createInjector(new com.google.inject.AbstractModule() {
      @Override protected void configure() {
        bind(AmbariEventPublisher.class).toInstance(publisher);
        bind(ActionManager.class).toInstance(actions);
        bind(KeyValueDAO.class).toProvider(() -> values);
      }
    });
    var listener = injector.getInstance(ManagedJavaRuntimeCompletionStore.class);
    org.junit.Assert.assertSame(listener, injector.getInstance(ManagedJavaRuntimeCompletionStore.class));
    verify(publisher).register(listener);
  }

}
