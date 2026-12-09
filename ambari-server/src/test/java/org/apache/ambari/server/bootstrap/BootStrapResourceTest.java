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

package org.apache.ambari.server.bootstrap;

import static org.mockito.Matchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

import java.io.IOException;
import java.lang.reflect.Field;
import java.net.ServerSocket;
import java.util.ArrayList;
import java.util.List;

import jakarta.ws.rs.client.Entity;
import jakarta.ws.rs.client.WebTarget;
import jakarta.ws.rs.container.ContainerRequestFilter;
import jakarta.ws.rs.container.ContainerResponseFilter;
import jakarta.ws.rs.core.MediaType;
import jakarta.ws.rs.core.Response;

import org.apache.ambari.server.api.rest.BootStrapResource;
import org.apache.ambari.server.bootstrap.BSResponse.BSRunStat;
import org.apache.ambari.server.bootstrap.BootStrapStatus.BSStat;
import org.apache.ambari.server.security.TestAuthenticationFactory;
import org.glassfish.jersey.server.ResourceConfig;
import org.glassfish.jersey.test.DeploymentContext;
import org.glassfish.jersey.test.JerseyTest;
import org.junit.Test;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;

import com.fasterxml.jackson.databind.JsonNode;
import com.google.inject.AbstractModule;
import com.google.inject.Guice;
import com.google.inject.Injector;

import junit.framework.Assert;

/**
 *  Testing bootstrap API.
 */
public class BootStrapResourceTest extends JerseyTest {

  static String PACKAGE_NAME = "org.apache.ambari.server.api.rest";
  private static final Logger LOG = LoggerFactory.getLogger(BootStrapResourceTest.class);
  Injector injector;
  BootStrapImpl bsImpl;
  private BootStrapImpl previousBsImpl;
  private volatile Authentication authentication;

  @Override
  protected ResourceConfig configure() {
    ResourceConfig config = new ResourceConfig();
    config.packages(PACKAGE_NAME);
    // Install the test principal on Jersey's request thread.
    config.register((ContainerRequestFilter) request -> {
      SecurityContextHolder.clearContext();
      SecurityContextHolder.getContext().setAuthentication(authentication);
    });
    config.register((ContainerResponseFilter) (request, response) -> SecurityContextHolder.clearContext());
    DeploymentContext.builder(config).build();
    return config;
  }

  public class MockModule extends AbstractModule {
    @Override
    protected void configure() {
      bsImpl = mock(BootStrapImpl.class);
      when(bsImpl.getStatus(0)).thenReturn(generateDummyBSStatus());
      when(bsImpl.runBootStrap(any(SshHostInfo.class))).thenReturn(generateBSResponse());
      bind(BootStrapImpl.class).toInstance(bsImpl);
      requestStaticInjection(BootStrapResource.class);
    }
  }

  @Override
  public void setUp() throws Exception {
    Field field = BootStrapResource.class.getDeclaredField("bsImpl");
    field.setAccessible(true);
    previousBsImpl = (BootStrapImpl) field.get(null);
    authenticate(TestAuthenticationFactory.createAdministrator());
    super.setUp();
    injector = Guice.createInjector(new MockModule());
  }

  @Override
  public void tearDown() throws Exception {
    try {
      super.tearDown();
    } finally {
      BootStrapResource.init(previousBsImpl);
      authentication = null;
      SecurityContextHolder.clearContext();
    }
  }

  protected int getPort(int defaultPort) {
    // Find a free port
    try (ServerSocket socket = new ServerSocket(0)) {
      return socket.getLocalPort();
    } catch (IOException e) {
      // Ignore
    }
    return defaultPort;
  }

  protected SshHostInfo createDummySshInfo() {
    SshHostInfo sshInfo = new SshHostInfo();
    sshInfo.setSshKey("awesome");
    ArrayList<String> hosts = new ArrayList<>();
    hosts.add("host1");
    sshInfo.setHosts(hosts);
    sshInfo.setVerbose(true);
    return sshInfo;
  }

