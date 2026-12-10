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
import { beforeEach, describe, expect, it, vi } from "vitest";
import { JavaRuntimeApi } from "../../api/javaRuntimeApi";
import { withJavaRuntimePolicy } from "./javaRuntimePayload";
import type { JavaRuntimeDraft } from "./javaRuntimeSelection";
vi.mock("../../api/javaRuntimeApi", async importOriginal => ({
  ...await importOriginal<typeof import("../../api/javaRuntimeApi")>(), JavaRuntimeApi: { clusterEnv: vi.fn() },
}));
const draft: JavaRuntimeDraft = { schema_version: 1, baseConfigTag: "tag-1", catalogRevision: "catalog-1",
  policy: { schema_version: 1, cluster_default: { runtime_id: "java11" }, services: {} } };
const operationId = "975107e3-a549-4a5c-813d-a8386f598423";
const preparation = { plan: { operationId, clusterName: null, runtimeId: "java11", policyTag: "draft-policy",
  catalogRevision: "catalog-1", hosts: ["n1"] },
  receipt: { schema_version: 1 as const, request_id: 123, operation_id: operationId } };
describe("Java policy deployment payload", () => {
  beforeEach(() => vi.clearAllMocks());
  it("permits an unconfigured read only for a new draft with an empty base tag", async () => {
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue({ tag: "", properties: {} });
    await withJavaRuntimePolicy([], { ...draft, baseConfigTag: "" }, "a", true, preparation);
    expect(JavaRuntimeApi.clusterEnv).toHaveBeenLastCalledWith("a", true);
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue({ tag: "tag-1", properties: { java_runtime_policy: JSON.stringify(draft.policy) } });
    await withJavaRuntimePolicy([], draft, "a", false);
    expect(JavaRuntimeApi.clusterEnv).toHaveBeenLastCalledWith("a", false);
    await withJavaRuntimePolicy([], draft, "a", true, preparation);
    expect(JavaRuntimeApi.clusterEnv).toHaveBeenLastCalledWith("a", false);
  });
  it("accepts an omitted unbound cluster only for new-cluster policy activation", async () => {
    const { clusterName: _omitted, ...savedPlan } = preparation.plan;
    const saved = { ...preparation, plan: savedPlan };
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue({ tag: "tag-1", properties: {} });
    const payload = await withJavaRuntimePolicy([], draft, "a", true, saved);
    expect(JSON.parse(String(payload[0].Clusters.desired_config[0].properties.java_runtime_preparations)))
      .toEqual([{ request_id: 123, operation_id: operationId }]);
    await expect(withJavaRuntimePolicy([], draft, "a", false, saved)).rejects.toMatchObject({ code: "DEFAULT_JAVA_NOT_READY" });
  });
  it("keeps legacy deployments free of additional reads", async () => {
    const payload: [] = [];
    expect(await withJavaRuntimePolicy(payload, null, "a", false)).toBe(payload);
    expect(JavaRuntimeApi.clusterEnv).not.toHaveBeenCalled();
  });
  it("preserves cluster-env and consolidates the policy without mutating input", async () => {
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue({ tag: "tag-1", properties: { unrelated: "keep", java_home_overrides: "{}", java_runtime_policy: JSON.stringify(draft.policy) } });
    const payload = [{ Clusters: { desired_config: [{ type: "cluster-env", properties: { changed: "new" }, service_config_version_note: "test" }] } }];
    const result = await withJavaRuntimePolicy(payload, draft, "a", false);
    expect(result).toHaveLength(1);
    expect(result[0].Clusters.desired_config[0].properties).toMatchObject({ unrelated: "keep", changed: "new", java_runtime_policy_base_tag: "tag-1", java_runtime_policy: JSON.stringify(draft.policy) });
    expect(payload[0].Clusters.desired_config[0].properties).toEqual({ changed: "new" });
  });
  it("refuses to rebase edits for an existing cluster", async () => {
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue({ tag: "tag-2", properties: {} });
    await expect(withJavaRuntimePolicy([], draft, "a", false)).rejects.toMatchObject({ code: "POLICY_CONFLICT" });
  });
  it("recovers a saved policy without rewriting concurrent unrelated properties", async () => {
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue({ tag: "saved", properties: {
      java_runtime_policy: JSON.stringify(draft.policy), java_runtime_policy_base_tag: "tag-1",
      changed: "new", unrelated: "concurrent",
    } });
    const payload = [{ Clusters: { desired_config: [
      { type: "cluster-env", properties: { changed: "new" }, service_config_version_note: "test" },
      { type: "hdfs-site", properties: { replication: "1" }, service_config_version_note: "test" },
    ] } }];
    expect(await withJavaRuntimePolicy(payload, draft, "a", false)).toEqual([
      { Clusters: { desired_config: [payload[0].Clusters.desired_config[1]] } },
    ]);
    expect(payload[0].Clusters.desired_config).toHaveLength(2);
  });
  it("rejects equal policy with another base or an unsaved cluster property", async () => {
    for (const properties of [
      { java_runtime_policy_base_tag: "foreign", changed: "new" },
      { java_runtime_policy_base_tag: "tag-1", changed: "old" },
    ]) {
      vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue({ tag: "saved", properties: {
        java_runtime_policy: JSON.stringify(draft.policy), ...properties,
      } });
      const payload = [{ Clusters: { desired_config: [{ type: "cluster-env", properties: { changed: "new" }, service_config_version_note: "test" }] } }];
      await expect(withJavaRuntimePolicy(payload, draft, "a", false)).rejects.toMatchObject({ code: "POLICY_CONFLICT" });
    }
  });
  it("recovers prepared publication only with the original request and operation", async () => {
    const job = { ...preparation, plan: { ...preparation.plan, clusterName: "a" } };
    const saved = { java_runtime_policy: JSON.stringify(draft.policy), java_runtime_policy_base_tag: "tag-1" };
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue({ tag: "saved", properties: {
      ...saved, java_runtime_preparations: JSON.stringify([preparation.receipt]),
    } });
    expect(await withJavaRuntimePolicy([], draft, "a", false, job)).toEqual([]);
    for (const references of ["invalid", "[]", JSON.stringify([{ ...preparation.receipt, request_id: 124 }]),
      JSON.stringify([{ ...preparation.receipt, operation_id: "a75107e3-a549-4a5c-813d-a8386f598423" }]),
      JSON.stringify([preparation.receipt, preparation.receipt])]) {
      vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue({ tag: "saved", properties: {
        ...saved, java_runtime_preparations: references,
      } });
      await expect(withJavaRuntimePolicy([], draft, "a", false, job)).rejects.toMatchObject({ code: "POLICY_CONFLICT" });
    }
  });
  it("reconciles the actual initial payload after a lost new-cluster response", async () => {
    const initial = { ...draft, baseConfigTag: "" };
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue({ tag: "bootstrap", properties: {} });
    const publication = await withJavaRuntimePolicy([], initial, "a", true, preparation);
    const saved = publication[0].Clusters.desired_config[0].properties as Record<string, string>;
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue({ tag: "saved", properties: saved });
    expect(await withJavaRuntimePolicy([], initial, "a", true, preparation)).toEqual([]);
    const pending = [{ Clusters: { desired_config: [{ type: "cluster-env", properties: { pending: "unsaved" }, service_config_version_note: "test" }] } }];
    await expect(withJavaRuntimePolicy(pending, initial, "a", true, preparation))
      .rejects.toMatchObject({ code: "POLICY_CONFLICT" });
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue({ tag: "saved", properties: {
      ...saved, java_runtime_preparations: "[]",
    } });
    await expect(withJavaRuntimePolicy([], initial, "a", true, preparation))
      .rejects.toMatchObject({ code: "POLICY_CONFLICT" });
  });
  it("does not recover a receipt for a foreign runtime, catalog or cluster", async () => {
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue({ tag: "saved", properties: {
      java_runtime_policy: JSON.stringify(draft.policy), java_runtime_policy_base_tag: "tag-1",
      java_runtime_preparations: JSON.stringify([preparation.receipt]),
    } });
    for (const plan of [{ ...preparation.plan, clusterName: "b" },
      { ...preparation.plan, clusterName: "a", runtimeId: "java17" },
      { ...preparation.plan, clusterName: "a", catalogRevision: "other" }]) {
      await expect(withJavaRuntimePolicy([], draft, "a", false, { ...preparation, plan }))
        .rejects.toMatchObject({ code: "DEFAULT_JAVA_NOT_READY" });
    }
  });
  it("allows only legacy initialization of a new cluster", async () => {
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue({ tag: "bootstrap", properties: { unrelated: "keep" } });
    const result = await withJavaRuntimePolicy([], { ...draft, baseConfigTag: "" }, "a", true, preparation);
    expect(result[0].Clusters.desired_config[0].properties.java_runtime_policy_base_tag).toBe("bootstrap");
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue({ tag: "foreign", properties: { java_runtime_policy: JSON.stringify({ ...draft.policy, cluster_default: { runtime_id: "foreign" } }) } });
    await expect(withJavaRuntimePolicy([], { ...draft, baseConfigTag: "" }, "a", true, preparation)).rejects.toMatchObject({ code: "POLICY_CONFLICT" });
  });
  it("requires the matching default preparation receipt for a new managed cluster", async () => {
    for (const value of [null, { ...preparation, receipt: null },
      { ...preparation, plan: { ...preparation.plan, runtimeId: "java17" } },
      { ...preparation, plan: { ...preparation.plan, catalogRevision: "stale" } }]) {
      await expect(withJavaRuntimePolicy([], draft, "a", true, value)).rejects.toMatchObject({ code: "DEFAULT_JAVA_NOT_READY" });
    }
    expect(JavaRuntimeApi.clusterEnv).not.toHaveBeenCalled();
  });
  it("persists request references without claiming they prove preparation success", async () => {
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue({ tag: "tag-1", properties: {} });
    const result = await withJavaRuntimePolicy([], draft, "a", true, preparation);
    expect(JSON.parse(String(result[0].Clusters.desired_config[0].properties.java_runtime_preparations)))
      .toEqual([{ request_id: 123, operation_id: operationId }]);
  });
  it("preserves and deduplicates existing preparation references", async () => {
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue({ tag: "tag-1", properties: {
      java_runtime_preparations: JSON.stringify([{ request_id: 123, operation_id: operationId }]),
    } });
    const result = await withJavaRuntimePolicy([], draft, "a", true, preparation);
    expect(JSON.parse(String(result[0].Clusters.desired_config[0].properties.java_runtime_preparations))).toHaveLength(1);
  });
  it("requires preparation before enabling or changing an existing cluster default", async () => {
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue({ tag: "tag-1", properties: {} });
    await expect(withJavaRuntimePolicy([], draft, "a", false)).rejects.toMatchObject({ code: "DEFAULT_JAVA_NOT_READY" });
  });
  it("replaces stale references after whole-cluster preparation of the same default", async () => {
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue({ tag: "tag-1", properties: {
      java_runtime_policy: JSON.stringify(draft.policy), java_runtime_preparations: "obsolete",
    } });
    const result = await withJavaRuntimePolicy([], draft, "a", false, {
      ...preparation, plan: { ...preparation.plan, clusterName: "a" },
    });
    expect(JSON.parse(String(result[0].Clusters.desired_config[0].properties.java_runtime_preparations)))
      .toEqual([{ request_id: 123, operation_id: operationId }]);
  });
  it("replaces obsolete default observations with the new default preparation", async () => {
    const oldOperation = "a75107e3-a549-4a5c-813d-a8386f598423";
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue({ tag: "tag-1", properties: {
      java_runtime_policy: JSON.stringify({ ...draft.policy, cluster_default: { runtime_id: "java17" } }),
      java_runtime_preparations: JSON.stringify([{ request_id: 100, operation_id: oldOperation }]),
      unrelated: "keep",
    } });
    const result = await withJavaRuntimePolicy([], draft, "a", false, {
      ...preparation, plan: { ...preparation.plan, clusterName: "a" },
    });
    const properties = result[0].Clusters.desired_config[0].properties;
    expect(JSON.parse(String(properties.java_runtime_preparations))).toEqual([{ request_id: 123, operation_id: operationId }]);
    expect(properties.unrelated).toBe("keep");
  });
  it("rejects an existing-cluster receipt from another cluster or runtime", async () => {
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue({ tag: "tag-1", properties: {} });
    for (const plan of [{ ...preparation.plan, clusterName: "b" },
      { ...preparation.plan, clusterName: "a", runtimeId: "java17" }]) {
      await expect(withJavaRuntimePolicy([], draft, "a", false, { ...preparation, plan }))
        .rejects.toMatchObject({ code: "DEFAULT_JAVA_NOT_READY" });
    }
  });
});
