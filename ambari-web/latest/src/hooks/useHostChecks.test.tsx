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

import { act, renderHook, waitFor } from "@testing-library/react";
import type { ContextType, PropsWithChildren } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AppContext } from "../store/context";

const mocks = vi.hoisted(() => ({
  getHostsData: vi.fn(),
  getRequestStatus: vi.fn(),
  makeRequest: vi.fn(),
  pausePolling: vi.fn(),
  poll: undefined as undefined | (() => Promise<void>),
  resumePolling: vi.fn(),
}));

vi.mock("../api/hostsApi", () => ({
  HostsApi: {
    getHostsData: mocks.getHostsData,
    getRequestStatus: mocks.getRequestStatus,
    makeRequest: mocks.makeRequest,
  },
}));
vi.mock("./usePolling", () => ({
  default: (poll: () => Promise<void>) => {
    mocks.poll = poll;
    return {
      pausePolling: mocks.pausePolling,
      resumePolling: mocks.resumePolling,
      stopPolling: vi.fn(),
    };
  },
}));

import { useHostChecks } from "./useHostChecks";

const contextValue = {
  ambariProperties: {
    "ambari.java.home": "/opt/ambari-java",
    "ambari.java.version": "17",
    jdk_location: "/resources",
  },
  clusterName: "cluster1",
} as ContextType<typeof AppContext>;

function wrapper({ children }: PropsWithChildren) {
  return <AppContext.Provider value={contextValue}>{children}</AppContext.Provider>;
}

describe("useHostChecks custom JDK validation", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.makeRequest.mockReset();
    mocks.poll = undefined;
    mocks.makeRequest
      .mockResolvedValueOnce({ Requests: { id: 11 } })
      .mockResolvedValueOnce({ Requests: { id: 12 } });
    mocks.getHostsData.mockResolvedValue({
      items: [{
        Hosts: {
          cpu_count: 4,
          disk_info: [],
          host_name: "host1",
          os_family: "redhat7",
          total_mem: 8192,
        },
      }],
    });
  });

  it.each([
    ["python3.11", "python3"],
    ["python3", "python3.11"],
  ])("keeps package names %s and %s distinct during registration", async (first, second) => {
    const { result } = renderHook(() => useHostChecks(false, true), { wrapper });
    await act(async () => {
      result.current.startHostCheck([{ name: "host1" }]);
    });
    const names = [first, second, "java-1.8.0-openjdk"];
    mocks.getRequestStatus.mockResolvedValueOnce({
      Requests: { id: 11, inputs: JSON.stringify({check_execute_list: "last_agent_env_check,installed_packages"}), request_status: "COMPLETED" },
      tasks: [{
        Tasks: {
          host_name: "host1",
          status: "COMPLETED",
          request_id: 11,
          structured_out: {
            installed_packages: names.map(name => ({ name, version: "1" })),
            last_agent_env_check: {},
          },
        },
      }],
    });
    await act(async () => {
      await mocks.poll?.();
    });
    expect(result.current.hostCheckResult.allWarnings).toEqual(
      names.map(name => expect.objectContaining({ name, hosts: ["host1"], category: "packages" })),
    );
    expect(mocks.makeRequest).toHaveBeenCalledTimes(2);
    mocks.getRequestStatus.mockResolvedValueOnce({
      Requests: { id: 12, inputs: JSON.stringify({check_execute_list: "java_home_check"}), request_status: "COMPLETED" },
      tasks: [{
        Tasks: {
          host_name: "host1",
          status: "COMPLETED",
          request_id: 12,
          structured_out: { java_home_check: { exit_code: 0 } },
        },
      }],
    });
    await act(async () => {
      await mocks.poll?.();
    });
    expect(result.current.isHostCheckRunning).toBe(false);
  });

  it("coalesces overlapping polls for the same restored request", async () => {
    renderHook(() => useHostChecks(false, true, {
      initialRequestID: 7,
      initialHosts: [{ name: "host1" }],
    }), { wrapper });
    mocks.getRequestStatus.mockResolvedValue({
      Requests: { id: 7, inputs: JSON.stringify({check_execute_list: "last_agent_env_check"}), request_status: "COMPLETED" },
      tasks: [{ Tasks: { id: 42, request_id: 7, host_name: "host1", status: "COMPLETED",
        structured_out: { installed_packages: [], last_agent_env_check: {} } } }],
    });
    await act(async () => {
      await Promise.all([mocks.poll?.(), mocks.poll?.()]);
    });
    expect(mocks.getRequestStatus).toHaveBeenCalledTimes(1);
    expect(mocks.makeRequest).toHaveBeenCalledTimes(1);
    expect(mocks.makeRequest.mock.calls[0][0].RequestInfo.parameters.check_execute_list)
      .toBe("java_home_check");
  });

  it.each([[9, 9], [7, 9], [undefined, 7]])(
    "does not advance request 7 using request %s and task parent %s",
    async (id, requestId) => {
      const { result } = renderHook(() => useHostChecks(false, true, {
        initialRequestID: 7,
        initialHosts: [{ name: "host1" }],
      }), { wrapper });
      mocks.getRequestStatus.mockResolvedValueOnce({
        Requests: { id, inputs: JSON.stringify({check_execute_list: "last_agent_env_check"}), request_status: "COMPLETED" },
        tasks: [{ Tasks: { host_name: "host1", request_id: requestId, status: "COMPLETED" } }],
      });
      await act(async () => { await mocks.poll?.(); });
      expect(mocks.makeRequest).not.toHaveBeenCalled();
      expect(result.current.isHostCheckRunning).toBe(true);
    },
  );

  it("runs java_home_check as a separate request and records host warnings", async () => {
    const { result } = renderHook(() => useHostChecks(false, true), { wrapper });

    await act(async () => {
      result.current.startHostCheck([{ name: "host1" }]);
      await Promise.resolve();
    });
    expect(mocks.makeRequest).toHaveBeenCalledTimes(1);

    mocks.getRequestStatus.mockResolvedValueOnce({
      Requests: {
        id: 11,
        inputs: JSON.stringify({check_execute_list: "last_agent_env_check,installed_packages,existing_repos,transparentHugePage"}),
        request_status: "COMPLETED",
      },
      tasks: [{
        Tasks: {
          host_name: "host1",
          request_id: 11,
          status: "COMPLETED",
          structured_out: {
            installed_packages: [],
            last_agent_env_check: {},
            transparentHugePage: { message: "never" },
          },
        },
      }],
    });
    await act(async () => {
      await mocks.poll?.();
    });

    expect(mocks.makeRequest).toHaveBeenLastCalledWith({
      RequestInfo: {
        action: "check_host",
        context: "Check hosts",
        parameters: {
          check_execute_list: "java_home_check",
          java_home: "/opt/ambari-java",
          java_version: "17",
          jdk_location: "/resources",
          threshold: "60",
        },
      },
      "Requests/resource_filters": [{ hosts: "host1" }],
    });

    mocks.getRequestStatus.mockResolvedValueOnce({
      Requests: { id: 12, inputs: JSON.stringify({check_execute_list: "java_home_check"}), request_status: "COMPLETED" },
      tasks: [{
        Tasks: {
          host_name: "host1",
          request_id: 12,
          status: "COMPLETED",
          structured_out: { java_home_check: { exit_code: 1 } },
        },
      }],
    });
    await act(async () => {
      await mocks.poll?.();
    });

    await waitFor(() => expect(
      result.current.hostCheckResult.jdkCategoryWarnings[0].hostsNames,
    ).toEqual(["host1"]));
  });
});
