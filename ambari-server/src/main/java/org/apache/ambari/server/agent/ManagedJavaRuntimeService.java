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

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.InvalidPathException;
import java.nio.file.Path;
import java.util.HashMap;
import java.util.Map;
import java.util.Set;

import org.apache.ambari.server.AmbariException;
import org.apache.ambari.server.api.services.AmbariMetaInfo;
import org.apache.ambari.server.configuration.Configuration;
import org.apache.ambari.server.state.Cluster;
import org.apache.ambari.server.state.Config;
import org.apache.ambari.server.state.Host;
import org.apache.ambari.server.state.Service;
import org.apache.ambari.server.state.ServiceComponent;
import org.apache.ambari.server.state.ServiceComponentHost;
import org.apache.ambari.server.state.ServiceInfo;
import org.apache.ambari.server.state.StackId;

import com.google.gson.JsonObject;
import com.google.inject.Inject;
import com.google.inject.Singleton;

/** Validates saved managed Java policy and pins resolved artifacts to real tasks. */
@Singleton
public class ManagedJavaRuntimeService {
  public static final String DEFAULT_PREPARATION_ROLE = "PREPARE_CLUSTER_DEFAULT_JAVA";
  public static final String AGENT_PROTOCOL = "MANAGED_JAVA_V1";

  public static void requireAgentProtocol(Host host) {
    AgentEnv environment = host.getLastAgentEnv();
    if (environment == null || !java.util.Arrays.asList(environment.getResourceProtocols()).contains(AGENT_PROTOCOL)) {
      throw new ManagedJavaRuntimeCatalog.InvalidRuntime("AGENT_UPGRADE_REQUIRED",
          "Target Agent must advertise managed Java protocol support: " + host.getHostName());
    }
  }
  public static final String CATALOG_PATH_PROPERTY = "java.runtime.catalog.path";
  private final Configuration configuration;
  private final AmbariMetaInfo metadata;
  @Inject
  private com.google.inject.Provider<ManagedJavaRuntimeDeploymentGate> deploymentGate;

  @Inject
  public ManagedJavaRuntimeService(Configuration configuration, AmbariMetaInfo metadata) {
    this.configuration = configuration;
    this.metadata = metadata;
  }

  public ManagedJavaRuntimeCatalog loadCatalog() {
    String location = configuration.getProperties().getProperty(CATALOG_PATH_PROPERTY);
    if (location == null || location.isBlank()) {
      throw new ManagedJavaRuntimeCatalog.InvalidRuntime("CATALOG_INVALID", "Administrator Java catalog is not configured");
    }
    try {
      Path path = Path.of(location);
      if (!path.isAbsolute() || !Files.isRegularFile(path) || Files.size(path) > 1024 * 1024) {
        throw new IOException("Invalid catalog file");
      }
      return new ManagedJavaRuntimeCatalog(Files.readString(path, StandardCharsets.UTF_8));
    } catch (IOException | InvalidPathException exception) {
      throw new ManagedJavaRuntimeCatalog.InvalidRuntime("CATALOG_INVALID", "Cannot read administrator Java catalog");
    }
  }

  /** Read-only observation using the same gate as actual service task publication. */
  public boolean defaultPreparationReady(Cluster cluster, Map<String, String> properties,
      ManagedJavaRuntimeCatalog catalog) {
    if (deploymentGate == null) return false;
    try {
      deploymentGate.get().verify(cluster, properties, catalog);
      return true;
    } catch (ManagedJavaRuntimeCatalog.InvalidRuntime error) {
      if (!"DEFAULT_JAVA_NOT_READY".equals(error.getCode())) throw error;
      return false;
    }
  }

