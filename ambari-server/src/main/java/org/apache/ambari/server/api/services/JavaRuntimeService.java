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

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.TreeSet;

import jakarta.ws.rs.GET;
import jakarta.ws.rs.POST;
import jakarta.ws.rs.Path;
import jakarta.ws.rs.PathParam;
import jakarta.ws.rs.Produces;
import jakarta.ws.rs.QueryParam;
import jakarta.ws.rs.core.MediaType;
import jakarta.ws.rs.core.Response;

import org.apache.ambari.server.AmbariException;
import org.apache.ambari.server.StaticallyInject;
import org.apache.ambari.server.agent.ManagedJavaRuntimeCatalog;
import org.apache.ambari.server.agent.ManagedJavaRuntimeOptions;
import org.apache.ambari.server.agent.ManagedJavaRuntimeService;
import org.apache.ambari.server.security.authorization.AuthorizationHelper;
import org.apache.ambari.server.security.authorization.ResourceType;
import org.apache.ambari.server.security.authorization.RoleAuthorization;
import org.apache.ambari.server.state.Cluster;
import org.apache.ambari.server.state.Clusters;
import org.apache.ambari.server.state.Config;
import org.apache.ambari.server.state.Host;
import org.apache.ambari.server.state.Service;
import org.apache.ambari.server.state.ServiceInfo;
import org.apache.ambari.server.state.StackId;

import com.google.gson.JsonObject;
import com.google.inject.Inject;
import com.google.inject.Provider;

import io.swagger.annotations.ApiOperation;

/** Read-only selection options for cluster preparation and service deployment. */
@Path("/java_runtimes")
@Produces(MediaType.APPLICATION_JSON)
@StaticallyInject
public class JavaRuntimeService {
  @Inject
  private static Provider<ManagedJavaRuntimeService> runtimeProvider;
  @Inject
  private static Provider<Clusters> clusterProvider;
  @Inject
  private static Provider<AmbariMetaInfo> metadataProvider;
  @Inject
  private static Provider<org.apache.ambari.server.agent.ManagedJavaRuntimePreparation> preparationProvider;

  private final ManagedJavaRuntimeService runtime;
  private final Clusters clusters;
  private final AmbariMetaInfo metadata;
  private org.apache.ambari.server.agent.ManagedJavaRuntimePreparation preparations;

  public JavaRuntimeService() {
    this(runtimeProvider.get(), clusterProvider.get(), metadataProvider.get());
    preparations = preparationProvider.get();
  }

  protected JavaRuntimeService(ManagedJavaRuntimeService runtime, Clusters clusters, AmbariMetaInfo metadata) {
    this.runtime = runtime;
    this.clusters = clusters;
    this.metadata = metadata;
  }

  public Response options(String clusterName, String stackName, String stackVersion, String serviceName, List<String> hostNames) {
    return options(clusterName, stackName, stackVersion, serviceName, hostNames, false);
  }

  @GET
  @Path("/options")
  @ApiOperation(value = "Returns approved Java runtime choices for the authorized target scope")
  public Response httpOptions(@QueryParam("cluster_name") String clusterName,
      @QueryParam("stack_name") String stackName, @QueryParam("stack_version") String stackVersion,
      @QueryParam("service_name") String serviceName, @QueryParam("host") List<String> hostNames,
      @QueryParam("new_hosts") List<String> newHostsValues) {
    if (newHostsValues != null && (newHostsValues.size() > 1
        || (newHostsValues.size() == 1 && !java.util.Set.of("true", "false").contains(newHostsValues.get(0))))) {
      return error(400, "POLICY_INVALID");
    }
    return options(clusterName, stackName, stackVersion, serviceName, hostNames,
        newHostsValues != null && newHostsValues.size() == 1 && "true".equals(newHostsValues.get(0)));
  }

