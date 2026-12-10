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

import java.util.List;

import org.apache.ambari.server.state.ComponentInfo;
import org.apache.ambari.server.state.Host;
import org.apache.ambari.server.state.ServiceInfo;
import org.apache.ambari.server.state.StackId;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonNull;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;

/** Safe read model for selectors; archive locations and checksums remain server-side. */
public final class ManagedJavaRuntimeOptions {
  private ManagedJavaRuntimeOptions() {
  }

  public static JsonObject describe(ManagedJavaRuntimeCatalog catalog, StackId stack, String service,
      ServiceInfo info, List<Host> hosts, String policyJson, String overrides, String configTag) {
    if (service != null && (info == null || info.getVersion() == null || info.getVersion().isBlank()
        || info.getComponents() == null || info.getComponents().isEmpty())) {
      throw new ManagedJavaRuntimeCatalog.InvalidRuntime("POLICY_INVALID", "Service has no component metadata");
    }
    JsonObject policy = catalog.validatePolicy(policyJson);
    JsonObject response = new JsonObject();
    response.addProperty("schema_version", 1);
    response.addProperty("catalog_revision", catalog.getRevision());
    response.addProperty("stack_name", stack.getStackName());
    response.addProperty("stack_version", stack.getStackVersion());
    response.addProperty("service_name", service);
    response.addProperty("service_version", info == null ? null : info.getVersion());
    response.addProperty("managed_supported", service == null || catalog.supportsService(
        stack.getStackName(), stack.getStackVersion(), service, info.getVersion()));
    response.addProperty("base_config_tag", configTag);
    response.addProperty("policy_enabled", policy != null);
    response.add("cluster_default", policy == null ? JsonNull.INSTANCE : policy.get("cluster_default").deepCopy());
    JsonObject selection = new JsonObject();
    selection.addProperty("mode", policy == null ? "legacy" : "cluster_default");
    if (policy != null && service != null && policy.getAsJsonObject("services").has(service)) {
      selection = policy.getAsJsonObject("services").getAsJsonObject(service).deepCopy();
    }
    response.add("current_selection", selection);
    response.add("manual_overrides", manualOverrides(service, info, overrides));
    JsonArray targets = new JsonArray();
    for (Host host : hosts) {
      JsonObject target = new JsonObject();
      target.addProperty("hostname", host.getHostName());
      target.addProperty("os_family", host.getOsFamily());
      target.addProperty("architecture", host.getOsArch());
      targets.add(target);
    }
    response.add("target_hosts", targets);
    JsonArray items = new JsonArray();
    for (JsonElement entry : catalog.getCatalog().getAsJsonArray("runtimes")) {
      JsonObject runtime = entry.getAsJsonObject();
      String runtimeId = runtime.get("runtime_id").getAsString();
      JsonObject item = new JsonObject();
      for (String name : List.of("runtime_id", "feature_version", "vendors", "releases")) {
        item.add(name, runtime.get(name).deepCopy());
      }
      JsonArray issues = new JsonArray();
      if (hosts.isEmpty()) {
        issue(issues, null, null, "TARGETS_REQUIRED");
      }
      JsonObject candidate = new JsonObject();
      candidate.addProperty("schema_version", 1);
      JsonObject defaultSelection = new JsonObject();
      defaultSelection.addProperty("runtime_id", runtimeId);
      candidate.add("cluster_default", defaultSelection);
      candidate.add("services", new JsonObject());
      for (Host host : hosts) {
        try {
          ManagedJavaRuntimeService.requireAgentProtocol(host);
        } catch (ManagedJavaRuntimeCatalog.InvalidRuntime error) {
          issue(issues, host.getHostName(), null, error.getCode());
        }
        if (service == null) {
          try {
            catalog.resolveClusterDefault(runtimeId, host.getOsFamily(), host.getOsArch());
          } catch (ManagedJavaRuntimeCatalog.InvalidRuntime error) {
            issue(issues, host.getHostName(), null, error.getCode());
          }
        } else {
          List<ComponentInfo> components = info.getComponents();
          for (ComponentInfo component : components) {
            try {
              catalog.resolve(candidate.toString(), stack.getStackName(), stack.getStackVersion(), service,
                  info.getVersion(), host.getOsFamily(), host.getOsArch(), component.getName(), overrides);
            } catch (ManagedJavaRuntimeCatalog.InvalidRuntime error) {
              issue(issues, host.getHostName(), component.getName(), error.getCode());
            }
          }
        }
      }
      item.addProperty("eligible", issues.isEmpty());
      item.add("issues", issues);
      items.add(item);
    }
    response.add("items", items);
    return response;
  }

  private static void issue(JsonArray issues, String host, String component, String code) {
    JsonObject issue = new JsonObject();
    issue.addProperty("hostname", host);
    issue.addProperty("component", component);
    issue.addProperty("error_code", code);
    issues.add(issue);
  }

  private static JsonArray manualOverrides(String service, ServiceInfo info, String raw) {
    JsonArray result = new JsonArray();
    if (service == null || raw == null || raw.isBlank()) {
      return result;
    }
    try {
      JsonObject overrides = JsonParser.parseString(raw).getAsJsonObject();
      for (var entry : overrides.entrySet()) {
        boolean relevant = service.equalsIgnoreCase(entry.getKey())
            || info.getComponents().stream().anyMatch(component -> component.getName().equalsIgnoreCase(entry.getKey()));
        if (relevant) {
          JsonObject value = new JsonObject();
          value.addProperty("scope", entry.getKey());
          if (entry.getValue().isJsonObject()) {
            for (String name : List.of("home", "version")) {
              JsonElement field = entry.getValue().getAsJsonObject().get(name);
              if (field != null && field.isJsonPrimitive()) {
                value.add(name, field.deepCopy());
              }
            }
          }
          result.add(value);
        }
      }
    } catch (RuntimeException error) {
      JsonObject value = new JsonObject();
      value.addProperty("error_code", "OVERRIDE_CONFLICT");
      result.add(value);
    }
    return result;
  }
}
