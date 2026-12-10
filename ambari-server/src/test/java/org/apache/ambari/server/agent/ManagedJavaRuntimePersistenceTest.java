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
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertThrows;
import static org.junit.Assert.assertTrue;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import org.apache.ambari.server.H2DatabaseCleaner;
import org.apache.ambari.server.Role;
import org.apache.ambari.server.RoleCommand;
import org.apache.ambari.server.actionmanager.ActionDBAccessor;
import org.apache.ambari.server.actionmanager.ActionManager;
import org.apache.ambari.server.actionmanager.Request;
import org.apache.ambari.server.actionmanager.RequestFactory;
import org.apache.ambari.server.actionmanager.Stage;
import org.apache.ambari.server.actionmanager.StageFactory;
import org.apache.ambari.server.api.services.AmbariMetaInfo;
import org.apache.ambari.server.audit.AuditLogger;
import org.apache.ambari.server.orm.GuiceJpaInitializer;
import org.apache.ambari.server.orm.InMemoryDefaultTestModule;
import org.apache.ambari.server.orm.dao.RequestDAO;
import org.apache.ambari.server.state.Clusters;
import org.junit.After;
import org.junit.Test;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.google.inject.Guice;
import com.google.inject.Injector;

public class ManagedJavaRuntimePersistenceTest {
  private Injector injector;
  private Path catalog;
  @After public void cleanup() throws Exception {
    if (injector != null) H2DatabaseCleaner.clearDatabaseAndStopPersistenceService(injector);
    if (catalog != null) Files.deleteIfExists(catalog);
  }
  @Test public void defaultPreparationSurvivesRealRequestPersistenceWithoutCluster() throws Exception {
    catalog = Files.createTempFile("java-catalog-", ".json");
    Files.writeString(catalog, """
      {"schema_version":1,"catalog_revision":"catalog-1",
       "runtimes":[{"runtime_id":"java11","feature_version":11,"vendors":["fixture"],"releases":["11.fixture"]}],
       "artifacts":[{"artifact_id":"java11-x64","runtime_id":"java11","os_family":"redhat7","architecture":"x86_64",
       "vendor":"fixture","release":"11.fixture","archive_name":"jdk.tar.gz","archive_root":"jdk",
       "sha256":"%s","download_url":"https://repo.example.invalid/jdk.tar.gz"}],"compatibility":[]}
      """.formatted("a".repeat(64)));
    InMemoryDefaultTestModule module = new InMemoryDefaultTestModule();
    module.getProperties().setProperty(ManagedJavaRuntimeService.CATALOG_PATH_PROPERTY, catalog.toString());
    injector = Guice.createInjector(module);
    H2DatabaseCleaner.resetSequences(injector);
    injector.getInstance(GuiceJpaInitializer.class);
    injector.getInstance(AmbariMetaInfo.class);
    // Match the NOT NULL constraint in the shipped PostgreSQL DDL, not just generated H2 metadata.
    var schema = injector.getInstance(jakarta.persistence.EntityManager.class);
    schema.getTransaction().begin();
    schema.createNativeQuery("ALTER TABLE host_role_command ALTER COLUMN event SET NOT NULL").executeUpdate();
    schema.getTransaction().commit();
    org.easymock.EasyMock.replay(injector.getInstance(AuditLogger.class));
    Clusters clusters = injector.getInstance(Clusters.class);
    clusters.addHost("java-test-host");
    long requestId = injector.getInstance(ActionManager.class).getNextRequestId();
    Stage stage = injector.getInstance(StageFactory.class).createNew(requestId, "/tmp/test-java", null, -1L,
        "managed-java-default:" + UUID.randomUUID(), "{}", "{}");
    stage.setStageId(0);
    Role role = Role.valueOf(ManagedJavaRuntimeService.DEFAULT_PREPARATION_ROLE);
    stage.addHostRoleExecutionCommand("java-test-host", role, RoleCommand.ACTIONEXECUTE,
        new org.apache.ambari.server.state.svccomphost.ServiceComponentHostOpInProgressEvent(
            role.name(), "java-test-host", System.currentTimeMillis()), null, null, false, false);
    ExecutionCommand command = stage.getExecutionCommandWrapper("java-test-host", role.name()).getExecutionCommand();
    JsonObject selected = injector.getInstance(ManagedJavaRuntimeService.class).loadCatalog()
        .resolveClusterDefault("java11", "redhat7", "x86_64");
    command.setCommandParams(new HashMap<>(Map.of("managed_java_runtime", selected.toString(),
        "java_policy_tag", "draft-1", "command_timeout", "1800")));
    Request request = injector.getInstance(RequestFactory.class).createNewFromStages(List.of(stage), "{}");
    assertEquals(-1L, request.getClusterId().longValue());
    request.setInputs("x".repeat(2000));
    injector.getInstance(ActionDBAccessor.class).persistActions(request);
    var entityManager = injector.getInstance(jakarta.persistence.EntityManager.class);
    entityManager.clear();
    entityManager.getEntityManagerFactory().getCache().evictAll();
    assertEquals(-1L, injector.getInstance(RequestDAO.class).findByPK(requestId).getClusterId().longValue());
    assertEquals(2000, injector.getInstance(RequestDAO.class).findByPK(requestId).getInputs().length());
    var tasks = injector.getInstance(ActionDBAccessor.class).getRequestTasks(requestId);
    assertEquals(1, tasks.size());
    assertTrue(tasks.get(0).getTaskId() > 0);
    JsonObject persisted = JsonParser.parseString(tasks.get(0).getExecutionCommandWrapper().getExecutionCommand()
        .getCommandParams().get("managed_java_runtime")).getAsJsonObject();
    assertEquals(Long.toString(tasks.get(0).getTaskId()), persisted.get("task_id").getAsString());
    assertEquals(Long.toString(requestId), persisted.get("request_id").getAsString());
    assertEquals("-1", persisted.get("cluster_id").getAsString());
    assertEquals(selected.get("artifact"), persisted.get("artifact"));
    JsonObject completion = persisted.deepCopy(); completion.addProperty("schema_version", 1);
    completion.addProperty("preparation_finished", true); completion.addProperty("status", "CANCELLED");
    JsonObject finishedOutput = new JsonObject(); finishedOutput.add("managed_java_execution", completion);
    CommandReport report = new CommandReport(); report.setTaskId(tasks.get(0).getTaskId());
    report.setRole(ManagedJavaRuntimeService.DEFAULT_PREPARATION_ROLE); report.setRoleCommand("ACTIONEXECUTE");
    report.setStatus("FAILED"); report.setStructuredOut(finishedOutput.toString());
    ManagedJavaRuntimeCompletionStore receipts = injector.getInstance(ManagedJavaRuntimeCompletionStore.class);
    receipts.onActionFinished(new org.apache.ambari.server.events.ActionFinalReportReceivedEvent(-1L, "java-test-host", report, false));
    entityManager.clear(); entityManager.getEntityManagerFactory().getCache().evictAll();
    var savedReceipt = injector.getInstance(org.apache.ambari.server.orm.dao.KeyValueDAO.class).findByKey(
        "ambari.internal.workflow:java-finished:" + requestId + ":" + tasks.get(0).getTaskId());
    assertNotNull(savedReceipt);
    assertTrue(JsonParser.parseString(savedReceipt.getValue()).getAsJsonObject()
        .getAsJsonObject("managed_java_execution").get("preparation_finished").getAsBoolean());
    assertTrue(receipts.hasFinished(persisted, "{}"));
    verifyAtomicPublicationAndRecovery(selected);
  }

