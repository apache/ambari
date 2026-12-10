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
import { useEffect } from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../../i18n";
import JavaDefaultPreparation, { type JavaDefaultPreparationState } from "./JavaDefaultPreparation";
import { JavaRuntimePreparationApi, type JavaPreparationPlan } from "../../api/javaRuntimePreparationApi";

vi.mock("../../api/javaRuntimePreparationApi", () => ({ JavaRuntimePreparationApi: { create: vi.fn(), status: vi.fn(), recover: vi.fn(), cancel: vi.fn() } }));
vi.mock("./JavaRuntimeSettings", () => ({ default: (props: any) => {
  useEffect(() => props.onBlocked(false), [props.onBlocked]);
  return <button disabled={!props.canEditDefault} onClick={() => props.onChange(null)}>Change default</button>;
} }));

const plan: JavaPreparationPlan = { operationId: "975107e3-a549-4a5c-813d-a8386f598423", clusterName: null,
  runtimeId: "java11", policyTag: "draft-1", catalogRevision: "catalog-1", hosts: ["n1"] };
const receipt = { schema_version: 1 as const, request_id: 123, operation_id: plan.operationId };
const draft: NonNullable<JavaDefaultPreparationState["draft"]> = { schema_version: 1,
  baseConfigTag: "", catalogRevision: "catalog-1", policy: { schema_version: 1,
    cluster_default: { runtime_id: "java11" }, services: {} } };
