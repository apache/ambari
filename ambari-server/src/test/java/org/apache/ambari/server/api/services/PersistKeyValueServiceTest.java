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
import static org.junit.Assert.assertThrows;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

import java.lang.reflect.Field;
import java.util.Map;

import jakarta.ws.rs.WebApplicationException;
import jakarta.ws.rs.core.Response;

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
    Map<String, String> visibleValues = Map.of("key1", "value1");
    when(persistKeyVal.getAllLegacyKeyValues()).thenReturn(visibleValues);
    assertEquals(visibleValues, StageUtils.fromJson(service.getAllKeyValues(), Map.class));
    verify(persistKeyVal).getAllLegacyKeyValues();
  }

  @Test
  public void administratorCanReadVisibleKeyValues() throws Exception {
    SecurityContextHolder.getContext().setAuthentication(TestAuthenticationFactory.createAdministrator());
    when(persistKeyVal.getAllLegacyKeyValues()).thenReturn(Map.of());
    assertEquals(Map.of(), StageUtils.fromJson(service.getAllKeyValues(), Map.class));
    verify(persistKeyVal).getAllLegacyKeyValues();
  }

  private void assertUnauthorized() {
    WebApplicationException exception = assertThrows(WebApplicationException.class, service::getAllKeyValues);
    assertEquals(Response.Status.UNAUTHORIZED.getStatusCode(), exception.getResponse().getStatus());
    verifyNoInteractions(persistKeyVal);
  }
}
