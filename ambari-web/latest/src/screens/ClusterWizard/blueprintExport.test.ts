/**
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

import { describe, expect, it } from "vitest";
import { buildBlueprintExport, buildBlueprintConfigurations } from "./blueprintExport";
import type { JavaRuntimeDraft } from "./javaRuntimeSelection";

describe("cluster Blueprint export", () => {
  const draft: JavaRuntimeDraft = { schema_version: 1, baseConfigTag: "source-tag", catalogRevision: "catalog-1", policy: {
    schema_version: 1, cluster_default: { runtime_id: "java17" }, services: {
      HDFS: { mode: "runtime", runtime_id: "java11" }, ZOOKEEPER: { mode: "cluster_default" },
    },
  } };
  it("exports default and service choices without source workflow identities", () => {
    const source = { MISC: { environment: { properties: {
      policy: { propertyName: "java_runtime_policy", type: "cluster-env", value: "old-policy" },
      references: { propertyName: "java_runtime_preparations", type: "cluster-env", value: "source-tasks", final: "true" },
      base: { propertyName: "java_runtime_policy_base_tag", type: "cluster-env", value: "old-tag", final: "true" },
      unrelated: { propertyName: "unrelated", type: "cluster-env", value: "keep", final: "true" },
    } } } };
    const before = structuredClone(source);
    const result = buildBlueprintConfigurations(source, draft);
    const env = result.find(value => value["cluster-env"])!["cluster-env"];
    expect(JSON.parse(String(env.properties.java_runtime_policy))).toEqual(draft.policy);
    expect(env.properties).toEqual({ java_runtime_policy: JSON.stringify(draft.policy), unrelated: "keep" });
    expect(env.properties_attributes).toEqual({ isFinal: { unrelated: "true" } });
    expect(source).toEqual(before);
  });
  it("adds a single cluster-env when choices exist only in the workflow draft", () => {
    const result = buildBlueprintExport({ clusterName: "a", stackName: "BIGTOP", stackVersion: "3.3.0",
      configProperties: {}, hosts: ["n1"], masterAssignments: [], selectedServiceNames: [],
      serviceComponents: [], slaveAssignments: [], javaRuntimeDraft: draft });
    expect(result.blueprint.configurations).toEqual([{ "cluster-env": {
      properties: { java_runtime_policy: JSON.stringify(draft.policy) },
    } }]);
    expect(result.clusterTemplate.configurations).toEqual([]);
  });
  it("removes source receipts from saved configurations even without a new selection", () => {
    const result = buildBlueprintConfigurations({ MISC: { environment: { properties: {
      policy: { propertyName: "java_runtime_policy", type: "cluster-env", value: JSON.stringify(draft.policy) },
      references: { propertyName: "java_runtime_preparations", type: "cluster-env", value: "[]" },
      base: { propertyName: "java_runtime_policy_base_tag", type: "cluster-env", value: "source-tag" },
    } } } });
    expect(result[0]["cluster-env"].properties).toEqual({ java_runtime_policy: JSON.stringify(draft.policy) });
  });
  it("rejects an invalid managed draft instead of exporting a different JDK selection", () => {
    expect(() => buildBlueprintConfigurations({}, { ...draft, schema_version: 2 } as unknown as JavaRuntimeDraft)).toThrow();
  });
  it("groups equal host topologies and retains configs, clients, and ALL components", () => {
    const result = buildBlueprintExport({
      clusterName: "cluster1",
      stackName: "HDP",
      stackVersion: "3.0",
      hosts: ["host1", { name: "host2" }],
      selectedServiceNames: ["HDFS"],
      masterAssignments: [{
        host_name: "host1",
        masterServices: [{ component: "NAMENODE", hostName: "host1" }],
      }],
      slaveAssignments: [
        { hostname: "host1", checkboxes: [{ checked: true, label: "DATANODE" }] },
        { hostname: "host2", checkboxes: [{ checked: true, label: "CLIENT" }] },
      ],
      serviceComponents: [{ components: [
        { StackServiceComponents: { cardinality: "1", component_name: "NAMENODE", service_name: "HDFS" } },
        { StackServiceComponents: { cardinality: "1+", component_name: "DATANODE", service_name: "HDFS" } },
        { StackServiceComponents: { cardinality: "0+", component_name: "HDFS_CLIENT", is_client: true, service_name: "HDFS" } },
        { StackServiceComponents: { cardinality: "ALL", component_name: "REQUIRED", service_name: "HDFS" } },
      ] }],
      configProperties: {
        HDFS: {
          "core-site": {
            properties: {
              auth: {
                final: "true",
                propertyAttributes: { type: "string" },
                propertyName: "hadoop.security.authentication",
                type: "core-site",
                value: "kerberos",
              },
              actionOnly: {
                final: "false",
                isRequiredByAgent: false,
                propertyAttributes: { type: "button" },
                propertyName: "test_connection",
                type: "core-site",
                value: "clicked",
              },
            },
          },
        },
      },
    });

    expect(result.blueprint.Blueprints).toEqual({
      blueprint_name: "cluster1",
      stack_name: "HDP",
      stack_version: "3.0",
    });
    expect(result.blueprint.configurations).toEqual([{
      "core-site": {
        properties: { "hadoop.security.authentication": "kerberos" },
        properties_attributes: {
          isFinal: { "hadoop.security.authentication": "true" },
        },
      },
    }]);
    expect(result.blueprint.host_groups).toEqual([
      {
        cardinality: "1",
        components: [{ name: "DATANODE" }, { name: "NAMENODE" }, { name: "REQUIRED" }],
        name: "host_group_0",
      },
      {
        cardinality: "1",
        components: [{ name: "HDFS_CLIENT" }, { name: "REQUIRED" }],
        name: "host_group_1",
      },
    ]);
    expect(result.clusterTemplate.host_groups[1]).toEqual({
      name: "host_group_1",
      hosts: [{ fqdn: "host2" }],
    });
  });
});
