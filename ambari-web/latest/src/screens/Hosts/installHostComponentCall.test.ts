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

import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  commonCreateComponent: vi.fn(),
  commonHostComponentUpdate: vi.fn(),
  hide: vi.fn(),
  hostComponentAddNewComponent: vi.fn(),
  show: vi.fn(),
  showErrorModal: vi.fn(),
}));

vi.mock("../../api/hostsApi", () => ({
  HostsApi: {
    commonCreateComponent: mocks.commonCreateComponent,
    commonHostComponentUpdate: mocks.commonHostComponentUpdate,
    hostComponentAddNewComponent: mocks.hostComponentAddNewComponent,
  },
}));
vi.mock("../../store/ModalManager", () => ({
  default: { hide: mocks.hide, show: mocks.show },
}));
vi.mock("../../Utils/Utility", async (importOriginal) => ({
  ...await importOriginal<typeof import("../../Utils/Utility")>(),
  showErrorModal: mocks.showErrorModal,
}));

import HostComponent, { IHostComponent } from "../../models/hostComponent";
import { IHost } from "../../models/host";
import { ComponentType } from "./enums";
import { installHostComponentCall } from "./utils";

const data = {
  clusterComponents: {
    items: [
      {
        ServiceComponentInfo: {
          component_name: "DATANODE",
        },
      },
    ],
  },
};

const createComponent = () => new HostComponent({
  clusterName: "c1",
  componentCategory: ComponentType.SLAVE,
  componentName: "DATANODE",
  displayName: "DataNode",
  hostName: "original-host",
  passiveState: "IMPLIED_FROM_HOST",
  serviceName: "HDFS",
} as IHostComponent);

type TestHost = Pick<IHost, "hostName" | "hostComponents">;

const createHostState = () => {
  let hosts: TestHost[] = [
    { hostName: "host1", hostComponents: [] },
    { hostName: "host2", hostComponents: [] },
  ];
  const setAllHostModels = vi.fn(
    (update: IHost[] | ((prevModels: IHost[]) => IHost[])) => {
      const next =
        typeof update === "function"
          ? update(hosts as unknown as IHost[])
          : update;
      hosts = next as unknown as TestHost[];
    }
  );
  return {
    getHosts: () => hosts,
    setAllHostModels,
  };
};

describe("installHostComponentCall", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.hostComponentAddNewComponent.mockResolvedValue({ Requests: { id: 1 } });
    mocks.commonHostComponentUpdate.mockResolvedValue({ Requests: { id: 2 } });
  });

  it("adds the component as a HostComponent with the target host name", async () => {
    const { getHosts, setAllHostModels } = createHostState();

    await installHostComponentCall(
      "host2",
      createComponent(),
      data,
      setAllHostModels
    );

    const target = getHosts().find((host) => host.hostName === "host2");
    const other = getHosts().find((host) => host.hostName === "host1");
    const added = target?.hostComponents[0];

    expect(target?.hostComponents).toHaveLength(1);
    expect(other?.hostComponents).toHaveLength(0);
    expect(added).toBeInstanceOf(HostComponent);
    expect(added?.hostName).toBe("host2");
    expect(added?.componentName).toBe("DATANODE");
    expect(added?.isImpliedState()).toBe(true);
  });

  it("does not append a component when the install request is rejected", async () => {
    mocks.hostComponentAddNewComponent.mockRejectedValue(
      new Error("install failed")
    );
    const { getHosts, setAllHostModels } = createHostState();

    await expect(
      installHostComponentCall("host2", createComponent(), data, setAllHostModels)
    ).rejects.toThrow("install failed");

    expect(mocks.showErrorModal).toHaveBeenCalledWith("install failed");
    expect(mocks.commonHostComponentUpdate).not.toHaveBeenCalled();
    expect(setAllHostModels).not.toHaveBeenCalled();
    expect(getHosts().every((host) => host.hostComponents.length === 0)).toBe(
      true
    );
  });

  it("does not append a component when the install update is rejected", async () => {
    mocks.commonHostComponentUpdate.mockRejectedValue(
      new Error("update failed")
    );
    const { getHosts, setAllHostModels } = createHostState();

    await expect(
      installHostComponentCall("host2", createComponent(), data, setAllHostModels)
    ).rejects.toThrow("update failed");

    expect(mocks.showErrorModal).toHaveBeenCalledWith("update failed");
    expect(setAllHostModels).not.toHaveBeenCalled();
    expect(getHosts().every((host) => host.hostComponents.length === 0)).toBe(
      true
    );
  });
});
