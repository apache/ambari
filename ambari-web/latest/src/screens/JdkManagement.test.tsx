/**
 * Licensed to the Apache Software Foundation (ASF) under one
 * or more contributor license agreements.  See the NOTICE file
 * distributed with this work for additional information
 * regarding copyright ownership.  The ASF licenses this file
 * to you under the Apache License, Version 2.0 (the
 * "License"); you may not use this file except in compliance
 * with the License.  You may obtain a copy of the License at
 *
 *     http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { readInstalledJdks } from "../api/jdkInventory";
import { outcomes } from "./useJdkActions";
import JdkManagement from "./JdkManagement";

const authorized = vi.hoisted(() => vi.fn((key: string) => key === "HOST.ADD_DELETE_COMPONENTS"));
vi.mock("../hooks/useAuthorizationPolicy", () => ({ default: () => ({ isAuthorized: authorized }) }));
const request = vi.hoisted(() => vi.fn());
vi.mock("../api/config/axiosConfig", () => ({ ambariApi: { request } }));
vi.mock("../store/context", async () => ({
  AppContext: (await import("react")).createContext({ clusterName: "test cluster" }),
}));
const translate = (key: string) => key;
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: translate }) }));

const a = { home: "/opt/11", major: 11, vendor: "Adoptium", version: "11.0.23" };
const host = (name: string, jdkInventory?: unknown, state = "HEALTHY") => ({
  Hosts: { host_name: name, host_state: state, last_agent_env: { jdkInventory } },
});

afterEach(() => { cleanup(); request.mockReset(); });

describe("JDK inventory", () => {
  it("shows inventory without task controls for a host viewer", async () => {
    authorized.mockReturnValue(false);
    try {
      request.mockResolvedValueOnce({ data: { items: [host("viewer-host", [a])] } });
      render(<JdkManagement />);
      expect(await screen.findByText("distribution JDK 11 × 1")).toBeTruthy();
      expect(screen.getByText("/opt/11")).toBeTruthy();
      expect(screen.queryByRole("checkbox")).toBeNull();
      expect(screen.queryByText("tools")).toBeNull();
      expect(screen.queryByText("result")).toBeNull();
      expect(request).toHaveBeenCalledTimes(1);
    } finally {
      authorized.mockReset();
    }
  });

  it("counts each host once per version and never requires an installation tool", async () => {
    request.mockResolvedValueOnce({ data: { items: [
      host("a", [a, { home: "/usr/java/11", major: 11 }]), host("b", []),
      host("c"), host("d", [a], "HEARTBEAT_LOST"), host("e", [{ home: "/jdk", major: 8 }]),
    ] } });
    render(<JdkManagement />);
    expect(await screen.findByText("distribution JDK 8 × 1 · JDK 11 × 1")).toBeTruthy();
    for (const value of ["/opt/11", "/usr/java/11", "JDK 11 · 11.0.23 · Adoptium", "unknown", "none", "offline"]) {
      expect(screen.getByText(value)).toBeTruthy();
    }
    expect(request).toHaveBeenCalledTimes(1);
    expect(request).toHaveBeenCalledWith(expect.objectContaining({ method: "GET", url: "/clusters/test%20cluster/hosts" }));
  });

  it("can retry a failed host request without creating an installation task", async () => {
    request.mockRejectedValueOnce(new Error()).mockResolvedValueOnce({ data: { items: [] } });
    render(<JdkManagement />);
    await screen.findByRole("alert");
    fireEvent.click(screen.getByText("refresh"));
    expect(await screen.findByText("empty")).toBeTruthy();
    expect(request.mock.calls.every(([call]) => call.method === "GET")).toBe(true);
  });

  it("treats malformed or conflicting reports as unknown", () => {
    for (const rows of [null, {}, [null], [a, a], [{ home: "relative", major: 8 }], [{ ...a, major: "11" }]]) {
      expect(readInstalledJdks({ jdkInventory: rows })).toBeUndefined();
    }
  });
});

describe("provider-independent JDK actions", () => {
  const provider = "internal";
  const plan = "a".repeat(64);
  const preview = { schema: 2, major: "11", provider, selection: "query", state: "available" as const,
    details: ["Install vendor JDK from mirror"], plan };
  const task = { host_name: "a", status: "COMPLETED", structured_out: { jdk: preview } };
  const query = { id: 1, hosts: ["a"], major: "11", provider };

  it("shows only a matching task diagnostic and keeps the failure state", () => {
    const failure = { ...preview, state: "failed", error: "Plan changed" };
    const report = (jdk: object) => outcomes(query, [{ ...task, status: "FAILED",
      structured_out: { jdk: jdk as typeof preview } }]).get("a");
    expect(report(failure)).toEqual({ state: "failed", diagnostic: "Plan changed" });
    expect(report({ ...failure, major: "17" })).toEqual({ state: "failed" });
    expect(report({ ...failure, error: ["bad"] })).toEqual({ state: "failed" });
  });

  function job(id: number, result: object, responseId = id) {
    request.mockResolvedValueOnce({ data: { Requests: { id } } })
      .mockResolvedValueOnce({ data: { Requests: { id: responseId, request_status: "COMPLETED" },
        tasks: [{ Tasks: { ...task, structured_out: { jdk: { schema: 2, selection: "query", ...result } } } }] } });
  }

  it("installs with a non-package tool, requires confirmation and refreshes from the host report", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
    request.mockResolvedValueOnce({ data: { items: [host("a", []), host("b", [], "HEARTBEAT_LOST")] } });
    job(1, { major: "providers", state: "providers", providers: ["other", provider] });
    job(2, { major: "discover", provider, state: "supported", versions: ["11", "23"] });
    job(3, preview);
    request.mockResolvedValueOnce({ data: { Requests: { id: 4 } } })
      .mockRejectedValueOnce(new Error("timeout"))
      .mockResolvedValueOnce({ data: { Requests: { id: 4, request_status: "COMPLETED" },
        tasks: [{ Tasks: { ...task, structured_out: { jdk: { schema: 2, major: "11", provider,
          state: "installed", home: a.home, selection: plan } } } }] } });
    request.mockResolvedValueOnce({ data: { items: [host("a", [a])] } });
    try {
      render(<JdkManagement />);
      expect((await screen.findByLabelText("b") as HTMLInputElement).disabled).toBe(true);
      fireEvent.click(screen.getByLabelText("a"));
      fireEvent.click(screen.getByText("tools"));
      fireEvent.change(await screen.findByLabelText("provider"), { target: { value: provider } });
      fireEvent.click(screen.getByText("discover"));
      await screen.findByText("JDK 23");
      fireEvent.change(screen.getByLabelText("JDK"), { target: { value: "11" } });
      fireEvent.click(screen.getByText("preview"));
      await screen.findByText(preview.details[0]);
      const install = screen.getByText("install · a");
      fireEvent.click(install);
      expect(confirm).toHaveBeenCalledWith(expect.stringContaining(preview.details[0]));
      expect(request).toHaveBeenCalledTimes(7);
      fireEvent.click(install);
      const retry = await screen.findByText("retryStatus");
      expect((screen.getByText("preview") as HTMLButtonElement).matches(":disabled")).toBe(true);
      fireEvent.click(retry);
      expect(await screen.findByText("distribution JDK 11 × 1")).toBeTruthy();
      expect(screen.getByText("installed")).toBeTruthy();
      expect(screen.queryByText("waiting")).toBeNull();
      const posts = request.mock.calls.map(([call]) => call).filter(call => call.method === "POST");
      expect(posts.map(call => call.data.RequestInfo.action)).toEqual(["jdk_query", "jdk_query", "jdk_query", "jdk_install"]);
      expect(posts[3].data.RequestInfo.parameters).toEqual({ jdk_provider: provider, jdk_major: "11", jdk_plan: plan });
      expect(posts[3].data["Requests/resource_filters"]).toEqual([{ hosts: "a" }]);
    } finally {
      confirm.mockRestore();
    }
  });

  it("retains inventory if no provider is enabled or a response belongs to a different request", async () => {
    request.mockResolvedValueOnce({ data: { items: [host("a", [a])] } });
    job(1, { major: "providers", state: "providers", providers: [] });
    job(2, { major: "providers", state: "providers", providers: [provider] }, 1);
    render(<JdkManagement />);
    fireEvent.click(await screen.findByLabelText("a"));
    fireEvent.click(screen.getByText("tools"));
    await screen.findByText("noTools");
    fireEvent.click(screen.getByText("tools"));
    await screen.findByText("checkTask");
    expect(screen.queryByLabelText("provider")).toBeNull();
    expect(screen.getByText(a.home)).toBeTruthy();
  });

  it("only offers tools enabled on every selected host and resets when selection changes", async () => {
    request.mockResolvedValueOnce({ data: { items: [host("a", []), host("b", [])] } })
      .mockResolvedValueOnce({ data: { Requests: { id: 1 } } })
      .mockResolvedValueOnce({ data: { Requests: { id: 1, request_status: "COMPLETED" },
        tasks: ["a", "b"].map(name => ({ Tasks: { host_name: name, status: "COMPLETED", structured_out: {
          jdk: { schema: 2, major: "providers", selection: "query", state: "providers", providers: [name, provider] },
        } } })) } });
    render(<JdkManagement />);
    fireEvent.click(await screen.findByLabelText("a"));
    fireEvent.click(screen.getByLabelText("b"));
    fireEvent.click(screen.getByText("tools"));
    const picker = await screen.findByLabelText("provider") as HTMLSelectElement;
    expect([...picker.options].map(option => option.value)).toEqual([provider]);
    fireEvent.click(screen.getByLabelText("b"));
    expect(screen.queryByLabelText("provider")).toBeNull();
  });

  it("blocks confirmation when the same plan describes different changes on two hosts", async () => {
    request.mockResolvedValueOnce({ data: { items: [host("a", []), host("b", [])] } });
    function both(id: number, result: object) {
      request.mockResolvedValueOnce({ data: { Requests: { id } } })
        .mockResolvedValueOnce({ data: { Requests: { id, request_status: "COMPLETED" },
          tasks: ["a", "b"].map(name => ({ Tasks: { ...task, host_name: name, structured_out: {
            jdk: { schema: 2, selection: "query", ...result, details: ["Install on " + name] },
          } } })) } });
    }
    both(1, { major: "providers", state: "providers", providers: [provider] });
    both(2, { major: "discover", provider, state: "supported", versions: ["11"] });
    both(3, preview);
    render(<JdkManagement />);
    fireEvent.click(await screen.findByLabelText("a"));
    fireEvent.click(screen.getByLabelText("b"));
    fireEvent.click(screen.getByText("tools"));
    fireEvent.click(await screen.findByText("discover"));
    fireEvent.change(await screen.findByLabelText("JDK"), { target: { value: "11" } });
    fireEvent.click(screen.getByText("preview"));
    fireEvent.click(await screen.findByText("install · a, b"));
    expect(screen.getByText("planMismatch")).toBeTruthy();
    expect(request).toHaveBeenCalledTimes(7);
  });

  it("rejects stale, malformed, foreign and duplicate task observations", () => {
    expect(outcomes(query, [task]).get("a")).toEqual(preview);
    for (const bad of [{ schema: 1 }, { error: "failed" }, { major: "8" }, { provider: "other" }, { plan: "" },
      { selection: plan }, { details: [] }, { details: [" "] }, { details: [["nested"]] }]) {
      const test = { ...task, structured_out: { jdk: { ...preview, ...bad } } } as typeof task;
      expect(outcomes(query, [test]).get("a")?.state).toBe("failed");
    }
    for (const tasks of [[], [task, task], [{ ...task, status: "FAILED" }], [{ ...task, host_name: "b" }]]) {
      expect(outcomes(query, tasks).get("a")?.state).toBe("failed");
    }
    expect(outcomes({ ...query, plan }, [task]).get("a")?.state).toBe("failed");
  });
});
