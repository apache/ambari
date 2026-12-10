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
import { useState } from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../../i18n";
import { JavaRuntimeApi, JavaRuntimeError, type JavaPolicy, type JavaRuntimeOptions, type JavaRuntimeQuery } from "../../api/javaRuntimeApi";
import JavaRuntimeSettings from "./JavaRuntimeSettings";
import type { JavaRuntimeDraft } from "./javaRuntimeSelection";

vi.mock("../../api/javaRuntimeApi", async importOriginal => ({
  ...await importOriginal<typeof import("../../api/javaRuntimeApi")>(),
  JavaRuntimeApi: { options: vi.fn(), policy: vi.fn() },
}));
const policy: JavaPolicy = { schema_version: 1, cluster_default: { runtime_id: "java11" }, services: {} };
const fixture = (query: JavaRuntimeQuery): JavaRuntimeOptions => ({
  schema_version: 1, catalog_revision: "catalog-1", base_config_tag: "tag-1", policy_enabled: true,
  managed_supported: true, stack_name: "BIGTOP", stack_version: "3.3.0", service_name: query.serviceName || null,
  service_version: query.serviceName ? "3.3.4-1" : null, cluster_default: policy.cluster_default,
  current_selection: { mode: "cluster_default" }, manual_overrides: [],
  target_hosts: query.hosts.map(hostname => ({ hostname, os_family: "redhat7", architecture: "x86_64" })),
  items: [8, 11].map(feature => ({ runtime_id: `java${feature}`, feature_version: feature, vendors: ["fixture"],
    releases: [`${feature}.fixture`], eligible: true, issues: [] })),
});
describe("service Java selector", () => {
  const change = vi.fn();
  const blocked = vi.fn();
  const props = () => ({ query: { clusterName: "cluster-a", hosts: ["n1"] }, services: ["HDFS"],
    scopeKey: "draft-a", draft: null, canEditDefault: true, canEditServices: true, onChange: change, onBlocked: blocked });
  beforeEach(async () => {
    vi.clearAllMocks();
    await i18n.changeLanguage("en");
    vi.mocked(JavaRuntimeApi.options).mockImplementation(async query => fixture(query));
    vi.mocked(JavaRuntimeApi.policy).mockResolvedValue(policy);
  });
  afterEach(cleanup);
  it("explains an Agent upgrade requirement before allowing a runtime selection", async () => {
    await i18n.changeLanguage("zh");
    vi.mocked(JavaRuntimeApi.options).mockImplementation(async query => ({ ...fixture(query),
      items: fixture(query).items.map(item => ({ ...item, eligible: false,
        issues: [{ hostname: "n1", component: null, error_code: "AGENT_UPGRADE_REQUIRED" }] })),
    }));
    render(<JavaRuntimeSettings {...props()} services={[]} />);
    const selection = await screen.findByRole("combobox", { name: "集群默认" });
    expect(Array.from((selection as HTMLSelectElement).options).filter(option => option.value).every(option => option.disabled)).toBe(true);
    fireEvent.click(screen.getByText("查看兼容性详情"));
    expect(screen.getAllByText(/目标主机的 Agent 需要升级/).length).toBeGreaterThan(0);
    await waitFor(() => expect(blocked).toHaveBeenLastCalledWith(true));
    expect(change).not.toHaveBeenCalled();
  });
  it("uses the cluster default and lets a service choose a compatible JDK", async () => {
    render(<JavaRuntimeSettings {...props()} />);
    const select = await screen.findByRole("combobox", { name: "HDFS (3.3.4-1)" });
    expect((select as HTMLSelectElement).value).toBe("cluster_default");
    fireEvent.change(select, { target: { value: "runtime:java8" } });
    expect(change).toHaveBeenCalledWith(expect.objectContaining({ baseConfigTag: "tag-1",
      policy: { ...policy, services: { HDFS: { mode: "runtime", runtime_id: "java8" } } } }));
  });
  it("restores a selection from persisted wizard state", async () => {
    const draft: JavaRuntimeDraft = { schema_version: 1, baseConfigTag: "tag-1", catalogRevision: "catalog-1",
      policy: { ...policy, services: { HDFS: { mode: "runtime", runtime_id: "java8" } } } };
    render(<JavaRuntimeSettings {...props()} draft={JSON.parse(JSON.stringify(draft))} />);
    expect((await screen.findByRole("combobox", { name: "HDFS (3.3.4-1)" }) as HTMLSelectElement).value).toBe("runtime:java8");
    await waitFor(() => expect(blocked).toHaveBeenLastCalledWith(false));
  });
  it("requires a default before choosing service versions for a new cluster", async () => {
    vi.mocked(JavaRuntimeApi.options).mockImplementation(async query => ({ ...fixture(query),
      base_config_tag: "", policy_enabled: false, cluster_default: null, current_selection: { mode: "legacy" } }));
    function Harness() {
      const [draft, setDraft] = useState<JavaRuntimeDraft | null>(null);
      return <JavaRuntimeSettings {...props()} query={{ stackName: "BIGTOP", stackVersion: "3.3.0", hosts: ["n1"] }} draft={draft} onChange={setDraft} />;
    }
    render(<Harness />);
    const service = await screen.findByRole("combobox", { name: "HDFS (3.3.4-1)" });
    expect((service as HTMLSelectElement).disabled).toBe(true);
    fireEvent.change(screen.getByRole("combobox", { name: "Cluster default" }), { target: { value: "java11" } });
    expect((service as HTMLSelectElement).disabled).toBe(false);
    expect((service as HTMLSelectElement).value).toBe("cluster_default");
  });
  it("honors edit permissions", async () => {
    render(<JavaRuntimeSettings {...props()} canEditDefault={false} canEditServices={false} />);
    await screen.findByRole("combobox", { name: "HDFS (3.3.4-1)" });
    expect(screen.getAllByRole("combobox").every(element => (element as HTMLSelectElement).disabled)).toBe(true);
    expect(change).not.toHaveBeenCalled();
  });
  it("blocks an incompatible restored choice without replacing it", async () => {
    vi.mocked(JavaRuntimeApi.options).mockImplementation(async query => ({ ...fixture(query), items: fixture(query).items.map(item => ({
      ...item, eligible: false, issues: [{ hostname: "n1", component: "NAMENODE", error_code: "OVERRIDE_CONFLICT" }],
    })) }));
    const draft: JavaRuntimeDraft = { schema_version: 1, baseConfigTag: "tag-1", catalogRevision: "catalog-1", policy };
    render(<JavaRuntimeSettings {...props()} draft={draft} />);
    await screen.findByRole("combobox", { name: "HDFS (3.3.4-1)" });
    await waitFor(() => expect(blocked).toHaveBeenLastCalledWith(true));
    expect(change).not.toHaveBeenCalled();
  });
  it("keeps explicit selections blocked when options fail and allows retry", async () => {
    vi.mocked(JavaRuntimeApi.options).mockRejectedValue(new JavaRuntimeError("CATALOG_INVALID"));
    const draft: JavaRuntimeDraft = { schema_version: 1, baseConfigTag: "tag-1", catalogRevision: "catalog-1", policy };
    render(<JavaRuntimeSettings {...props()} draft={draft} />);
    await screen.findByText(/administrator JDK catalog is unavailable/);
    expect(blocked).toHaveBeenLastCalledWith(true);
    vi.mocked(JavaRuntimeApi.options).mockImplementation(async query => fixture(query));
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await screen.findByRole("combobox", { name: "HDFS (3.3.4-1)" });
    await waitFor(() => expect(blocked).toHaveBeenLastCalledWith(false));
  });
  it("rejects stale configuration tags instead of rebasing the draft", async () => {
    render(<JavaRuntimeSettings {...props()} draft={{ schema_version: 1, baseConfigTag: "old-tag", catalogRevision: "catalog-1", policy }} />);
    await screen.findByText(/configuration changed/);
    expect(blocked).toHaveBeenLastCalledWith(true);
    expect(change).not.toHaveBeenCalled();
  });
  it("ignores late results from an earlier workflow scope", async () => {
    const pending: Array<() => void> = [];
    vi.mocked(JavaRuntimeApi.options).mockImplementation(query => query.hosts[0] === "n1"
      ? new Promise(resolve => pending.push(() => resolve({ ...fixture(query), items: fixture(query).items.map(item => ({ ...item, releases: ["stale-release"] })) })))
      : Promise.resolve(fixture(query)));
    const rendered = render(<JavaRuntimeSettings {...props()} />);
    rendered.rerender(<JavaRuntimeSettings {...props()} scopeKey="draft-b" query={{ clusterName: "cluster-b", hosts: ["n2"] }} />);
    await screen.findByRole("combobox", { name: "HDFS (3.3.4-1)" });
    await act(async () => { pending.forEach(resolve => resolve()); });
    expect(screen.queryByText(/stale-release/)).toBeNull();
  });
});
