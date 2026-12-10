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

import java.util.OptionalLong;
import java.util.UUID;

import jakarta.persistence.EntityManager;
import jakarta.persistence.LockModeType;

import org.apache.ambari.server.AmbariException;
import org.apache.ambari.server.orm.RequiresSession;
import org.apache.ambari.server.orm.entities.KeyValueEntity;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.google.inject.Inject;
import com.google.inject.Provider;
import com.google.inject.Singleton;
import com.google.inject.persist.Transactional;

/** Durable publication identity in the existing, API-reserved internal namespace. */
@Singleton
public class ManagedJavaRuntimeOperationStore {
  private static final String PREFIX = "ambari.internal.workflow:java-default:";
  private final Provider<EntityManager> managers;

  @FunctionalInterface public interface Publisher { long publish() throws AmbariException; }

  @Inject public ManagedJavaRuntimeOperationStore(Provider<EntityManager> managers) { this.managers = managers; }

  @Transactional(rollbackOn = {Exception.class})
  public long publish(UUID operationId, int ownerId, String fingerprint, Publisher publisher) throws AmbariException {
    if (operationId == null || ownerId <= 0 || fingerprint == null || !fingerprint.matches("[0-9a-f]{64}")) {
      throw new IllegalArgumentException("Invalid Java preparation publication identity");
    }
    EntityManager manager = managers.get();
    String key = PREFIX + operationId;
    KeyValueEntity entity = manager.find(KeyValueEntity.class, key, LockModeType.PESSIMISTIC_WRITE);
    if (entity != null) {
      manager.refresh(entity, LockModeType.PESSIMISTIC_WRITE);
      JsonObject previous = record(entity, ownerId);
      if (!fingerprint.equals(previous.get("fingerprint").getAsString())) {
        throw new ManagedJavaRuntimeCatalog.InvalidRuntime("OPERATION_CONFLICT", "The Java operation already belongs to another intent");
      }
      return requestId(previous);
    }
    JsonObject record = new JsonObject();
    record.addProperty("schema_version", 1); record.addProperty("owner_id", ownerId);
    record.addProperty("fingerprint", fingerprint);
    entity = new KeyValueEntity(); entity.setKey(key); entity.setValue(record.toString());
    manager.persist(entity);
    // The unique key must be claimed before any publication side effects occur.
    manager.flush();
    try {
      long requestId = publisher.publish();
      if (requestId <= 0) throw new IllegalStateException("No persistent Java preparation request was published");
      record.addProperty("request_id", requestId); entity.setValue(record.toString());
      manager.flush();
      return requestId;
    } catch (Exception error) {
      if (manager.getTransaction().isActive()) manager.getTransaction().setRollbackOnly();
      if (error instanceof AmbariException ambari) throw ambari;
      if (error instanceof RuntimeException runtime) throw runtime;
      throw new IllegalStateException(error);
    }
  }

  @RequiresSession
  public OptionalLong find(UUID operationId, int ownerId) {
    if (operationId == null || ownerId <= 0) throw new IllegalArgumentException("Invalid Java preparation owner");
    EntityManager manager = managers.get();
    KeyValueEntity entity = manager.find(KeyValueEntity.class, PREFIX + operationId);
    if (entity == null) return OptionalLong.empty();
    manager.refresh(entity);
    return OptionalLong.of(requestId(record(entity, ownerId)));
  }

  private JsonObject record(KeyValueEntity entity, int ownerId) {
    JsonObject value = JsonParser.parseString(entity.getValue()).getAsJsonObject();
    if (!value.get("schema_version").getAsJsonPrimitive().isNumber()
        || !"1".equals(value.get("schema_version").getAsString())
        || !value.get("owner_id").getAsJsonPrimitive().isNumber()
        || value.get("owner_id").getAsBigDecimal().intValueExact() != ownerId) {
      throw new ManagedJavaRuntimeCatalog.InvalidRuntime("OPERATION_CONFLICT", "The Java operation belongs to another owner");
    }
    return value;
  }

  private long requestId(JsonObject value) {
    if (!value.has("request_id") || !value.get("request_id").getAsJsonPrimitive().isNumber()) {
      throw new ManagedJavaRuntimeCatalog.InvalidRuntime("OPERATION_UNRESOLVED", "The Java operation has no confirmed request identity");
    }
    long id = value.get("request_id").getAsBigDecimal().longValueExact();
    if (id <= 0) throw new IllegalStateException("Invalid persisted Java preparation request identity");
    return id;
  }
}
