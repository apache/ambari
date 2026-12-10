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

export type JavaSelection = { mode: "cluster_default" } | { mode: "runtime"; runtime_id: string };
export type JavaPolicy = {
  schema_version: 1;
  cluster_default: { runtime_id: string };
  services: Record<string, JavaSelection>;
};
export type JavaRuntimeQuery = {
  clusterName?: string;
  stackName?: string;
  stackVersion?: string;
  serviceName?: string;
  newHosts?: boolean;
  hosts: string[];
};
export type JavaRuntimeOption = {
  runtime_id: string;
  feature_version: number;
  vendors: string[];
  releases: string[];
  eligible: boolean;
  issues: Array<{ hostname: string | null; component: string | null; error_code: string }>;
};
export type JavaRuntimeOptions = {
  default_preparation_ready?: boolean;
  new_hosts?: boolean;
  schema_version: 1;
  catalog_revision: string;
  base_config_tag: string;
  policy_enabled: boolean;
  managed_supported: boolean;
  cluster_default: { runtime_id: string } | null;
  current_selection: JavaSelection | { mode: "legacy" };
  service_name: string | null;
  service_version: string | null;
  stack_name: string;
  stack_version: string;
  target_hosts: Array<{ hostname: string; os_family: string | null; architecture: string | null }>;
  manual_overrides: Array<{ scope?: string; home?: string; version?: number | string; error_code?: string }>;
  items: JavaRuntimeOption[];
};

const object = (value: unknown): value is Record<string, any> =>
  value !== null && typeof value === "object" && !Array.isArray(value);
const text = (value: unknown): value is string => typeof value === "string" && value.length > 0;
const strings = (value: unknown): value is string[] => Array.isArray(value) && value.every(text);
const selection = (value: unknown) => object(value)
  && (value.mode === "cluster_default" || (value.mode === "runtime" && text(value.runtime_id)));
export class JavaRuntimeError extends Error {
  constructor(public readonly code: string) { super(code); }
}
const invalid = (): never => { throw new JavaRuntimeError("INVALID_JAVA_RUNTIME_RESPONSE"); };

export function parseJavaPolicy(value: unknown): JavaPolicy | null {
  if (value == null || value === "") return null;
  let policy: unknown;
  try { policy = typeof value === "string" ? JSON.parse(value) : value; }
  catch { return invalid(); }
  if (!object(policy) || policy.schema_version !== 1 || !object(policy.cluster_default)
      || !text(policy.cluster_default.runtime_id) || !object(policy.services)
      || !Object.entries(policy.services).every(([name, choice]) => text(name) && selection(choice))) return invalid();
  return structuredClone(policy) as JavaPolicy;
}

export function validateJavaOptions(value: unknown, query: JavaRuntimeQuery): JavaRuntimeOptions {
  if (object(value) && value.default_preparation_ready !== undefined
      && (typeof value.default_preparation_ready !== "boolean" || !query.clusterName || !!query.serviceName
        || query.newHosts === true || value.policy_enabled !== true)) return invalid();
  if (!object(value) || value.schema_version !== 1 || !text(value.catalog_revision)
      || typeof value.base_config_tag !== "string" || typeof value.policy_enabled !== "boolean"
      || typeof value.managed_supported !== "boolean"
      || value.service_name !== (query.serviceName || null) || !text(value.stack_name) || !text(value.stack_version)
      || !Array.isArray(value.target_hosts) || !Array.isArray(value.manual_overrides) || !Array.isArray(value.items)) return invalid();
  if (!query.clusterName && (value.stack_name !== query.stackName || value.stack_version !== query.stackVersion)) return invalid();
  if ((value.new_hosts !== undefined && typeof value.new_hosts !== "boolean")
      || (query.newHosts ? value.new_hosts !== true : value.new_hosts === true)) return invalid();
  if (!value.target_hosts.every((host: unknown) => object(host) && text(host.hostname)
      && (host.os_family === null || text(host.os_family)) && (host.architecture === null || text(host.architecture)))) return invalid();
  const targets = value.target_hosts.map((host: { hostname: string }) => host.hostname).sort();
  if (JSON.stringify(targets) !== JSON.stringify([...new Set(query.hosts)].sort())) return invalid();
  if (value.policy_enabled ? !object(value.cluster_default) || !text(value.cluster_default.runtime_id)
      : value.cluster_default !== null) return invalid();
  if (!selection(value.current_selection) && !(object(value.current_selection) && value.current_selection.mode === "legacy")) return invalid();
  if (query.serviceName ? !text(value.service_version) : value.service_version !== null) return invalid();
  if (value.policy_enabled ? !selection(value.current_selection) : value.current_selection.mode !== "legacy") return invalid();
  if (!value.manual_overrides.every((entry: unknown) => object(entry)
      && (entry.scope === undefined || text(entry.scope)) && (entry.home === undefined || typeof entry.home === "string")
      && (entry.version === undefined || typeof entry.version === "string" || typeof entry.version === "number")
      && (entry.error_code === undefined || text(entry.error_code)))) return invalid();
  const ids = new Set<string>();
  for (const item of value.items) {
    if (!object(item) || !text(item.runtime_id) || ids.has(item.runtime_id)
        || !Number.isInteger(item.feature_version) || item.feature_version <= 0
        || !strings(item.vendors) || !item.vendors.length || !strings(item.releases) || !item.releases.length
        || typeof item.eligible !== "boolean" || !Array.isArray(item.issues)
        || !item.issues.every((issue: unknown) => object(issue) && text(issue.error_code)
          && (issue.hostname === null || targets.includes(issue.hostname))
          && (issue.component === null || text(issue.component)))
        || item.eligible !== (item.issues.length === 0) || (item.eligible && targets.length === 0)) return invalid();
    ids.add(item.runtime_id);
  }
  return structuredClone(value) as JavaRuntimeOptions;
}