  public Response options(String clusterName, String stackName, String stackVersion, String serviceName,
      List<String> hostNames, boolean newHosts) {
    try {
      Cluster cluster = null;
      if (clusterName != null) {
        cluster = clusters.getCluster(clusterName);
        if (!AuthorizationHelper.isAuthorized(ResourceType.CLUSTER, cluster.getResourceId(),
            RoleAuthorization.CLUSTER_VIEW_CONFIGS)) {
          return error(403, "FORBIDDEN");
        }
      } else if (!AuthorizationHelper.isAuthorized(ResourceType.AMBARI, null,
          RoleAuthorization.AMBARI_ADD_DELETE_CLUSTERS)) {
        return error(403, "FORBIDDEN");
      }
      if (newHosts) {
        if (cluster == null || serviceName != null) return error(400, "POLICY_INVALID");
        if (!AuthorizationHelper.isAuthorized(ResourceType.CLUSTER, cluster.getResourceId(), RoleAuthorization.HOST_ADD_DELETE_HOSTS)) {
          return error(403, "FORBIDDEN");
        }
      }
      if (hostNames == null || hostNames.size() > 1000
          || hostNames.stream().anyMatch(name -> name == null || name.isBlank() || name.length() > 255)) {
        return error(400, "TARGETS_INVALID");
      }
      StackId stack;
      if (cluster == null) {
        if (stackName == null || stackName.isBlank() || stackVersion == null || stackVersion.isBlank()) {
          return error(400, "POLICY_INVALID");
        }
        stack = new StackId(stackName, stackVersion);
      } else {
        stack = cluster.getDesiredStackVersion();
        if ((stackName != null && !stackName.equals(stack.getStackName()))
            || (stackVersion != null && !stackVersion.equals(stack.getStackVersion()))) {
          return error(400, "POLICY_INVALID");
        }
      }
      ServiceInfo info = null;
      if (serviceName != null) {
        if (serviceName.isBlank()) {
          return error(400, "POLICY_INVALID");
        }
        Service installed = cluster == null ? null : cluster.getServices().get(serviceName);
        if (installed == null) {
          info = metadata.getService(stack.getStackName(), stack.getStackVersion(), serviceName);
        } else {
          stack = installed.getDesiredStackId();
          info = metadata.getService(installed);
        }
      }
      List<Host> hosts = new ArrayList<>();
      for (String name : new TreeSet<>(hostNames)) {
        Host host = cluster == null || newHosts ? clusters.getHost(name) : cluster.getHost(name);
        if (host == null) {
          return error(404, "TARGET_NOT_FOUND");
        }
        hosts.add(host);
      }
      Config config = cluster == null ? null : cluster.getDesiredConfigByType("cluster-env");
      Map<String, String> properties = config == null ? Map.of() : config.getProperties();
      ManagedJavaRuntimeCatalog catalog = runtime.loadCatalog();
      JsonObject result = ManagedJavaRuntimeOptions.describe(catalog, stack, serviceName,
          info, hosts, properties.get(ManagedJavaRuntimeCatalog.POLICY_PROPERTY),
          properties.get("java_home_overrides"), config == null ? "" : config.getTag());
      result.addProperty("new_hosts", newHosts);
      if (cluster != null && serviceName == null && !newHosts && result.get("policy_enabled").getAsBoolean()) {
        result.addProperty("default_preparation_ready", runtime.defaultPreparationReady(cluster, properties, catalog));
      }
      return Response.ok(result.toString(), MediaType.APPLICATION_JSON_TYPE).build();
    } catch (ManagedJavaRuntimeCatalog.InvalidRuntime error) {
      return error("CATALOG_INVALID".equals(error.getCode()) ? 503 : 400, error.getCode());
    } catch (AmbariException error) {
      return error(404, "TARGET_NOT_FOUND");
    }
  }

  private static Response error(int status, String code) {
    JsonObject response = new JsonObject();
    response.addProperty("schema_version", 1);
    response.addProperty("error_code", code);
    return Response.status(status).entity(response.toString()).type(MediaType.APPLICATION_JSON_TYPE).build();
  }

