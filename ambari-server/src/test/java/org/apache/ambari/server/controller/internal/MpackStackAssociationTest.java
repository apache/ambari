/**
 * Licensed to the Apache Software Foundation (ASF) under one
 * or more contributor license agreements.  See the NOTICE file
 * distributed with this work for additional information
 * regarding copyright ownership.  The ASF licenses this file
 * to you under the Apache License, Version 2.0 (the
 * "License"); you may not use this file except in compliance
 * with the License.  You may obtain a copy of the License at
 * <p>
 * http://www.apache.org/licenses/LICENSE-2.0
 * <p>
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */
package org.apache.ambari.server.controller.internal;

import static org.apache.ambari.server.controller.internal.MpackResourceProvider.STACK_NAME_PROPERTY_ID;
import static org.apache.ambari.server.controller.internal.MpackResourceProvider.STACK_VERSION_PROPERTY_ID;
import static org.easymock.EasyMock.createMock;
import static org.easymock.EasyMock.expect;
import static org.easymock.EasyMock.replay;
import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertThrows;
import static org.junit.Assert.assertTrue;

import org.apache.ambari.server.controller.AmbariManagementController;
import org.apache.ambari.server.controller.MpackResponse;
import org.apache.ambari.server.controller.predicate.AndPredicate;
import org.apache.ambari.server.controller.predicate.EqualsPredicate;
import org.apache.ambari.server.controller.predicate.OrPredicate;
import org.apache.ambari.server.controller.spi.NoSuchResourceException;
import org.apache.ambari.server.controller.spi.Predicate;
import org.apache.ambari.server.orm.dao.StackDAO;
import org.apache.ambari.server.orm.entities.StackEntity;
import org.apache.ambari.server.state.Mpack;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;

public class MpackStackAssociationTest {
  private final StackDAO original = MpackResourceProvider.stackDAO;
  private final StackEntity stack = new StackEntity();
  private final AmbariManagementController controller = createMock(AmbariManagementController.class);
  private final MpackResourceProvider provider = new MpackResourceProvider(controller);
  private final Predicate name = new EqualsPredicate<>(STACK_NAME_PROPERTY_ID, "BIGTOP");
  private final Predicate version = new EqualsPredicate<>(STACK_VERSION_PROPERTY_ID, "3.3.0");
  private final Predicate exact = new AndPredicate(name, version);

  @Before
  public void setUp() {
    MpackResourceProvider.stackDAO = new StackDAO() {
      @Override
      public StackEntity find(String name, String version) {
        return "BIGTOP".equals(name) && "3.3.0".equals(version) ? stack : null;
      }
    };
  }

  @After
  public void restore() {
    MpackResourceProvider.stackDAO = original;
  }

  @Test
  public void builtInStackHasNoManagementPack() throws Exception {
    replay(controller);
    assertTrue(provider.getResources(null, exact).isEmpty());
  }

  @Test
  public void missingStackIsNotAnEmptyAssociation() {
    replay(controller);
    Predicate unknown = new EqualsPredicate<>(STACK_VERSION_PROPERTY_ID, "unknown");
    assertThrows(NoSuchResourceException.class,
        () -> provider.getResources(null, new AndPredicate(name, unknown)));
  }

  @Test
  public void invalidPredicatesAreNotAnEmptyAssociation() {
    replay(controller);
    Predicate blank = new EqualsPredicate<>(STACK_VERSION_PROPERTY_ID, " ");
    for (Predicate invalid : new Predicate[] {name, new AndPredicate(name, blank),
        new OrPredicate(name, version), new AndPredicate(name, version, version)}) {
      assertThrows(IllegalArgumentException.class, () -> provider.getResources(null, invalid));
    }
  }

  @Test
  public void brokenMappingStillFails() {
    stack.setMpackId(17L);
    expect(controller.getMpack(17L)).andReturn(null);
    replay(controller);
    assertThrows(NoSuchResourceException.class, () -> provider.getResources(null, exact));
  }

  @Test
  public void existingMappingStillReturnsItsManagementPack() throws Exception {
    stack.setMpackId(17L);
    Mpack mpack = new Mpack();
    mpack.setResourceId(17L);
    mpack.setMpackId("17");
    expect(controller.getMpack(17L)).andReturn(new MpackResponse(mpack));
    replay(controller);
    assertEquals(17L, provider.getResources(null, exact).iterator().next()
        .getPropertyValue(MpackResourceProvider.MPACK_RESOURCE_ID));
  }
}