export const JavaRuntimeApi = {
  async options(query: JavaRuntimeQuery, signal?: AbortSignal): Promise<JavaRuntimeOptions> {
    if ((query.newHosts !== undefined && typeof query.newHosts !== "boolean")
        || (query.newHosts && (!query.clusterName || query.serviceName))) throw new JavaRuntimeError("POLICY_INVALID");
    const params = new URLSearchParams();
    if (query.clusterName) params.set("cluster_name", query.clusterName);
    else {
      params.set("stack_name", query.stackName || "");
      params.set("stack_version", query.stackVersion || "");
    }
    if (query.serviceName) params.set("service_name", query.serviceName);
    if (query.newHosts) params.set("new_hosts", "true");
    [...new Set(query.hosts)].sort().forEach(host => params.append("host", host));
    const response = await supressErrorAmbariApi.get(`/java_runtimes/options?${params}`, { signal });
    return validateJavaOptions(response.data, query);
  },
  async policy(clusterName: string, tag: string, signal?: AbortSignal): Promise<JavaPolicy | null> {
    const params = new URLSearchParams({ type: "cluster-env", tag });
    const response = await supressErrorAmbariApi.get(`/clusters/${encodeURIComponent(clusterName)}/configurations?${params}`, { signal });
    const items = response.data?.items;
    if (!Array.isArray(items) || items.length !== 1 || items[0].type !== "cluster-env"
        || items[0].tag !== tag || !object(items[0].properties)) return invalid();
    return parseJavaPolicy(items[0].properties.java_runtime_policy);
  },
  async clusterEnv(clusterName: string, allowUnconfigured = false): Promise<{ tag: string; properties: Record<string, string> }> {
    const cluster = await supressErrorAmbariApi.get(`/clusters/${encodeURIComponent(clusterName)}?fields=Clusters/desired_configs/cluster-env`);
    if (!object(cluster.data?.Clusters)) return invalid();
    // A newly created cluster has no selected configurations yet. The Server
    // omits desired_configs rather than returning an empty object in this case.
    if (allowUnconfigured && cluster.data.Clusters.cluster_name === clusterName
        && !Object.prototype.hasOwnProperty.call(cluster.data.Clusters, "desired_configs")) {
      return { tag: "", properties: {} };
    }
    if (!object(cluster.data.Clusters.desired_configs)) return invalid();
    const selected = cluster.data.Clusters.desired_configs["cluster-env"];
    if (selected === undefined) return { tag: "", properties: {} };
    if (!object(selected) || !text(selected.tag)) return invalid();
    const params = new URLSearchParams({ type: "cluster-env", tag: selected.tag });
    const response = await supressErrorAmbariApi.get(`/clusters/${encodeURIComponent(clusterName)}/configurations?${params}`);
    const items = response.data?.items;
    if (!Array.isArray(items) || items.length !== 1 || items[0].type !== "cluster-env"
        || items[0].tag !== selected.tag || !object(items[0].properties)
        || !Object.values(items[0].properties).every(value => typeof value === "string")) return invalid();
    return { tag: selected.tag, properties: { ...items[0].properties } };
  },
};