  protected BSResponse generateBSResponse() {
    BSResponse response = new BSResponse();
    response.setLog("Logging");
    response.setRequestId(1);
    response.setStatus(BSRunStat.OK);
    return response;
  }

  protected BootStrapStatus generateDummyBSStatus() {
    BootStrapStatus status = new BootStrapStatus();
    status.setLog("Logging ");
    status.setStatus(BSStat.ERROR);
    status.setHostsStatus(new ArrayList<>());
    return status;
  }

  @Test
  public void bootStrapGet() {
    WebTarget webTarget = target("/bootstrap/0");
    BootStrapStatus status = webTarget.request(MediaType.APPLICATION_JSON)
            .get(BootStrapStatus.class);
    LOG.info("GET Response from the API " + status.getLog() + " " +
            status.getStatus());
    Assert.assertEquals(BSStat.ERROR, status.getStatus());
  }

  @Test
  public void bootStrapPost() {
    WebTarget webTarget = target("/bootstrap");
    JsonNode object = webTarget.request(MediaType.APPLICATION_JSON)
            .post(Entity.json(createDummySshInfo()), JsonNode.class);
    Assert.assertEquals("OK", object.get("status").asText());
  }

  @Test
  public void bootStrapHostsGet() {
    when(bsImpl.getHostInfo(null)).thenReturn(List.of(createHostStatus()));
    JsonNode hosts = target("/bootstrap/hosts").request(MediaType.APPLICATION_JSON).get(JsonNode.class);
    Assert.assertEquals("host1", hosts.get(0).get("hostName").asText());
    verify(bsImpl).getHostInfo(null);
  }

  @Test
  public void bootStrapHostsPost() {
    SshHostInfo info = createDummySshInfo();
    when(bsImpl.getHostInfo(info.getHosts())).thenReturn(List.of(createHostStatus()));
    JsonNode hosts = target("/bootstrap/hosts").request(MediaType.APPLICATION_JSON)
        .post(Entity.json(info), JsonNode.class);
    Assert.assertEquals("host1", hosts.get(0).get("hostName").asText());
    verify(bsImpl).getHostInfo(info.getHosts());
  }

  @Test
  public void unauthenticatedRequestsAreRejected() {
    authenticate(null);
    assertAllEndpointsRejected(Response.Status.UNAUTHORIZED);
  }

  @Test
  public void unauthenticatedAdministratorIsRejected() {
    Authentication administrator = TestAuthenticationFactory.createAdministrator();
    administrator.setAuthenticated(false);
    authenticate(administrator);
    assertAllEndpointsRejected(Response.Status.UNAUTHORIZED);
  }

  @Test
  public void clusterUserRequestsAreRejected() {
    authenticate(TestAuthenticationFactory.createClusterUser());
    assertAllEndpointsRejected(Response.Status.FORBIDDEN);
  }

  private void authenticate(Authentication principal) {
    authentication = principal;
    SecurityContextHolder.getContext().setAuthentication(principal);
  }

  private void assertAllEndpointsRejected(Response.Status expected) {
    try (Response response = target("/bootstrap").request(MediaType.APPLICATION_JSON)
        .post(Entity.json(createDummySshInfo()))) {
      Assert.assertEquals(expected.getStatusCode(), response.getStatus());
    }
    try (Response response = target("/bootstrap/0").request(MediaType.APPLICATION_JSON).get()) {
      Assert.assertEquals(expected.getStatusCode(), response.getStatus());
    }
    try (Response response = target("/bootstrap/hosts").request(MediaType.APPLICATION_JSON).get()) {
      Assert.assertEquals(expected.getStatusCode(), response.getStatus());
    }
    try (Response response = target("/bootstrap/hosts").request(MediaType.APPLICATION_JSON)
        .post(Entity.json(createDummySshInfo()))) {
      Assert.assertEquals(expected.getStatusCode(), response.getStatus());
    }
    verifyNoInteractions(bsImpl);
  }

  private BSHostStatus createHostStatus() {
    BSHostStatus status = new BSHostStatus();
    status.setHostName("host1");
    return status;
  }
}
