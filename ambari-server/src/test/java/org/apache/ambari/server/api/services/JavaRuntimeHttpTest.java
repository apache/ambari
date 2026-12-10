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

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertTrue;
import static org.mockito.Mockito.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

import org.apache.ambari.server.agent.ManagedJavaRuntimePreparation;
import org.apache.ambari.server.agent.ManagedJavaRuntimeService;
import org.apache.ambari.server.security.authorization.AuthorizationException;
import org.apache.ambari.server.state.Clusters;
import org.glassfish.jersey.jdkhttp.JdkHttpServerFactory;
import org.glassfish.jersey.server.ResourceConfig;
import org.glassfish.jersey.server.ServerProperties;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.google.inject.AbstractModule;
import com.google.inject.Guice;
import com.sun.net.httpserver.HttpServer;

/** Loopback HTTP routing with controlled preparation and storage dependencies. */
public class JavaRuntimeHttpTest {
  private final ManagedJavaRuntimePreparation preparation = mock(ManagedJavaRuntimePreparation.class);
  private final Map<String, Object> previous = new HashMap<>();
  private final UUID operation = UUID.fromString("975107e3-a549-4a5c-813d-a8386f598423");
  private HttpServer server;
  private ExecutorService executor;
  private URI base;
  @Before public void setup() throws Exception {
    for (String name : List.of("runtimeProvider", "clusterProvider", "metadataProvider", "preparationProvider")) {
      var field = JavaRuntimeService.class.getDeclaredField(name); field.setAccessible(true); previous.put(name, field.get(null));
    }
    Guice.createInjector(new AbstractModule() {
      @Override protected void configure() {
        bind(ManagedJavaRuntimeService.class).toProvider(() -> mock(ManagedJavaRuntimeService.class));
        bind(ManagedJavaRuntimePreparation.class).toProvider(() -> preparation);
        bind(Clusters.class).toProvider(() -> mock(Clusters.class));
        bind(AmbariMetaInfo.class).toProvider(() -> mock(AmbariMetaInfo.class));
        requestStaticInjection(JavaRuntimeService.class);
      }
    });
    var config = new ResourceConfig().register(JavaRuntimeService.class)
        .property(ServerProperties.FEATURE_AUTO_DISCOVERY_DISABLE, true);
    server = JdkHttpServerFactory.createHttpServer(URI.create("http://127.0.0.1:0/api/v1/"), config, false);
    executor = Executors.newSingleThreadExecutor(); server.setExecutor(executor); server.start();
    base = URI.create("http://127.0.0.1:" + server.getAddress().getPort() + "/api/v1/");
  }
  @After public void cleanup() throws Exception {
    if (server != null) server.stop(0);
    if (executor != null) executor.shutdownNow();
    for (var entry : previous.entrySet()) {
      var field = JavaRuntimeService.class.getDeclaredField(entry.getKey()); field.setAccessible(true); field.set(null, entry.getValue());
    }
  }
  private HttpResponse<String> send(String path, String body) throws Exception {
    var request = HttpRequest.newBuilder(base.resolve(path)).timeout(Duration.ofSeconds(10)).header("Accept", "application/json");
    if (body == null) request.GET();
    else request.header("Content-Type", "application/json").header("X-Requested-By", "ambari")
        .POST(HttpRequest.BodyPublishers.ofString(body));
    return HttpClient.newHttpClient().send(request.build(), HttpResponse.BodyHandlers.ofString());
  }
  private String plan() {
    return "{\"schema_version\":1,\"operation_id\":\"" + operation
        + "\",\"runtime_id\":\"java11\",\"policy_tag\":\"intent-1\",\"hosts\":[\"n1\"]}";
  }
  @Test public void publicationRecoveryStatusAndCancellationUseActualRoutes() throws Exception {
    when(preparation.create(null, operation, "java11", "intent-1", List.of("n1"))).thenReturn(123L);
    var accepted = send("java_runtimes/preparations", plan());
    assertEquals(202, accepted.statusCode());
    assertTrue(accepted.headers().firstValue("Content-Type").orElse("").startsWith("application/json"));
    JsonObject receipt = JsonParser.parseString(accepted.body()).getAsJsonObject();
    assertEquals(123L, receipt.get("request_id").getAsLong());
    assertEquals(operation.toString(), receipt.get("operation_id").getAsString());
    when(preparation.recover(operation)).thenReturn(receipt);
    var recovered = send("java_runtimes/preparations/operations/" + operation, null);
    assertEquals(200, recovered.statusCode()); assertEquals(receipt, JsonParser.parseString(recovered.body()));
    JsonObject progress = receipt.deepCopy(); progress.addProperty("ready", false);
    when(preparation.status(123L, operation)).thenReturn(progress);
    var status = send("java_runtimes/preparations/123?operation_id=" + operation, null);
    assertEquals(200, status.statusCode()); assertEquals(progress, JsonParser.parseString(status.body()));
    when(preparation.cancel(123L, operation)).thenReturn(receipt);
    assertEquals(202, send("java_runtimes/preparations/123/cancel?operation_id=" + operation, "").statusCode());
    verify(preparation).cancel(123L, operation);
  }
  @Test public void invalidBodyAndDeniedPublicationReturnTypedErrors() throws Exception {
    var invalid = send("java_runtimes/preparations", plan().replace("\"schema_version\":1", "\"schema_version\":true"));
    assertEquals(400, invalid.statusCode()); verifyNoInteractions(preparation);
    when(preparation.create(null, operation, "java11", "intent-1", List.of("n1"))).thenThrow(new AuthorizationException("denied"));
    var forbidden = send("java_runtimes/preparations", plan());
    assertEquals(403, forbidden.statusCode());
    assertEquals("FORBIDDEN", JsonParser.parseString(forbidden.body()).getAsJsonObject().get("error_code").getAsString());
  }
  @Test public void ambiguousOrInvalidHostModesAreRejectedBeforeScopeResolution() throws Exception {
    for (String mode : List.of("invalid", "1", "TRUE", "", "true&new_hosts=false")) {
      var response = send("java_runtimes/options?new_hosts=" + mode, null);
      assertEquals(400, response.statusCode());
      assertEquals("POLICY_INVALID", JsonParser.parseString(response.body()).getAsJsonObject().get("error_code").getAsString());
    }
    verifyNoInteractions(preparation);
  }
  @Test public void newHostPublicationPreservesExplicitClusterScope() throws Exception {
    when(preparation.create("a", operation, "java11", "intent-1", List.of("n1"), true)).thenReturn(124L);
    String body = plan().replace("\"hosts\"", "\"cluster_name\":\"a\",\"new_hosts\":true,\"hosts\"");
    var response = send("java_runtimes/preparations", body);
    assertEquals(202, response.statusCode());
    assertEquals(124L, JsonParser.parseString(response.body()).getAsJsonObject().get("request_id").getAsLong());
    verify(preparation).create("a", operation, "java11", "intent-1", List.of("n1"), true);
    verify(preparation, never()).create(any(), any(), any(), any(), any());
  }
}
