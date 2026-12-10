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
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../../i18n";
import { JavaRuntimeApi } from "../../api/javaRuntimeApi";
import ExistingClusterJavaPreparation from "./ExistingClusterJavaPreparation";
import type { JavaDefaultPreparationState } from "./JavaDefaultPreparation";
import type { JavaRuntimeDraft } from "./javaRuntimeSelection";

const child = vi.hoisted(() => vi.fn());
vi.mock("./JavaDefaultPreparation", () => ({ default: (props: any) => {
  child(props); return <><button onClick={() => props.onReady(true)}>Verify replacement default</button>
    <button onClick={() => props.onSettled(true)}>Confirm original execution ended</button></>;
} }));
vi.mock("../../api/javaRuntimeApi", async importOriginal => ({
  ...await importOriginal<typeof import("../../api/javaRuntimeApi")>(), JavaRuntimeApi: { clusterEnv: vi.fn(), options: vi.fn() },
}));
const draft: JavaRuntimeDraft = { schema_version: 1, baseConfigTag: "v7", catalogRevision: "c1",
  policy: { schema_version: 1, cluster_default: { runtime_id: "java11" }, services: {} } };
const props = () => ({ clusterName: "a", hosts: ["n1"], scopeKey: "add-services-a", draft: structuredClone(draft) as JavaRuntimeDraft | null,
  saved: null as JavaDefaultPreparationState | null, canPrepare: true, onSave: vi.fn(), onReady: vi.fn() });
const savedJob = (): JavaDefaultPreparationState => ({ draft, job: { plan: {
  operationId: "975107e3-a549-4a5c-813d-a8386f598423", clusterName: "a", runtimeId: "java11",
  policyTag: "intent-1", catalogRevision: "old-catalog", hosts: ["n1"],
}, receipt: { schema_version: 1, request_id: 123, operation_id: "975107e3-a549-4a5c-813d-a8386f598423" } } });

