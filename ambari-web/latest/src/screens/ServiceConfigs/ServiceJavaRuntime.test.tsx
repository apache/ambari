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
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import ServiceJavaRuntime from "./ServiceJavaRuntime";
const mocks = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn(), hosts: vi.fn(), save: vi.fn(), payload: vi.fn(), ready: true }));
const draft = { schema_version: 1, baseConfigTag: "v1", catalogRevision: "catalog-1",
  policy: { schema_version: 1, cluster_default: { runtime_id: "java11" }, services: { HDFS: { mode: "runtime", runtime_id: "java17" } } } };
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("../../api/workflowStateApi", () => ({ default: { get: mocks.get, put: mocks.put } }));
vi.mock("../../api/hostsApi", () => ({ HostsApi: { getAllHosts: mocks.hosts } }));
vi.mock("../../api/configsApi", () => ({ default: { saveConfigs: mocks.save } }));
vi.mock("../ClusterWizard/javaRuntimePayload", () => ({ withJavaRuntimePolicy: mocks.payload }));
vi.mock("../ClusterWizard/JavaRuntimeSettings", () => ({ default: (props: any) => {
  useEffect(() => props.onBlocked(false), [props.onBlocked]);
  return <button disabled={!props.canEditServices && !props.canEditDefault} onClick={() => props.onChange(draft)}>Select JDK</button>;
} }));
vi.mock("../ClusterWizard/ExistingClusterJavaPreparation", () => ({ default: (props: any) => {
  useEffect(() => props.onReady(mocks.ready), [props.onReady, mocks.ready]);
  return <span data-testid="operation">{props.saved.job?.plan.operationId || "none"}</span>;
} }));
const props = { clusterId: 1, clusterName: "cluster-a", serviceName: "HDFS", canEdit: true, canEditDefault: true, current: true };
describe("installed service JDK configuration", () => {
  beforeEach(() => {
    vi.resetAllMocks(); mocks.ready = true;
    mocks.get.mockResolvedValue({ revision: 7, owner: null, workflow: "IDLE", phase: "IDLE", values: { unrelated: "keep" } });
    mocks.hosts.mockResolvedValue({ items: [{ Hosts: { host_name: "n1" } }] });
    mocks.put.mockImplementation(async (_scope, update) => ({ ...update, values: update.workflow === "IDLE" ? {} : update.values, revision: update.expected_revision + 1 }));
    mocks.payload.mockResolvedValue([{ Clusters: { desired_config: [] } }]); mocks.save.mockResolvedValue({});
  });
  afterEach(cleanup);
  it("persists selection with CAS, preserves other workflow values and explicitly saves policy", async () => {
    const onSaved = vi.fn();
    render(<ServiceJavaRuntime {...props} onSaved={onSaved} />);
    fireEvent.click(await screen.findByText("Select JDK"));
    await waitFor(() => expect(mocks.put).toHaveBeenCalledTimes(1));
    expect(mocks.put.mock.calls[0][1]).toMatchObject({ expected_revision: 7, workflow: "SERVICE_JAVA_CONFIG", values: { unrelated: "keep", serviceJavaRuntimeEdits: { HDFS: { draft, job: null } } } });
    const save = screen.getByText("javaRuntime.existing.save") as HTMLButtonElement;
    await waitFor(() => expect(save.disabled).toBe(false)); fireEvent.click(save);
    await screen.findByText("javaRuntime.existing.saved");
    expect(mocks.payload).toHaveBeenCalledWith([], draft, "cluster-a", false, null);
    expect(mocks.save).toHaveBeenCalledTimes(1);
    expect(onSaved).toHaveBeenCalledTimes(1);
    expect(mocks.put.mock.calls[1][1]).toMatchObject({ expected_revision: 8, values: { unrelated: "keep", serviceJavaRuntimeEdits: { HDFS: { draft: null, job: null } } } });
  });
  it("does not activate a selection when draft persistence conflicts", async () => {
    mocks.put.mockRejectedValue(new Error("revision conflict"));
    render(<ServiceJavaRuntime {...props} />); fireEvent.click(await screen.findByText("Select JDK"));
    await screen.findByText("javaRuntime.preparation.error");
    expect(mocks.save).not.toHaveBeenCalled();
  });
  it("restores the original operation and keeps saving blocked until preparation is ready", async () => {
    mocks.ready = false;
    mocks.get.mockResolvedValue({ revision: 9, workflow: "SERVICE_JAVA_CONFIG", phase: "CONFIGURE", values: {
      serviceJavaRuntimeOwner: "HDFS",
      serviceJavaRuntimeEdits: { HDFS: { draft, job: { plan: { operationId: "original-operation" }, receipt: { request_id: 42 } } } },
    } });
    render(<ServiceJavaRuntime {...props} />);
    await screen.findByText("original-operation");
    expect((screen.getByText("javaRuntime.existing.save") as HTMLButtonElement).disabled).toBe(true);
    expect(mocks.put).not.toHaveBeenCalled(); expect(mocks.save).not.toHaveBeenCalled();
  });
  it.each([{ canEdit: false }, { current: false }])("keeps unauthorized and historical/group views read-only: %j", async override => {
    render(<ServiceJavaRuntime {...props} {...override} />);
    expect((await screen.findByText("Select JDK") as HTMLButtonElement).disabled).toBe(true);
    expect(mocks.put).not.toHaveBeenCalled(); expect(mocks.save).not.toHaveBeenCalled();
  });
  it("retains the draft after a failed config save for exact-state recovery", async () => {
    mocks.save.mockRejectedValue(new Error("lost response"));
    render(<ServiceJavaRuntime {...props} />); fireEvent.click(await screen.findByText("Select JDK"));
    const save = screen.getByText("javaRuntime.existing.save") as HTMLButtonElement;
    await waitFor(() => expect(save.disabled).toBe(false)); fireEvent.click(save);
    await screen.findByText("javaRuntime.preparation.error");
    expect(mocks.put).toHaveBeenCalledTimes(1);
    expect(mocks.get.mock.calls).toHaveLength(1);
  });
  it("does not overwrite another service's active JDK draft", async () => {
    mocks.get.mockResolvedValue({ revision: 9, workflow: "SERVICE_JAVA_CONFIG", phase: "CONFIGURE", values: {
      serviceJavaRuntimeOwner: "HIVE", serviceJavaRuntimeEdits: { HIVE: { draft, job: null } },
    } });
    render(<ServiceJavaRuntime {...props} />);
    expect((await screen.findByText("Select JDK") as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(/javaRuntime.existing.otherService/).textContent).toContain("HIVE");
    expect(mocks.put).not.toHaveBeenCalled();
  });
  it("explicitly discards a selection without saving a configuration", async () => {
    render(<ServiceJavaRuntime {...props} />);
    fireEvent.click(await screen.findByText("Select JDK"));
    const discard = screen.getByText("javaRuntime.existing.discard") as HTMLButtonElement;
    await waitFor(() => expect(discard.disabled).toBe(false));
    fireEvent.click(discard);
    await waitFor(() => expect(mocks.put).toHaveBeenCalledTimes(2));
    expect(mocks.put.mock.calls[1][1]).toMatchObject({ expected_revision: 8, workflow: "IDLE" });
    expect(mocks.save).not.toHaveBeenCalled();
  });
});
