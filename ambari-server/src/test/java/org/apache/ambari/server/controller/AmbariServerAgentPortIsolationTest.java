/*
 * Licensed to the Apache Software Foundation (ASF) under one
 * or more contributor license agreements.  See the NOTICE file
 * distributed with this work for additional information
 * regarding copyright ownership.  The ASF licenses this file
 * to you under the Apache License, Version 2.0 (the
 * "License"); you may not use this file except in compliance
 * with the License.  You may obtain a copy of the License at
 *
 *     http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */
package org.apache.ambari.server.controller;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertInstanceOf;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

import java.io.IOException;
import java.io.InputStream;
import java.lang.reflect.Field;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.KeyStore;
import java.time.Duration;
import java.util.Arrays;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.TimeUnit;
import java.util.stream.Collectors;

import javax.net.ssl.KeyManager;
import javax.net.ssl.KeyManagerFactory;
import javax.net.ssl.SSLContext;
import javax.net.ssl.TrustManagerFactory;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.ServletRequest;
import jakarta.servlet.ServletResponse;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;

import org.apache.ambari.server.api.AmbariPersistFilter;
import org.apache.ambari.server.api.GsonJsonProvider;
import org.apache.ambari.server.api.MpackJsonProvider;
import org.apache.ambari.server.api.rest.BootStrapResource;
import org.apache.ambari.server.api.rest.HealthCheck;
import org.apache.ambari.server.api.rest.KdcServerReachabilityCheck;
import org.apache.ambari.server.api.services.BlueprintService;
import org.apache.ambari.server.api.services.ClusterService;
import org.apache.ambari.server.api.services.KeyService;
import org.apache.ambari.server.api.services.MpackExceptionMapper;
import org.apache.ambari.server.api.services.PersistKeyValueService;
import org.apache.ambari.server.configuration.Configuration;
import org.apache.ambari.server.security.CertificateManager;
import org.apache.ambari.server.security.SignCertResponse;
import org.apache.ambari.server.security.unsecured.rest.AgentServerReachability;
import org.apache.ambari.server.security.unsecured.rest.CertificateDownload;
import org.apache.ambari.server.security.unsecured.rest.CertificateSign;
import org.apache.ambari.server.security.unsecured.rest.ConnectionInfo;
import org.eclipse.jetty.server.HttpConfiguration;
import org.eclipse.jetty.server.HttpConnectionFactory;
import org.eclipse.jetty.server.SecureRequestCustomizer;
import org.eclipse.jetty.server.Server;
import org.eclipse.jetty.server.ServerConnector;
import org.eclipse.jetty.server.SslConnectionFactory;
import org.eclipse.jetty.util.ssl.SslContextFactory;
import org.glassfish.jersey.jackson.JacksonFeature;
import org.glassfish.jersey.server.ResourceConfig;
import org.glassfish.jersey.server.ServerProperties;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.web.context.support.GenericWebApplicationContext;
import org.springframework.web.servlet.DispatcherServlet;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;

public class AmbariServerAgentPortIsolationTest {
  private static final String CA_PEM = "-----BEGIN CERTIFICATE-----\nTEST_CA_PEM\n-----END CERTIFICATE-----";
  private static final String SIGN_REQUEST = "{\"csr\":\"TEST_CSR\",\"passphrase\":\"test-secret\"}";

  private Server server;
  private final Map<Field, Object> originalStaticState = new LinkedHashMap<>();

  @TempDir
  private Path temporaryDirectory;

  @AfterEach
  public void stopServerAndRestoreStaticState() throws Exception {
    try {
      if (server != null) {
        server.stop();
      }
    } finally {
      for (Map.Entry<Field, Object> entry : originalStaticState.entrySet()) {
        entry.getKey().set(null, entry.getValue());
      }
    }
  }

