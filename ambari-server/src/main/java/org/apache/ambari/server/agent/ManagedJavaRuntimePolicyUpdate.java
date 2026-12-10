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

import java.util.HashSet;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

import org.apache.ambari.server.state.Config;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;

/** Semantic policy changes and the configuration version on which they are based. */
public final class ManagedJavaRuntimePolicyUpdate {
  public static final String BASE_TAG_PROPERTY = "java_runtime_policy_base_tag";

  private ManagedJavaRuntimePolicyUpdate() {
  }

  public record Changes(boolean clusterDefault, Set<String> services) {
    public boolean changed() {
      return clusterDefault || !services.isEmpty();
    }
  }

  public static Changes changes(Map<String, String> before, Map<String, String> after) {
    boolean preparationChanged = !Objects.equals(preparations(before), preparations(after));
    JsonObject oldPolicy = policy(before);
    JsonObject newPolicy = policy(after);
    if (Objects.equals(oldPolicy, newPolicy)) {
      return new Changes(preparationChanged, Set.of());
    }
    if (oldPolicy == null || newPolicy == null) {
      return new Changes(true, Set.of());
    }
    JsonObject oldServices = services(oldPolicy);
    JsonObject newServices = services(newPolicy);
    Set<String> changed = new HashSet<>(oldServices.keySet());
    changed.addAll(newServices.keySet());
    changed.removeIf(name -> Objects.equals(oldServices.get(name), newServices.get(name)));
    oldPolicy.remove("services");
    newPolicy.remove("services");
    return new Changes(preparationChanged || !oldPolicy.equals(newPolicy), Set.copyOf(changed));
  }

  /** Must also run under the cluster write lock immediately before activation. */
  public static void validateBase(Config current, Map<String, String> requested) {
    Map<String, String> before = current == null ? Map.of() : current.getProperties();
    if (!changes(before, requested).changed()) {
      return;
    }
    String expected = requested.get(BASE_TAG_PROPERTY);
    String actual = current == null ? "" : current.getTag();
    if (expected == null || !Objects.equals(expected, actual)) {
      throw new ManagedJavaRuntimeCatalog.InvalidRuntime("POLICY_CONFLICT",
          "Java policy was based on another configuration version; reload and retry");
    }
  }

  private static JsonObject services(JsonObject policy) {
    if (!policy.has("services") || !policy.get("services").isJsonObject()) {
      throw new ManagedJavaRuntimeCatalog.InvalidRuntime("POLICY_INVALID", "Expected service selections");
    }
    return policy.getAsJsonObject("services");
  }

  private static com.google.gson.JsonArray preparations(Map<String, String> properties) {
    String raw = properties == null ? null : properties.get(ManagedJavaRuntimeDeploymentGate.PROPERTY);
    if (raw == null || raw.isBlank()) return null;
    try {
      var references = JsonParser.parseString(raw).getAsJsonArray();
      return references.isEmpty() ? null : references;
    } catch (RuntimeException error) {
      throw new ManagedJavaRuntimeCatalog.InvalidRuntime("POLICY_INVALID", "Expected Java preparation reference array");
    }
  }

  private static JsonObject policy(Map<String, String> properties) {
    if (properties == null) {
      return null;
    }
    String value = properties.get(ManagedJavaRuntimeCatalog.POLICY_PROPERTY);
    if (value == null || value.isBlank()) {
      return null;
    }
    try {
      return JsonParser.parseString(value).getAsJsonObject();
    } catch (RuntimeException exception) {
      throw new ManagedJavaRuntimeCatalog.InvalidRuntime("POLICY_INVALID", "Expected Java policy JSON object");
    }
  }
}
