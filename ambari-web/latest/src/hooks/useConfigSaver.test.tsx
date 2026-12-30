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

import { act, renderHook } from "@testing-library/react";
import { ComponentProps, ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ConfigPropertiesType } from "../screens/CommonConfigs/types";

const mocks = vi.hoisted(() => ({
  saveConfigs: vi.fn(),
  updateConfigGroupProperties: vi.fn(),
  showModal: vi.fn(),
}));
vi.mock("../api/configsApi", () => ({
  default: {
    saveConfigs: mocks.saveConfigs,
    updateConfigGroupProperties: mocks.updateConfigGroupProperties,
  },
}));
vi.mock("../store/ModalManager", () => ({
  default: { show: mocks.showModal, hide: vi.fn() },
}));

import { useConfigSaver } from "./useConfigSaver";
import { AppContext } from "../store/context";

const property = (name: string, value: string, previousValue: string) => ({
  propertyName: name,
  propertyDisplayname: name,
  propertyValue: value,
  propertyAttributes: { type: "text" },
  fileName: "hdfs-site.xml",
  value,
  previousValue,
  final: "false",
  savedFinal: "false",
  isEditable: true,
  foundInPropertyValues: true,
  isRequiredByAgent: true,
  propertyType: ["TEXT"],
  confirmPassword: `confirm-${name}`,
});

const configProperties: ConfigPropertiesType = {
  HDFS: {
    "Advanced hdfs-site": {
      errors: 0,
      properties: {
        changed: property("changed", "new", "old"),
        unchanged: property("unchanged", "keep", "keep"),
        deleted: {
          ...property("deleted", "old", "old"),
          value: null,
          isVisible: false,
        },
        uiOnly: {
          ...property("uiOnly", "ui-state", "old-ui-state"),
          isRequiredByAgent: false,
        },
      },
    },
  },
  YARN: {
    "Advanced shared hdfs-site": {
      errors: 0,
      properties: {
        yarnOnly: property("yarnOnly", "keep-yarn", "keep-yarn"),
      },
    },
  },
};

const wrapper = ({ children }: { children: ReactNode }) => (
  <AppContext.Provider
    value={
      {
        clusterName: "c1",
        services: [{ ServiceInfo: { service_name: "HDFS" } }],
      } as unknown as ComponentProps<typeof AppContext.Provider>["value"]
    }
  >
    {children}
  </AppContext.Provider>
);

