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
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../../../i18n";
import { JavaRuntimeApi } from "../../../api/javaRuntimeApi";
import AddHostJavaPreparation from "./AddHostJavaPreparation";
import type { JavaDefaultPreparationState } from "../../ClusterWizard/JavaDefaultPreparation";

const child = vi.hoisted(() => vi.fn());
vi.mock("../../ClusterWizard/JavaDefaultPreparation", () => ({ default: (props: any) => {
  child(props); return <div>Inherited JDK preparation</div>;
} }));
vi.mock("../../../api/javaRuntimeApi", async importOriginal => ({
  ...await importOriginal<typeof import("../../../api/javaRuntimeApi")>(),
  JavaRuntimeApi: { clusterEnv: vi.fn(), options: vi.fn() },
}));
const policy = { schema_version: 1, cluster_default: { runtime_id: "java11" }, services: {} };
const config = () => ({ tag: "version-7", properties: { java_runtime_policy: JSON.stringify(policy) } });
const props = () => ({ clusterName: "a", hosts: ["n2"], scopeKey: "add-host-a", canEdit: true,
  initial: { draft: null, job: null } as JavaDefaultPreparationState, onReady: vi.fn(), onSave: vi.fn() });
const outstanding = () => {
  const current = props();
  current.initial = { draft: { schema_version: 1, baseConfigTag: "version-7", catalogRevision: "catalog-1", policy: policy as any },
    job: { plan: { operationId: "975107e3-a549-4a5c-813d-a8386f598423", clusterName: "a", newHosts: true,
      policyTag: "version-7", catalogRevision: "catalog-1", runtimeId: "java11", hosts: ["n2"] },
      receipt: { schema_version: 1, request_id: 123, operation_id: "975107e3-a549-4a5c-813d-a8386f598423" } } };
  return current;
};

