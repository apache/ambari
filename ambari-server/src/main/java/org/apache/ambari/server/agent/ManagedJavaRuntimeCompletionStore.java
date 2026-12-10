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

import java.util.Set;

import org.apache.ambari.server.EagerSingleton;
import org.apache.ambari.server.actionmanager.ActionManager;
import org.apache.ambari.server.actionmanager.HostRoleCommand;
import org.apache.ambari.server.events.ActionFinalReportReceivedEvent;
import org.apache.ambari.server.events.publishers.AmbariEventPublisher;
import org.apache.ambari.server.orm.dao.KeyValueDAO;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import com.google.common.eventbus.Subscribe;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.google.inject.Inject;
import com.google.inject.Provider;
import com.google.inject.Singleton;

/** Retains real Agent completion even when ordinary reports for ABORTED tasks are skipped. */
@EagerSingleton
@Singleton
public class ManagedJavaRuntimeCompletionStore {
  private static final Logger LOG = LoggerFactory.getLogger(ManagedJavaRuntimeCompletionStore.class);
  private static final String PREFIX = "ambari.internal.workflow:java-finished:";
  private final Provider<ActionManager> actions;
  private final KeyValueDAO values;

  @Inject public ManagedJavaRuntimeCompletionStore(AmbariEventPublisher publisher,
      Provider<ActionManager> actions, KeyValueDAO values) {
    this.actions = actions; this.values = values; publisher.register(this);
  }

  @Subscribe public void onActionFinished(ActionFinalReportReceivedEvent event) {
    if (!Boolean.FALSE.equals(event.isEmulated())
        || !ManagedJavaRuntimeService.DEFAULT_PREPARATION_ROLE.equals(event.getRole())) return;
    CommandReport report = event.getCommandReport();
    if (report == null || report.getTaskId() <= 0 || !"ACTIONEXECUTE".equals(report.getRoleCommand())
        || report.getStatus() == null || !Set.of("COMPLETED", "FAILED", "ABORTED").contains(report.getStatus())) return;
    try {
      HostRoleCommand task = actions.get().getTaskById(report.getTaskId());
      if (task == null || task.getTaskId() != report.getTaskId() || task.getRequestId() <= 0
          || !event.getHostname().equals(task.getHostName())
          || !ManagedJavaRuntimeService.DEFAULT_PREPARATION_ROLE.equals(task.getRole().name())) return;
      ExecutionCommand command = task.getExecutionCommandWrapper().getExecutionCommand();
      JsonObject expected = JsonParser.parseString(command.getCommandParams().get(ManagedJavaRuntimeCatalog.COMMAND_PARAMETER)).getAsJsonObject();
      if (!Long.toString(task.getTaskId()).equals(expected.get("task_id").getAsString())
          || !Long.toString(task.getRequestId()).equals(expected.get("request_id").getAsString())
          || !event.getHostname().equals(expected.get("hostname").getAsString())
          || !(event.getClusterId() == null ? "-1" : event.getClusterId().toString()).equals(expected.get("cluster_id").getAsString())) return;
      JsonObject completion = ManagedJavaRuntimeResult.verifyExecution(expected, report.getStructuredOut());
      retain(expected, completion, "AGENT");
    } catch (RuntimeException error) {
      LOG.warn("Could not retain a verified Java completion for task {}", report.getTaskId());
    }
  }

  /** Called after scheduler abort persistence, before any further dispatch iteration. */
  public boolean confirmNeverDispatched(HostRoleCommand task) {
    if (task == null || task.getRole() == null
        || !ManagedJavaRuntimeService.DEFAULT_PREPARATION_ROLE.equals(task.getRole().name())
        || task.getRoleCommand() != org.apache.ambari.server.RoleCommand.ACTIONEXECUTE
        || task.getStatus() != org.apache.ambari.server.actionmanager.HostRoleStatus.ABORTED
        || task.getAttemptCount() != 0 || task.getStartTime() >= 0 || task.getOriginalStartTime() >= 0
        || task.getLastAttemptTime() >= 0) return false;
    try {
      JsonObject expected = JsonParser.parseString(task.getExecutionCommandWrapper().getExecutionCommand()
          .getCommandParams().get(ManagedJavaRuntimeCatalog.COMMAND_PARAMETER)).getAsJsonObject();
      if (!Long.toString(task.getTaskId()).equals(expected.get("task_id").getAsString())
          || !Long.toString(task.getRequestId()).equals(expected.get("request_id").getAsString())
          || !task.getHostName().equals(expected.get("hostname").getAsString())) return false;
      JsonObject output = new JsonObject(); JsonObject completion = expected.deepCopy();
      completion.addProperty("schema_version", 1); completion.addProperty("preparation_finished", true);
      completion.addProperty("status", "CANCELLED"); output.add("managed_java_execution", completion);
      retain(expected, ManagedJavaRuntimeResult.verifyExecution(expected, output.toString()), "SERVER_NOT_DISPATCHED");
      return true;
    } catch (RuntimeException error) {
      LOG.warn("Could not confirm an undispatched Java preparation task {}", task.getTaskId());
      return false;
    }
  }

  private void retain(JsonObject expected, JsonObject completion, String source) {
    JsonObject retained = new JsonObject(); retained.addProperty("confirmation_source", source);
    retained.add("managed_java_execution", completion);
    values.updateValueWithLock(key(expected), previous -> {
      if (previous != null && !JsonParser.parseString(previous).equals(retained)) {
        throw new ManagedJavaRuntimeCatalog.InvalidRuntime("RESULT_IDENTITY_MISMATCH", "Conflicting Java completion receipt");
      }
      return retained.toString();
    });
  }

  public boolean hasFinished(JsonObject expected, String taskOutput) {
    try { ManagedJavaRuntimeResult.verifyExecution(expected, taskOutput); return true; }
    catch (ManagedJavaRuntimeCatalog.InvalidRuntime ignored) { }
    var record = values.findByKey(key(expected));
    if (record == null) return false;
    try {
      JsonObject retained = JsonParser.parseString(record.getValue()).getAsJsonObject();
      if (!retained.has("confirmation_source") || !retained.get("confirmation_source").isJsonPrimitive()
          || !retained.get("confirmation_source").getAsJsonPrimitive().isString()
          || !Set.of("AGENT", "SERVER_NOT_DISPATCHED").contains(retained.get("confirmation_source").getAsString())) return false;
      ManagedJavaRuntimeResult.verifyExecution(expected, record.getValue()); return true;
    } catch (RuntimeException ignored) { return false; }
  }

  private String key(JsonObject expected) {
    long request = expected.get("request_id").getAsBigDecimal().longValueExact();
    long task = expected.get("task_id").getAsBigDecimal().longValueExact();
    if (request <= 0 || task <= 0) throw new IllegalArgumentException("Invalid Java completion identity");
    return PREFIX + request + ":" + task;
  }
}
