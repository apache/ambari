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

import java.nio.file.Path;
import java.util.HashMap;
import java.util.HashSet;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.UUID;

import org.apache.ambari.server.AmbariException;
import org.apache.ambari.server.Role;
import org.apache.ambari.server.RoleCommand;
import org.apache.ambari.server.actionmanager.ActionManager;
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
import org.apache.ambari.server.state.svccomphost.ServiceComponentHostOpInProgressEvent;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.google.inject.Inject;
import com.google.inject.Provider;
import com.google.inject.Singleton;

/** Uses durable Ambari requests for default Java preparation, including pre-cluster hosts. */
@Singleton
public class ManagedJavaRuntimePreparation {
  private static final String PREFIX = "managed-java-default:";
  private final ManagedJavaRuntimeService runtime;
  private final StageFactory stages;
  private final Provider<ActionManager> actions;
  private final Clusters clusters;
  private final RequestFactory requests;
  private final ManagedJavaRuntimeOperationStore operations;
  @Inject
  private Provider<ManagedJavaRuntimeCompletionStore> completions;

  @Inject public ManagedJavaRuntimePreparation(ManagedJavaRuntimeService runtime, StageFactory stages,
      Provider<ActionManager> actions, Clusters clusters, RequestFactory requests, ManagedJavaRuntimeOperationStore operations) {
    this.runtime = runtime; this.stages = stages; this.actions = actions; this.clusters = clusters;
    this.requests = requests;
    this.operations = operations;
  }

  private Cluster authorize(String name, boolean write) throws AmbariException,
      org.apache.ambari.server.security.authorization.AuthorizationException {
    if (name == null) {
      AuthorizationHelper.verifyAuthorization(ResourceType.AMBARI, null, Set.of(RoleAuthorization.AMBARI_ADD_DELETE_CLUSTERS));
      return null;
    }
    Cluster cluster = clusters.getCluster(name);
    AuthorizationHelper.verifyAuthorization(ResourceType.CLUSTER, cluster.getResourceId(),
        Set.of(write ? RoleAuthorization.CLUSTER_MODIFY_CONFIGS : RoleAuthorization.CLUSTER_VIEW_CONFIGS));
    return cluster;
  }

  public long create(String clusterName, UUID operationId, String runtimeId, String policyTag,
      List<String> hostNames) throws AmbariException, AuthorizationException {
    return create(clusterName, operationId, runtimeId, policyTag, hostNames, false);
  }

  public long create(String clusterName, UUID operationId, String runtimeId, String policyTag,
      List<String> hostNames, boolean newHosts) throws AmbariException, AuthorizationException {
    Cluster cluster = authorize(clusterName, true);
    if (newHosts) {
      if (cluster == null) throw new IllegalArgumentException("New-host preparation requires an existing cluster");
      AuthorizationHelper.verifyAuthorization(ResourceType.CLUSTER, cluster.getResourceId(), Set.of(RoleAuthorization.HOST_ADD_DELETE_HOSTS));
    }
    if (operationId == null || policyTag == null || policyTag.isBlank() || hostNames == null
        || hostNames.isEmpty() || hostNames.size() > 1000 || new HashSet<>(hostNames).size() != hostNames.size()
        || hostNames.stream().anyMatch(name -> name == null || name.isBlank())) {
      throw new IllegalArgumentException("Invalid default Java preparation scope");
    }
    ManagedJavaRuntimeCatalog catalog = runtime.loadCatalog();
    if (newHosts) {
      Config current = cluster.getDesiredConfigByType("cluster-env");
      JsonObject policy = current == null ? null : catalog.validatePolicy(current.getProperties().get(ManagedJavaRuntimeCatalog.POLICY_PROPERTY));
      if (policy == null || !current.getTag().equals(policyTag)
          || !policy.getAsJsonObject("cluster_default").get("runtime_id").getAsString().equals(runtimeId)) {
        throw new ManagedJavaRuntimeCatalog.InvalidRuntime("POLICY_CONFLICT", "New hosts must prepare the current cluster default Java");
      }
    }
    Map<String, JsonObject> plans = new TreeMap<>();
    for (String name : hostNames) {
      Host host = cluster == null || newHosts ? clusters.getHost(name) : cluster.getHost(name);
      if (host == null) throw new IllegalArgumentException("Target is not registered in this scope");
      ManagedJavaRuntimeService.requireAgentProtocol(host);
      plans.put(name, catalog.resolveClusterDefault(runtimeId, host.getOsFamily(), host.getOsArch()));
    }
    JsonObject intent = new JsonObject();
    intent.addProperty("schema_version", 1);
    intent.addProperty("operation_id", operationId.toString());
    intent.addProperty("cluster_name", clusterName);
    intent.addProperty("cluster_id", cluster == null ? "-1" : Long.toString(cluster.getClusterId()));
    intent.addProperty("execution_cluster_id", "-1");
    intent.addProperty("new_hosts", newHosts);
    intent.addProperty("runtime_id", runtimeId);
    intent.addProperty("policy_tag", policyTag);
    intent.addProperty("catalog_revision", catalog.getRevision());
    JsonArray targets = new JsonArray(); plans.keySet().forEach(targets::add); intent.add("hosts", targets);
    JsonObject snapshot = new JsonObject(); snapshot.add("intent", intent);
    JsonObject selectedPlans = new JsonObject(); plans.forEach(selectedPlans::add); snapshot.add("plans", selectedPlans);
    return operations.publish(operationId, AuthorizationHelper.getAuthenticatedId(), fingerprint(snapshot), () -> {
      long requestId = actions.get().getNextRequestId();
      Stage stage = stages.createNew(requestId,
          Path.of(System.getProperty("java.io.tmpdir"), "ambari-java", Long.toString(requestId)).toString(),
          null, -1, PREFIX + operationId, "{}", "{}");
      stage.setStageId(0);
      for (var entry : plans.entrySet()) {
        Role role = Role.valueOf(ManagedJavaRuntimeService.DEFAULT_PREPARATION_ROLE);
        stage.addHostRoleExecutionCommand(entry.getKey(), role, RoleCommand.ACTIONEXECUTE,
            new ServiceComponentHostOpInProgressEvent(role.name(), entry.getKey(), System.currentTimeMillis()),
            null, null, false, false);
        ExecutionCommand command = stage.getExecutionCommandWrapper(entry.getKey(), role.name()).getExecutionCommand();
        command.setCommandParams(new HashMap<>(Map.of(
            ManagedJavaRuntimeCatalog.COMMAND_PARAMETER, entry.getValue().toString(),
            "java_policy_tag", policyTag, "command_timeout", "1800")));
      }
      Request request = requests.createNewFromStages(List.of(stage), "{}");
      request.setInputs(intent.toString());
      request.setUserName(AuthorizationHelper.getAuthenticatedName());
      actions.get().sendActions(request, null);
      return requestId;
    });
  }