describe("Add Service default Java preparation", () => {
  beforeEach(async () => {
    vi.resetAllMocks(); await i18n.changeLanguage("en");
    vi.mocked(JavaRuntimeApi.options).mockResolvedValue({ base_config_tag: "v7", catalog_revision: "c1",
      default_preparation_ready: true } as any);
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue({ tag: "v7", properties: { java_runtime_policy: JSON.stringify({
      ...draft.policy, cluster_default: { runtime_id: "java17" },
    }) } });
  });
  afterEach(cleanup);
  it("keeps original operation observable without reading changed or unavailable metadata", () => {
    const current = props(); current.saved = savedJob(); current.draft = null;
    render(<ExistingClusterJavaPreparation {...current} />);
    expect(child.mock.calls.at(-1)![0].initial.job).toEqual(current.saved.job);
    expect(JavaRuntimeApi.clusterEnv).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Verify replacement default" }));
    expect(current.onReady).toHaveBeenLastCalledWith(false);
  });
  it("requires completion, a known receipt and write permission before releasing old intent", () => {
    const current = props(); current.saved = savedJob();
    const rendered = render(<ExistingClusterJavaPreparation {...current} />);
    const release = () => screen.getByRole("button", { name: "Continue with current selection after previous preparation" });
    expect((release() as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Confirm original execution ended" }));
    expect((release() as HTMLButtonElement).disabled).toBe(false);
    rendered.rerender(<ExistingClusterJavaPreparation {...current} canPrepare={false} />);
    expect((release() as HTMLButtonElement).disabled).toBe(true);
    rendered.rerender(<ExistingClusterJavaPreparation {...current} saved={{ ...current.saved!, job: { ...current.saved!.job!, receipt: null } }} />);
    expect((release() as HTMLButtonElement).disabled).toBe(true);
    expect(current.onSave).not.toHaveBeenCalled();
  });
  it("persists clearing the old identity before loading current preparation", async () => {
    const current = props(); current.saved = savedJob();
    let resolve!: () => void;
    current.onSave.mockReturnValue(new Promise<void>(done => { resolve = done; }));
    render(<ExistingClusterJavaPreparation {...current} />);
    fireEvent.click(screen.getByRole("button", { name: "Confirm original execution ended" }));
    fireEvent.click(screen.getByRole("button", { name: "Continue with current selection after previous preparation" }));
    expect(current.onSave).toHaveBeenCalledWith({ draft: current.draft, job: null });
    expect(JavaRuntimeApi.clusterEnv).not.toHaveBeenCalled();
    resolve();
    await waitFor(() => expect(JavaRuntimeApi.clusterEnv).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(child.mock.calls.at(-1)![0].initial.job).toBeNull());
  });
  it("retains the original identity when clearing it cannot be persisted", async () => {
    const current = props(); current.saved = savedJob(); current.onSave.mockRejectedValue(new Error("unavailable"));
    render(<ExistingClusterJavaPreparation {...current} />);
    fireEvent.click(screen.getByRole("button", { name: "Confirm original execution ended" }));
    fireEvent.click(screen.getByRole("button", { name: "Continue with current selection after previous preparation" }));
    await screen.findByRole("alert");
    expect(child.mock.calls.at(-1)![0].initial.job).toEqual(current.saved.job);
    expect(JavaRuntimeApi.clusterEnv).not.toHaveBeenCalled();
  });
  it("preserves the legacy path when no managed selection was made", async () => {
    const current = props(); current.draft = null; render(<ExistingClusterJavaPreparation {...current} />);
    await waitFor(() => expect(current.onReady).toHaveBeenLastCalledWith(true));
    expect(JavaRuntimeApi.clusterEnv).not.toHaveBeenCalled(); expect(child).not.toHaveBeenCalled();
  });
  it("does not require another default preparation for a service-only edit", async () => {
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue({ tag: "v7", properties: { java_runtime_policy: JSON.stringify(draft.policy) } });
    const current = props(); current.draft!.policy.services.HDFS = { mode: "cluster_default" };
    render(<ExistingClusterJavaPreparation {...current} />);
    await waitFor(() => expect(current.onReady).toHaveBeenLastCalledWith(true));
    expect(child).not.toHaveBeenCalled();
  });
  it("requires preparation of a replacement default and keeps its selector read-only", async () => {
    const current = props(); render(<ExistingClusterJavaPreparation {...current} />);
    await screen.findByRole("button", { name: "Verify replacement default" });
    expect(current.onReady).toHaveBeenLastCalledWith(false);
    expect(child.mock.calls.at(-1)![0]).toMatchObject({ query: { clusterName: "a", hosts: ["n1"] },
      initial: { draft, job: null }, defaultSelectionLocked: true, canEdit: true });
    fireEvent.click(screen.getByRole("button", { name: "Verify replacement default" }));
    expect(current.onReady).toHaveBeenLastCalledWith(true);
  });
  it("prepares the unchanged default when the server rejects old observations", async () => {
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue({ tag: "v7", properties: { java_runtime_policy: JSON.stringify(draft.policy) } });
    vi.mocked(JavaRuntimeApi.options).mockResolvedValue({ base_config_tag: "v7", catalog_revision: "c1",
      default_preparation_ready: false } as any);
    const current = props(); render(<ExistingClusterJavaPreparation {...current} />);
    await screen.findByRole("button", { name: "Verify replacement default" });
    expect(current.onReady).toHaveBeenLastCalledWith(false);
  });
  it("blocks missing readiness, foreign catalog and concurrent options snapshots", async () => {
    for (const options of [{ base_config_tag: "v7", catalog_revision: "c1" },
      { base_config_tag: "v8", catalog_revision: "c1", default_preparation_ready: true },
      { base_config_tag: "v7", catalog_revision: "foreign", default_preparation_ready: true }]) {
      vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue({ tag: "v7", properties: { java_runtime_policy: JSON.stringify(draft.policy) } });
      vi.mocked(JavaRuntimeApi.options).mockResolvedValue(options as any);
      const current = props(); render(<ExistingClusterJavaPreparation {...current} />);
      await screen.findByRole("alert");
      expect(current.onReady).toHaveBeenLastCalledWith(false);
      cleanup();
    }
  });
  it("requires preparation when opting a legacy cluster into managed selection", async () => {
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValue({ tag: "v7", properties: {} });
    render(<ExistingClusterJavaPreparation {...props()} />);
    await screen.findByRole("button", { name: "Verify replacement default" });
  });
  it("blocks stale configuration and failed reads instead of allowing deployment", async () => {
    vi.mocked(JavaRuntimeApi.clusterEnv).mockResolvedValueOnce({ tag: "v8", properties: {} }).mockRejectedValueOnce(new Error("unavailable"));
    const current = props(); render(<ExistingClusterJavaPreparation {...current} />);
    await screen.findByRole("alert");
    expect(current.onReady).toHaveBeenLastCalledWith(false); expect(child).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(JavaRuntimeApi.clusterEnv).toHaveBeenCalledTimes(2));
    expect(current.onReady).toHaveBeenLastCalledWith(false);
  });
  it("preserves the original task identity when reentering the wizard", async () => {
    const current = props(); current.canPrepare = false;
    current.saved = { draft, job: { plan: { operationId: "975107e3-a549-4a5c-813d-a8386f598423",
      clusterName: "a", runtimeId: "java11", policyTag: "intent-1", catalogRevision: "c1", hosts: ["n1"] }, receipt: null } };
    render(<ExistingClusterJavaPreparation {...current} />);
    await screen.findByRole("button", { name: "Verify replacement default" });
    expect(child.mock.calls.at(-1)![0].initial.job).toEqual(current.saved.job);
    expect(child.mock.calls.at(-1)![0].canEdit).toBe(false);
  });
});
