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

import java.util.HashSet;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

import org.apache.ambari.server.state.Cluster;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.google.inject.Inject;
import com.google.inject.Provider;
import com.google.inject.Singleton;

/** Rechecks durable default-Java observations before any managed service task is published. */
@Singleton
public class ManagedJavaRuntimeDeploymentGate {
  public static final String PROPERTY = "java_runtime_preparations";
  private final Provider<ManagedJavaRuntimePreparation> preparations;

  @Inject public ManagedJavaRuntimeDeploymentGate(Provider<ManagedJavaRuntimePreparation> preparations) {
    this.preparations = preparations;
  }

  public void verify(Cluster cluster, Map<String, String> properties, ManagedJavaRuntimeCatalog catalog) {
    try {
      JsonObject policy = catalog.validatePolicy(properties.get(ManagedJavaRuntimeCatalog.POLICY_PROPERTY));
      String runtimeId = policy.getAsJsonObject("cluster_default").get("runtime_id").getAsString();
      var references = JsonParser.parseString(properties.getOrDefault(PROPERTY, "[]")).getAsJsonArray();
      if (references.isEmpty() || references.size() > 1000) throw new IllegalArgumentException();
      Set<String> uncovered = new HashSet<>(cluster.getHostNames());
      Set<Long> seen = new HashSet<>();
      if (uncovered.isEmpty()) throw new IllegalArgumentException();
      for (var entry : references) {
        JsonObject reference = entry.getAsJsonObject();
        if (!reference.keySet().equals(Set.of("request_id", "operation_id"))
            || !reference.get("request_id").getAsJsonPrimitive().isNumber()
            || !reference.get("operation_id").getAsJsonPrimitive().isString()) throw new IllegalArgumentException();
        long requestId = reference.get("request_id").getAsBigDecimal().longValueExact();
        if (requestId <= 0 || !seen.add(requestId)) throw new IllegalArgumentException();
        UUID operationId = UUID.fromString(reference.get("operation_id").getAsString());
        JsonObject result = preparations.get().statusForDeployment(requestId, operationId, catalog);
        if (!result.get("ready").getAsBoolean() || !runtimeId.equals(result.get("runtime_id").getAsString())
            || !catalog.getRevision().equals(result.get("catalog_revision").getAsString())) throw new IllegalArgumentException();
        if (result.get("cluster_name").isJsonNull()) {
          if (!"-1".equals(result.get("cluster_id").getAsString())) throw new IllegalArgumentException();
        } else if (!cluster.getClusterName().equals(result.get("cluster_name").getAsString())
            || !Long.toString(cluster.getClusterId()).equals(result.get("cluster_id").getAsString())) throw new IllegalArgumentException();
        for (var target : result.getAsJsonArray("target_hosts")) {
          String hostname = target.getAsString();
          if (!cluster.getHostNames().contains(hostname)) throw new IllegalArgumentException();
          uncovered.remove(hostname);
        }
      }
      if (!uncovered.isEmpty()) throw new IllegalArgumentException();
    } catch (Exception error) {
      throw new ManagedJavaRuntimeCatalog.InvalidRuntime("DEFAULT_JAVA_NOT_READY",
          "Verified default Java preparation is required for every cluster target host");
    }
  }
}
