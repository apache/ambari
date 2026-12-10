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
import { supressErrorAmbariApi } from "./config/axiosConfig";
import { JavaRuntimeError } from "./javaRuntimeApi";
import { isAxiosError } from "axios";

export type JavaPreparationPlan = {
  operationId: string;
  // Scoped workflow persistence omits null object members for unbound drafts.
  clusterName?: string | null;
  runtimeId: string;
  policyTag: string;
  catalogRevision: string;
  hosts: string[];
  newHosts?: boolean;
};
export type JavaPreparationReceipt = { schema_version: 1; request_id: number; operation_id: string };
export type JavaPreparationHost = {
  hostname: string;
  task_id: number;
  task_status: string;
  preparation_finished: boolean;
  error_code?: string;
  result?: {
    status: "READY";
    source: "EXISTING" | "MANAGED_INSTALL";
    runtime_id: string;
    artifact_id: string | null;
    resolved_home: string;
  };
};
export type JavaPreparationStatus = JavaPreparationReceipt & {
  new_hosts?: boolean;
  cluster_name: string | null;
  runtime_id: string;
  policy_tag: string;
  catalog_revision: string;
  target_hosts: string[];
  ready: boolean;
  hosts: JavaPreparationHost[];
};

const object = (value: unknown): value is Record<string, any> =>
  value !== null && typeof value === "object" && !Array.isArray(value);
const text = (value: unknown): value is string => typeof value === "string" && value.trim().length > 0;
const id = (value: unknown): value is number => Number.isSafeInteger(value) && Number(value) > 0;
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const invalid = (): never => { throw new JavaRuntimeError("INVALID_JAVA_PREPARATION_RESPONSE"); };
const statuses = new Set(["PENDING", "QUEUED", "IN_PROGRESS", "HOLDING", "COMPLETED", "FAILED",
  "HOLDING_FAILED", "TIMEDOUT", "HOLDING_TIMEDOUT", "ABORTED", "SKIPPED_FAILED"]);

function validPlan(plan: JavaPreparationPlan): void {
  if (!uuid.test(plan.operationId) || !(plan.clusterName == null || text(plan.clusterName))
      || (plan.newHosts !== undefined && typeof plan.newHosts !== "boolean") || (plan.newHosts && !text(plan.clusterName))
      || !text(plan.runtimeId) || !text(plan.policyTag) || !text(plan.catalogRevision)
      || !Array.isArray(plan.hosts) || !plan.hosts.length || plan.hosts.length > 1000
      || !plan.hosts.every(text) || new Set(plan.hosts).size !== plan.hosts.length) {
    throw new JavaRuntimeError("INVALID_JAVA_PREPARATION_PLAN");
  }
}

export function validateJavaPreparationReceipt(value: unknown, operationId: string): JavaPreparationReceipt {
  if (!object(value) || value.schema_version !== 1 || !id(value.request_id)
      || value.operation_id !== operationId) return invalid();
  return { schema_version: 1, request_id: value.request_id, operation_id: value.operation_id };
}

