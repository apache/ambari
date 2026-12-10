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
import { JavaRuntimeApi } from "../../../api/javaRuntimeApi";
import { JavaRuntimePreparationApi } from "../../../api/javaRuntimePreparationApi";
import ClusterDeploymentApi from "../../../api/clusterDeployment";
import type { JavaDefaultPreparationState } from "../../ClusterWizard/JavaDefaultPreparation";
import { prepareAddHostJava } from "./addHostJavaRuntime";

vi.mock("../../../api/javaRuntimeApi", async importOriginal => ({
  ...await importOriginal<typeof import("../../../api/javaRuntimeApi")>(),
  JavaRuntimeApi: { clusterEnv: vi.fn(), options: vi.fn() },
}));
vi.mock("../../../api/javaRuntimePreparationApi", async importOriginal => ({
  ...await importOriginal<typeof import("../../../api/javaRuntimePreparationApi")>(), JavaRuntimePreparationApi: { status: vi.fn() },
}));
vi.mock("../../../api/clusterDeployment", () => ({ default: { applyClusterConfigs: vi.fn() } }));
const operation = "975107e3-a549-4a5c-813d-a8386f598423";
const policy = { schema_version: 1 as const, cluster_default: { runtime_id: "java11" }, services: {} };
const reference = { request_id: 12, operation_id: operation };
const config = () => ({ tag: "v7", properties: { java_runtime_policy: JSON.stringify(policy),
  unrelated: "preserved", java_runtime_preparations: "[]" } });
const state = (): JavaDefaultPreparationState => ({
  draft: { schema_version: 1, baseConfigTag: "v7", catalogRevision: "c1", policy: structuredClone(policy) },
  job: { plan: { operationId: operation, clusterName: "a", newHosts: true, hosts: ["n2"],
    runtimeId: "java11", catalogRevision: "c1", policyTag: "v7" }, receipt: { schema_version: 1, ...reference } },
});

describe("Add Host Java deployment checkpoint", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue(config());
    vi.mocked(JavaRuntimeApi.options).mockResolvedValue({ policy_enabled: true, base_config_tag: "v7",
      catalog_revision: "c1", cluster_default: policy.cluster_default } as any);
    vi.mocked(JavaRuntimePreparationApi.status).mockResolvedValue({ ready: true } as any);
  });
  it("preserves legacy deployment without catalog or preparation calls", async () => {
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue({ tag: "legacy", properties: {} });
    await prepareAddHostJava("a", ["n2"]);
    expect(JavaRuntimeApi.options).not.toHaveBeenCalled();
    expect(JavaRuntimePreparationApi.status).not.toHaveBeenCalled();
    expect(ClusterDeploymentApi.applyClusterConfigs).not.toHaveBeenCalled();
  });
  it("persists the verified reference while preserving policy and unrelated properties", async () => {
    const saved = state(); await prepareAddHostJava("a", ["n2"], saved);
    expect(JavaRuntimePreparationApi.status).toHaveBeenCalledExactlyOnceWith(saved.job!.plan, saved.job!.receipt);
    const [cluster, payload] = vi.mocked(ClusterDeploymentApi.applyClusterConfigs).mock.calls[0];
    expect(cluster).toBe("a");
    expect(payload[0].Clusters.desired_config[0].properties).toMatchObject({ unrelated: "preserved",
      java_runtime_policy: JSON.stringify(policy), java_runtime_policy_base_tag: "v7",
      java_runtime_preparations: JSON.stringify([reference]),
    });
  });
  it.each(["missing", "foreign-cluster", "foreign-host", "ordinary-mode", "changed-default"])("blocks %s preparation", async failure => {
    const saved = state();
    if (failure === "foreign-cluster") saved.job!.plan.clusterName = "b";
    if (failure === "foreign-host") saved.job!.plan.hosts = ["n3"];
    if (failure === "ordinary-mode") saved.job!.plan.newHosts = false;
    if (failure === "changed-default") saved.job!.plan.runtimeId = "java17";
    await expect(prepareAddHostJava("a", ["n2"], failure === "missing" ? undefined : saved)).rejects.toMatchObject({ code: "DEFAULT_JAVA_NOT_READY" });
    expect(ClusterDeploymentApi.applyClusterConfigs).not.toHaveBeenCalled();
  });
  it("blocks unfinished execution even when a saved receipt exists", async () => {
    vi.mocked(JavaRuntimePreparationApi.status).mockResolvedValue({ ready: false } as any);
    await expect(prepareAddHostJava("a", ["n2"], state())).rejects.toMatchObject({ code: "DEFAULT_JAVA_NOT_READY" });
    expect(ClusterDeploymentApi.applyClusterConfigs).not.toHaveBeenCalled();
  });
  it("rechecks a stored reference after a lost configuration response without writing again", async () => {
    const current = config(); current.tag = "v8"; current.properties.java_runtime_preparations = JSON.stringify([reference]);
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue(current);
    vi.mocked(JavaRuntimeApi.options).mockResolvedValue({ policy_enabled: true, base_config_tag: "v8",
      catalog_revision: "c1", cluster_default: policy.cluster_default } as any);
    await prepareAddHostJava("a", ["n2"], state());
    expect(JavaRuntimePreparationApi.status).toHaveBeenCalledTimes(1);
    expect(ClusterDeploymentApi.applyClusterConfigs).not.toHaveBeenCalled();
  });
  it("rejects a concurrent config edit before reference publication", async () => {
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValueOnce(config()).mockResolvedValueOnce({ ...config(), tag: "v8" });
    await expect(prepareAddHostJava("a", ["n2"], state())).rejects.toMatchObject({ code: "POLICY_CONFLICT" });
    expect(ClusterDeploymentApi.applyClusterConfigs).not.toHaveBeenCalled();
  });
  it("rejects malformed existing references instead of treating them as verified", async () => {
    const current = config(); current.properties.java_runtime_preparations = JSON.stringify([{ request_id: 12 }]);
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue(current);
    await expect(prepareAddHostJava("a", ["n2"], state())).rejects.toMatchObject({ code: "DEFAULT_JAVA_NOT_READY" });
    expect(ClusterDeploymentApi.applyClusterConfigs).not.toHaveBeenCalled();
  });
});