  private long persistAdditionalRequest(JsonObject selected) throws Exception {
    long id = injector.getInstance(ActionManager.class).getNextRequestId();
    Stage stage = injector.getInstance(StageFactory.class).createNew(id, "/tmp/test-java", null, -1L,
        "managed-java-default:" + UUID.randomUUID(), "{}", "{}");
    stage.setStageId(0);
    Role role = Role.valueOf(ManagedJavaRuntimeService.DEFAULT_PREPARATION_ROLE);
    stage.addHostRoleExecutionCommand("java-test-host", role, RoleCommand.ACTIONEXECUTE,
        new org.apache.ambari.server.state.svccomphost.ServiceComponentHostOpInProgressEvent(
            role.name(), "java-test-host", System.currentTimeMillis()), null, null, false, false);
    stage.getExecutionCommandWrapper("java-test-host", role.name()).getExecutionCommand().setCommandParams(
        new HashMap<>(Map.of("managed_java_runtime", selected.toString(), "java_policy_tag", "draft-1", "command_timeout", "1800")));
    Request request = injector.getInstance(RequestFactory.class).createNewFromStages(List.of(stage), "{}");
    request.setInputs("atomic-java-publication-test");
    injector.getInstance(ActionDBAccessor.class).persistActions(request);
    return id;
  }

