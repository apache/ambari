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
import static org.junit.Assert.assertThrows;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

import org.apache.ambari.server.state.Cluster;
import org.junit.Before;
import org.junit.Test;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;

public class ManagedJavaRuntimeDeploymentGateTest {
  private final Cluster cluster = mock(Cluster.class);
  private final ManagedJavaRuntimePreparation preparations = mock(ManagedJavaRuntimePreparation.class);
  private final ManagedJavaRuntimeCatalog catalog = mock(ManagedJavaRuntimeCatalog.class);
  private final ManagedJavaRuntimeDeploymentGate gate = new ManagedJavaRuntimeDeploymentGate(() -> preparations);
  private final UUID operation = UUID.randomUUID();
  private final Map<String, String> properties = new HashMap<>();
  private JsonObject status;

  @Before public void setup() throws Exception {
    when(cluster.getClusterName()).thenReturn("cluster-b"); when(cluster.getClusterId()).thenReturn(42L);
    when(cluster.getHostNames()).thenReturn(Set.of("n1", "n2"));
    properties.put("java_runtime_policy", "policy");
    properties.put(ManagedJavaRuntimeDeploymentGate.PROPERTY, "[{\"request_id\":123,\"operation_id\":\"" + operation + "\"}]");
    when(catalog.validatePolicy("policy")).thenReturn(JsonParser.parseString("{\"cluster_default\":{\"runtime_id\":\"java11\"}}").getAsJsonObject());
    when(catalog.getRevision()).thenReturn("catalog-1");
    status = JsonParser.parseString("""
      {"ready":true,"cluster_name":null,"cluster_id":"-1","runtime_id":"java11",
       "catalog_revision":"catalog-1","target_hosts":["n1","n2"]}
      """).getAsJsonObject();
    when(preparations.statusForDeployment(123L, operation, catalog)).thenAnswer(call -> status);
  }
  private void rejected() {
    assertEquals("DEFAULT_JAVA_NOT_READY", assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class,
        () -> gate.verify(cluster, properties, catalog)).getCode());
  }
  @Test public void acceptsVerifiedPreClusterCoverage() {
    gate.verify(cluster, properties, catalog);
  }
  @Test public void readOnlyReadinessUsesTheActualGateAndCurrentCatalog() throws Exception {
    ManagedJavaRuntimeService service = new ManagedJavaRuntimeService(null, null);
    org.junit.Assert.assertFalse(service.defaultPreparationReady(cluster, properties, catalog));
    var field = ManagedJavaRuntimeService.class.getDeclaredField("deploymentGate");
    field.setAccessible(true);
    field.set(service, (com.google.inject.Provider<ManagedJavaRuntimeDeploymentGate>) () -> gate);
    org.junit.Assert.assertTrue(service.defaultPreparationReady(cluster, properties, catalog));
    status.addProperty("catalog_revision", "obsolete");
    org.junit.Assert.assertFalse(service.defaultPreparationReady(cluster, properties, catalog));
    status.addProperty("catalog_revision", "catalog-1");
    status.add("target_hosts", JsonParser.parseString("[\"n1\"]"));
    org.junit.Assert.assertFalse(service.defaultPreparationReady(cluster, properties, catalog));
  }
  @Test public void acceptsOnlyTheExactExistingClusterIdentity() {
    status.addProperty("cluster_name", "cluster-b"); status.addProperty("cluster_id", "42");
    gate.verify(cluster, properties, catalog);
    status.addProperty("cluster_id", "43"); rejected();
    status.addProperty("cluster_id", "42"); status.addProperty("cluster_name", "other"); rejected();
  }
  @Test public void rejectsUnreadyRuntimeAndCatalogChanges() {
    for (String key : List.of("ready", "runtime_id", "catalog_revision", "cluster_id")) {
      JsonObject before = status.deepCopy();
      if (key.equals("ready")) status.addProperty(key, false); else status.addProperty(key, "foreign");
      rejected(); status = before;
    }
  }
  @Test public void refusesMissingNewHostsAndForeignTargets() {
    status.add("target_hosts", JsonParser.parseString("[\"n1\"]")); rejected();
    status.add("target_hosts", JsonParser.parseString("[\"n1\",\"n2\",\"n3\"]")); rejected();
  }
  @Test public void rejectsMissingMalformedAndDuplicateReferences() {
    for (String value : List.of("", "[]", "{}", "[{}]", "[{\"request_id\":1.5,\"operation_id\":\"" + operation + "\"}]")) {
      properties.put(ManagedJavaRuntimeDeploymentGate.PROPERTY, value); rejected();
    }
    String reference = "{\"request_id\":123,\"operation_id\":\"" + operation + "\"}";
    properties.put(ManagedJavaRuntimeDeploymentGate.PROPERTY, "[" + reference + "," + reference + "]"); rejected();
  }
  @Test public void acceptsAdditionalPreparationForNewHosts() throws Exception {
    status.add("target_hosts", JsonParser.parseString("[\"n1\"]"));
    UUID next = UUID.randomUUID(); JsonObject additional = status.deepCopy();
    additional.add("target_hosts", JsonParser.parseString("[\"n2\"]"));
    when(preparations.statusForDeployment(124L, next, catalog)).thenReturn(additional);
    properties.put(ManagedJavaRuntimeDeploymentGate.PROPERTY, "[{\"request_id\":123,\"operation_id\":\"" + operation
        + "\"},{\"request_id\":124,\"operation_id\":\"" + next + "\"}]");
    gate.verify(cluster, properties, catalog);
  }
}
