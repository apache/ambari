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
package org.apache.ambari.server.api.rest;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.fail;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyZeroInteractions;
import static org.mockito.Mockito.verifyNoMoreInteractions;
import static org.mockito.Mockito.when;

import java.lang.reflect.Field;

import javax.ws.rs.WebApplicationException;
import javax.ws.rs.core.Response;

import org.apache.ambari.server.KdcServerConnectionVerification;
import org.apache.ambari.server.security.TestAuthenticationFactory;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;

public class KdcServerReachabilityCheckTest {
  private final KdcServerReachabilityCheck resource = new KdcServerReachabilityCheck();
  private KdcServerConnectionVerification checker;
  private KdcServerConnectionVerification previousChecker;
  private Field checkerField;

  @Before
  public void setUp() throws Exception {
    SecurityContextHolder.clearContext();
    checkerField = KdcServerReachabilityCheck.class.getDeclaredField("kdcConnectionChecker");
    checkerField.setAccessible(true);
    previousChecker = (KdcServerConnectionVerification) checkerField.get(null);
    checker = mock(KdcServerConnectionVerification.class);
    checkerField.set(null, checker);
  }

  @After
  public void tearDown() throws Exception {
    try {
      checkerField.set(null, previousChecker);
    } finally {
      SecurityContextHolder.clearContext();
    }
  }

  @Test
  public void unauthenticatedRequestsAreRejected() {
    assertAllEndpointsRejected(Response.Status.UNAUTHORIZED);
  }

  @Test
  public void unauthenticatedAdministratorIsRejected() {
    Authentication authentication = TestAuthenticationFactory.createAdministrator();
    authentication.setAuthenticated(false);
    SecurityContextHolder.getContext().setAuthentication(authentication);
    assertAllEndpointsRejected(Response.Status.UNAUTHORIZED);
  }

  @Test
  public void clusterUserRequestsAreForbidden() {
    SecurityContextHolder.getContext().setAuthentication(TestAuthenticationFactory.createClusterUser());
    assertAllEndpointsRejected(Response.Status.FORBIDDEN);
  }

  @Test
  public void administratorCanCheckAllRepresentations() {
    SecurityContextHolder.getContext().setAuthentication(TestAuthenticationFactory.createAdministrator());
    assertAllRepresentations(true);
  }

  @Test
  public void clusterAdministratorCanCheckAllRepresentations() {
    SecurityContextHolder.getContext().setAuthentication(TestAuthenticationFactory.createClusterAdministrator());
    assertAllRepresentations(true);
  }

  @Test
  public void authorizedUnreachableChecksKeepTheirResponseFormats() {
    SecurityContextHolder.getContext().setAuthentication(TestAuthenticationFactory.createClusterAdministrator());
    assertAllRepresentations(false);
  }

  @Test
  public void plainTextCheckStopsAtFirstReachableHost() {
    SecurityContextHolder.getContext().setAuthentication(TestAuthenticationFactory.createAdministrator());
    when(checker.isKdcReachable("reachable-host")).thenReturn(true);
    assertEquals("REACHABLE", resource.plainTextCheck(null, null,
        " , unreachable-host, reachable-host, unchecked-host"));
    verify(checker).isKdcReachable("unreachable-host");
    verify(checker).isKdcReachable("reachable-host");
    verifyNoMoreInteractions(checker);
  }

  private void assertAllEndpointsRejected(Response.Status expected) {
    WebApplicationException plainText = assertWebApplicationException(
        () -> resource.plainTextCheck(null, null, "kdc-host"));
    WebApplicationException xml = assertWebApplicationException(
        () -> resource.xmlCheck(null, null, "kdc-host"));
    WebApplicationException html = assertWebApplicationException(
        () -> resource.htmlCheck(null, null, "kdc-host"));
    assertEquals(expected.getStatusCode(), plainText.getResponse().getStatus());
    assertEquals(expected.getStatusCode(), xml.getResponse().getStatus());
    assertEquals(expected.getStatusCode(), html.getResponse().getStatus());
    verifyZeroInteractions(checker);
  }

  private void assertAllRepresentations(boolean reachable) {
    when(checker.isKdcReachable("kdc-host")).thenReturn(reachable);
    String status = reachable ? "REACHABLE" : "UNREACHABLE";
    assertEquals(status, resource.plainTextCheck(null, null, "kdc-host"));
    assertEquals("<?xml version=\"1.0\"?><status>" + status + "</status>",
        resource.xmlCheck(null, null, "kdc-host"));
    assertEquals("<html>\n<title>Status</title>\n<body><h1>" + status + "</body></h1>\n</html> ",
        resource.htmlCheck(null, null, "kdc-host"));
    verify(checker, times(3)).isKdcReachable("kdc-host");
  }

  private interface Request {
    void run() throws Exception;
  }

  private WebApplicationException assertWebApplicationException(Request request) {
    try {
      request.run();
      fail("Expected WebApplicationException");
    } catch (WebApplicationException e) {
      return e;
    } catch (Exception e) {
      throw new AssertionError(e);
    }
    throw new AssertionError("Expected WebApplicationException");
  }
}
