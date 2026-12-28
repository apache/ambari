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
import JdkManagement from "./JdkManagement";

const request = vi.hoisted(() => vi.fn());
vi.mock("../api/config/axiosConfig", () => ({ ambariApi: { request } }));
vi.mock("../store/context", async () => ({
  AppContext: (await import("react")).createContext({ clusterName: "test cluster" }),
}));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

const a = { home: "/opt/11", major: 11, vendor: "Adoptium", version: "11.0.23" };
const host = (name: string, jdkInventory?: unknown, state = "HEALTHY") => ({
  Hosts: { host_name: name, host_state: state, last_agent_env: { jdkInventory } },
});

afterEach(() => { cleanup(); request.mockReset(); });

describe("JDK inventory", () => {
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
