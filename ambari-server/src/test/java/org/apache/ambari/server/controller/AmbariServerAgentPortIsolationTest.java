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

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;
import static org.junit.Assert.fail;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyZeroInteractions;
import static org.mockito.Mockito.when;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.lang.reflect.Field;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.security.KeyStore;
import java.util.Arrays;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.TimeUnit;
import java.util.stream.Collectors;
import java.util.zip.GZIPInputStream;

import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.KeyManager;
import javax.net.ssl.KeyManagerFactory;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLException;
import javax.net.ssl.TrustManagerFactory;
import javax.servlet.FilterChain;
import javax.servlet.ServletException;
import javax.servlet.ServletRequest;
import javax.servlet.ServletResponse;
import javax.servlet.http.HttpServletRequest;
import javax.servlet.http.HttpServletResponse;

import org.apache.ambari.server.api.AmbariPersistFilter;
import org.apache.ambari.server.api.GsonJsonProvider;
import org.apache.ambari.server.api.rest.BootStrapResource;
import org.apache.ambari.server.api.rest.HealthCheck;
import org.apache.ambari.server.api.rest.KdcServerReachabilityCheck;
import org.apache.ambari.server.api.services.BlueprintService;
import org.apache.ambari.server.api.services.ClusterService;
import org.apache.ambari.server.api.services.KeyService;
import org.apache.ambari.server.api.services.PersistKeyValueService;
import org.apache.ambari.server.configuration.Configuration;
import org.apache.ambari.server.security.CertificateManager;
import org.apache.ambari.server.security.SignCertResponse;
import org.apache.ambari.server.security.unsecured.rest.AgentServerReachability;
import org.apache.ambari.server.security.unsecured.rest.CertificateDownload;
import org.apache.ambari.server.security.unsecured.rest.CertificateSign;
import org.apache.ambari.server.security.unsecured.rest.ConnectionInfo;
import org.eclipse.jetty.server.Handler;
import org.eclipse.jetty.server.HttpConfiguration;
import org.eclipse.jetty.server.HttpConnectionFactory;
import org.eclipse.jetty.server.SecureRequestCustomizer;
import org.eclipse.jetty.server.Server;
import org.eclipse.jetty.server.ServerConnector;
import org.eclipse.jetty.server.SslConnectionFactory;
import org.eclipse.jetty.server.handler.ContextHandlerCollection;
import org.eclipse.jetty.servlet.FilterHolder;
import org.eclipse.jetty.servlet.ServletContextHandler;
import org.eclipse.jetty.servlet.ServletHolder;
import org.eclipse.jetty.servlets.GzipFilter;
import org.eclipse.jetty.util.ssl.SslContextFactory;
import org.junit.After;
import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;
import org.springframework.web.context.support.GenericWebApplicationContext;
import org.springframework.web.servlet.DispatcherServlet;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.sun.jersey.api.core.PackagesResourceConfig;
import com.sun.jersey.api.core.ResourceConfig;
import com.sun.jersey.api.json.JSONConfiguration;

public class AmbariServerAgentPortIsolationTest {
  private static final String CA_PEM = "-----BEGIN CERTIFICATE-----\nTEST_CA_PEM\n-----END CERTIFICATE-----";
  private static final String SIGN_REQUEST = "{\"csr\":\"TEST_CSR\",\"passphrase\":\"test-secret\"}";

  private Server server;
  private final Map<Field, Object> originalStaticState = new LinkedHashMap<>();

  @Rule
  public TemporaryFolder temporaryDirectory = new TemporaryFolder();

  @After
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
    assertEquals(setOf(AgentServerReachability.class, CertificateDownload.class, CertificateSign.class,
        ConnectionInfo.class, GsonJsonProvider.class), registeredClasses);
    Set<Class<?>> resourceClasses = registeredClasses.stream()
        .filter(type -> type.isAnnotationPresent(javax.ws.rs.Path.class))
        .collect(Collectors.toSet());

