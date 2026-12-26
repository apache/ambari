/**
 * Licensed to the Apache Software Foundation (ASF) under one or more
 * contributor license agreements.  See the NOTICE file distributed with
 * this work for additional information regarding copyright ownership.
 * The ASF licenses this file to You under the Apache License, Version 2.0
 * (the "License"); you may not use this file except in compliance with
 * the License.  You may obtain a copy of the License at
 *
 *     http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import fixture from "./testData/legacy-scheduler-configuration.json";
import type { CapacityApi } from "./api";
import App from "./App";
import type { ConfigurationPayload } from "./types";

const makeApi = (operator = true): CapacityApi => ({
  root: "/api/test",
  cluster: vi.fn().mockResolvedValue({ Clusters: { cluster_name: "MyCluster", version: "HDP-2.6" } }),
  privilege: vi.fn().mockResolvedValue(operator),
  latest: vi.fn().mockResolvedValue(fixture as ConfigurationPayload),
  byTag: vi.fn().mockResolvedValue(fixture as ConfigurationPayload),
  versions: vi.fn().mockResolvedValue([{ tag: "version1400218672484", version: 7 }]),
  configValue: vi.fn().mockImplementation((_site: string, config: string) => Promise.resolve(config === "yarn.resourcemanager.scheduler.monitor.enable" ? "true" : "false")),
  nodeLabels: vi.fn().mockResolvedValue(["gpu"]),
  rmQueues: vi.fn().mockResolvedValue([
    { path: "root", state: "RUNNING" },
    { path: "root.engineering", state: "RUNNING" },
  ]),
  save: vi.fn().mockResolvedValue({}),
  refresh: vi.fn().mockResolvedValue(fixture as ConfigurationPayload),
  restart: vi.fn().mockResolvedValue(fixture as ConfigurationPayload),
});

describe("Capacity Scheduler application", () => {
  it("loads queue, scheduler, mappings, advanced, and version surfaces", async () => {
    const user = userEvent.setup();
    render(<App api={makeApi()} />);
    expect(await screen.findByRole("heading", { name: "root" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Scheduler" }));
    expect(screen.getByLabelText("Maximum applications")).toHaveValue(10000);
    await user.click(screen.getByRole("button", { name: "Queue mappings" }));
    expect(screen.getByPlaceholderText("u:%user:%primary_group")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Advanced" }));
    expect(screen.getByText("Generated capacity-scheduler.xml")).toBeInTheDocument();
    expect(screen.getByText("v7")).toBeInTheDocument();
  });

  it("adds a child queue and marks the configuration dirty", async () => {
    const user = userEvent.setup();
    render(<App api={makeApi()} />);
    await screen.findByRole("heading", { name: "root" });
    await user.click(screen.getAllByTitle("Add child queue")[0]);
    await user.type(screen.getByLabelText("Queue name"), "NewQueue");
    await user.click(screen.getByRole("button", { name: "Add queue" }));
    expect(screen.getAllByText("NewQueue").length).toBeGreaterThan(0);
    expect(screen.getByText(/pending property change/)).toBeInTheDocument();
  });

  const taggedPayload = (tag: string): ConfigurationPayload => ({
    items: [{ ...(fixture as ConfigurationPayload).items![0], tag }],
  });

  const editAndConfirmSave = async (user: ReturnType<typeof userEvent.setup>) => {
    await user.click(await screen.findByRole("button", { name: "Scheduler" }));
    await user.type(screen.getByLabelText("Maximum applications"), "1");
    await user.click(screen.getByRole("button", { name: "Save and refresh" }));
    await user.click(screen.getByRole("button", { name: "Confirm" }));
  };

  it("saves and refreshes when the configuration is unchanged since it was loaded", async () => {
    const user = userEvent.setup();
    const api = makeApi();
    render(<App api={api} />);
    await editAndConfirmSave(user);
    expect(await screen.findByText("Configuration saved and queue refresh requested.")).toBeInTheDocument();
    expect(api.save).toHaveBeenCalledTimes(1);
    expect(api.refresh).toHaveBeenCalledTimes(1);
  });

  it("does not save when the configuration was changed elsewhere since it was loaded", async () => {
    const user = userEvent.setup();
    const api = makeApi();
    render(<App api={api} />);
    await screen.findByRole("heading", { name: "root" });
    vi.mocked(api.latest).mockResolvedValue(taggedPayload("changed-elsewhere"));
    await editAndConfirmSave(user);
    expect(await screen.findByRole("alert")).toHaveTextContent("Nothing was saved");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Maximum applications")).toHaveValue(100001);
    expect(api.save).not.toHaveBeenCalled();
    expect(api.refresh).not.toHaveBeenCalled();
  });

  it("does not save when the latest configuration cannot be read", async () => {
    const user = userEvent.setup();
    const api = makeApi();
    render(<App api={api} />);
    await screen.findByRole("heading", { name: "root" });
    vi.mocked(api.latest).mockRejectedValue(new Error("Server unavailable"));
    await editAndConfirmSave(user);
    expect(await screen.findByRole("alert")).toHaveTextContent("Server unavailable");
    expect(api.save).not.toHaveBeenCalled();
  });

  it("can retry repeatedly after the configuration was saved but the refresh failed", async () => {
    const user = userEvent.setup();
    const api = makeApi();
    // Only the first save creates a new tag. Ambari ignores a save with unchanged properties.
    vi.mocked(api.save).mockImplementationOnce(async () => {
      vi.mocked(api.latest).mockResolvedValue(taggedPayload("saved"));
    });
    vi.mocked(api.refresh)
      .mockRejectedValueOnce(new Error("First refresh failed"))
      .mockRejectedValueOnce(new Error("Second refresh failed"));
    render(<App api={api} />);
    await editAndConfirmSave(user);
    expect(await screen.findByText("First refresh failed")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Confirm" }));
    expect(await screen.findByText("Second refresh failed")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Confirm" }));
    expect(await screen.findByText("Configuration saved and queue refresh requested.")).toBeInTheDocument();
    expect(api.save).toHaveBeenCalledTimes(3);
  });

  it("saves an older version loaded from the history as a new version", async () => {
    const user = userEvent.setup();
    const api = makeApi();
    vi.mocked(api.versions).mockResolvedValue([{ tag: "version1", version: 6 }]);
    vi.mocked(api.byTag).mockResolvedValue(taggedPayload("version1"));
    render(<App api={api} />);
    await user.click(await screen.findByRole("button", { name: "Advanced" }));
    await user.click(screen.getByRole("button", { name: /v6/ }));
    await screen.findByText(/Loaded version1/);
    await editAndConfirmSave(user);
    expect(await screen.findByText("Configuration saved and queue refresh requested.")).toBeInTheDocument();
    expect(api.save).toHaveBeenCalledTimes(1);
  });

  it("enforces read-only mode for users without operator privileges", async () => {
    render(<App api={makeApi(false)} />);
    expect(await screen.findByText(/only Ambari or cluster administrators and operators can edit/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Save and refresh/ })).toBeDisabled();
  });
});