describe("new-host default Java preparation", () => {
  beforeEach(async () => {
    vi.resetAllMocks(); await i18n.changeLanguage("en");
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue(config());
    vi.mocked(JavaRuntimeApi.options).mockResolvedValue({ policy_enabled: true, base_config_tag: "version-7",
      catalog_revision: "catalog-1", cluster_default: policy.cluster_default } as any);
  });
  afterEach(cleanup);
  it("keeps legacy clusters independent of the managed Java catalog", async () => {
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue({ tag: "legacy", properties: {} });
    const current = props(); render(<AddHostJavaPreparation {...current} />);
    await waitFor(() => expect(current.onReady).toHaveBeenLastCalledWith(true));
    expect(JavaRuntimeApi.options).not.toHaveBeenCalled(); expect(child).not.toHaveBeenCalled();
  });
  it("loads the existing policy and queries explicitly registered new hosts", async () => {
    const current = props(); render(<AddHostJavaPreparation {...current} />);
    await screen.findByText("Inherited JDK preparation");
    expect(JavaRuntimeApi.options).toHaveBeenCalledWith({ clusterName: "a", newHosts: true, hosts: ["n2"] }, expect.any(AbortSignal));
    expect(child.mock.calls.at(-1)![0].initial).toEqual({ job: null, draft: {
      schema_version: 1, baseConfigTag: "version-7", catalogRevision: "catalog-1", policy,
    } });
    expect(current.onReady).toHaveBeenLastCalledWith(false);
  });
  it("blocks a configuration changed between reading policy and options", async () => {
    vi.mocked(JavaRuntimeApi.options).mockResolvedValue({ policy_enabled: true, base_config_tag: "version-8",
      catalog_revision: "catalog-1", cluster_default: policy.cluster_default } as any);
    const current = props(); render(<AddHostJavaPreparation {...current} />);
    await screen.findByRole("alert");
    expect(child).not.toHaveBeenCalled(); expect(current.onReady).toHaveBeenLastCalledWith(false);
  });
  it("does not treat a configuration read failure as a legacy cluster", async () => {
    vi.mocked(JavaRuntimeApi.clusterEnv).mockRejectedValue(new Error("unavailable"));
    const current = props(); render(<AddHostJavaPreparation {...current} />);
    await screen.findByRole("alert");
    expect(child).not.toHaveBeenCalled(); expect(current.onReady).toHaveBeenLastCalledWith(false);
  });
  it("preserves an unresolved task identity instead of replacing it on refresh", async () => {
    const current = props();
    current.initial = { draft: { schema_version: 1, baseConfigTag: "version-7", catalogRevision: "catalog-1", policy: policy as any },
      job: { plan: { operationId: "975107e3-a549-4a5c-813d-a8386f598423", clusterName: "a", newHosts: true,
        policyTag: "version-7", catalogRevision: "catalog-1", runtimeId: "java11", hosts: ["n2"] }, receipt: null } };
    render(<AddHostJavaPreparation {...current} />);
    await screen.findByText("Inherited JDK preparation");
    expect(child.mock.calls.at(-1)![0].initial).toEqual(current.initial);
  });
  it("keeps observing the original operation when reading the current policy fails", async () => {
    vi.mocked(JavaRuntimeApi.clusterEnv).mockRejectedValue(new Error("unavailable"));
    const current = outstanding(); render(<AddHostJavaPreparation {...current} />);
    await screen.findByText("Inherited JDK preparation");
    expect(JavaRuntimeApi.clusterEnv).not.toHaveBeenCalled();
    expect(child.mock.calls.at(-1)![0].initial).toEqual(current.initial);
    expect(screen.queryByRole("button", { name: "Reload current cluster default JDK" })).toBeNull();
    expect(current.onSave).not.toHaveBeenCalled();
    expect(current.onReady).not.toHaveBeenCalledWith(true);
  });
  it("reloads a changed default only after original completion and a durable clear", async () => {
    const current = outstanding();
    let saved!: () => void;
    current.onSave.mockReturnValueOnce(new Promise<void>(resolve => { saved = resolve; }));
    const nextPolicy = { ...policy, cluster_default: { runtime_id: "java17" } };
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue({ tag: "version-8", properties: { java_runtime_policy: JSON.stringify(nextPolicy) } });
    vi.mocked(JavaRuntimeApi.options).mockResolvedValue({ policy_enabled: true, base_config_tag: "version-8",
      catalog_revision: "catalog-2", cluster_default: nextPolicy.cluster_default } as any);
    render(<AddHostJavaPreparation {...current} />);
    await screen.findByText("Inherited JDK preparation");
    act(() => child.mock.calls.at(-1)![0].onSettled(true));
    fireEvent.click(screen.getByRole("button", { name: "Reload current cluster default JDK" }));
    expect(current.onSave).toHaveBeenCalledExactlyOnceWith({ draft: null, job: null });
    expect(JavaRuntimeApi.clusterEnv).not.toHaveBeenCalled();
    expect((screen.getByRole("button", { name: "Reload current cluster default JDK" }) as HTMLButtonElement).disabled).toBe(true);
    await act(async () => saved());
    await waitFor(() => expect(child.mock.calls.at(-1)![0].initial).toEqual({ job: null, draft: {
      schema_version: 1, baseConfigTag: "version-8", catalogRevision: "catalog-2", policy: nextPolicy,
    } }));
    expect(current.onReady).not.toHaveBeenCalledWith(true);
  });
  it("does not discard an outstanding operation when managed policy was removed", async () => {
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue({ tag: "legacy", properties: {} });
    const current = outstanding(); render(<AddHostJavaPreparation {...current} />);
    await screen.findByText("Inherited JDK preparation");
    expect(current.onReady).not.toHaveBeenCalledWith(true);
    act(() => child.mock.calls.at(-1)![0].onSettled(true));
    fireEvent.click(screen.getByRole("button", { name: "Reload current cluster default JDK" }));
    await waitFor(() => expect(current.onReady).toHaveBeenLastCalledWith(true));
    expect(current.onSave).toHaveBeenCalledExactlyOnceWith({ draft: null, job: null });
    expect(JavaRuntimeApi.options).not.toHaveBeenCalled();
  });
  it("retains the original identity if its completion checkpoint cannot be saved", async () => {
    const current = outstanding(); current.onSave.mockRejectedValue(new Error("save failed"));
    render(<AddHostJavaPreparation {...current} />);
    await screen.findByText("Inherited JDK preparation");
    act(() => child.mock.calls.at(-1)![0].onSettled(true));
    fireEvent.click(screen.getByRole("button", { name: "Reload current cluster default JDK" }));
    await screen.findByRole("alert");
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await screen.findByText("Inherited JDK preparation");
    expect(child.mock.calls.at(-1)![0].initial).toEqual(current.initial);
    expect(JavaRuntimeApi.clusterEnv).not.toHaveBeenCalled();
    expect(current.onReady).not.toHaveBeenCalledWith(true);
  });
  it("requires edit permission to clear a completed operation", async () => {
    const current = outstanding(); current.canEdit = false;
    render(<AddHostJavaPreparation {...current} />);
    await screen.findByText("Inherited JDK preparation");
    act(() => child.mock.calls.at(-1)![0].onSettled(true));
    const button = screen.getByRole("button", { name: "Reload current cluster default JDK" }) as HTMLButtonElement;
    expect(button.disabled).toBe(true); fireEvent.click(button);
    expect(current.onSave).not.toHaveBeenCalled();
  });
  it("cannot clear a publication whose request identity is still unresolved", async () => {
    const current = outstanding(); current.initial.job!.receipt = null;
    render(<AddHostJavaPreparation {...current} />);
    await screen.findByText("Inherited JDK preparation");
    act(() => child.mock.calls.at(-1)![0].onSettled(true));
    expect(screen.queryByRole("button", { name: "Reload current cluster default JDK" })).toBeNull();
    expect(current.onSave).not.toHaveBeenCalled();
    expect(JavaRuntimeApi.clusterEnv).not.toHaveBeenCalled();
  });
  it("ignores an old cluster response after the workflow changes", async () => {
    let resolve!: (value: { tag: string; properties: Record<string, string> }) => void;
    vi.mocked(JavaRuntimeApi.clusterEnv).mockReturnValueOnce(new Promise(done => { resolve = done; }));
    const current = props(); const view = render(<AddHostJavaPreparation {...current} />);
    view.rerender(<AddHostJavaPreparation {...current} clusterName="b" scopeKey="add-host-b" />);
    await screen.findByText("Inherited JDK preparation");
    await act(async () => resolve({ tag: "legacy", properties: {} }));
    expect(current.onReady).toHaveBeenLastCalledWith(false);
    expect(child.mock.calls.at(-1)![0].query.clusterName).toBe("b");
  });
});
