/**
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
import { beforeEach, expect, it, vi } from "vitest";
import { withJavaRuntimePolicy } from "./javaRuntimePayload";
import type { JavaRuntimeDraft } from "./javaRuntimeSelection";
const api = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock("../../api/config/axiosConfig", () => ({ supressErrorAmbariApi: api }));
const clusterName = "managed-java-test";
const operation = "975107e3-a549-4a5c-813d-a8386f598423";
const draft: JavaRuntimeDraft = { schema_version: 1, baseConfigTag: "", catalogRevision: "catalog-1",
  policy: { schema_version: 1, cluster_default: { runtime_id: "java17" },
    services: { HDFS: { mode: "runtime", runtime_id: "java11" } } } };
const job = { plan: { operationId: operation, clusterName: null, runtimeId: "java17", policyTag: "original-policy",
  catalogRevision: "catalog-1", hosts: ["host1.example.test"] }, receipt: { schema_version: 1 as const, request_id: 19, operation_id: operation } };
beforeEach(() => vi.resetAllMocks());
it("builds the first policy from the actual no-desired-configs response and recovers a committed PUT", async () => {
  api.get.mockResolvedValueOnce({ data: { Clusters: { cluster_name: clusterName } } });
  const payload = [{ Clusters: { desired_config: [{ type: "hdfs-site", properties: { "dfs.replication": "1" }, service_config_version_note: "initial" }] } }];
  const result = await withJavaRuntimePolicy(payload, draft, clusterName, true, job);
  const environment = result.flatMap(entry => entry.Clusters.desired_config).find(entry => entry.type === "cluster-env")!;
  expect(JSON.parse(String(environment.properties.java_runtime_policy))).toEqual(draft.policy);
  expect(JSON.parse(String(environment.properties.java_runtime_preparations))).toEqual([{ request_id: 19, operation_id: operation }]);
  expect(result[0]).toEqual(payload[0]);
  api.get.mockResolvedValueOnce({ data: { Clusters: { cluster_name: clusterName, desired_configs: { "cluster-env": { tag: "saved-1" } } } } })
    .mockResolvedValueOnce({ data: { items: [{ type: "cluster-env", tag: "saved-1", properties: environment.properties }] } });
  expect(await withJavaRuntimePolicy([], draft, clusterName, true, job)).toEqual([]);
});
it("does not accept omitted configuration for an existing cluster or bypass preparation", async () => {
  api.get.mockResolvedValue({ data: { Clusters: { cluster_name: clusterName } } });
  await expect(withJavaRuntimePolicy([], draft, clusterName, false, { ...job, plan: { ...job.plan, clusterName } }))
    .rejects.toThrow("INVALID_JAVA_RUNTIME_RESPONSE");
  api.get.mockClear();
  await expect(withJavaRuntimePolicy([], draft, clusterName, true, null)).rejects.toThrow("DEFAULT_JAVA_NOT_READY");
  expect(api.get).not.toHaveBeenCalled();
});
