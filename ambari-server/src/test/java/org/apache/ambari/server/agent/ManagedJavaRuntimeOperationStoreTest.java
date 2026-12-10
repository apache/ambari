/*
 * Licensed to the Apache Software Foundation (ASF) under one or more
 * contributor license agreements. See the NOTICE file distributed with
 * this work for additional information regarding copyright ownership.
 * The ASF licenses this file to You under the Apache License, Version 2.0
 * (the "License"); you may not use this file except in compliance with
 * the License. You may obtain a copy of the License at
 * http://www.apache.org/licenses/LICENSE-2.0
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */
package org.apache.ambari.server.agent;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertThrows;
import static org.mockito.Mockito.any;
import static org.mockito.Mockito.anyString;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.eq;
import static org.mockito.Mockito.inOrder;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

import java.util.UUID;

import jakarta.persistence.EntityManager;
import jakarta.persistence.EntityTransaction;

import org.apache.ambari.server.AmbariException;
import org.apache.ambari.server.orm.entities.KeyValueEntity;
import org.junit.Before;
import org.junit.Test;

import com.google.gson.JsonParser;

public class ManagedJavaRuntimeOperationStoreTest {
  private final EntityManager manager = mock(EntityManager.class);
  private final EntityTransaction transaction = mock(EntityTransaction.class);
  private final ManagedJavaRuntimeOperationStore store = new ManagedJavaRuntimeOperationStore(() -> manager);
  private final UUID operation = UUID.randomUUID();
  private final ManagedJavaRuntimeOperationStore.Publisher publisher = mock(ManagedJavaRuntimeOperationStore.Publisher.class);
  private KeyValueEntity inserted;

  @Before public void setup() throws Exception {
    when(manager.getTransaction()).thenReturn(transaction); when(transaction.isActive()).thenReturn(true);
    doAnswer(call -> { inserted = call.getArgument(0); return null; }).when(manager).persist(any());
    when(publisher.publish()).thenReturn(123L);
  }
  @Test public void claimsAndFlushesBeforePublication() throws Exception {
    assertEquals(123L, store.publish(operation, 7, "a".repeat(64), publisher));
    var order = inOrder(manager, publisher); order.verify(manager).persist(any());
    order.verify(manager).flush(); order.verify(publisher).publish(); order.verify(manager).flush();
    assertEquals("ambari.internal.workflow:java-default:" + operation, inserted.getKey());
    assertEquals(123L, JsonParser.parseString(inserted.getValue()).getAsJsonObject().get("request_id").getAsLong());
  }
  @Test public void replaysTheOriginalReceiptWithoutRepublishing() throws Exception {
    store.publish(operation, 7, "a".repeat(64), publisher);
    when(manager.find(eq(KeyValueEntity.class), anyString(), any(jakarta.persistence.LockModeType.class))).thenReturn(inserted);
    when(manager.find(eq(KeyValueEntity.class), anyString())).thenReturn(inserted);
    assertEquals(123L, store.publish(operation, 7, "a".repeat(64), publisher));
    assertEquals(123L, store.find(operation, 7).orElseThrow());
    verify(publisher, times(1)).publish();
  }
  @Test public void anotherOwnerOrIntentCannotReuseAnOperation() throws Exception {
    store.publish(operation, 7, "a".repeat(64), publisher);
    when(manager.find(eq(KeyValueEntity.class), anyString(), any(jakarta.persistence.LockModeType.class))).thenReturn(inserted);
    assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class, () -> store.publish(operation, 8, "a".repeat(64), publisher));
    assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class, () -> store.publish(operation, 7, "b".repeat(64), publisher));
    verify(publisher, times(1)).publish();
  }
  @Test public void databaseClaimFailureCannotPublish() throws Exception {
    doThrow(new jakarta.persistence.PersistenceException("fixture")).when(manager).flush();
    assertThrows(jakarta.persistence.PersistenceException.class, () -> store.publish(operation, 7, "a".repeat(64), publisher));
    verifyNoInteractions(publisher);
  }
  @Test public void failedPublicationMarksTheWholeTransactionForRollback() throws Exception {
    when(publisher.publish()).thenThrow(new AmbariException("fixture"));
    assertThrows(AmbariException.class, () -> store.publish(operation, 7, "a".repeat(64), publisher));
    verify(transaction).setRollbackOnly();
  }
  @Test public void anIncompleteRecordIsUnresolvedRatherThanRepublished() throws Exception {
    inserted = new KeyValueEntity(); inserted.setValue("{\"schema_version\":1,\"owner_id\":7,\"fingerprint\":\"" + "a".repeat(64) + "\"}");
    when(manager.find(eq(KeyValueEntity.class), anyString(), any(jakarta.persistence.LockModeType.class))).thenReturn(inserted);
    assertEquals("OPERATION_UNRESOLVED", assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class,
        () -> store.publish(operation, 7, "a".repeat(64), publisher)).getCode());
    verifyNoInteractions(publisher);
  }
}