  @POST
  @Path("/preparations")
  @ApiOperation(value = "Publishes an idempotent cluster default Java preparation request")
  public Response prepare(String body) {
    try {
      if (body == null || body.length() > 65536) return error(400, "POLICY_INVALID");
      JsonObject request = com.google.gson.JsonParser.parseString(body).getAsJsonObject();
      if (!java.util.Set.of("schema_version", "operation_id", "cluster_name", "runtime_id", "policy_tag", "hosts", "new_hosts").containsAll(request.keySet())
          || !request.has("schema_version") || !request.get("schema_version").isJsonPrimitive()
          || !request.get("schema_version").getAsJsonPrimitive().isNumber()
          || !request.get("schema_version").getAsString().equals("1")) return error(400, "POLICY_INVALID");
      List<String> hosts = new ArrayList<>();
      for (var value : request.getAsJsonArray("hosts")) hosts.add(inputText(value));
      java.util.UUID operation = java.util.UUID.fromString(inputText(request.get("operation_id")));
      if (request.has("new_hosts") && (!request.get("new_hosts").isJsonPrimitive()
          || !request.get("new_hosts").getAsJsonPrimitive().isBoolean())) return error(400, "POLICY_INVALID");
      String targetCluster = request.has("cluster_name") && !request.get("cluster_name").isJsonNull()
          ? inputText(request.get("cluster_name")) : null;
      long id = request.has("new_hosts") && request.get("new_hosts").getAsBoolean()
          ? preparations.create(targetCluster, operation, inputText(request.get("runtime_id")), inputText(request.get("policy_tag")), hosts, true)
          : preparations.create(targetCluster, operation, inputText(request.get("runtime_id")), inputText(request.get("policy_tag")), hosts);
      JsonObject response = new JsonObject(); response.addProperty("schema_version", 1);
      response.addProperty("request_id", id); response.addProperty("operation_id", operation.toString());
      return Response.accepted(response.toString()).type(MediaType.APPLICATION_JSON_TYPE).build();
    } catch (org.apache.ambari.server.security.authorization.AuthorizationException error) {
      return error(403, "FORBIDDEN");
    } catch (ManagedJavaRuntimeCatalog.InvalidRuntime error) {
      return error(java.util.Set.of("OPERATION_CONFLICT", "OPERATION_UNRESOLVED").contains(error.getCode()) ? 409 : 400, error.getCode());
    } catch (AmbariException error) {
      return error(404, "TARGET_NOT_FOUND");
    } catch (IllegalArgumentException | IllegalStateException | NullPointerException | com.google.gson.JsonParseException error) {
      return error(400, "POLICY_INVALID");
    }
  }

  @GET
  @Path("/preparations/operations/{operationId}")
  @ApiOperation(value = "Recovers the original Java preparation request identity")
  public Response recoverPreparation(@PathParam("operationId") String operationId) {
    try {
      return Response.ok(preparations.recover(java.util.UUID.fromString(operationId)).toString(), MediaType.APPLICATION_JSON_TYPE).build();
    } catch (org.apache.ambari.server.security.authorization.AuthorizationException error) {
      return error(403, "FORBIDDEN");
    } catch (ManagedJavaRuntimeCatalog.InvalidRuntime error) {
      return error("OPERATION_NOT_FOUND".equals(error.getCode()) ? 404 : 409, error.getCode());
    } catch (AmbariException error) {
      return error(404, "TARGET_NOT_FOUND");
    } catch (IllegalArgumentException | IllegalStateException | NullPointerException | com.google.gson.JsonParseException error) {
      return error(400, "RESULT_IDENTITY_MISMATCH");
    }
  }

  @GET
  @Path("/preparations/{requestId}")
  @ApiOperation(value = "Returns verified host results for the original Java preparation operation")
  public Response preparation(@PathParam("requestId") long requestId, @QueryParam("operation_id") String operationId) {
    try {
      return Response.ok(preparations.status(requestId, java.util.UUID.fromString(operationId)).toString(), MediaType.APPLICATION_JSON_TYPE).build();
    } catch (org.apache.ambari.server.security.authorization.AuthorizationException error) {
      return error(403, "FORBIDDEN");
    } catch (AmbariException error) {
      return error(404, "TARGET_NOT_FOUND");
    } catch (IllegalArgumentException | IllegalStateException | NullPointerException | com.google.gson.JsonParseException error) {
      return error(400, "RESULT_IDENTITY_MISMATCH");
    }
  }

  @POST
  @Path("/preparations/{requestId}/cancel")
  @ApiOperation(value = "Requests cancellation of the original Java preparation operation")
  public Response cancelPreparation(@PathParam("requestId") long requestId, @QueryParam("operation_id") String operationId) {
    try {
      return Response.accepted(preparations.cancel(requestId, java.util.UUID.fromString(operationId)).toString())
          .type(MediaType.APPLICATION_JSON_TYPE).build();
    } catch (org.apache.ambari.server.security.authorization.AuthorizationException error) {
      return error(403, "FORBIDDEN");
    } catch (AmbariException error) {
      return error(404, "TARGET_NOT_FOUND");
    } catch (IllegalArgumentException | IllegalStateException | NullPointerException | com.google.gson.JsonParseException error) {
      return error(400, "RESULT_IDENTITY_MISMATCH");
    }
  }

  private static String inputText(com.google.gson.JsonElement value) {
    if (value == null || !value.isJsonPrimitive() || !value.getAsJsonPrimitive().isString() || value.getAsString().isBlank()) {
      throw new IllegalArgumentException("Expected nonempty string");
    }
    return value.getAsString();
  }
}
