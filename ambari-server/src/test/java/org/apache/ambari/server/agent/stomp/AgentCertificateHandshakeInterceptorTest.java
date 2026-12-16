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
package org.apache.ambari.server.agent.stomp;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import java.security.cert.X509Certificate;
import java.util.HashMap;
import java.util.Map;

import org.apache.ambari.server.configuration.Configuration;
import org.junit.Before;
import org.junit.BeforeClass;
import org.junit.ClassRule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;
import org.springframework.http.server.ServerHttpRequest;
import org.springframework.http.server.ServletServerHttpRequest;
import org.springframework.http.server.ServletServerHttpResponse;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.web.socket.WebSocketHandler;

public class AgentCertificateHandshakeInterceptorTest {
  @ClassRule
  public static TemporaryFolder temporaryFolder = new TemporaryFolder();

  private static X509Certificate agentCertificate;
  private static X509Certificate certificateWithoutIdentity;
  private Configuration configuration;
  private AgentCertificateHandshakeInterceptor interceptor;
  private MockHttpServletRequest request;
  private MockHttpServletResponse response;
  private Map<String, Object> attributes;
  private WebSocketHandler webSocketHandler;

  @BeforeClass
  public static void generateCertificates() throws Exception {
    agentCertificate = AgentCertificateTestUtils.certificate(temporaryFolder, "OU=agent1.example.com");
    certificateWithoutIdentity = AgentCertificateTestUtils.certificate(temporaryFolder, "O=ExampleOrg");
  }

  @Before
  public void setUp() {
    configuration = mock(Configuration.class);
    when(configuration.isTwoWaySsl()).thenReturn(true);
    interceptor = new AgentCertificateHandshakeInterceptor(configuration);
    request = new MockHttpServletRequest();
    response = new MockHttpServletResponse();
    attributes = new HashMap<>();
    webSocketHandler = mock(WebSocketHandler.class);
  }

  @Test
  public void storesVerifiedPeerIdentity() {
    request.setAttribute("jakarta.servlet.request.X509Certificate", new X509Certificate[]{agentCertificate});

    assertTrue(beforeHandshake());
    Object identity = attributes.get(AgentCertificateIdentity.SESSION_ATTRIBUTE_KEY);
    assertTrue(identity instanceof AgentCertificateIdentity);
    assertTrue(((AgentCertificateIdentity) identity).matchesHostname("agent1.example.com"));
  }

  @Test
  public void rejectsMissingPeerCertificate() {
    assertForbidden();
  }

  @Test
  public void rejectsEmptyCertificateChain() {
    request.setAttribute("jakarta.servlet.request.X509Certificate", new X509Certificate[0]);

    assertForbidden();
  }

  @Test
  public void rejectsNullLeafEvenWhenAnotherCertificateHasIdentity() {
    request.setAttribute("jakarta.servlet.request.X509Certificate", new X509Certificate[]{null, agentCertificate});

    assertForbidden();
  }

  @Test
  public void rejectsCertificateWithoutHostIdentity() {
    request.setAttribute("jakarta.servlet.request.X509Certificate", new X509Certificate[]{certificateWithoutIdentity});

    assertForbidden();
  }

  @Test
  public void rejectsInvalidCertificateAttributeType() {
    request.setAttribute("jakarta.servlet.request.X509Certificate", "agent1.example.com");

    assertForbidden();
  }

  @Test
  public void rejectsRequestWithoutServletPeerCertificate() {
    assertFalse(interceptor.beforeHandshake(mock(ServerHttpRequest.class),
        new ServletServerHttpResponse(response), webSocketHandler, attributes));
    assertEquals(403, response.getStatus());
    assertTrue(attributes.isEmpty());
  }

  @Test
  public void permitsMissingCertificateWhenTwoWaySslIsDisabled() {
    when(configuration.isTwoWaySsl()).thenReturn(false);

    assertTrue(beforeHandshake());
    assertTrue(attributes.isEmpty());
  }

  @Test
  public void storesEmptyIdentityWhenTwoWaySslIsDisabled() {
    when(configuration.isTwoWaySsl()).thenReturn(false);
    request.setAttribute("jakarta.servlet.request.X509Certificate", new X509Certificate[]{certificateWithoutIdentity});

    assertTrue(beforeHandshake());
    AgentCertificateIdentity identity = (AgentCertificateIdentity) attributes.get(AgentCertificateIdentity.SESSION_ATTRIBUTE_KEY);
    assertTrue(identity.isEmpty());
  }

  private boolean beforeHandshake() {
    return interceptor.beforeHandshake(new ServletServerHttpRequest(request),
        new ServletServerHttpResponse(response), webSocketHandler, attributes);
  }

  private void assertForbidden() {
    assertFalse(beforeHandshake());
    assertEquals(403, response.getStatus());
    assertTrue(attributes.isEmpty());
  }
}
