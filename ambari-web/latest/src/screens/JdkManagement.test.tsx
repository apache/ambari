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

import { describe, expect, it, vi } from "vitest";
import JdkManagement, { outcomes } from "./JdkManagement";

import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

const request = vi.hoisted(() => vi.fn());
vi.mock("../api/config/axiosConfig", () => ({ ambariApi: { request } }));
vi.mock("../store/context", async () => ({
  AppContext: (await import("react")).createContext({ clusterName: "cluster" }),
}));
const translate = (key: string) => key;
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: translate }) }));

describe("JDK action results", () => {
  const query = { id: 1, hosts: ["a", "b"], major: "11" };
  const task = { host_name: "a", status: "COMPLETED", structured_out: {
    jdk_yum: { schema: 1, major: "11", selection: "query", state: "available" as const,
    packages: [["test", "java-11-openjdk-devel", "0", "11", "1", "x86_64", "b".repeat(64)]], plan: "a".repeat(64) }
  } };
  it("requires confirmation and excludes offline hosts from installation", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
    const inventory = { data: { items: [
      { Hosts: { host_name: "a", host_state: "HEALTHY" } },
      { Hosts: { host_name: "b", host_state: "HEARTBEAT_LOST" } }
    ] } };
    request.mockResolvedValueOnce(inventory).mockResolvedValueOnce({ data: { Requests: { id: 1 } } })
      .mockResolvedValueOnce({ data: { Requests: { id: 1, request_status: "COMPLETED" }, tasks: [{ Tasks: task }] } })
      .mockResolvedValueOnce({ data: { Requests: { id: 2 } } })
      .mockResolvedValueOnce({ data: { Requests: { id: 2, request_status: "FAILED" }, tasks: [] } })
      .mockResolvedValueOnce(inventory);
    try {
      render(<JdkManagement />);
      expect((await screen.findByLabelText("b") as HTMLInputElement).disabled).toBe(true);
      fireEvent.click(screen.getByLabelText("a"));
      fireEvent.click(screen.getByText("query"));
      const button = await screen.findByText(/install · a/);
      fireEvent.click(button);
      expect(request).toHaveBeenCalledTimes(3);
      fireEvent.click(button);
      await waitFor(() => expect(request).toHaveBeenCalledTimes(6));
      expect(request.mock.calls[3][0].data).toMatchObject({
        RequestInfo: { action: "jdk_yum_install", parameters: { jdk_major: "11", jdk_plan: "a".repeat(64) } },
        "Requests/resource_filters": [{ hosts: "a" }]
      });
      await screen.findByText("retry");
    } finally {
      cleanup();
      confirm.mockRestore();
    }
  });

  it("only enables the confirmed query host", () => {
    const result = outcomes(query, [task]);
    expect(result.get("a")?.state).toBe("available");
    expect(result.get("b")?.state).toBe("failed");
  });
  it("rejects failed, duplicate or unexpected responses", () => {
    expect(outcomes({ ...query, major: "17" }, [task]).get("a")?.state).toBe("failed");
    expect(outcomes(query, [task, task]).get("a")?.state).toBe("failed");
    expect(outcomes(query, [{ ...task, status: "FAILED" }]).get("a")?.plan).toBeUndefined();
    expect(outcomes({ ...query, plan: "a".repeat(64) }, [task]).get("a")?.state).toBe("failed");
  });
});