  public void validateConfiguration(Cluster cluster, String type, Map<String, String> properties) {
    if (!"cluster-env".equals(type)) {
      return;
    }
    ManagedJavaRuntimePolicyUpdate.validateBase(cluster.getDesiredConfigByType(type), properties);
    String policy = properties.get(ManagedJavaRuntimeCatalog.POLICY_PROPERTY);
    if (policy == null || policy.isBlank()) {
      return;
    }
    ManagedJavaRuntimeCatalog catalog = loadCatalog();
    JsonObject parsed = catalog.validatePolicy(policy);
    String overrides = properties.get("java_home_overrides");
    try {
      StackId stack = cluster.getDesiredStackVersion();
      for (String name : parsed.getAsJsonObject("services").keySet()) {
        Service installed = cluster.getServices().get(name);
        StackId selectedStack = installed == null ? stack : installed.getDesiredStackId();
        ServiceInfo info = installed == null
            ? metadata.getService(selectedStack.getStackName(), selectedStack.getStackVersion(), name)
            : metadata.getService(installed);
        if (!catalog.supportsService(selectedStack.getStackName(), selectedStack.getStackVersion(), name, info.getVersion())) {
          throw new ManagedJavaRuntimeCatalog.InvalidRuntime("POLICY_INVALID", "Service has no declared Java compatibility: " + name);
        }
        catalog.validateServiceSelection(policy, selectedStack.getStackName(), selectedStack.getStackVersion(), name, info.getVersion());
      }
      for (Service service : cluster.getServices().values()) {
        ServiceInfo info = metadata.getService(service);
        StackId serviceStack = service.getDesiredStackId();
        if (!catalog.supportsService(serviceStack.getStackName(), serviceStack.getStackVersion(), service.getName(), info.getVersion())) {
          continue;
        }
        catalog.validateServiceSelection(policy, serviceStack.getStackName(), serviceStack.getStackVersion(),
            service.getName(), info.getVersion());
        for (ServiceComponent component : service.getServiceComponents().values()) {
          for (ServiceComponentHost sch : component.getServiceComponentHosts().values()) {
            Host host = sch.getHost();
            catalog.resolve(policy, serviceStack.getStackName(), serviceStack.getStackVersion(),
                service.getName(), info.getVersion(), host.getOsFamily(), host.getOsArch(),
                component.getName(), overrides);
          }
        }
      }
    } catch (AmbariException exception) {
      throw new ManagedJavaRuntimeCatalog.InvalidRuntime("POLICY_INVALID", "Cannot resolve service metadata for managed Java");
    }
  }

  public void bindTask(Cluster cluster, ExecutionCommand command, long requestId, long stageId) throws AmbariException {
    if (command != null && DEFAULT_PREPARATION_ROLE.equals(command.getRole())) {
      bindDefaultTask(command, requestId, stageId);
      return;
    }
    if (command == null || command.getServiceName() == null || command.getRoleCommand() == null) {
      return;
    }
    Map<String, String> parameters = command.getCommandParams() == null
        ? new HashMap<>() : new HashMap<>(command.getCommandParams());
    String operation = command.getRoleCommand().name();
    if ("CUSTOM_COMMAND".equals(operation)) {
      operation = parameters.get("custom_command");
    }
    if (operation == null || !Set.of("INSTALL", "START", "RESTART", "SERVICE_CHECK").contains(operation)) {
      parameters.remove(ManagedJavaRuntimeCatalog.COMMAND_PARAMETER);
      command.setCommandParams(parameters);
      return;
    }
    Config config = cluster.getDesiredConfigByType("cluster-env");
    String policy = config == null ? null : config.getProperties().get(ManagedJavaRuntimeCatalog.POLICY_PROPERTY);
    if (policy == null || policy.isBlank()) {
      if (parameters.containsKey(ManagedJavaRuntimeCatalog.COMMAND_PARAMETER)) {
        throw new ManagedJavaRuntimeCatalog.InvalidRuntime("POLICY_INVALID", "Managed Java command parameter is reserved");
      }
      return;
    }
    Service service = cluster.getService(command.getServiceName());
    StackId stack = service.getDesiredStackId();
    ServiceInfo info = metadata.getService(service);
    ManagedJavaRuntimeCatalog catalog = loadCatalog();
    JsonObject parsed = catalog.validatePolicy(policy);
    if (deploymentGate == null) {
      throw new ManagedJavaRuntimeCatalog.InvalidRuntime("DEFAULT_JAVA_NOT_READY", "Default Java deployment gate is unavailable");
    }
    deploymentGate.get().verify(cluster, config.getProperties(), catalog);
    if (!catalog.supportsService(stack.getStackName(), stack.getStackVersion(), service.getName(), info.getVersion())) {
      if (parsed.getAsJsonObject("services").has(service.getName())
          || parameters.containsKey(ManagedJavaRuntimeCatalog.COMMAND_PARAMETER)) {
        throw new ManagedJavaRuntimeCatalog.InvalidRuntime("PLATFORM_UNSUPPORTED",
            "Selected service has no declared Java compatibility: " + service.getName());
      }
      return;
    }
    Host host = cluster.getHost(command.getHostname());
    if (host == null || command.getRole() == null || command.getRole().isBlank()
        || command.getHostname() == null || command.getHostname().isBlank()
        || config.getTag() == null || config.getTag().isBlank()
        || cluster.getClusterId() <= 0 || command.getTaskId() <= 0 || requestId <= 0) {
      throw new ManagedJavaRuntimeCatalog.InvalidRuntime("RESULT_IDENTITY_MISMATCH",
          "Managed Java needs a persistent task, host and policy identity");
    }
    requireAgentProtocol(host);
    JsonObject result = catalog.resolve(policy, stack.getStackName(), stack.getStackVersion(),
        service.getName(), info.getVersion(), host.getOsFamily(), host.getOsArch(), command.getRole(),
        config.getProperties().get("java_home_overrides"));
    result.addProperty("cluster_id", Long.toString(cluster.getClusterId()));
    result.addProperty("request_id", Long.toString(requestId));
    result.addProperty("task_id", Long.toString(command.getTaskId()));
    result.addProperty("service", command.getServiceName());
    result.addProperty("component", command.getRole());
    result.addProperty("hostname", command.getHostname());
    result.addProperty("operation", operation);
    result.addProperty("policy_tag", config.getTag());
    command.setClusterId(Long.toString(cluster.getClusterId()));
    command.setRequestAndStage(requestId, stageId);
    parameters.put(ManagedJavaRuntimeCatalog.COMMAND_PARAMETER, result.toString());
    command.setCommandParams(parameters);
  }

