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
package org.apache.ambari.server.api.services;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.fail;
import static org.mockito.Mockito.spy;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyZeroInteractions;

import java.lang.reflect.Field;
import java.util.Arrays;
import java.util.HashSet;
import java.util.UUID;

import javax.ws.rs.WebApplicationException;
import javax.ws.rs.core.Response;

import org.apache.ambari.server.security.TestAuthenticationFactory;
import org.apache.ambari.server.utils.StageUtils;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;

public class KeyServiceTest {
  private final KeyService service = new KeyService();
  private PersistKeyValueImpl persistKeyVal;
  private PersistKeyValueImpl previousPersistKeyVal;

  @Before
  public void setUp() throws Exception {
    SecurityContextHolder.clearContext();
    Field field = KeyService.class.getDeclaredField("persistKeyVal");
    field.setAccessible(true);
    previousPersistKeyVal = (PersistKeyValueImpl) field.get(null);
    persistKeyVal = spy(new PersistKeyValueImpl());
    KeyService.init(persistKeyVal);
  }

  @After
  public void tearDown() {
    KeyService.init(previousPersistKeyVal);
    SecurityContextHolder.clearContext();
  }

  @Test
  public void unauthenticatedRequestsAreRejected() {
    assertRejected(1, Response.Status.UNAUTHORIZED);
  }

  @Test
  public void unauthenticatedAdministratorIsRejected() {
    Authentication authentication = TestAuthenticationFactory.createAdministrator();
    authentication.setAuthenticated(false);
    SecurityContextHolder.getContext().setAuthentication(authentication);
    assertRejected(1, Response.Status.UNAUTHORIZED);
  }

  @Test
  public void clusterUserIsForbidden() {
    SecurityContextHolder.getContext().setAuthentication(TestAuthenticationFactory.createClusterUser());
    assertRejected(1, Response.Status.FORBIDDEN);
  }

  @Test
  public void clusterAdministratorIsForbidden() {
    SecurityContextHolder.getContext().setAuthentication(TestAuthenticationFactory.createClusterAdministrator());
    assertRejected(1, Response.Status.FORBIDDEN);
  }

  @Test
  public void invalidNumbersAreRejected() {
    SecurityContextHolder.getContext().setAuthentication(TestAuthenticationFactory.createAdministrator());
    assertRejected(-1, Response.Status.BAD_REQUEST);
    assertRejected(1001, Response.Status.BAD_REQUEST);
  }

  @Test
  public void authenticationAndAuthorizationPrecedeNumberValidation() {
    assertRejected(-1, Response.Status.UNAUTHORIZED);
    SecurityContextHolder.getContext().setAuthentication(TestAuthenticationFactory.createClusterUser());
    assertRejected(1001, Response.Status.FORBIDDEN);
  }

  @Test
  public void administratorCanGenerateKeysIncludingBoundaryCounts() throws Exception {
    SecurityContextHolder.getContext().setAuthentication(TestAuthenticationFactory.createAdministrator());
    for (int number : new int[] {0, 2, 1000}) {
      String[] keys = StageUtils.fromJson(service.getKeys(number), String[].class);
      assertEquals(number, keys.length);
      assertEquals(number, new HashSet<>(Arrays.asList(keys)).size());
      for (String key : keys) {
        assertEquals(key, UUID.fromString(key).toString());
      }
      verify(persistKeyVal).generateKeys(number);
    }
  }

  private void assertRejected(int number, Response.Status expected) {
    WebApplicationException exception = assertWebApplicationException(() -> service.getKeys(number));
    assertEquals(expected.getStatusCode(), exception.getResponse().getStatus());
    verifyZeroInteractions(persistKeyVal);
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