  public JsonObject recover(UUID operationId) throws AmbariException, AuthorizationException {
    long requestId = operations.find(operationId, AuthorizationHelper.getAuthenticatedId()).orElseThrow(
        () -> new ManagedJavaRuntimeCatalog.InvalidRuntime("OPERATION_NOT_FOUND", "No Java preparation request is recorded for this operation"));
    // Re-authorize the persisted scope even if permissions changed since publication.
    status(requestId, operationId);
    JsonObject receipt = new JsonObject(); receipt.addProperty("schema_version", 1);
    receipt.addProperty("request_id", requestId); receipt.addProperty("operation_id", operationId.toString());
    return receipt;
  }

  private String fingerprint(JsonObject snapshot) {
    try {
      return HexFormat.of().formatHex(java.security.MessageDigest.getInstance("SHA-256").digest(
          snapshot.toString().getBytes(java.nio.charset.StandardCharsets.UTF_8)));
    } catch (java.security.NoSuchAlgorithmException error) { throw new IllegalStateException(error); }
  }

  public JsonObject status(long requestId, UUID operationId) throws AmbariException, AuthorizationException {
    return readStatus(requestId, operationId, true, null);
  }

  public JsonObject cancel(long requestId, UUID operationId) throws AmbariException, AuthorizationException {
    JsonObject snapshot = readStatus(requestId, operationId, false, null);
    authorizeIntent(snapshot, true);
    actions.get().cancelRequest(requestId, "Default Java preparation cancelled by user");
    JsonObject receipt = new JsonObject(); receipt.addProperty("schema_version", 1);
    receipt.addProperty("request_id", requestId); receipt.addProperty("operation_id", operationId.toString());
    return receipt;
  }

  private void authorizeIntent(JsonObject intent, boolean write) throws AmbariException, AuthorizationException {
    Cluster current = authorize(intent.get("cluster_name").isJsonNull() ? null : intent.get("cluster_name").getAsString(), write);
    if (!(current == null ? "-1" : Long.toString(current.getClusterId())).equals(intent.get("cluster_id").getAsString())) {
      throw new IllegalArgumentException("The preparation belongs to another cluster identity");
    }
  }

  JsonObject statusForDeployment(long requestId, UUID operationId, ManagedJavaRuntimeCatalog catalog)
      throws AmbariException, AuthorizationException {
    return readStatus(requestId, operationId, false, catalog);
  }