  private void bindDefaultTask(ExecutionCommand command, long requestId, long stageId) {
    try {
      if (command.getRoleCommand() != org.apache.ambari.server.RoleCommand.ACTIONEXECUTE
          || command.getServiceName() != null || command.getTaskId() <= 0 || requestId <= 0
          || command.getHostname() == null || command.getHostname().isBlank()
          || command.getClusterId() == null || command.getClusterId().isBlank()) {
        throw new IllegalArgumentException();
      }
      JsonObject selected = com.google.gson.JsonParser.parseString(
          command.getCommandParams().get(ManagedJavaRuntimeCatalog.COMMAND_PARAMETER)).getAsJsonObject();
      ManagedJavaRuntimeCatalog catalog = loadCatalog();
      JsonObject payload = catalog.resolveClusterDefault(selected.get("runtime_id").getAsString(),
          selected.get("os_family").getAsString(), selected.get("architecture").getAsString());
      if (!payload.equals(selected) || !command.getCommandParams().containsKey("java_policy_tag")
          || command.getCommandParams().get("java_policy_tag").isBlank()) {
        throw new IllegalArgumentException();
      }
      payload.addProperty("policy_tag", command.getCommandParams().get("java_policy_tag"));
      payload.addProperty("cluster_id", command.getClusterId());
      payload.addProperty("request_id", Long.toString(requestId));
      payload.addProperty("task_id", Long.toString(command.getTaskId()));
      payload.add("service", com.google.gson.JsonNull.INSTANCE);
      payload.addProperty("component", DEFAULT_PREPARATION_ROLE);
      payload.addProperty("hostname", command.getHostname());
      payload.addProperty("operation", "prepare_cluster_default");
      Map<String, String> parameters = new HashMap<>(command.getCommandParams());
      parameters.put(ManagedJavaRuntimeCatalog.COMMAND_PARAMETER, payload.toString());
      command.setRequestAndStage(requestId, stageId);
      command.setCommandParams(parameters);
    } catch (ManagedJavaRuntimeCatalog.InvalidRuntime error) {
      throw error;
    } catch (RuntimeException error) {
      throw new ManagedJavaRuntimeCatalog.InvalidRuntime("RESULT_IDENTITY_MISMATCH", "Invalid default Java preparation task");
    }
  }
}