  @Test
  public void agentCertResourceConfigOnlyRegistersEnrollmentResources() {
    ResourceConfig config = AmbariServer.createAgentCertResourceConfig();
    Set<Class<?>> registeredClasses = config.getClasses();
    Set<Class<?>> resourceClasses = registeredClasses.stream()
        .filter(type -> type.isAnnotationPresent(jakarta.ws.rs.Path.class))
        .collect(Collectors.toSet());

    assertEquals(Set.of(AgentServerReachability.class, CertificateDownload.class,
        CertificateSign.class, ConnectionInfo.class), resourceClasses);
    assertTrue(config.isRegistered(GsonJsonProvider.class));
    assertTrue(config.isRegistered(JacksonFeature.class));
    for (Class<?> type : registeredClasses) {
      assertFalse(type.getName().startsWith("org.apache.ambari.server.api.rest"), type.getName());
      assertFalse(type.getName().startsWith("org.apache.ambari.server.api.services"), type.getName());
    }
    for (Class<?> type : List.of(BootStrapResource.class, HealthCheck.class, KdcServerReachabilityCheck.class,
        ClusterService.class, BlueprintService.class, KeyService.class, PersistKeyValueService.class)) {
      assertFalse(config.isRegistered(type), type.getName());
      assertFalse(registeredClasses.contains(type), type.getName());
    }
    assertTrue(providerPackages(config).isEmpty(), "Enrollment must not configure package scanning");
  }

  @Test
  public void clientApiResourceConfigDoesNotScanParentApiPackage() {
    ResourceConfig config = AmbariServer.createClientApiResourceConfig();
    Set<Class<?>> discovered = config.getClasses();

    for (Class<?> type : List.of(BootStrapResource.class, HealthCheck.class, ClusterService.class,
        BlueprintService.class, KeyService.class, PersistKeyValueService.class, GsonJsonProvider.class,
        MpackJsonProvider.class, MpackExceptionMapper.class)) {
      assertTrue(discovered.contains(type), type.getName());
    }
    assertTrue(config.isRegistered(GsonJsonProvider.class));
    assertTrue(config.isRegistered(MpackJsonProvider.class));
    assertTrue(config.isRegistered(JacksonFeature.class));
    Set<String> scannedPackages = providerPackages(config);
    assertEquals(Set.of("org.apache.ambari.server.api.rest", "org.apache.ambari.server.api.services",
        "org.apache.ambari.eventdb.webservice"), scannedPackages);
    assertFalse(scannedPackages.contains("org.apache.ambari.server.api"));
  }