  private JsonObject readStatus(long requestId, UUID operationId, boolean checkReadPermission,
      ManagedJavaRuntimeCatalog catalog) throws AmbariException, AuthorizationException {
    List<Request> persisted = actions.get().getRequests(List.of(requestId));
    if (persisted.size() != 1 || persisted.get(0).getRequestId() != requestId || operationId == null
        || !(PREFIX + operationId).equals(persisted.get(0).getRequestContext())) {
      throw new IllegalArgumentException("Unknown Java preparation request");
    }
    JsonObject intent = JsonParser.parseString(persisted.get(0).getInputs()).getAsJsonObject();
    if (intent.get("schema_version").getAsInt() != 1 || operationId == null
        || !operationId.toString().equals(intent.get("operation_id").getAsString())) {
      throw new IllegalArgumentException("Preparation operation does not match request");
    }
    if (checkReadPermission) {
      authorizeIntent(intent, false);
    }
    Set<String> remaining = new HashSet<>();
    intent.getAsJsonArray("hosts").forEach(value -> remaining.add(value.getAsString()));
    JsonArray results = new JsonArray(); boolean ready = !remaining.isEmpty();
    for (HostRoleCommand task : actions.get().getRequestTasks(requestId)) {
      if (task.getRequestId() != requestId || !remaining.remove(task.getHostName())) throw new IllegalArgumentException("Unexpected preparation task scope");
      ExecutionCommand command = task.getExecutionCommandWrapper().getExecutionCommand();
      JsonObject expected = JsonParser.parseString(command.getCommandParams().get(ManagedJavaRuntimeCatalog.COMMAND_PARAMETER)).getAsJsonObject();
      if (catalog != null) {
        Host currentHost = clusters.getHost(task.getHostName());
        if (currentHost == null) throw new IllegalArgumentException("Prepared Java host is no longer registered");
        JsonObject current = catalog.resolveClusterDefault(intent.get("runtime_id").getAsString(),
            currentHost.getOsFamily(), currentHost.getOsArch());
        for (String key : current.keySet()) {
          if (!current.get(key).equals(expected.get(key))) throw new IllegalArgumentException("Prepared Java artifact is stale");
        }
      }
      String executionCluster = intent.has("execution_cluster_id")
          ? intent.get("execution_cluster_id").getAsString() : intent.get("cluster_id").getAsString();
      if (!executionCluster.equals(expected.get("cluster_id").getAsString())) throw new IllegalArgumentException("Preparation execution scope differs from request");
      for (String key : List.of("runtime_id", "policy_tag", "catalog_revision")) {
        if (!intent.get(key).equals(expected.get(key))) throw new IllegalArgumentException("Preparation snapshot differs from request");
      }
      if (!Long.toString(task.getTaskId()).equals(expected.get("task_id").getAsString())
          || !Long.toString(requestId).equals(expected.get("request_id").getAsString())
          || !task.getHostName().equals(expected.get("hostname").getAsString())
          || !"prepare_cluster_default".equals(expected.get("operation").getAsString())) throw new IllegalArgumentException("Invalid persisted task binding");
      JsonObject item = new JsonObject(); item.addProperty("hostname", task.getHostName());
      item.addProperty("task_id", task.getTaskId()); item.addProperty("task_status", task.getStatus().name());
      boolean finished = completions != null && completions.get().hasFinished(expected, task.getStructuredOut());
      item.addProperty("preparation_finished", finished);
      if (!finished) ready = false;
      if (task.getStatus() == HostRoleStatus.COMPLETED) {
        try {
          JsonObject verified = ManagedJavaRuntimeResult.verify(expected, task.getStatus(), task.getStructuredOut());
          JsonObject safe = new JsonObject();
          for (String key : List.of("status", "source", "runtime_id", "artifact_id", "resolved_home")) safe.add(key, verified.get(key));
          item.add("result", safe);
        }
        catch (ManagedJavaRuntimeCatalog.InvalidRuntime error) { ready = false; item.addProperty("error_code", error.getCode()); }
      } else {
        ready = false;
        if (Set.of(HostRoleStatus.FAILED, HostRoleStatus.TIMEDOUT, HostRoleStatus.HOLDING_FAILED,
            HostRoleStatus.HOLDING_TIMEDOUT, HostRoleStatus.SKIPPED_FAILED).contains(task.getStatus())) {
          try { item.addProperty("error_code", ManagedJavaRuntimeResult.verifyFailure(expected, task.getStatus(), task.getStructuredOut())); }
          catch (ManagedJavaRuntimeCatalog.InvalidRuntime error) { item.addProperty("error_code", error.getCode()); }
        }
      }
      results.add(item);
    }
    if (!remaining.isEmpty()) ready = false;
    JsonObject response = new JsonObject(); response.addProperty("schema_version", 1);
    response.addProperty("request_id", requestId); response.addProperty("operation_id", operationId.toString());
    for (String key : List.of("cluster_name", "cluster_id", "runtime_id", "policy_tag", "catalog_revision")) {
      response.add(key, intent.get(key));
    }
    response.add("target_hosts", intent.get("hosts"));
    response.addProperty("new_hosts", intent.has("new_hosts") && intent.get("new_hosts").getAsBoolean());
    response.addProperty("ready", ready); response.add("hosts", results);
    return response;
  }
}