    assertEquals(setOf(AgentServerReachability.class, CertificateDownload.class,
        CertificateSign.class, ConnectionInfo.class), resourceClasses);
    assertTrue(config.getClasses().contains(GsonJsonProvider.class));
    assertEquals(Boolean.TRUE, config.getFeatures().get(JSONConfiguration.FEATURE_POJO_MAPPING));
    for (Class<?> type : registeredClasses) {
      assertFalse(type.getName(), type.getName().startsWith("org.apache.ambari.server.api.rest"));
      assertFalse(type.getName(), type.getName().startsWith("org.apache.ambari.server.api.services"));
    }
    for (Class<?> type : Arrays.asList(BootStrapResource.class, HealthCheck.class, KdcServerReachabilityCheck.class,
        ClusterService.class, BlueprintService.class, KeyService.class, PersistKeyValueService.class)) {
      assertFalse(type.getName(), config.getClasses().contains(type));
      assertFalse(type.getName(), registeredClasses.contains(type));
    }
    assertTrue("Enrollment must not configure package scanning", providerPackages(config).isEmpty());
  }

  @Test
  public void clientApiResourceConfigDoesNotScanParentApiPackage() {
    ResourceConfig config = AmbariServer.createClientApiResourceConfig();
    Set<Class<?>> discovered = config.getClasses();

    for (Class<?> type : Arrays.asList(BootStrapResource.class, HealthCheck.class, ClusterService.class,
        BlueprintService.class, KeyService.class, PersistKeyValueService.class, GsonJsonProvider.class)) {
      assertTrue(type.getName(), discovered.contains(type));
    }
    assertTrue(config.getClasses().contains(GsonJsonProvider.class));
    assertEquals(Boolean.TRUE, config.getFeatures().get(JSONConfiguration.FEATURE_POJO_MAPPING));
    Set<String> scannedPackages = providerPackages(config);
    assertEquals(setOf("org.apache.ambari.server.api.rest", "org.apache.ambari.server.api.services",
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

    SSLContext reachabilityClient = oneWayHttpsClient(keyStore);
    for (String path : Arrays.asList("/ca", "/ca/")) {
      TestResponse response = send(reachabilityClient, oneWayConnector, "https", "GET", path);
      assertEquals(path, 200, response.statusCode());
      assertEquals(path, "", response.body());
    }
    try {
      send(reachabilityClient, twoWayConnector, "https", "GET", "/agent/stomp/v1");
      fail("The two-way connector must require a client certificate when mutual TLS is enabled");
    } catch (SSLException expected) {
      assertTrue(persistFilter.paths.isEmpty());
    }

    SSLContext client = httpsClient(keyStore, password);
    for (String path : Arrays.asList("/cert/ca", "/cert/ca/")) {
      TestResponse response = send(client, oneWayConnector, "https", "GET", path);
      assertEquals(path, 200, response.statusCode());
      assertTrue(path, response.body().contains(CA_PEM));
    }

    TestResponse connectionInfo = send(client, oneWayConnector, "https", "GET", "/connection_info");
    assertEquals(200, connectionInfo.statusCode());
    JsonObject connectionJson = new JsonParser().parse(connectionInfo.body()).getAsJsonObject();
    assertEquals("true", connectionJson.get(Configuration.SRVR_TWO_WAY_SSL.getKey()).getAsString());

    TestResponse signed = send(client, oneWayConnector, "https", "POST", "/certs/agent.example.com");
    assertEquals(200, signed.statusCode());
    JsonObject signedJson = new JsonParser().parse(signed.body()).getAsJsonObject();
    assertEquals(SignCertResponse.OK_STATUS, signedJson.get("result").getAsString());
    assertEquals("SIGNED_CERT_PEM", signedJson.get("signedCa").getAsString());
    verify(certificateManager).signAgentCrt("agent.example.com", "TEST_CSR", "test-secret");

    for (String path : Arrays.asList("/check", "/agent/v1/check", "/clusters", "/blueprints", "/keys/1",
        "/persist/", "/resources/foo", "/agent/stomp/v1", "/ca/extra", "/cert/ca/extra")) {
      assertEquals("one-way GET " + path, 403, send(client, oneWayConnector, "https", "GET", path).statusCode());
    }
    assertEquals(403, send(client, oneWayConnector, "https", "POST", "/bootstrap").statusCode());
    assertTrue("One-way requests must not invoke the two-way persistence filter", persistFilter.paths.isEmpty());

    TestResponse stomp = send(client, twoWayConnector, "https", "GET", "/agent/stomp/v1");
    assertEquals(200, stomp.statusCode());
    assertEquals("STOMP_OK", stomp.body());
    assertEquals(setOf("/agent/stomp/v1"), persistFilter.paths);
    assertAllClientAndEnrollmentPathsAbsent(client, twoWayConnector);

    for (String path : Arrays.asList("/check", "/agent/v1/check", "/bootstrap/hosts", "/clusters", "/blueprints",
        "/keys/1", "/persist/", "/agent/v1/bootstrap", "/agent/v1/clusters", "/ca", "/ca/",
        "/cert/ca", "/connection_info")) {
      assertEquals("two-way GET " + path, 404, send(client, twoWayConnector, "https", "GET", path).statusCode());
    }
    for (String path : Arrays.asList("/bootstrap", "/certs/agent.example.com")) {
      assertEquals("two-way POST " + path, 404, send(client, twoWayConnector, "https", "POST", path).statusCode());
    }
    verify(certificateManager).signAgentCrt("agent.example.com", "TEST_CSR", "test-secret");
  }

  @Test
  public void rejectsClientRestApiOnTwoWayConnectorWhenMutualTlsIsDisabled() throws Exception {
    char[] password = UUID.randomUUID().toString().toCharArray();
    KeyStore keyStore = createKeyStore(password);
    server = new Server();
    ServerConnector oneWayConnector = httpsConnector(keyStore, password,
        AmbariServer.AGENT_ONE_WAY_CONNECTOR_NAME, false);
    ServerConnector twoWayConnector = httpsConnector(keyStore, password,
        AmbariServer.AGENT_TWO_WAY_CONNECTOR_NAME, false);
    server.addConnector(oneWayConnector);
    server.addConnector(twoWayConnector);
    CertificateManager certificateManager = mock(CertificateManager.class);
    configureAgentHandlers(certificateManager, new RecordingPersistFilter(), false);
    server.start();

    SSLContext client = oneWayHttpsClient(keyStore);
    assertEquals(200, send(client, oneWayConnector, "https", "GET", "/ca").statusCode());
    assertAllClientAndEnrollmentPathsAbsent(client, twoWayConnector);
    for (String path : Arrays.asList("/check", "/agent/v1/check", "/clusters", "/blueprints", "/keys/1",
        "/persist/", "/ca", "/ca/", "/cert/ca", "/connection_info")) {
      assertEquals("two-way GET " + path, 404, send(client, twoWayConnector, "https", "GET", path).statusCode());
    }
    for (String path : Arrays.asList("/bootstrap", "/certs/agent.example.com")) {
      assertEquals("two-way POST " + path, 404, send(client, twoWayConnector, "https", "POST", path).statusCode());
    }

    TestResponse stomp = send(client, twoWayConnector, "https", "GET", "/agent/stomp/v1");
    assertEquals(200, stomp.statusCode());
    assertEquals("STOMP_OK", stomp.body());
    verifyZeroInteractions(certificateManager);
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

    SSLContext client = null;
    for (String path : Arrays.asList("/ca", "/ca/", "/cert/ca")) {
      assertEquals(path, 403, send(client, oneWayConnector, "http", "GET", path).statusCode());
    }
    verifyZeroInteractions(certificateManager);
  }

  private void assertAllClientAndEnrollmentPathsAbsent(SSLContext client, ServerConnector connector) throws Exception {
    for (String method : new String[] {"GET", "POST", "PUT", "DELETE", "HEAD", "OPTIONS", "TRACE"}) {
      for (String path : new String[] {"/", "/check", "/bootstrap", "/bootstrap/hosts", "/kdc_check/host",
          "/clusters", "/blueprints", "/keys/1", "/persist", "/persist/key", "/api/v1/clusters",
          "/agent/v1/check", "/agent/v1/bootstrap", "/agent/v1/clusters", "/ca", "/ca/", "/cert/ca",
          "/cert/ca/", "/connection_info", "/certs/agent.example.com", "/resources/foo"}) {
        assertEquals(method + " " + path, 404, send(client, connector, "https", method, path).statusCode());
      }
    }
  }

  private Set<String> providerPackages(ResourceConfig config) {
    Object value = config.getProperty(PackagesResourceConfig.PROPERTY_PACKAGES);
    if (value == null) {
      return setOf();
    }
    String[] packages = value instanceof String[] ? (String[]) value
        : new String[] {(String) value};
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
    ContextHandlerCollection handlers = ambariServer.configureAgentServerHandlers(
        new GenericWebApplicationContext(), dispatcher, persistFilter);
    assertEquals(2, handlers.getHandlers().length);
    for (Handler handler : handlers.getHandlers()) {
      ServletContextHandler context = (ServletContextHandler) handler;
      assertEquals("/", context.getContextPath());
      assertEquals(null, context.getSessionHandler());
      assertTrue(Arrays.stream(context.getServletHandler().getFilters())
          .anyMatch(filter -> GzipFilter.class.equals(filter.getHeldClass())));
      if (Arrays.asList(context.getVirtualHosts()).contains("@" + AmbariServer.AGENT_TWO_WAY_CONNECTOR_NAME)) {
        for (ServletHolder holder : context.getServletHandler().getServlets()) {
          assertFalse(com.sun.jersey.spi.container.servlet.ServletContainer.class.isAssignableFrom(holder.getHeldClass()));
        }
      } else {
        assertEquals(0, context.getEventListeners().length);
        for (FilterHolder filter : context.getServletHandler().getFilters()) {
          assertFalse(filter.getFilter() instanceof AmbariPersistFilter);
        }
      }
    }
    server.setHandler(handlers);
  }

  private Field preserveStaticField(Class<?> owner, String name) throws Exception {
    Field field = owner.getDeclaredField(name);
    field.setAccessible(true);
    originalStaticState.put(field, field.get(null));
    return field;
  }

  private KeyStore createKeyStore(char[] password) throws Exception {
    Path keyStorePath = temporaryDirectory.getRoot().toPath().resolve("ambari-test.p12");
    Path keytoolOutput = temporaryDirectory.getRoot().toPath().resolve("keytool-output.txt");
    ProcessBuilder builder = new ProcessBuilder(
        Paths.get(System.getProperty("java.home"), "bin", "keytool").toString(),
        "-genkeypair", "-alias", "ambari-test", "-keyalg", "RSA", "-keysize", "2048",
        "-dname", "CN=localhost", "-ext", "SAN=DNS:localhost,IP:127.0.0.1",
        "-validity", "1", "-storetype", "PKCS12", "-keystore", keyStorePath.toString(),
        "-storepass:env", "AMBARI_TEST_KEYSTORE_PASSWORD", "-noprompt");
    builder.environment().put("AMBARI_TEST_KEYSTORE_PASSWORD", new String(password));
    Process keytool = builder.redirectErrorStream(true).redirectOutput(keytoolOutput.toFile()).start();
    try {
      assertTrue("keytool timed out", keytool.waitFor(30, TimeUnit.SECONDS));
      assertEquals(new String(Files.readAllBytes(keytoolOutput), StandardCharsets.UTF_8), 0, keytool.exitValue());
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
    SslContextFactory ssl = new SslContextFactory();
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

  private SSLContext httpsClient(KeyStore keyStore, char[] password) throws Exception {
    TrustManagerFactory trust = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
    trust.init(keyStore);
    KeyManagerFactory keys = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm());
    keys.init(keyStore, password);
    SSLContext ssl = SSLContext.getInstance("TLS");
    ssl.init(keys.getKeyManagers(), trust.getTrustManagers(), null);
    return ssl;
  }

  private SSLContext oneWayHttpsClient(KeyStore trustStore) throws Exception {
    TrustManagerFactory trust = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
    trust.init(trustStore);
    SSLContext ssl = SSLContext.getInstance("TLS");
    ssl.init(new KeyManager[0], trust.getTrustManagers(), null);
    return ssl;
  }

  private TestResponse send(SSLContext client, ServerConnector connector, String scheme,
      String method, String path) throws Exception {
    HttpURLConnection connection = (HttpURLConnection) new URL(
        scheme + "://127.0.0.1:" + connector.getLocalPort() + path).openConnection();
    connection.setConnectTimeout(10000);
    connection.setReadTimeout(10000);
    connection.setInstanceFollowRedirects(false);
    if (connection instanceof HttpsURLConnection) {
      ((HttpsURLConnection) connection).setSSLSocketFactory(client.getSocketFactory());
    }
    connection.setRequestMethod(method);
    connection.setRequestProperty("Accept-Encoding", "gzip");
    try {
      if ("POST".equals(method) || "PUT".equals(method)) {
        connection.setRequestProperty("Content-Type", "application/json");
        connection.setDoOutput(true);
        try (OutputStream output = connection.getOutputStream()) {
          output.write(SIGN_REQUEST.getBytes(StandardCharsets.UTF_8));
        }
      }
      int status = connection.getResponseCode();
      InputStream input = status >= 400 ? connection.getErrorStream() : connection.getInputStream();
      if (input == null) {
        return new TestResponse(status, "");
      }
      if ("gzip".equalsIgnoreCase(connection.getContentEncoding())) {
        input = new GZIPInputStream(input);
      }
      try (InputStream body = input; ByteArrayOutputStream output = new ByteArrayOutputStream()) {
        byte[] buffer = new byte[4096];
        int count;
        while ((count = body.read(buffer)) != -1) {
          output.write(buffer, 0, count);
        }
        return new TestResponse(status, new String(output.toByteArray(), StandardCharsets.UTF_8));
      }
    } finally {
      connection.disconnect();
    }
  }

  private static class TestResponse {
    private final int status;
    private final String body;

    private TestResponse(int status, String body) {
      this.status = status;
      this.body = body;
    }

    int statusCode() {
      return status;
    }

    String body() {
      return body;
    }
  }

  @SafeVarargs
  private static <T> Set<T> setOf(T... values) {
    return new HashSet<>(Arrays.asList(values));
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