  @Test
  public void isolatesOneWayEnrollmentAndTwoWayStompAcrossConnectors() throws Exception {
    char[] password = UUID.randomUUID().toString().toCharArray();
    KeyStore keyStore = createKeyStore(password);
    server = new Server();
    ServerConnector oneWayConnector = httpsConnector(keyStore, password,
        AmbariServer.AGENT_ONE_WAY_CONNECTOR_NAME, false);
    ServerConnector twoWayConnector = httpsConnector(keyStore, password,
        AmbariServer.AGENT_TWO_WAY_CONNECTOR_NAME, true);
    server.addConnector(oneWayConnector);
    server.addConnector(twoWayConnector);

    CertificateManager certificateManager = mock(CertificateManager.class);
    when(certificateManager.getCACertificateChainContent()).thenReturn(CA_PEM);
    SignCertResponse signedCertificate = new SignCertResponse();
    signedCertificate.setResult(SignCertResponse.OK_STATUS);
    signedCertificate.setSignedCa("SIGNED_CERT_PEM");
    when(certificateManager.signAgentCrt("agent.example.com", "TEST_CSR", "test-secret"))
        .thenReturn(signedCertificate);
    RecordingPersistFilter persistFilter = new RecordingPersistFilter();
    configureAgentHandlers(certificateManager, persistFilter, true);
    server.start();

    HttpClient reachabilityClient = oneWayHttpsClient(keyStore);
    for (String path : List.of("/ca", "/ca/")) {
      HttpResponse<String> response = send(reachabilityClient, oneWayConnector, "https", "GET", path);
      assertEquals(200, response.statusCode(), path);
      assertEquals("", response.body(), path);
    }

    HttpClient client = httpsClient(keyStore, password);
    for (String path : List.of("/cert/ca", "/cert/ca/")) {
      HttpResponse<String> response = send(client, oneWayConnector, "https", "GET", path);
      assertEquals(200, response.statusCode(), path);
      assertTrue(response.body().contains(CA_PEM), path);
    }

    HttpResponse<String> connectionInfo = send(client, oneWayConnector, "https", "GET", "/connection_info");
    assertEquals(200, connectionInfo.statusCode());
    JsonObject connectionJson = JsonParser.parseString(connectionInfo.body()).getAsJsonObject();
    assertEquals("true", connectionJson.get("security.server.two_way_ssl").getAsString());

    HttpResponse<String> signed = send(client, oneWayConnector, "https", "POST", "/certs/agent.example.com");
    assertEquals(200, signed.statusCode());
    JsonObject signedJson = JsonParser.parseString(signed.body()).getAsJsonObject();
    assertEquals(SignCertResponse.OK_STATUS, signedJson.get("result").getAsString());
    assertEquals("SIGNED_CERT_PEM", signedJson.get("signedCa").getAsString());
    verify(certificateManager).signAgentCrt("agent.example.com", "TEST_CSR", "test-secret");

    for (String path : List.of("/check", "/agent/v1/check", "/clusters", "/blueprints", "/keys/1",
        "/persist/", "/resources/foo", "/agent/stomp/v1", "/ca/extra", "/cert/ca/extra")) {
      assertEquals(403, send(client, oneWayConnector, "https", "GET", path).statusCode(), "one-way GET " + path);
    }
    assertEquals(403, send(client, oneWayConnector, "https", "POST", "/bootstrap").statusCode());
    assertTrue(persistFilter.paths.isEmpty(), "One-way requests must not invoke the two-way persistence filter");

    HttpResponse<String> stomp = send(client, twoWayConnector, "https", "GET", "/agent/stomp/v1");
    assertEquals(200, stomp.statusCode());
    assertEquals("STOMP_OK", stomp.body());
    assertEquals(Set.of("/agent/stomp/v1"), persistFilter.paths);

    for (String path : List.of("/check", "/agent/v1/check", "/bootstrap/hosts", "/clusters", "/blueprints",
        "/keys/1", "/persist/", "/agent/v1/bootstrap", "/agent/v1/clusters", "/ca", "/ca/",
        "/cert/ca", "/connection_info")) {
      assertEquals(404, send(client, twoWayConnector, "https", "GET", path).statusCode(), "two-way GET " + path);
    }
    for (String path : List.of("/bootstrap", "/certs/agent.example.com")) {
      assertEquals(404, send(client, twoWayConnector, "https", "POST", path).statusCode(), "two-way POST " + path);
    }
    verify(certificateManager).signAgentCrt("agent.example.com", "TEST_CSR", "test-secret");
  }

  @Test
  public void rejectsClientRestApiOnTwoWayConnectorWhenMutualTlsIsDisabled() throws Exception {
    char[] password = UUID.randomUUID().toString().toCharArray();
    KeyStore keyStore = createKeyStore(password);
    server = new Server();
    ServerConnector twoWayConnector = httpsConnector(keyStore, password,
        AmbariServer.AGENT_TWO_WAY_CONNECTOR_NAME, false);
    server.addConnector(twoWayConnector);
    CertificateManager certificateManager = mock(CertificateManager.class);
    configureAgentHandlers(certificateManager, new RecordingPersistFilter(), false);
    server.start();

    HttpClient client = oneWayHttpsClient(keyStore);
    for (String path : List.of("/check", "/agent/v1/check", "/clusters", "/blueprints", "/keys/1",
        "/persist/", "/ca", "/ca/", "/cert/ca", "/connection_info")) {
      assertEquals(404, send(client, twoWayConnector, "https", "GET", path).statusCode(), "two-way GET " + path);
    }
    for (String path : List.of("/bootstrap", "/certs/agent.example.com")) {
      assertEquals(404, send(client, twoWayConnector, "https", "POST", path).statusCode(), "two-way POST " + path);
    }

    HttpResponse<String> stomp = send(client, twoWayConnector, "https", "GET", "/agent/stomp/v1");
    assertEquals(200, stomp.statusCode());
    assertEquals("STOMP_OK", stomp.body());
    verifyNoInteractions(certificateManager);
  }

