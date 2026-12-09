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

package org.apache.ambari.server.security;

import static junit.framework.Assert.assertEquals;
import static junit.framework.Assert.assertNull;
import static junit.framework.Assert.assertSame;
import static org.easymock.EasyMock.createNiceMock;

import java.io.IOException;

import jakarta.servlet.http.HttpServletResponse;

import org.apache.ambari.server.configuration.Configuration;
import org.apache.ambari.server.state.stack.OsFamily;
import org.junit.Before;
import org.junit.Test;
import org.springframework.mock.web.MockFilterChain;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;

import com.google.inject.Binder;
import com.google.inject.Guice;
import com.google.inject.Injector;
import com.google.inject.Module;

public class SecurityFilterTest {
  
  private Injector injector;

  @Before
  public void setUp() throws IOException {
    injector = Guice.createInjector(new MockModule());
    SecurityFilter.init(injector.getInstance(Configuration.class));
  }

  @Test
  public void mustFilterNonHttpsRequests() throws Exception {
    for (String path : new String[] {"/ca", "/ca/", "/cert/ca"}) {
      for (int port : new int[] {8440, 8441}) {
        MockHttpServletRequest request = getDefaultRequest();
        request.setRequestURI(path);
        request.setScheme("http");
        request.setServerPort(port);
        request.setLocalPort(port);
        assertForbidden(request);
      }
    }
  }

  @Test
  public void mustAllowEnrollmentRequests() throws Exception {
    for (String path : new String[] {
        "/ca", "/ca/", "/cert/ca", "/cert/ca/", "/connection_info", "/certs/www.andromeda-01.com"}) {
      for (int port : new int[] {8440, 8441}) {
        MockHttpServletRequest request = getDefaultRequest();
        request.setRequestURI(path);
        request.setServerPort(port);
        request.setLocalPort(port);
        assertAllowed(request);
      }
    }
  }

  @Test
  public void mustAllowCertCreationRequests() throws Exception {
    MockHttpServletRequest request = getDefaultRequest();
    request.setRequestURI("/certs/www.andromeda-01.com");
    request.setMethod("POST");
    assertAllowed(request);
  }

  @Test
  public void mustAllowCaseInsensitiveHttpsScheme() throws Exception {
    MockHttpServletRequest request = getDefaultRequest();
    request.setRequestURI("/cert/ca");
    request.setScheme("HTTPS");
    assertAllowed(request);
  }

  @Test
  public void mustRejectDisallowedPathsOnBothPorts() throws Exception {
    for (String path : new String[] {
        "/resources/foo", "/bootstrap", "/clusters", "/agent/stomp/v1", "/certs/",
        "/certs/0host", "/ca/extra", "/cert/ca/extra", "/connection_info/", "/certs/host/extra"}) {
      for (int port : new int[] {8440, 8441}) {
        MockHttpServletRequest request = getDefaultRequest();
        request.setRequestURI(path);
        request.setServerPort(port);
        request.setLocalPort(port);
        assertForbidden(request);
      }
    }
  }

  @Test
  public void mustRejectUnsafePathsOnBothPorts() throws Exception {
    for (String path : new String[] {
        null, "", "cert/ca", "//cert/ca", "/cert//ca", "/certs/host\\name",
        "/certs/.", "/certs/..", "/ca/../bootstrap", "/ca/%2e%2e/bootstrap", "/ca%2fextra",
        "/cert/ca/../bootstrap", "/./cert/ca",
        "/certs/host%2f..", "/certs/host%2Fname", "/certs/%2e%2e", "/certs/host%2Ename",
        "/certs/host%5cname", "/certs/host%5Cname"}) {
      for (int port : new int[] {8440, 8441}) {
        MockHttpServletRequest request = getDefaultRequest();
        request.setRequestURI(path);
        request.setServerPort(port);
        request.setLocalPort(port);
        assertForbidden(request);
      }
    }
  }

  @Test
  public void mustAllowContextRelativeEnrollmentPaths() throws Exception {
    for (String path : new String[] {
        "/ca", "/ca/", "/cert/ca", "/cert/ca/", "/connection_info", "/certs/www.andromeda-01.com"}) {
      MockHttpServletRequest request = getDefaultRequest();
      request.setContextPath("/ambari");
      request.setRequestURI("/ambari" + path);
      assertAllowed(request);
    }
  }

  @Test
  public void mustRejectInvalidContextRelativePaths() throws Exception {
    for (String path : new String[] {
        "/ambari", "/ambari/", "/other/cert/ca", "/ambaricert/ca", "/ambari//cert/ca",
        "/ambari/certs/..", "/ambari/certs/host%2F.."}) {
      MockHttpServletRequest request = getDefaultRequest();
      request.setContextPath("/ambari");
      request.setRequestURI(path);
      assertForbidden(request);
    }
  }

  @Test
  public void mustValidateRequestUriDespiteAllowedServletPath() throws Exception {
    MockHttpServletRequest request = getDefaultRequest();
    request.setRequestURI("/bootstrap");
    request.setServletPath("/cert/ca");
    assertForbidden(request);
  }

  private void assertAllowed(MockHttpServletRequest request) throws Exception {
    SecurityFilter filter = new SecurityFilter();
    MockHttpServletResponse response = new MockHttpServletResponse();
    MockFilterChain chain = new MockFilterChain();
    filter.doFilter(request, response, chain);
    assertEquals(HttpServletResponse.SC_OK, response.getStatus());
    assertSame(request, chain.getRequest());
    assertSame(response, chain.getResponse());
  }

  private void assertForbidden(MockHttpServletRequest request) throws Exception {
    SecurityFilter filter = new SecurityFilter();
    MockHttpServletResponse response = new MockHttpServletResponse();
    MockFilterChain chain = new MockFilterChain();
    filter.doFilter(request, response, chain);
    assertEquals("Unexpected status for " + request.getRequestURI(),
        HttpServletResponse.SC_FORBIDDEN, response.getStatus());
    assertNull(chain.getRequest());
    assertNull(chain.getResponse());
  }

  private MockHttpServletRequest getDefaultRequest() {
    MockHttpServletRequest request = new MockHttpServletRequest();
    request.setServerPort(8440);
    request.setLocalPort(8440);
    request.setMethod("GET");
    request.setServerName("www.andromeda-01.com");
    request.setScheme("https");
    return request;
  }

  private class MockModule implements Module {
    @Override
    public void configure(Binder binder) {
      binder.bind(OsFamily.class).toInstance(createNiceMock(OsFamily.class));
    }
  }
}
