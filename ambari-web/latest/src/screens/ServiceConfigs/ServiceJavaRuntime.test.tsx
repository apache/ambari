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

import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import ServiceJavaRuntime, { parseOverrides } from "./ServiceJavaRuntime";
import ConfigsApi from "../../api/configsApi";

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("../../api/configsApi", () => ({ default: {
  loadConfigTags: vi.fn(), getConfigsByTags: vi.fn(), updateServiceConfigurations: vi.fn(),
} }));
vi.mock("../../api/config/axiosConfig", () => ({ ambariApi: {
  request: async () => ({ data: { items: [
    { Hosts: { host_name: "one", last_agent_env: { installedJdks: { "/jdk": 11 } } },
      host_components: [{ HostRoles: { service_name: "APP", component_name: "WORKER" } }] },
    { Hosts: { host_name: "two" },
      host_components: [{ HostRoles: { service_name: "OTHER", component_name: "CLIENT" } }] },
  ] } }),
} }));

const saved = { OTHER: { home: "/other", version: 8 }, APP: { home: "/jdk", version: 11 } };
const tags = (tag: string) => ({ Clusters: { desired_configs: { "cluster-env": { tag } } } });
beforeEach(() => {
  vi.mocked(ConfigsApi.loadConfigTags).mockResolvedValue(tags("v1"));
  vi.mocked(ConfigsApi.getConfigsByTags).mockResolvedValue({ items: [{
    type: "cluster-env", tag: "v1", properties: { keep: "yes", java_home_overrides: JSON.stringify(saved) },
  }] });
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

it("clears only the requested override and preserves unrelated settings", async () => {
  render(<ServiceJavaRuntime cluster="c" service="APP" editable />);
  const select = await screen.findByLabelText("JDK");
  expect(screen.queryByText(/two/)).toBeNull();
  fireEvent.change(select, { target: { value: "" } });
  fireEvent.click(screen.getByText("serviceJdk.save"));
  await waitFor(() => expect(ConfigsApi.updateServiceConfigurations).toHaveBeenCalledOnce());
  const request = vi.mocked(ConfigsApi.updateServiceConfigurations).mock.calls[0][1];
  const props = request.desired_config[0].properties;
  expect(props.keep).toBe("yes");
  expect(JSON.parse(props.java_home_overrides)).toEqual({ OTHER: saved.OTHER });
});

it("does not save a stale selection", async () => {
  render(<ServiceJavaRuntime cluster="c" service="APP" editable />);
  fireEvent.change(await screen.findByLabelText("JDK"), { target: { value: "" } });
  vi.mocked(ConfigsApi.loadConfigTags).mockResolvedValue(tags("v2"));
  vi.mocked(ConfigsApi.getConfigsByTags).mockResolvedValue({ items: [
    { type: "cluster-env", tag: "v2", properties: {} },
  ] });
  fireEvent.click(screen.getByText("serviceJdk.save"));
  await screen.findByText("serviceJdk.conflict");
  expect(ConfigsApi.updateServiceConfigurations).not.toHaveBeenCalled();
});

it("rejects malformed or ambiguous legacy mappings", () => {
  for (const raw of ["{", "[]", '{"APP":{}}', '{"App":{},"APP":{}}']) {
    expect(() => parseOverrides(raw)).toThrow();
  }
});