export function validateJavaPreparationStatus(value: unknown, plan: JavaPreparationPlan,
  receipt: JavaPreparationReceipt): JavaPreparationStatus {
  validPlan(plan);
  validateJavaPreparationReceipt(receipt, plan.operationId);
  const identity = validateJavaPreparationReceipt(value, plan.operationId);
  if (!object(value) || identity.request_id !== receipt.request_id
      || (value.new_hosts !== undefined && typeof value.new_hosts !== "boolean")
      || (plan.newHosts ? value.new_hosts !== true : value.new_hosts === true)
      || value.cluster_name !== (plan.clusterName ?? null) || value.runtime_id !== plan.runtimeId
      || value.policy_tag !== plan.policyTag || value.catalog_revision !== plan.catalogRevision
      || !Array.isArray(value.target_hosts) || !value.target_hosts.every(text)
      || JSON.stringify([...value.target_hosts].sort()) !== JSON.stringify([...plan.hosts].sort())
      || typeof value.ready !== "boolean" || !Array.isArray(value.hosts)) return invalid();
  const hosts = new Set<string>();
  const tasks = new Set<number>();
  for (const host of value.hosts) {
    if (!object(host) || !plan.hosts.includes(host.hostname) || hosts.has(host.hostname)
        || !id(host.task_id) || tasks.has(host.task_id) || !statuses.has(host.task_status)
        || typeof host.preparation_finished !== "boolean"
        || (host.error_code !== undefined && !text(host.error_code))) return invalid();
    hosts.add(host.hostname); tasks.add(host.task_id);
    if (host.result !== undefined) {
      const result = host.result;
      if (host.task_status !== "COMPLETED" || host.error_code !== undefined || !object(result)
          || result.status !== "READY" || result.runtime_id !== plan.runtimeId
          || !text(result.resolved_home) || !result.resolved_home.startsWith("/")
          || !(result.source === "EXISTING" ? result.artifact_id === null
            : result.source === "MANAGED_INSTALL" && text(result.artifact_id))) return invalid();
    } else if (host.task_status === "COMPLETED" && !text(host.error_code)) return invalid();
  }
  const ready = hosts.size === plan.hosts.length
    && value.hosts.every((host: JavaPreparationHost) => host.task_status === "COMPLETED" && host.preparation_finished && !!host.result);
  if (value.ready !== ready) return invalid();
  return structuredClone(value) as JavaPreparationStatus;
}

export const JavaRuntimePreparationApi = {
  async cancel(plan: JavaPreparationPlan, receipt: JavaPreparationReceipt,
    signal?: AbortSignal): Promise<JavaPreparationReceipt> {
    validPlan(plan); validateJavaPreparationReceipt(receipt, plan.operationId);
    const params = new URLSearchParams({ operation_id: plan.operationId });
    const response = await supressErrorAmbariApi.post(
      `/java_runtimes/preparations/${receipt.request_id}/cancel?${params}`, null, { signal });
    if (response.status !== 202) return invalid();
    const accepted = validateJavaPreparationReceipt(response.data, plan.operationId);
    if (accepted.request_id !== receipt.request_id) return invalid();
    return accepted;
  },
  async recover(plan: JavaPreparationPlan, signal?: AbortSignal): Promise<JavaPreparationReceipt | null> {
    validPlan(plan);
    try {
      const response = await supressErrorAmbariApi.get(
        `/java_runtimes/preparations/operations/${plan.operationId}`, { signal });
      return validateJavaPreparationReceipt(response.data, plan.operationId);
    } catch (error) {
      if (isAxiosError(error) && error.response?.status === 404
          && error.response.data?.schema_version === 1 && error.response.data?.error_code === "OPERATION_NOT_FOUND") return null;
      throw error;
    }
  },
  async create(plan: JavaPreparationPlan, signal?: AbortSignal): Promise<JavaPreparationReceipt> {
    validPlan(plan);
    // Preserve the operation identity across recovery; never invent an automatic retry identity.
    const response = await supressErrorAmbariApi.post("/java_runtimes/preparations", {
      schema_version: 1, operation_id: plan.operationId, cluster_name: plan.clusterName ?? null,
      runtime_id: plan.runtimeId, policy_tag: plan.policyTag, hosts: [...plan.hosts].sort(),
      ...(plan.newHosts ? { new_hosts: true } : {}),
    }, { signal });
    if (response.status !== 202) return invalid();
    return validateJavaPreparationReceipt(response.data, plan.operationId);
  },
  async status(plan: JavaPreparationPlan, receipt: JavaPreparationReceipt,
    signal?: AbortSignal): Promise<JavaPreparationStatus> {
    validPlan(plan);
    validateJavaPreparationReceipt(receipt, plan.operationId);
    const params = new URLSearchParams({ operation_id: plan.operationId });
    const response = await supressErrorAmbariApi.get(
      `/java_runtimes/preparations/${receipt.request_id}?${params}`, { signal });
    return validateJavaPreparationStatus(response.data, plan, receipt);
  },
};
