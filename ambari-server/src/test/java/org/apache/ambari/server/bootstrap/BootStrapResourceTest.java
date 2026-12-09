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
import static org.mockito.Mockito.verifyZeroInteractions;
import static org.mockito.Mockito.when;

import java.io.IOException;
import java.lang.reflect.Field;
import java.net.ServerSocket;
import java.util.ArrayList;
import java.util.Collections;

import javax.ws.rs.core.MediaType;
import javax.ws.rs.core.Response;

import org.apache.ambari.server.api.rest.BootStrapResource;
import org.apache.ambari.server.bootstrap.BSResponse.BSRunStat;
import org.apache.ambari.server.bootstrap.BootStrapStatus.BSStat;
import org.apache.ambari.server.security.TestAuthenticationFactory;
import org.codehaus.jettison.json.JSONException;
import org.codehaus.jettison.json.JSONObject;
import org.junit.Test;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;

import com.google.inject.AbstractModule;
import com.google.inject.Guice;
import com.google.inject.Injector;
import com.sun.jersey.api.client.ClientResponse;
import com.sun.jersey.api.client.UniformInterfaceException;
import com.sun.jersey.api.client.WebResource;
import com.sun.jersey.api.core.ResourceConfig;
import com.sun.jersey.spi.container.ContainerRequest;
import com.sun.jersey.spi.container.ContainerRequestFilter;
import com.sun.jersey.spi.container.ContainerResponse;
import com.sun.jersey.spi.container.ContainerResponseFilter;
import com.sun.jersey.spi.container.servlet.ServletContainer;
import com.sun.jersey.test.framework.JerseyTest;
import com.sun.jersey.test.framework.WebAppDescriptor;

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

  public static class TestAuthenticationFilter implements ContainerRequestFilter, ContainerResponseFilter {
    private static volatile Authentication authentication;

    @Override
    public ContainerRequest filter(ContainerRequest request) {
      SecurityContextHolder.clearContext();
      SecurityContextHolder.getContext().setAuthentication(authentication);
      return request;
    }

    @Override
    public ContainerResponse filter(ContainerRequest request, ContainerResponse response) {
      SecurityContextHolder.clearContext();
      return response;
    }
  }

  public BootStrapResourceTest() {
    super(new WebAppDescriptor.Builder(PACKAGE_NAME).servletClass(ServletContainer.class)
        .initParam(ResourceConfig.PROPERTY_CONTAINER_REQUEST_FILTERS, TestAuthenticationFilter.class.getName())
        .initParam(ResourceConfig.PROPERTY_CONTAINER_RESPONSE_FILTERS, TestAuthenticationFilter.class.getName())
        .build());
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
    TestAuthenticationFilter.authentication = TestAuthenticationFactory.createAdministrator();
    super.setUp();
    injector = Guice.createInjector(new MockModule());
  }

  @Override
  public void tearDown() throws Exception {
    try {
      super.tearDown();
    } finally {
      BootStrapResource.init(previousBsImpl);
      TestAuthenticationFilter.authentication = null;
      SecurityContextHolder.clearContext();
    }
  }

  @Override
  protected int getPort(int defaultPort) {
    // Find a free port
    try (ServerSocket socket = new ServerSocket(0)) {
      return socket.getLocalPort();
    } catch (IOException e) {
      // Ignore
    }
    return defaultPort;
  }

  protected JSONObject createDummySshInfo() throws JSONException {
    JSONObject json = new JSONObject();
    json.put("sshkey", "awesome");
    json.put("hosts", new ArrayList<String>());
    return json;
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
  public void bootStrapGet() throws UniformInterfaceException, JSONException {
    WebResource webResource = resource();
    BootStrapStatus status = webResource.path("/bootstrap/0").type(
        MediaType.APPLICATION_JSON)
        .get(BootStrapStatus.class);
    LOG.info("GET Response from the API " + status.getLog() + " " +
        status.getStatus());
    Assert.assertEquals(status.getStatus(), BSStat.ERROR);
  }

  @Test
  public void bootStrapPost() throws UniformInterfaceException, JSONException {
    WebResource webResource = resource();
    JSONObject object = webResource.path("/bootstrap").type(
        MediaType.APPLICATION_JSON).post(JSONObject.class, createDummySshInfo());

    Assert.assertEquals("OK", object.get("status"));
  }

  @Test
  public void bootStrapHostsGet() throws Exception {
    when(bsImpl.getHostInfo(null)).thenReturn(Collections.singletonList(createHostStatus()));
    String hosts = resource().path("/bootstrap/hosts").accept(MediaType.APPLICATION_JSON).get(String.class);
    Assert.assertTrue(hosts.contains("host1"));
    verify(bsImpl).getHostInfo(null);
  }

  @Test
  public void bootStrapHostsPost() throws Exception {
    when(bsImpl.getHostInfo(Collections.emptyList())).thenReturn(Collections.singletonList(createHostStatus()));
    String hosts = resource().path("/bootstrap/hosts").type(MediaType.APPLICATION_JSON)
        .accept(MediaType.APPLICATION_JSON).post(String.class, createDummySshInfo());
    Assert.assertTrue(hosts.contains("host1"));
    verify(bsImpl).getHostInfo(Collections.emptyList());
  }

  @Test
  public void unauthenticatedRequestsAreRejected() throws Exception {
    TestAuthenticationFilter.authentication = null;
    assertAllEndpointsRejected(Response.Status.UNAUTHORIZED);
  }

  @Test
  public void unauthenticatedAdministratorIsRejected() throws Exception {
    Authentication administrator = TestAuthenticationFactory.createAdministrator();
    administrator.setAuthenticated(false);
    TestAuthenticationFilter.authentication = administrator;
    assertAllEndpointsRejected(Response.Status.UNAUTHORIZED);
  }

  @Test
  public void clusterUserRequestsAreRejected() throws Exception {
    TestAuthenticationFilter.authentication = TestAuthenticationFactory.createClusterUser();
    assertAllEndpointsRejected(Response.Status.FORBIDDEN);
  }

  @Test
  public void clusterAdministratorCanBootstrapHosts() throws Exception {
    TestAuthenticationFilter.authentication = TestAuthenticationFactory.createClusterAdministrator();
    bootStrapGet();
    bootStrapPost();
    bootStrapHostsGet();
    bootStrapHostsPost();
  }

  private void assertAllEndpointsRejected(Response.Status expected) throws Exception {
    for (String path : new String[] {"/bootstrap", "/bootstrap/hosts"}) {
      ClientResponse response = resource().path(path).type(MediaType.APPLICATION_JSON)
          .post(ClientResponse.class, createDummySshInfo());
      try {
        Assert.assertEquals(expected.getStatusCode(), response.getStatus());
      } finally {
        response.close();
      }
    }
    for (String path : new String[] {"/bootstrap/0", "/bootstrap/hosts"}) {
      ClientResponse response = resource().path(path).get(ClientResponse.class);
      try {
        Assert.assertEquals(expected.getStatusCode(), response.getStatus());
      } finally {
        response.close();
      }
    }
    verifyZeroInteractions(bsImpl);
  }

  private BSHostStatus createHostStatus() {
    BSHostStatus status = new BSHostStatus();
    status.setHostName("host1");
    return status;
  }
}