  @Test
  public void rejectsPlainHttpEnrollmentOnOneWayConnector() throws Exception {
    server = new Server();
    ServerConnector oneWayConnector = new ServerConnector(server);
    oneWayConnector.setHost("127.0.0.1");
    oneWayConnector.setPort(0);
    oneWayConnector.setName(AmbariServer.AGENT_ONE_WAY_CONNECTOR_NAME);
    server.addConnector(oneWayConnector);
    CertificateManager certificateManager = mock(CertificateManager.class);
    configureAgentHandlers(certificateManager, new RecordingPersistFilter(), true);
    server.start();

    HttpClient client = HttpClient.newHttpClient();
    for (String path : List.of("/ca", "/ca/", "/cert/ca")) {
      assertEquals(403, send(client, oneWayConnector, "http", "GET", path).statusCode(), path);
    }
    verifyNoInteractions(certificateManager);
  }

  private Set<String> providerPackages(ResourceConfig config) {
    Object value = config.getProperty(ServerProperties.PROVIDER_PACKAGES);
    if (value == null) {
      return Set.of();
    }
    String[] packages = value instanceof String[] ? (String[]) value
        : new String[] {assertInstanceOf(String.class, value)};
    return Arrays.stream(packages).flatMap(name -> Arrays.stream(name.split("[,;\\s]+")))
        .filter(name -> !name.isEmpty()).collect(Collectors.toSet());
  }

  private void configureAgentHandlers(CertificateManager certificateManager, RecordingPersistFilter persistFilter,
      boolean twoWaySsl) throws Exception {
    Configuration configs = mock(Configuration.class);
    when(configs.isAgentApiGzipped()).thenReturn(true);
    when(configs.isApiGzipped()).thenReturn(true);
    when(configs.getApiGzipMinSize()).thenReturn("1024");
    when(configs.getStompMaxIncomingMessageSize()).thenReturn(65536);
    when(configs.isTwoWaySsl()).thenReturn(twoWaySsl);

    preserveStaticField(CertificateDownload.class, "certMan");
    preserveStaticField(CertificateSign.class, "certMan");
    preserveStaticField(ConnectionInfo.class, "conf");
    // ConnectionInfo.init mutates a static map; keep other tests' map and dependencies intact.
    preserveStaticField(ConnectionInfo.class, "response").set(null, new HashMap<String, String>());
    CertificateDownload.init(certificateManager);
    CertificateSign.init(certificateManager);
    ConnectionInfo.init(configs);

    DispatcherServlet dispatcher = new DispatcherServlet(new GenericWebApplicationContext()) {
      @Override
      protected void service(HttpServletRequest request, HttpServletResponse response) throws IOException {
        response.setStatus(HttpServletResponse.SC_OK);
        response.setContentType("text/plain");
        response.getWriter().write("STOMP_OK");
      }
    };
    AmbariServer ambariServer = new AmbariServer();
    ambariServer.configs = configs;
    server.setHandler(ambariServer.configureAgentServerHandlers(
        new GenericWebApplicationContext(), dispatcher, persistFilter));
  }

  private Field preserveStaticField(Class<?> owner, String name) throws Exception {
    Field field = owner.getDeclaredField(name);
    field.setAccessible(true);
    originalStaticState.put(field, field.get(null));
    return field;
  }

