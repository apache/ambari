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

import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import JdkSelector from "./ServiceJavaRuntime";
import { getJdkScopes, validJdkPairs } from "./jdkSelection";
import type { ConfigPropertiesType } from "../CommonConfigs/types";

const request = vi.hoisted(() => vi.fn());
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("../../api/config/axiosConfig", () => ({ ambariApi: { request } }));
afterEach(() => {
  cleanup();
  request.mockReset();
});

function host(name: string, component: string, path: string, state = "HEALTHY") {
  return {
    Hosts: { host_name: name, host_state: state,
      last_agent_env: { jdkInventory: [{ home: path, major: 11 }] } },
    host_components: [{ HostRoles: { service_name: "CUSTOM", component_name: component } }],
  };
}

function metadata(): ConfigPropertiesType {
  const properties = Object.fromEntries(["custom", "worker", "query_node"].flatMap(prefix =>
    ["home", "major"].map(key => {
      const propertyName = prefix + "_jdk_" + key;
      return [propertyName, { propertyName, propertyDisplayname: propertyName, propertyValue: "inherit",
        previousValue: "inherit", final: "false", fileName: "custom-env.xml", isEditable: true, value: "inherit",
        propertyAttributes: { type: key === "home" ? "jdk-selector" : "string" } }];
    })));
  return { CUSTOM: { advanced: { errors: 0, properties } } };
}

function form(group = "Default", configs = metadata(), items = [
  host("one", "WORKER", "/jdk"), host("two", "QUERY_NODE", "/other"),
]) {
  request.mockResolvedValue({ data: { items } });
  const update = vi.fn();
  render(<JdkSelector cluster="demo" service="CUSTOM" editable scopes={getJdkScopes(configs, "CUSTOM")}
    update={update} group={group}
    groups={[{ ConfigGroup: { group_name: "pilot", hosts: [{ host_name: "one" }] } }]} />);
  return () => update.mock.calls[0][0](configs).CUSTOM.advanced.properties;
}

const field = (name: string) => screen.getByLabelText(name + "_jdk_home") as HTMLSelectElement;
const option = async (name: string, path: string) =>
  await within(field(name)).findByText("Java 11 · " + path) as HTMLOptionElement;

it("selects a custom service component and leaves the other scopes unchanged", async () => {
  const result = form();
  const choice = await option("query_node", "/other");
  expect(choice.disabled).toBe(false);
  fireEvent.change(field("query_node"), { target: { value: choice.value } });
  expect(result().query_node_jdk_home.value).toBe("/other");
  expect(result().query_node_jdk_major.value).toBe("11");
  expect(result().custom_jdk_home.value).toBe("inherit");
  expect(result().worker_jdk_home.value).toBe("inherit");
  expect(request).toHaveBeenCalledTimes(1);
  expect(request).toHaveBeenCalledWith(expect.objectContaining({ method: "GET", url: "/clusters/demo/hosts" }));
});

it("does not equate the same major at different paths", async () => {
  form();
  expect((await option("custom", "/jdk")).disabled).toBe(true);
  expect((await option("custom", "/other")).disabled).toBe(true);
  expect(screen.getByText("serviceJdk.paths")).toBeTruthy();
});

it("writes a pair only for the selected configuration group", async () => {
  const result = form("pilot");
  const choice = await option("custom", "/jdk");
  expect(choice.disabled).toBe(false);
  expect(field("custom").value).toBe("group");
  fireEvent.change(field("custom"), { target: { value: choice.value } });
  expect(result().custom_jdk_home.value).toBe("inherit");
  expect(result().custom_jdk_home.overrideValues[0]).toMatchObject({ groupName: "pilot", value: "/jdk" });
  expect(result().custom_jdk_major.overrideValues[0].value).toBe("11");
});

function withOverride() {
  const configs = metadata();
  const fields = configs.CUSTOM.advanced.properties;
  for (const [key, value] of [["home", "/jdk"], ["major", "11"]]) {
    fields["worker_jdk_" + key].overrideValues = [
      { groupName: "pilot", value, previousValue: value, savedFinal: "false", final: "false" },
    ];
  }
  return configs;
}

it("excludes group-pinned roles from the service default coverage", async () => {
  form("Default", withOverride());
  expect((await option("custom", "/other")).disabled).toBe(false);
});

it("removes both overrides when returning to the default group", async () => {
  const result = form("pilot", withOverride());
  await option("worker", "/jdk");
  fireEvent.change(field("worker"), { target: { value: "group" } });
  expect(result().worker_jdk_home.overrideValues[0].value).toBeNull();
  expect(result().worker_jdk_major.overrideValues[0].value).toBeNull();
});

it("respects final and non-overridable properties in a group", async () => {
  const configs = metadata();
  configs.CUSTOM.advanced.properties.worker_jdk_major.final = "true";
  configs.CUSTOM.advanced.properties.custom_jdk_home.propertyAttributes.overridable = false;
  form("pilot", configs);
  await option("worker", "/jdk");
  expect(field("worker").disabled).toBe(true);
  expect(field("custom").disabled).toBe(true);
});

it("does not offer stale homes when a target loses heartbeat", async () => {
  form("Default", metadata(), [host("one", "WORKER", "/jdk"), host("two", "WORKER", "/jdk", "HEARTBEAT_LOST")]);
  expect((await option("worker", "/jdk")).disabled).toBe(true);
  expect(screen.getAllByText("serviceJdk.unknown two").length).toBeGreaterThan(0);
});

it("requires a complete pair in the same file and the same group", () => {
  const configs = withOverride();
  const fields = configs.CUSTOM.advanced.properties;
  const scopes = getJdkScopes(configs, "CUSTOM");
  expect(validJdkPairs(scopes, "pilot")).toBe(true);
  fields.worker_jdk_home.overrideValues = [];
  expect(validJdkPairs(scopes, "pilot")).toBe(false);
  fields.worker_jdk_home.value = null;
  fields.worker_jdk_major.value = null;
  expect(validJdkPairs(scopes, "Default")).toBe(true);
  fields.worker_jdk_major.fileName = "another.xml";
  const incomplete: string[] = [];
  expect(validJdkPairs(getJdkScopes(configs, "CUSTOM", incomplete), "Default")).toBe(true);
  expect(incomplete).toEqual(["worker_jdk_home"]);
});

it.each(["group", "service"])("checks only changed inheritance through %s defaults", async mode => {
  const configs = withOverride();
  const fields = configs.CUSTOM.advanced.properties;
  for (const [key, value] of [["home", "/missing"], ["major", "11"]]) {
    const scope = mode === "group" ? "worker" : "custom";
    const field = fields[scope + "_jdk_" + key];
    field.previousValue = field.value = value;
    fields["worker_jdk_" + key].overrideValues![0].value = mode === "group" ? null : "inherit";
  }
  form("pilot", configs);
  expect(await screen.findByText(/serviceJdk.unavailable/)).toBeTruthy();
});

it("lists an unsafe path but prevents choosing it", async () => {
  const item = host("one", "WORKER", "/unsafe");
  Object.assign(item.Hosts.last_agent_env.jdkInventory[0], { unsafePath: true });
  form("Default", metadata(), [item]);
  expect((await option("worker", "/unsafe")).disabled).toBe(true);
});
