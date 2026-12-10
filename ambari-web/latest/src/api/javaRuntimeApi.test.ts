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
import { JavaRuntimeApi, parseJavaPolicy, validateJavaOptions, type JavaRuntimeOptions } from "./javaRuntimeApi";
const mocks = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock("./config/axiosConfig", () => ({ supressErrorAmbariApi: mocks }));

export const runtimeOptions = (service: string | null = "HDFS"): JavaRuntimeOptions => ({
  schema_version: 1, catalog_revision: "catalog-1", base_config_tag: "tag-1", policy_enabled: true,
  managed_supported: true, stack_name: "BIGTOP", stack_version: "3.3.0", service_name: service,
  service_version: service ? "3.3.4-1" : null, cluster_default: { runtime_id: "java11" },
  current_selection: { mode: "cluster_default" },
  target_hosts: [{ hostname: "n1", os_family: "redhat7", architecture: "x86_64" }], manual_overrides: [],
  items: [8, 11].map(feature => ({ runtime_id: `java${feature}`, feature_version: feature,
    vendors: ["fixture"], releases: [`${feature}.fixture`], eligible: true, issues: [] })),
});
describe("managed Java response validation", () => {
  beforeEach(() => vi.clearAllMocks());
  it("accepts an omitted desired_configs only in explicit named-cluster initialization", async () => {
    mocks.get.mockResolvedValue({ data: { Clusters: { cluster_name: "new-cluster" } } });
    expect(await JavaRuntimeApi.clusterEnv("new-cluster", true)).toEqual({ tag: "", properties: {} });
    expect(mocks.get).toHaveBeenCalledTimes(1);
    await expect(JavaRuntimeApi.clusterEnv("new-cluster")).rejects.toThrow("INVALID_JAVA_RUNTIME_RESPONSE");
    await expect(JavaRuntimeApi.clusterEnv("foreign", true)).rejects.toThrow("INVALID_JAVA_RUNTIME_RESPONSE");
  });
  it("does not confuse malformed or unauthorized responses with initial empty configuration", async () => {
    for (const Clusters of [null, {}, { cluster_name: "new-cluster", desired_configs: null },
      { cluster_name: "new-cluster", desired_configs: [] }, { cluster_name: "new-cluster", desired_configs: "" }]) {
      mocks.get.mockResolvedValue({ data: { Clusters } });
      await expect(JavaRuntimeApi.clusterEnv("new-cluster", true)).rejects.toThrow("INVALID_JAVA_RUNTIME_RESPONSE");
    }
    mocks.get.mockRejectedValue(new Error("HTTP 403"));
    await expect(JavaRuntimeApi.clusterEnv("new-cluster", true)).rejects.toThrow("HTTP 403");
  });
  it("still reads and validates an existing selected configuration during initialization", async () => {
    mocks.get.mockResolvedValueOnce({ data: { Clusters: { cluster_name: "new-cluster",
      desired_configs: { "cluster-env": { tag: "saved-1" } } } } })
      .mockResolvedValueOnce({ data: { items: [{ type: "cluster-env", tag: "saved-1", properties: { existing: "keep" } }] } });
    expect(await JavaRuntimeApi.clusterEnv("new-cluster", true)).toEqual({ tag: "saved-1", properties: { existing: "keep" } });
  });
  const query = { clusterName: "cluster-a", serviceName: "HDFS", hosts: ["n1"] };
  it("requires the version, service and exact target set", () => {
    expect(validateJavaOptions(runtimeOptions(), query).schema_version).toBe(1);
    for (const change of [{ schema_version: 2 }, { service_name: "HIVE" }, { target_hosts: [] }, { service_version: null }]) {
      expect(() => validateJavaOptions({ ...runtimeOptions(), ...change }, query)).toThrow();
    }
  });
  it("accepts readiness only as a boolean observation of an existing managed cluster default", () => {
    const observation = { ...runtimeOptions(null), default_preparation_ready: false };
    const scope = { clusterName: "cluster-a", hosts: ["n1"] };
    expect(validateJavaOptions(observation, scope).default_preparation_ready).toBe(false);
    for (const value of ["true", null, 1]) {
      expect(() => validateJavaOptions({ ...observation, default_preparation_ready: value }, scope)).toThrow();
    }
    expect(() => validateJavaOptions({ ...runtimeOptions(), default_preparation_ready: true }, query)).toThrow();
    expect(() => validateJavaOptions({ ...observation, new_hosts: true }, { ...scope, newHosts: true })).toThrow();
  });
  it("rejects ambiguous eligibility and foreign issue identities", () => {
    for (const mutate of [
      (value: any) => { value.items[0].eligible = "true"; },
      (value: any) => { value.items[0].issues = [{ hostname: "foreign", component: null, error_code: "PLATFORM_UNSUPPORTED" }]; },
      (value: any) => { value.items[0].feature_version = true; },
      (value: any) => { value.items.push(value.items[0]); },
    ]) {
      const value = runtimeOptions(); mutate(value);
      expect(() => validateJavaOptions(value, query)).toThrow();
    }
  });
  it("copies policy snapshots and preserves unrelated selections", () => {
    const source = { schema_version: 1, cluster_default: { runtime_id: "java11" }, services: { HIVE: { mode: "runtime", runtime_id: "java8" } } };
    const result = parseJavaPolicy(source)!;
    result.services.HIVE = { mode: "cluster_default" };
    expect(source.services.HIVE.runtime_id).toBe("java8");
    expect(parseJavaPolicy("")).toBeNull();
    expect(() => parseJavaPolicy("{malformed}")).toThrow();
  });
  it("sends repeated, encoded and deduplicated host parameters", async () => {
    mocks.get.mockResolvedValue({ data: runtimeOptions() });
    await JavaRuntimeApi.options({ ...query, hosts: ["n1", "n1"] });
    expect(mocks.get.mock.calls[0][0]).toBe("/java_runtimes/options?cluster_name=cluster-a&service_name=HDFS&host=n1");
  });
  it("rejects configuration snapshots with another tag", async () => {
    mocks.get.mockResolvedValue({ data: { items: [{ type: "cluster-env", tag: "foreign", properties: {} }] } });
    await expect(JavaRuntimeApi.policy("a/b", "tag-1")).rejects.toThrow();
    expect(mocks.get.mock.calls[0][0]).toContain("a%2Fb");
  });
  it("queries new registered hosts only through the explicit cluster default mode", async () => {
    const query = { clusterName: "cluster-a", hosts: ["n1"], newHosts: true };
    const options = { ...runtimeOptions(null), new_hosts: true };
    mocks.get.mockResolvedValue({ data: options });
    expect((await JavaRuntimeApi.options(query)).new_hosts).toBe(true);
    expect(mocks.get.mock.calls[0][0]).toBe("/java_runtimes/options?cluster_name=cluster-a&new_hosts=true&host=n1");
    expect(() => validateJavaOptions({ ...options, new_hosts: false }, query)).toThrow();
    expect(() => validateJavaOptions(options, { ...query, newHosts: false })).toThrow();
  });
  it("does not use the new-host mode for another service or a missing cluster", async () => {
    await expect(JavaRuntimeApi.options({ hosts: ["n1"], newHosts: true })).rejects.toThrow("POLICY_INVALID");
    await expect(JavaRuntimeApi.options({ clusterName: "cluster-a", hosts: ["n1"], serviceName: "HDFS", newHosts: true })).rejects.toThrow("POLICY_INVALID");
    expect(mocks.get).not.toHaveBeenCalled();
  });
});