  private KeyStore createKeyStore(char[] password) throws Exception {
    Path keyStorePath = temporaryDirectory.resolve("ambari-test.p12");
    Path keytoolOutput = temporaryDirectory.resolve("keytool-output.txt");
    ProcessBuilder builder = new ProcessBuilder(
        Path.of(System.getProperty("java.home"), "bin", "keytool").toString(),
        "-genkeypair", "-alias", "ambari-test", "-keyalg", "RSA", "-keysize", "2048",
        "-dname", "CN=localhost", "-ext", "SAN=DNS:localhost,IP:127.0.0.1",
        "-validity", "1", "-storetype", "PKCS12", "-keystore", keyStorePath.toString(),
        "-storepass:env", "AMBARI_TEST_KEYSTORE_PASSWORD", "-noprompt");
    builder.environment().put("AMBARI_TEST_KEYSTORE_PASSWORD", new String(password));
    Process keytool = builder.redirectErrorStream(true).redirectOutput(keytoolOutput.toFile()).start();
    try {
      assertTrue(keytool.waitFor(30, TimeUnit.SECONDS), "keytool timed out");
      assertEquals(0, keytool.exitValue(), Files.readString(keytoolOutput));
    } finally {
      if (keytool.isAlive()) {
        keytool.destroyForcibly();
        keytool.waitFor(5, TimeUnit.SECONDS);
      }
    }
    KeyStore keyStore = KeyStore.getInstance("PKCS12");
    try (InputStream input = Files.newInputStream(keyStorePath)) {
      keyStore.load(input, password);
    }
    assertTrue(keyStore.isKeyEntry("ambari-test"));
    return keyStore;
  }

  private ServerConnector httpsConnector(KeyStore keyStore, char[] password, String name, boolean needClientAuth) {
    SslContextFactory.Server ssl = new SslContextFactory.Server();
    ssl.setKeyStore(keyStore);
    ssl.setKeyStorePassword(new String(password));
    ssl.setTrustStore(keyStore);
    ssl.setNeedClientAuth(needClientAuth);
    HttpConfiguration https = new HttpConfiguration();
    https.addCustomizer(new SecureRequestCustomizer());
    ServerConnector connector = new ServerConnector(server,
        new SslConnectionFactory(ssl, "http/1.1"), new HttpConnectionFactory(https));
    connector.setHost("127.0.0.1");
    connector.setPort(0);
    connector.setName(name);
    return connector;
  }

  private HttpClient httpsClient(KeyStore keyStore, char[] password) throws Exception {
    TrustManagerFactory trust = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
    trust.init(keyStore);
    KeyManagerFactory keys = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm());
    keys.init(keyStore, password);
    SSLContext ssl = SSLContext.getInstance("TLS");
    ssl.init(keys.getKeyManagers(), trust.getTrustManagers(), null);
    return HttpClient.newBuilder().sslContext(ssl).connectTimeout(Duration.ofSeconds(10))
        .version(HttpClient.Version.HTTP_1_1).build();
  }

  private HttpClient oneWayHttpsClient(KeyStore trustStore) throws Exception {
    TrustManagerFactory trust = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
    trust.init(trustStore);
    SSLContext ssl = SSLContext.getInstance("TLS");
    ssl.init(new KeyManager[0], trust.getTrustManagers(), null);
    return HttpClient.newBuilder().sslContext(ssl).connectTimeout(Duration.ofSeconds(10))
        .version(HttpClient.Version.HTTP_1_1).build();
  }

  private HttpResponse<String> send(HttpClient client, ServerConnector connector, String scheme,
      String method, String path) throws Exception {
    HttpRequest.Builder request = HttpRequest.newBuilder(
        URI.create(scheme + "://127.0.0.1:" + connector.getLocalPort() + path))
        .timeout(Duration.ofSeconds(10));
    if ("POST".equals(method)) {
      request.header("Content-Type", "application/json").POST(HttpRequest.BodyPublishers.ofString(SIGN_REQUEST));
    } else {
      request.GET();
    }
    return client.send(request.build(), HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
  }

  private static class RecordingPersistFilter extends AmbariPersistFilter {
    private final Set<String> paths = ConcurrentHashMap.newKeySet();

    private RecordingPersistFilter() {
      super(null);
    }

    @Override
    public void doFilter(ServletRequest request, ServletResponse response, FilterChain chain)
        throws IOException, ServletException {
      paths.add(((HttpServletRequest) request).getRequestURI());
      chain.doFilter(request, response);
    }
  }
}
