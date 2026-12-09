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
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyZeroInteractions;
import static org.mockito.Mockito.when;

import java.lang.reflect.Field;
import java.util.Collections;
import java.util.List;
import java.util.Map;

import javax.ws.rs.WebApplicationException;
import javax.ws.rs.core.Response;

import org.apache.ambari.server.security.TestAuthenticationFactory;
import org.apache.ambari.server.utils.StageUtils;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;

public class PersistKeyValueServiceTest {
  private final PersistKeyValueService service = new PersistKeyValueService();
  private PersistKeyValueImpl persistKeyVal;
  private PersistKeyValueImpl previousPersistKeyVal;

  @Before
  public void setUp() throws Exception {
    SecurityContextHolder.clearContext();
    Field field = PersistKeyValueService.class.getDeclaredField("persistKeyVal");
    field.setAccessible(true);
    previousPersistKeyVal = (PersistKeyValueImpl) field.get(null);
    persistKeyVal = mock(PersistKeyValueImpl.class);
    PersistKeyValueService.init(persistKeyVal);
  }

  @After
  public void tearDown() {
    PersistKeyValueService.init(previousPersistKeyVal);
    SecurityContextHolder.clearContext();
  }

  @Test
  public void unauthenticatedRequestsAreRejected() {
    assertUnauthorized();
  }

  @Test
  public void unauthenticatedAdministratorIsRejected() {
    Authentication authentication = TestAuthenticationFactory.createAdministrator();
    authentication.setAuthenticated(false);
    SecurityContextHolder.getContext().setAuthentication(authentication);
    assertUnauthorized();
  }

  @Test
  public void authenticatedUserCanReadVisibleKeyValues() throws Exception {
    SecurityContextHolder.getContext().setAuthentication(TestAuthenticationFactory.createClusterUser());
    Map<String, String> visibleValues = Collections.singletonMap("key1", "value1");
    when(persistKeyVal.getAllKeyValues()).thenReturn(visibleValues);
    assertEquals(visibleValues, StageUtils.fromJson(service.getAllKeyValues(), Map.class));
    verify(persistKeyVal).getAllKeyValues();
  }

  @Test
  public void administratorCanReadVisibleKeyValues() throws Exception {
    SecurityContextHolder.getContext().setAuthentication(TestAuthenticationFactory.createAdministrator());
    when(persistKeyVal.getAllKeyValues()).thenReturn(Collections.emptyMap());
    assertEquals(Collections.emptyMap(), StageUtils.fromJson(service.getAllKeyValues(), Map.class));
    verify(persistKeyVal).getAllKeyValues();
  }

  @Test
  public void authenticatedUserCanReadAndWriteIndividualValues() throws Exception {
    SecurityContextHolder.getContext().setAuthentication(TestAuthenticationFactory.createClusterUser());
    when(persistKeyVal.getValue("key1")).thenReturn("value1");
    when(persistKeyVal.put("value2")).thenReturn("key2");
    assertEquals("value1", service.getKey("key1"));
    assertEquals(202, service.update("{\"key1\":\"updated\"}").getStatus());
    assertEquals(Collections.singletonList("key2"), StageUtils.fromJson(service.store("[\"value2\"]"), List.class));
    verify(persistKeyVal).getValue("key1");
    verify(persistKeyVal).put("key1", "updated");
    verify(persistKeyVal).put("value2");
  }

  private void assertUnauthorized() {
    assertUnauthorized(() -> service.getAllKeyValues());
    assertUnauthorized(() -> service.getKey("key1"));
    // Invalid JSON must be rejected before parsing or persistence.
    assertUnauthorized(() -> service.update("invalid"));
    assertUnauthorized(() -> service.store("invalid"));
    verifyZeroInteractions(persistKeyVal);
  }

  private interface Request {
    void run() throws Exception;
  }

  private void assertUnauthorized(Request request) {
    try {
      request.run();
      fail("Expected unauthenticated request to fail");
    } catch (WebApplicationException e) {
      assertEquals(Response.Status.UNAUTHORIZED.getStatusCode(), e.getResponse().getStatus());
    } catch (Exception e) {
      throw new AssertionError(e);
    }
  }
}