const restored = () => ({ draft, job: { plan, receipt } });
const observed = (ready = true) => ({ ...receipt, cluster_name: null, runtime_id: "java11", policy_tag: "draft-1",
  catalog_revision: "catalog-1", target_hosts: ["n1"], ready,
  hosts: [{ hostname: "n1", task_id: 400, task_status: ready ? "COMPLETED" : "IN_PROGRESS", preparation_finished: ready,
    ...(ready ? { result: { status: "READY" as const, source: "EXISTING" as const,
      runtime_id: "java11", artifact_id: null, resolved_home: "/opt/java11" } } : {}) }],
});
const props = (initial: JavaDefaultPreparationState = { draft, job: null }) => ({
  query: { stackName: "BIGTOP", stackVersion: "3.3.0", hosts: ["n1"] }, scopeKey: "draft-a",
  initial, canEdit: true, onSave: vi.fn().mockResolvedValue(undefined), onReady: vi.fn(), onSettled: vi.fn(),
});
describe("default Java host preparation", () => {
  beforeEach(async () => {
    vi.resetAllMocks(); await i18n.changeLanguage("en");
    vi.mocked(JavaRuntimePreparationApi.create).mockImplementation(async submitted => ({ ...receipt, operation_id: submitted.operationId }));
    vi.mocked(JavaRuntimePreparationApi.status).mockResolvedValue(observed());
  });
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
  it("observes the original completed request after persistence omits null clusterName", async () => {
    const saved = structuredClone(restored());
    delete saved.job.plan.clusterName;
    const current = props(saved);
    render(<JavaDefaultPreparation {...current} />);
    await waitFor(() => expect(current.onReady).toHaveBeenLastCalledWith(true));
    expect(JavaRuntimePreparationApi.status).toHaveBeenCalledWith(saved.job.plan, receipt, expect.any(AbortSignal));
    expect(JavaRuntimePreparationApi.create).not.toHaveBeenCalled();
    expect(current.onSave).not.toHaveBeenCalled();
  });
  it("does not treat an omitted cluster as a matching existing-cluster request", async () => {
    const saved = structuredClone(restored());
    delete saved.job.plan.clusterName;
    const current = { ...props(saved), query: { clusterName: "cluster-a", hosts: ["n1"] } };
    render(<JavaDefaultPreparation {...current} />);
    await screen.findByText(/target hosts or JDK changed/);
    expect(JavaRuntimePreparationApi.status).not.toHaveBeenCalled();
    expect(JavaRuntimePreparationApi.create).not.toHaveBeenCalled();
    expect(current.onReady).toHaveBeenLastCalledWith(false);
  });
  it("publishes on HTTP when randomUUID is unavailable but secure random values exist", async () => {
    const getRandomValues = crypto.getRandomValues.bind(crypto);
    vi.stubGlobal("crypto", { getRandomValues });
    const current = props();
    render(<JavaDefaultPreparation {...current} />);
    fireEvent.click(screen.getByRole("button", { name: "Prepare JDK" }));
    await waitFor(() => expect(JavaRuntimePreparationApi.create).toHaveBeenCalledTimes(1));
    const submitted = vi.mocked(JavaRuntimePreparationApi.create).mock.calls[0][0];
    const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
    expect(submitted.operationId).toMatch(uuid);
    expect(submitted.policyTag).toMatch(uuid);
    expect(submitted.operationId).not.toBe(submitted.policyTag);
    await waitFor(() => expect(current.onReady).toHaveBeenLastCalledWith(true));
  });
  it("reports UUID generation failure, unlocks and permits a safe first publication after recovery", async () => {
    const getRandomValues = crypto.getRandomValues.bind(crypto);
    vi.stubGlobal("crypto", {});
    const current = props();
    render(<JavaDefaultPreparation {...current} />);
    const button = screen.getByRole("button", { name: "Prepare JDK" }) as HTMLButtonElement;
    fireEvent.click(button);
    await screen.findByText("Could not confirm JDK preparation. Service deployment remains blocked.");
    await waitFor(() => expect(button.disabled).toBe(false));
    expect(current.onSave).not.toHaveBeenCalled();
    expect(JavaRuntimePreparationApi.create).not.toHaveBeenCalled();
    expect(current.onReady).toHaveBeenLastCalledWith(false);
    vi.stubGlobal("crypto", { getRandomValues });
    fireEvent.click(button);
    await waitFor(() => expect(current.onReady).toHaveBeenLastCalledWith(true));
    expect(JavaRuntimePreparationApi.create).toHaveBeenCalledTimes(1);
  });
  it("requires a selected default and edit permission", async () => {
    const current = props({ draft: null, job: null }); current.canEdit = false;
    render(<JavaDefaultPreparation {...current} />);
    expect((screen.getByRole("button", { name: "Prepare JDK" }) as HTMLButtonElement).disabled).toBe(true);
    await waitFor(() => expect(current.onReady).toHaveBeenLastCalledWith(false));
    expect(JavaRuntimePreparationApi.create).not.toHaveBeenCalled();
  });
  it("pins new-host preparation to the saved cluster default and configuration tag", async () => {
    const current = { ...props({ draft: { ...draft, baseConfigTag: "version-7" }, job: null }),
      query: { clusterName: "cluster-a", newHosts: true, hosts: ["n2"] } };
    render(<JavaDefaultPreparation {...current} />);
    expect((screen.getByRole("button", { name: "Change default" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Prepare JDK" }));
    await waitFor(() => expect(JavaRuntimePreparationApi.create).toHaveBeenCalledTimes(1));
    expect(vi.mocked(JavaRuntimePreparationApi.create).mock.calls[0][0]).toMatchObject({
      clusterName: "cluster-a", newHosts: true, runtimeId: "java11", policyTag: "version-7", hosts: ["n2"],
    });
  });
  it("rejects restored preparation from the ordinary host mode", async () => {
    const current = { ...props(restored()), query: { hosts: ["n1"], newHosts: true, clusterName: "cluster-a" } };
    current.initial.job!.plan = { ...plan, clusterName: "cluster-a" };
    render(<JavaDefaultPreparation {...current} />);
    await screen.findByText("The target hosts or JDK changed. Return to the original selection to check the outstanding request.");
    expect(JavaRuntimePreparationApi.status).not.toHaveBeenCalled();
    expect(JavaRuntimePreparationApi.create).not.toHaveBeenCalled();
    expect(current.onReady).toHaveBeenLastCalledWith(false);
  });
  it("persists intent before publication and receipt before polling", async () => {
    const order: string[] = [];
    const current = props();
    current.onSave.mockImplementation(async state => { order.push(state.job.receipt ? "receipt" : "intent"); });
    vi.mocked(JavaRuntimePreparationApi.create).mockImplementation(async submitted => {
      order.push("publish"); return { ...receipt, operation_id: submitted.operationId };
    });
    vi.mocked(JavaRuntimePreparationApi.status).mockImplementation(async () => { order.push("poll"); return observed(); });
    render(<JavaDefaultPreparation {...current} />);
    fireEvent.click(screen.getByRole("button", { name: "Prepare JDK" }));
    fireEvent.click(screen.getByRole("button", { name: "Prepare JDK" }));
    await waitFor(() => expect(current.onReady).toHaveBeenLastCalledWith(true));
    expect(order).toEqual(["intent", "publish", "receipt", "poll"]);
    expect(JavaRuntimePreparationApi.create).toHaveBeenCalledTimes(1);
    expect(screen.getByText("/opt/java11")).toBeTruthy();
  });
  it("does not publish if durable intent storage fails", async () => {
    const current = props(); current.onSave.mockRejectedValue(new Error("storage failed"));
    render(<JavaDefaultPreparation {...current} />);
    fireEvent.click(screen.getByRole("button", { name: "Prepare JDK" }));
    await screen.findByText("Could not confirm JDK preparation. Service deployment remains blocked.");
    expect(JavaRuntimePreparationApi.create).not.toHaveBeenCalled();
    expect(current.onReady).toHaveBeenLastCalledWith(false);
  });
  it("keeps a lost publication response unresolved without resubmission", async () => {
    vi.mocked(JavaRuntimePreparationApi.create).mockRejectedValue(new Error("connection lost"));
    const current = props(); render(<JavaDefaultPreparation {...current} />);
    fireEvent.click(screen.getByRole("button", { name: "Prepare JDK" }));
    await screen.findByText("Could not confirm JDK preparation. Service deployment remains blocked.");
    expect((screen.getByRole("button", { name: "Prepare JDK" }) as HTMLButtonElement).disabled).toBe(true);
    expect(JavaRuntimePreparationApi.create).toHaveBeenCalledTimes(1);
    expect(current.onReady).toHaveBeenLastCalledWith(false);
  });
  it("recovers a lost publication without publishing another request", async () => {
    vi.mocked(JavaRuntimePreparationApi.recover).mockResolvedValue(receipt);
    const current = props({ draft, job: { plan, receipt: null } });
    render(<JavaDefaultPreparation {...current} />);
    fireEvent.click(screen.getByRole("button", { name: "Check and recover" }));
    await waitFor(() => expect(current.onReady).toHaveBeenLastCalledWith(true));
    expect(JavaRuntimePreparationApi.create).not.toHaveBeenCalled();
    expect(current.onSave).toHaveBeenCalledWith({ draft, job: { plan, receipt } });
  });
  it("replays only the original intent when the operation is authoritatively absent", async () => {
    vi.mocked(JavaRuntimePreparationApi.recover).mockResolvedValue(null);
    const current = props({ draft, job: { plan, receipt: null } });
    render(<JavaDefaultPreparation {...current} />);
    fireEvent.click(screen.getByRole("button", { name: "Check and recover" }));
    await waitFor(() => expect(current.onReady).toHaveBeenLastCalledWith(true));
    expect(JavaRuntimePreparationApi.create).toHaveBeenCalledExactlyOnceWith(plan);
  });
  it("does not republish if recovery itself fails", async () => {
    vi.mocked(JavaRuntimePreparationApi.recover).mockRejectedValue(new Error("read failed"));
    const current = props({ draft, job: { plan, receipt: null } });
    render(<JavaDefaultPreparation {...current} />);
    fireEvent.click(screen.getByRole("button", { name: "Check and recover" }));
    await screen.findByText("Could not confirm JDK preparation. Service deployment remains blocked.");
    expect(JavaRuntimePreparationApi.create).not.toHaveBeenCalled();
    expect(current.onReady).toHaveBeenLastCalledWith(false);
  });
  it("rechecks a restored request and never trusts saved readiness", async () => {
    let finish!: (value: ReturnType<typeof observed>) => void;
    vi.mocked(JavaRuntimePreparationApi.status).mockReturnValue(new Promise(resolve => { finish = resolve; }));
    const current = props(restored()); render(<JavaDefaultPreparation {...current} />);
    await waitFor(() => expect(JavaRuntimePreparationApi.status).toHaveBeenCalledTimes(1));
    expect(current.onReady).toHaveBeenLastCalledWith(false);
    await act(async () => finish(observed()));
    await waitFor(() => expect(current.onReady).toHaveBeenLastCalledWith(true));
    expect(JavaRuntimePreparationApi.create).not.toHaveBeenCalled();
  });
  it("does not apply a result after leaving the page", async () => {
    let finish!: (value: ReturnType<typeof observed>) => void;
    vi.mocked(JavaRuntimePreparationApi.status).mockReturnValue(new Promise(resolve => { finish = resolve; }));
    const current = props(restored()); const view = render(<JavaDefaultPreparation {...current} />);
    await waitFor(() => expect(JavaRuntimePreparationApi.status).toHaveBeenCalledTimes(1));
    view.unmount(); await act(async () => finish(observed()));
    expect(current.onReady).toHaveBeenLastCalledWith(false);
  });
  it("observes the original request after changing targets without treating it as new-target readiness", async () => {
    const current = props(restored()); current.query.hosts = ["n2"];
    render(<JavaDefaultPreparation {...current} />);
    expect(await screen.findByText("The target hosts or JDK changed. Return to the original selection to check the outstanding request.")).toBeTruthy();
    expect(current.onReady).toHaveBeenLastCalledWith(false);
    expect(JavaRuntimePreparationApi.status).toHaveBeenCalledWith(plan, receipt, expect.any(AbortSignal));
    expect(JavaRuntimePreparationApi.create).not.toHaveBeenCalled();
    await screen.findByText("/opt/java11");
    expect(current.onReady).toHaveBeenLastCalledWith(false);
    expect(screen.getByText("n1")).toBeTruthy();
  });
  it("can cancel the original running targets after the host selection changes", async () => {
    vi.mocked(JavaRuntimePreparationApi.status).mockResolvedValue(observed(false));
    vi.mocked(JavaRuntimePreparationApi.cancel).mockResolvedValue(receipt);
    const current = props(restored()); current.query.hosts = ["n2"];
    render(<JavaDefaultPreparation {...current} />);
    fireEvent.click(await screen.findByRole("button", { name: "Cancel preparation" }));
    await waitFor(() => expect(JavaRuntimePreparationApi.cancel).toHaveBeenCalledWith(plan, receipt));
    expect(JavaRuntimePreparationApi.create).not.toHaveBeenCalled();
    expect(current.onReady).toHaveBeenLastCalledWith(false);
  });
  it("allows preparing the new targets only once the old execution has finished", async () => {
    const current = props(restored()); current.query.hosts = ["n2"];
    render(<JavaDefaultPreparation {...current} />);
    await screen.findByText("/opt/java11");
    fireEvent.click(screen.getByRole("button", { name: "Prepare JDK" }));
    await waitFor(() => expect(JavaRuntimePreparationApi.create).toHaveBeenCalledTimes(1));
    const submitted = vi.mocked(JavaRuntimePreparationApi.create).mock.calls[0][0];
    expect(submitted.hosts).toEqual(["n2"]); expect(submitted.operationId).not.toBe(plan.operationId);
  });
  it("allows retrying a failed status query without republishing", async () => {
    vi.mocked(JavaRuntimePreparationApi.status).mockRejectedValueOnce(new Error("read failed")).mockResolvedValue(observed());
    const current = props(restored()); render(<JavaDefaultPreparation {...current} />);
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    await waitFor(() => expect(current.onReady).toHaveBeenLastCalledWith(true));
    expect(JavaRuntimePreparationApi.create).not.toHaveBeenCalled();
  });
  it("shows the verified host failure in the selected language without enabling deployment", async () => {
    await i18n.changeLanguage("zh");
    vi.mocked(JavaRuntimePreparationApi.status).mockResolvedValue({ ...observed(false),
      hosts: [{ hostname: "n1", task_id: 400, task_status: "FAILED", preparation_finished: true, error_code: "CHECKSUM_MISMATCH" }] });
    const current = props(restored()); render(<JavaDefaultPreparation {...current} />);
    const reason = await screen.findByText("JDK 安装包校验值与批准的安装包不一致。");
    expect(reason.title).toBe("CHECKSUM_MISMATCH");
    expect(current.onReady).toHaveBeenLastCalledWith(false);
    expect(JavaRuntimePreparationApi.create).not.toHaveBeenCalled();
  });
  it("does not start another operation while another target is still running", async () => {
    const initial = restored(); initial.job.plan = { ...plan, hosts: ["n1", "n2"] };
    const current = props(initial); current.query.hosts = ["n1", "n2"];
    vi.mocked(JavaRuntimePreparationApi.status).mockResolvedValue({ ...observed(false), target_hosts: ["n1", "n2"],
      hosts: [{ hostname: "n1", task_id: 400, task_status: "FAILED", preparation_finished: true }, { hostname: "n2", task_id: 401, task_status: "IN_PROGRESS", preparation_finished: false }] });
    render(<JavaDefaultPreparation {...current} />);
    await screen.findByText("Failed");
    expect(current.onSettled).toHaveBeenLastCalledWith(false);
    expect((screen.getByRole("button", { name: "Prepare JDK" }) as HTMLButtonElement).disabled).toBe(true);
    expect(current.onReady).toHaveBeenLastCalledWith(false);
  });
  it("keeps resumable failed tasks locked instead of publishing another request", async () => {
    vi.mocked(JavaRuntimePreparationApi.status).mockResolvedValue({ ...observed(false),
      hosts: [{ hostname: "n1", task_id: 400, task_status: "HOLDING_FAILED", preparation_finished: false }] });
    render(<JavaDefaultPreparation {...props(restored())} />);
    await screen.findByText("Failed, on hold");
    expect((screen.getByRole("button", { name: "Prepare JDK" }) as HTMLButtonElement).disabled).toBe(true);
  });
  it("permits a new preparation only after all previous tasks have ended", async () => {
    vi.mocked(JavaRuntimePreparationApi.status).mockResolvedValueOnce({ ...observed(false),
      hosts: [{ hostname: "n1", task_id: 400, task_status: "FAILED", preparation_finished: true }] }).mockResolvedValue(observed());
    const current = props(restored()); render(<JavaDefaultPreparation {...current} />);
    await screen.findByText("Failed");
    await waitFor(() => expect(current.onSettled).toHaveBeenLastCalledWith(true));
    fireEvent.click(screen.getByRole("button", { name: "Prepare JDK" }));
    await waitFor(() => expect(current.onReady).toHaveBeenLastCalledWith(true));
    const submitted = vi.mocked(JavaRuntimePreparationApi.create).mock.calls[0][0];
    expect(submitted.operationId).not.toBe(plan.operationId);
    expect(submitted.runtimeId).toBe("java11");
  });
  it("does not unlock retry from scheduler cancellation without an Agent completion", async () => {
    vi.mocked(JavaRuntimePreparationApi.status).mockResolvedValue({ ...observed(false),
      hosts: [{ hostname: "n1", task_id: 400, task_status: "ABORTED", preparation_finished: false }] });
    const current = props(restored()); render(<JavaDefaultPreparation {...current} />);
    await screen.findByText("Cancelled");
    expect(screen.getByText("Waiting for the host to confirm execution has ended")).toBeTruthy();
    expect(current.onSettled).toHaveBeenLastCalledWith(false);
    expect((screen.getByRole("button", { name: "Prepare JDK" }) as HTMLButtonElement).disabled).toBe(true);
    expect(current.onReady).toHaveBeenLastCalledWith(false);
  });
  it("persists cancellation intent and keeps deployment blocked after acceptance", async () => {
    vi.mocked(JavaRuntimePreparationApi.status).mockResolvedValue(observed(false));
    vi.mocked(JavaRuntimePreparationApi.cancel).mockResolvedValue(receipt);
    const current = props(restored()); render(<JavaDefaultPreparation {...current} />);
    fireEvent.click(await screen.findByRole("button", { name: "Cancel preparation" }));
    await waitFor(() => expect(JavaRuntimePreparationApi.cancel).toHaveBeenCalledExactlyOnceWith(plan, receipt));
    expect(current.onSave).toHaveBeenCalledWith({ draft, job: { plan, receipt, cancelRequested: true } });
    expect(current.onReady).toHaveBeenLastCalledWith(false);
    expect((screen.getByRole("button", { name: "Prepare JDK" }) as HTMLButtonElement).disabled).toBe(true);
  });
  it("can repeat the same cancellation after a lost response without a new preparation", async () => {
    vi.mocked(JavaRuntimePreparationApi.status).mockResolvedValue(observed(false));
    vi.mocked(JavaRuntimePreparationApi.cancel).mockRejectedValueOnce(new Error("connection lost")).mockResolvedValue(receipt);
    const current = props(restored()); render(<JavaDefaultPreparation {...current} />);
    fireEvent.click(await screen.findByRole("button", { name: "Cancel preparation" }));
    await waitFor(() => expect((screen.getByRole("button", { name: "Request cancellation again" }) as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByRole("button", { name: "Request cancellation again" }));
    await waitFor(() => expect(JavaRuntimePreparationApi.cancel).toHaveBeenCalledTimes(2));
    expect(JavaRuntimePreparationApi.create).not.toHaveBeenCalled();
    expect(current.onReady).toHaveBeenLastCalledWith(false);
  });
});