describe("configuration save lifecycle", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("preserves complete file content including significant trailing whitespace", async () => {
    mocks.saveConfigs.mockResolvedValue({});
    const content = "# comment\nkey=escaped\\ \n\n";
    const files: ConfigPropertiesType = { HDFS: { site: { errors: 0, properties: {
      content: { ...property("content", content, "old"), propertyAttributes: { type: "content" } },
    } } } };
    const { result } = renderHook(() => useConfigSaver(false, vi.fn(), "Default", files, "HDFS", [], "File edit"), { wrapper });
    await act(async () => { expect(await result.current.saveStepConfigs()).toBe(true); });
    expect(mocks.saveConfigs.mock.calls[0][1][0].Clusters.desired_config[0].properties.content).toBe(content);
  });

  it("keeps saving state until the full replacement payload settles", async () => {
    let resolveSave!: (value: unknown) => void;
    mocks.saveConfigs.mockReturnValue(
      new Promise((resolve) => {
        resolveSave = resolve;
      })
    );
    const setSubmitDisabled = vi.fn();
    const { result } = renderHook(
      () =>
        useConfigSaver(
          false,
          setSubmitDisabled,
          "Default",
          configProperties,
          "HDFS",
          [],
          "Module 04 save"
        ),
      { wrapper }
    );

    let saveResult!: Promise<boolean>;
    act(() => {
      saveResult = result.current.saveStepConfigs();
    });
    expect(result.current.saveInProgress).toBe(true);
    expect(setSubmitDisabled).toHaveBeenCalledWith(true);

    await act(async () => {
      resolveSave({});
      expect(await saveResult).toBe(true);
    });

    expect(result.current.saveInProgress).toBe(false);
    expect(setSubmitDisabled).toHaveBeenLastCalledWith(false);
    expect(mocks.saveConfigs).toHaveBeenCalledWith("c1", [
      {
        Clusters: {
          desired_config: [
            expect.objectContaining({
              type: "hdfs-site",
              properties: { changed: "new", unchanged: "keep" },
              properties_attributes: expect.objectContaining({
                text: { changed: "true", unchanged: "true" },
              }),
            }),
          ],
        },
      },
    ]);
  });

  it("returns false and restores the submit state after a rejected save", async () => {
    mocks.saveConfigs.mockRejectedValue(new Error("save failed"));
    const setSubmitDisabled = vi.fn();
    const { result } = renderHook(
      () =>
        useConfigSaver(
          false,
          setSubmitDisabled,
          "Default",
          configProperties,
          "HDFS",
          [],
          "Module 04 save"
        ),
      { wrapper }
    );

    await act(async () => {
      expect(await result.current.saveStepConfigs()).toBe(false);
    });
    expect(result.current.saveInProgress).toBe(false);
    expect(setSubmitDisabled).toHaveBeenLastCalledWith(false);
    expect(mocks.showModal).toHaveBeenCalled();
  });

  it("saves override final state only in the selected config group", async () => {
    mocks.updateConfigGroupProperties.mockResolvedValue({ saved: true });
    const groupConfigs = structuredClone(configProperties);
    const changed = groupConfigs.HDFS["Advanced hdfs-site"].properties.changed;
    changed.value = "default-value";
    changed.previousValue = "default-value";
    changed.overrideValues = [
      {
        groupName: "Blue",
        value: "group-value",
        previousValue: "group-value",
        final: "true",
        savedFinal: "false",
      },
    ];
    const setSubmitDisabled = vi.fn();
    const { result } = renderHook(
      () =>
        useConfigSaver(
          false,
          setSubmitDisabled,
          "Blue",
          groupConfigs,
          "HDFS",
          [
            {
              ConfigGroup: {
                id: 17,
                group_name: "Blue",
                tag: "HDFS",
                description: "Blue hosts",
                hosts: [{ host_name: "host1" }],
              },
            },
          ],
          "Group final state",
        ),
      { wrapper },
    );

    await act(async () => {
      expect(await result.current.saveStepConfigs()).toBe(true);
    });

    expect(mocks.updateConfigGroupProperties).toHaveBeenCalledWith(
      "c1",
      17,
      expect.objectContaining({
        ConfigGroup: expect.objectContaining({
          desired_configs: [
            expect.objectContaining({
              type: "hdfs-site",
              properties: { changed: "group-value" },
              properties_attributes: expect.objectContaining({
                final: { changed: "true" },
              }),
            }),
          ],
        }),
      }),
    );
  });

  it("removes a cleared override without pinning its default in the group", async () => {
    mocks.updateConfigGroupProperties.mockResolvedValue({ saved: true });
    const configs = structuredClone(configProperties);
    const fields = configs.HDFS["Advanced hdfs-site"].properties;
    for (const key of ["home", "major"]) {
      const name = "hdfs_jdk_" + key;
      fields[name] = {
        ...property(name, "inherit", "inherit"),
        overrideValues: [{ groupName: "Blue", value: null, previousValue: key === "home" ? "/jdk" : "11",
          final: "false", savedFinal: "false" }],
      };
    }
    const { result } = renderHook(() =>
      useConfigSaver(false, vi.fn(), "Blue", configs, "HDFS",
        [{ ConfigGroup: { id: 17, group_name: "Blue", tag: "HDFS", hosts: [] } }], "Clear JDK"),
      { wrapper });
    await act(async () => {
      expect(await result.current.saveStepConfigs()).toBe(true);
    });
    expect(mocks.updateConfigGroupProperties.mock.calls[0][2].ConfigGroup.desired_configs)
      .toEqual([{ type: "hdfs-site", properties: {} }]);
  });

  it("does not save overrides of a same-named config group of another service", async () => {
    mocks.updateConfigGroupProperties.mockResolvedValue({ saved: true });
    const groupConfigs = structuredClone(configProperties);
    const changed = groupConfigs.HDFS["Advanced hdfs-site"].properties.changed;
    changed.value = "default-value";
    changed.previousValue = "default-value";
    changed.overrideValues = [
      {
        groupName: "Blue",
        value: "group-value",
        previousValue: "old-group-value",
        final: "false",
        savedFinal: "false",
      },
    ];
    // Config group names are unique only within a service: YARN has its own "Blue"
    groupConfigs.YARN["Advanced shared hdfs-site"].properties.yarnOnly = {
      ...property("yarnOnly", "keep-yarn", "keep-yarn"),
      fileName: "yarn-site.xml",
      overrideValues: [
        {
          groupName: "Blue",
          value: "yarn-group-value",
          previousValue: "yarn-group-value",
          final: "false",
          savedFinal: "false",
        },
      ],
    };
    const { result } = renderHook(
      () =>
        useConfigSaver(
          false,
          vi.fn(),
          "Blue",
          groupConfigs,
          "HDFS",
          [
            {
              ConfigGroup: {
                id: 17,
                group_name: "Blue",
                tag: "HDFS",
                description: "Blue hosts",
                hosts: [{ host_name: "host1" }],
              },
            },
          ],
          "Same-named group of another service",
        ),
      { wrapper },
    );

    await act(async () => {
      expect(await result.current.saveStepConfigs()).toBe(true);
    });

    expect(mocks.updateConfigGroupProperties).toHaveBeenCalledWith(
      "c1",
      17,
      expect.objectContaining({
        ConfigGroup: expect.objectContaining({
          desired_configs: [
            expect.objectContaining({
              type: "hdfs-site",
              properties: { changed: "group-value" },
            }),
          ],
        }),
      }),
    );
  });
});
