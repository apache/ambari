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
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import i18n from "../../i18n";
import { JavaRuntimeApi, type JavaPolicy } from "../../api/javaRuntimeApi";
import WorkflowStateApi from "../../api/workflowStateApi";
import { HostsApi } from "../../api/hostsApi";
import ConfigsApi from "../../api/configsApi";
import ServiceJavaRuntime from "./ServiceJavaRuntime";

const initialPolicy: JavaPolicy = { schema_version: 1, cluster_default: { runtime_id: "java11" }, services: {} };
let policy: JavaPolicy;
let tag: string;
let properties: Record<string, string>;
let state: any;
beforeEach(async () => {
  await i18n.changeLanguage("en");
  policy = structuredClone(initialPolicy); tag = "tag-1";
  properties = { java_runtime_policy: JSON.stringify(policy), unrelated: "preserved" };
  state = { revision: 0, workflow: "IDLE", phase: "IDLE", values: {} };
  vi.spyOn(WorkflowStateApi, "get").mockImplementation(async () => structuredClone(state));
  vi.spyOn(WorkflowStateApi, "put").mockImplementation(async (_scope, update) => {
    expect(update.expected_revision).toBe(state.revision);
    state = { ...update, revision: state.revision + 1, values: update.workflow === "IDLE" ? {} : update.values };
    return structuredClone(state);
  });
  vi.spyOn(HostsApi, "getAllHosts").mockResolvedValue({ items: [{ Hosts: { host_name: "n1" } }] } as any);
  vi.spyOn(JavaRuntimeApi, "options").mockImplementation(async query => ({
    schema_version: 1, catalog_revision: "catalog-1", base_config_tag: tag, policy_enabled: true,
    managed_supported: true, stack_name: "BIGTOP", stack_version: "3.3.0", service_name: query.serviceName || null,
    service_version: query.serviceName ? "3.3.4-1" : null, cluster_default: policy.cluster_default,
    current_selection: query.serviceName ? policy.services[query.serviceName] || { mode: "cluster_default" } : { mode: "cluster_default" },
    default_preparation_ready: true, manual_overrides: [],
    target_hosts: [{ hostname: "n1", os_family: "redhat7", architecture: "x86_64" }],
    items: [8, 11].map(feature => ({ runtime_id: `java${feature}`, feature_version: feature,
      vendors: ["fixture"], releases: [`${feature}.fixture`], eligible: true, issues: [] })),
  }));
  vi.spyOn(JavaRuntimeApi, "policy").mockImplementation(async () => structuredClone(policy));
  vi.spyOn(JavaRuntimeApi, "clusterEnv").mockImplementation(async () => ({ tag, properties: { ...properties } } as any));
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });
const props = { clusterId: 1, clusterName: "cluster-a", serviceName: "HDFS", canEdit: true, canEditDefault: false, current: true };
it.each([false, true])("saves through the real selector, readiness and policy merge; lost response=%s", async lostResponse => {
  const save = vi.spyOn(ConfigsApi, "saveConfigs").mockImplementation(async (_cluster, body) => {
    properties = body.Clusters.desired_config[0].properties;
    policy = JSON.parse(properties.java_runtime_policy); tag = "tag-2";
    if (lostResponse) throw new Error("response lost after commit");
    return {};
  });
  let mounted = render(<ServiceJavaRuntime {...props} />);
  const selector = await screen.findByRole("combobox", { name: "HDFS (3.3.4-1)" });
  expect((screen.getByRole("combobox", { name: "Cluster default" }) as HTMLSelectElement).disabled).toBe(true);
  fireEvent.change(selector, { target: { value: "runtime:java8" } });
  const submit = await screen.findByRole("button", { name: "Save JDK selection" });
  await waitFor(() => expect((submit as HTMLButtonElement).disabled).toBe(false));
  expect(state.workflow).toBe("SERVICE_JAVA_CONFIG");
  mounted.unmount(); mounted = render(<ServiceJavaRuntime {...props} />);
  expect((await screen.findByRole("combobox", { name: "HDFS (3.3.4-1)" }) as HTMLSelectElement).value).toBe("runtime:java8");
  const restoredSubmit = screen.getByRole("button", { name: "Save JDK selection" });
  await waitFor(() => expect((restoredSubmit as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(restoredSubmit);
  if (lostResponse) {
    await screen.findByRole("alert");
    expect(state.workflow).toBe("SERVICE_JAVA_CONFIG");
    fireEvent.click(restoredSubmit);
  }
  await screen.findByText(/JDK selection saved/);
  expect(policy).toEqual({ ...initialPolicy, services: { HDFS: { mode: "runtime", runtime_id: "java8" } } });
  expect(properties.unrelated).toBe("preserved");
  expect(save).toHaveBeenCalledTimes(1);
  expect(state.workflow).toBe("IDLE");
});