  private void verifyAtomicPublicationAndRecovery(JsonObject selected) throws Exception {
    ManagedJavaRuntimeOperationStore store = injector.getInstance(ManagedJavaRuntimeOperationStore.class);
    var manager = injector.getInstance(jakarta.persistence.EntityManager.class);
    var callbacks = new java.util.concurrent.atomic.AtomicInteger();
    UUID operation = UUID.randomUUID(); String fingerprint = "b".repeat(64);
    ManagedJavaRuntimeOperationStore.Publisher publish = () -> {
      callbacks.incrementAndGet();
      try { return persistAdditionalRequest(selected); }
      catch (org.apache.ambari.server.AmbariException error) { throw error; }
      catch (Exception error) { throw new IllegalStateException(error); }
    };
    long first = store.publish(operation, 7, fingerprint, publish);
    manager.clear(); manager.getEntityManagerFactory().getCache().evictAll();
    assertEquals(first, store.find(operation, 7).orElseThrow());
    assertEquals(first, store.publish(operation, 7, fingerprint, publish));
    assertEquals(1, callbacks.get());
    assertEquals(1, injector.getInstance(ActionDBAccessor.class).getRequestTasks(first).size());
    assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class, () -> store.publish(operation, 8, fingerprint, publish));
    assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class, () -> store.publish(operation, 7, "c".repeat(64), publish));
    UUID rollbackOperation = UUID.randomUUID();
    var rolledBackRequest = new java.util.concurrent.atomic.AtomicLong();
    assertThrows(org.apache.ambari.server.AmbariException.class, () -> store.publish(rollbackOperation, 7, fingerprint, () -> {
      rolledBackRequest.set(publish.publish());
      throw new org.apache.ambari.server.AmbariException("Controlled publication failure");
    }));
    manager.clear(); manager.getEntityManagerFactory().getCache().evictAll();
    assertTrue(store.find(rollbackOperation, 7).isEmpty());
    assertNull(injector.getInstance(RequestDAO.class).findByPK(rolledBackRequest.get()));
    assertTrue(store.publish(rollbackOperation, 7, fingerprint, publish) > 0);
    int beforeConcurrent = callbacks.get();
    UUID concurrentOperation = UUID.randomUUID();
    var start = new java.util.concurrent.CountDownLatch(1);
    var workers = java.util.concurrent.Executors.newFixedThreadPool(2);
    try {
      java.util.concurrent.Callable<Long> call = () -> {
        start.await(); return store.publish(concurrentOperation, 7, fingerprint, publish);
      };
      var one = workers.submit(call); var two = workers.submit(call); start.countDown();
      Long published = null;
      for (var future : List.of(one, two)) {
        try {
          long result = future.get(45, java.util.concurrent.TimeUnit.SECONDS);
          if (published != null) assertEquals(published.longValue(), result);
          published = result;
        } catch (java.util.concurrent.ExecutionException error) {
          assertTrue(error.getCause() instanceof jakarta.persistence.PersistenceException);
        }
      }
      assertNotNull(published);
      assertEquals(beforeConcurrent + 1, callbacks.get());
      manager.clear(); manager.getEntityManagerFactory().getCache().evictAll();
      assertEquals(published.longValue(), store.publish(concurrentOperation, 7, fingerprint, publish));
      assertEquals(beforeConcurrent + 1, callbacks.get());
    } finally { workers.shutdownNow(); }
  }
}
