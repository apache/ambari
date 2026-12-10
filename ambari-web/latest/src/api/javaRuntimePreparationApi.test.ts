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
import { JavaRuntimePreparationApi, validateJavaPreparationStatus, type JavaPreparationPlan } from "./javaRuntimePreparationApi";
const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }));
vi.mock("./config/axiosConfig", () => ({ supressErrorAmbariApi: api }));

const plan: JavaPreparationPlan = {
  operationId: "975107e3-a549-4a5c-813d-a8386f598423", clusterName: null,
  runtimeId: "java11", policyTag: "draft-1", catalogRevision: "catalog-1", hosts: ["n1", "n2"],
};
const receipt = { schema_version: 1 as const, request_id: 123, operation_id: plan.operationId };
const complete = () => ({ ...receipt, cluster_name: null, runtime_id: plan.runtimeId,
  policy_tag: plan.policyTag, catalog_revision: plan.catalogRevision, target_hosts: [...plan.hosts], ready: true,
  hosts: plan.hosts.map((hostname, index) => ({ hostname, task_id: 400 + index, task_status: "COMPLETED", preparation_finished: true,
    result: { status: "READY", source: "EXISTING", runtime_id: "java11", artifact_id: null, resolved_home: "/opt/java11" } })),
});

describe("default Java preparation transport", () => {
  beforeEach(() => vi.resetAllMocks());
  it("restores an unbound persisted plan with its null cluster member omitted", async () => {
    const { clusterName: _omitted, ...saved } = plan;
    api.get.mockResolvedValue({ data: complete() });
    expect((await JavaRuntimePreparationApi.status(saved, receipt)).ready).toBe(true);
    expect(api.post).not.toHaveBeenCalled();
    expect(() => validateJavaPreparationStatus({ ...complete(), cluster_name: "foreign" }, saved, receipt)).toThrow();
    await expect(JavaRuntimePreparationApi.create({ ...saved, newHosts: true })).rejects.toThrow("INVALID_JAVA_PREPARATION_PLAN");
  });
  it("publishes a scoped request without treating acceptance as readiness", async () => {
    api.post.mockResolvedValue({ status: 202, data: receipt });
    expect(await JavaRuntimePreparationApi.create(plan)).toEqual(receipt);
    expect(api.post).toHaveBeenCalledWith("/java_runtimes/preparations", {
      schema_version: 1, operation_id: plan.operationId, cluster_name: null,
      runtime_id: "java11", policy_tag: "draft-1", hosts: ["n1", "n2"],
    }, { signal: undefined });
    expect(api.get).not.toHaveBeenCalled();
  });
  it("does not republish after a lost response", async () => {
    api.post.mockRejectedValue(new Error("connection lost"));
    await expect(JavaRuntimePreparationApi.create(plan)).rejects.toThrow("connection lost");
    expect(api.post).toHaveBeenCalledTimes(1);
  });
  it("recovers the original receipt without publishing", async () => {
    api.get.mockResolvedValue({ data: receipt });
    expect(await JavaRuntimePreparationApi.recover(plan)).toEqual(receipt);
    expect(api.get).toHaveBeenCalledWith(`/java_runtimes/preparations/operations/${plan.operationId}`, { signal: undefined });
    expect(api.post).not.toHaveBeenCalled();
  });
  it("requests cancellation for the exact persisted operation without claiming completion", async () => {
    api.post.mockResolvedValue({ status: 202, data: receipt });
    expect(await JavaRuntimePreparationApi.cancel(plan, receipt)).toEqual(receipt);
    expect(api.post).toHaveBeenCalledWith(`/java_runtimes/preparations/123/cancel?operation_id=${plan.operationId}`,
      null, { signal: undefined });
    expect(api.get).not.toHaveBeenCalled();
  });
  it("rejects cancellation receipts for another request or unaccepted responses", async () => {
    for (const response of [{ status: 200, data: receipt }, { status: 202, data: { ...receipt, request_id: 124 } }]) {
      api.post.mockResolvedValue(response);
      await expect(JavaRuntimePreparationApi.cancel(plan, receipt)).rejects.toThrow("INVALID_JAVA_PREPARATION_RESPONSE");
    }
  });
  it("treats only the structured missing-operation response as absent", async () => {
    api.get.mockRejectedValue({ isAxiosError: true, response: { status: 404,
      data: { schema_version: 1, error_code: "OPERATION_NOT_FOUND" } } });
    expect(await JavaRuntimePreparationApi.recover(plan)).toBeNull();
    for (const data of [{}, { schema_version: 2, error_code: "OPERATION_NOT_FOUND" },
      { schema_version: 1, error_code: "TARGET_NOT_FOUND" }]) {
      api.get.mockRejectedValue({ isAxiosError: true, response: { status: 404, data } });
      await expect(JavaRuntimePreparationApi.recover(plan)).rejects.toBeTruthy();
    }
  });
  it("rejects recovery receipts from another operation", async () => {
    api.get.mockResolvedValue({ data: { ...receipt, operation_id: "foreign" } });
    await expect(JavaRuntimePreparationApi.recover(plan)).rejects.toThrow("INVALID_JAVA_PREPARATION_RESPONSE");
  });
  it("rejects malformed receipts and non-accepted publications", async () => {
    for (const value of [{ status: 200, data: receipt }, { status: 202, data: { ...receipt, request_id: 0 } },
      { status: 202, data: { ...receipt, operation_id: "foreign" } }]) {
      api.post.mockResolvedValue(value);
      await expect(JavaRuntimePreparationApi.create(plan)).rejects.toThrow("INVALID_JAVA_PREPARATION_RESPONSE");
    }
  });
  it("rejects ambiguous plans before transport", async () => {
    for (const change of [{ hosts: [] }, { hosts: ["n1", "n1"] }, { operationId: "unknown" }, { policyTag: "" }]) {
      await expect(JavaRuntimePreparationApi.create({ ...plan, ...change })).rejects.toThrow("INVALID_JAVA_PREPARATION_PLAN");
    }
    expect(api.post).not.toHaveBeenCalled();
  });
  it("preserves explicit new-host scope in publication and progress validation", async () => {
    const newHostPlan = { ...plan, clusterName: "cluster-b", newHosts: true };
    api.post.mockResolvedValue({ status: 202, data: receipt });
    await JavaRuntimePreparationApi.create(newHostPlan);
    expect(api.post.mock.calls[0][1]).toMatchObject({ cluster_name: "cluster-b", new_hosts: true });
    const progress = { ...complete(), cluster_name: "cluster-b", new_hosts: true };
    expect(validateJavaPreparationStatus(progress, newHostPlan, receipt).ready).toBe(true);
    expect(() => validateJavaPreparationStatus({ ...progress, new_hosts: false }, newHostPlan, receipt)).toThrow();
    expect(() => validateJavaPreparationStatus(progress, { ...newHostPlan, newHosts: false }, receipt)).toThrow();
  });
  it("does not prepare new hosts without an existing cluster", async () => {
    await expect(JavaRuntimePreparationApi.create({ ...plan, newHosts: true })).rejects.toThrow("INVALID_JAVA_PREPARATION_PLAN");
    expect(api.post).not.toHaveBeenCalled();
  });
  it("polls only the matching persisted request with cancellation", async () => {
    api.get.mockResolvedValue({ data: complete() });
    const signal = new AbortController().signal;
    expect((await JavaRuntimePreparationApi.status(plan, receipt, signal)).ready).toBe(true);
    expect(api.get).toHaveBeenCalledWith(`/java_runtimes/preparations/123?operation_id=${plan.operationId}`, { signal });
  });
  it("rejects stale scope and version identities", () => {
    for (const change of [{ request_id: 124 }, { operation_id: "foreign" }, { cluster_name: "other" },
      { runtime_id: "java17" }, { policy_tag: "old" }, { catalog_revision: "old" }, { target_hosts: ["n1"] }]) {
      expect(() => validateJavaPreparationStatus({ ...complete(), ...change }, plan, receipt)).toThrow();
    }
  });
  it("keeps incomplete target sets unresolved", () => {
    const value = complete(); value.hosts.pop(); value.ready = false;
    expect(validateJavaPreparationStatus(value, plan, receipt).ready).toBe(false);
    value.ready = true;
    expect(() => validateJavaPreparationStatus(value, plan, receipt)).toThrow();
  });
  it("requires execution completion separately from runtime readiness", () => {
    const value = complete(); value.hosts[0].preparation_finished = false;
    expect(() => validateJavaPreparationStatus(value, plan, receipt)).toThrow();
    value.ready = false;
    expect(validateJavaPreparationStatus(value, plan, receipt).ready).toBe(false);
    delete (value.hosts[0] as any).preparation_finished;
    expect(() => validateJavaPreparationStatus(value, plan, receipt)).toThrow();
  });
  it("rejects foreign hosts, duplicate tasks and invalid task states", () => {
    for (const mutate of [
      (value: any) => { value.hosts[0].hostname = "foreign"; },
      (value: any) => { value.hosts[1].task_id = value.hosts[0].task_id; },
      (value: any) => { value.hosts[1].hostname = "n1"; },
      (value: any) => { value.hosts[0].task_status = "SUCCESS"; },
      (value: any) => { value.hosts[0].task_id = "400"; },
    ]) {
      const value = complete(); mutate(value);
      expect(() => validateJavaPreparationStatus(value, plan, receipt)).toThrow();
    }
  });
  it("never accepts a completed task without verified runtime output", () => {
    for (const mutate of [
      (value: any) => { delete value.hosts[0].result; },
      (value: any) => { value.hosts[0].result.runtime_id = "java17"; },
      (value: any) => { value.hosts[0].result.resolved_home = "relative/java"; },
      (value: any) => { value.hosts[0].result.source = "MANAGED_INSTALL"; },
      (value: any) => { value.hosts[0].task_status = "IN_PROGRESS"; },
    ]) {
      const value = complete(); mutate(value);
      expect(() => validateJavaPreparationStatus(value, plan, receipt)).toThrow();
    }
  });
  it("preserves failed or rejected observations as not ready", () => {
    for (const task_status of ["FAILED", "TIMEDOUT", "ABORTED", "COMPLETED"]) {
      const value: any = complete(); value.ready = false;
      delete value.hosts[0].result;
      Object.assign(value.hosts[0], { task_status, error_code: "RESULT_IDENTITY_MISMATCH" });
      expect(validateJavaPreparationStatus(value, plan, receipt).ready).toBe(false);
    }
  });
});
