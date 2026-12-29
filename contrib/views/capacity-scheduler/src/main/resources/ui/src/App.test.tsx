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
import { render, screen, waitFor } from "@testing-library/react";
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

  const delayKey = "yarn.scheduler.capacity.node-locality-delay";
  const maximumApplicationsKey = "yarn.scheduler.capacity.maximum-applications";

  // Keeps the configuration like Ambari, which ignores a save with unchanged properties.
  const makeServer = () => {
    const initial = (fixture as ConfigurationPayload).items![0];
    const state = { tag: initial.tag, properties: { ...initial.properties } as Record<string, string> };
    const read = (): ConfigurationPayload => ({ items: [{ ...initial, tag: state.tag, properties: { ...state.properties } }] });
    const change = (key: string, value: string) => {
      state.properties[key] = value;
      state.tag = "changed-elsewhere";
    };
    const api = makeApi();
    vi.mocked(api.latest).mockImplementation(async () => read());
    vi.mocked(api.save).mockImplementation(async (properties, _note, tag) => {
      const keys = Object.keys(properties);
      if (keys.length === Object.keys(state.properties).length && keys.every((key) => properties[key] === state.properties[key])) return;
      state.properties = { ...properties };
      state.tag = tag;
    });
    return { api, state, read, change };
  };

  const editAndConfirmSave = async (user: ReturnType<typeof userEvent.setup>) => {
    await user.click(await screen.findByRole("button", { name: "Scheduler" }));
    await user.type(screen.getByLabelText("Maximum applications"), "1");
    await user.click(screen.getByRole("button", { name: "Save and refresh" }));
    await confirm(user);
  };
  const confirm = (user: ReturnType<typeof userEvent.setup>) => user.click(screen.getByRole("button", { name: "Confirm" }));
  const savedAndRefreshed = "Configuration saved and queue refresh requested.";

  it("saves and refreshes when the configuration is unchanged since it was loaded", async () => {
    const user = userEvent.setup();
    const { api, state } = makeServer();
    render(<App api={api} />);
    await editAndConfirmSave(user);
    expect(await screen.findByText(savedAndRefreshed)).toBeInTheDocument();
    expect(state.properties[maximumApplicationsKey]).toBe("100001");
    expect(api.save).toHaveBeenCalledTimes(1);
    expect(api.refresh).toHaveBeenCalledTimes(1);
    await editAndConfirmSave(user);
    await waitFor(() => expect(api.refresh).toHaveBeenCalledTimes(2));
    expect(api.save).toHaveBeenCalledTimes(2);
  });

  it("does not save when the configuration was changed elsewhere since it was loaded", async () => {
    const user = userEvent.setup();
    const { api, change } = makeServer();
    render(<App api={api} />);
    await screen.findByRole("heading", { name: "root" });
    change(delayKey, "80");
    await editAndConfirmSave(user);
    expect(await screen.findByRole("alert")).toHaveTextContent("Nothing was saved");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Maximum applications")).toHaveValue(100001);
    expect(api.save).not.toHaveBeenCalled();
    expect(api.refresh).not.toHaveBeenCalled();
  });

  it("does not save when the latest configuration cannot be read", async () => {
    const user = userEvent.setup();
    const { api } = makeServer();
    render(<App api={api} />);
    await screen.findByRole("heading", { name: "root" });
    vi.mocked(api.latest).mockRejectedValue(new Error("Server unavailable"));
    await editAndConfirmSave(user);
    expect(await screen.findByRole("alert")).toHaveTextContent("Server unavailable");
    expect(api.save).not.toHaveBeenCalled();
  });

  it.each([
    ["the tag is missing", (payload: ConfigurationPayload) => ({ items: [{ ...payload.items![0], tag: undefined }] })],
    ["the tag is empty", (payload: ConfigurationPayload) => ({ items: [{ ...payload.items![0], tag: "" }] })],
    ["the tag is blank", (payload: ConfigurationPayload) => ({ items: [{ ...payload.items![0], tag: "   " }] })],
    ["the tag is not a string", (payload: ConfigurationPayload) => ({ items: [{ ...payload.items![0], tag: 123 as unknown as string }] })],
    ["there are several records", (payload: ConfigurationPayload) => ({ items: [payload.items![0], payload.items![0]] })],
    ["there is no record", () => ({ items: [] })],
  ])("does not save when %s", async (_name, broken) => {
    const user = userEvent.setup();
    const { api, read } = makeServer();
    render(<App api={api} />);
    await screen.findByRole("heading", { name: "root" });
    vi.mocked(api.latest).mockImplementation(async () => broken(read()));
    await editAndConfirmSave(user);
    expect(await screen.findByRole("alert")).toHaveTextContent("could not be verified. Nothing was saved.");
    expect(screen.getByLabelText("Maximum applications")).toHaveValue(100001);
    expect(api.save).not.toHaveBeenCalled();
    expect(api.refresh).not.toHaveBeenCalled();
  });

  it.each([
    [undefined, true],
    [undefined, false],
    ["   ", true],
    ["   ", false],
    [123, true],
    [123, false],
  ])("does not save when the loaded configuration had the invalid tag %j (still invalid: %s)", async (tag, stillInvalid) => {
    const user = userEvent.setup();
    const { api, read } = makeServer();
    const invalid = async () => ({ items: [{ ...read().items![0], tag: tag as string | undefined }] });
    if (stillInvalid) vi.mocked(api.latest).mockImplementation(invalid);
    else vi.mocked(api.latest).mockImplementationOnce(invalid);
    render(<App api={api} />);
    await editAndConfirmSave(user);
    expect(await screen.findByRole("alert")).toHaveTextContent("could not be verified. Nothing was saved.");
    expect(api.save).not.toHaveBeenCalled();
  });

  it("repeats only the refresh after the configuration was saved but the refresh failed", async () => {
    const user = userEvent.setup();
    const { api } = makeServer();
    vi.mocked(api.refresh)
      .mockRejectedValueOnce(new Error("First refresh failed"))
      .mockRejectedValueOnce(new Error("Second refresh failed"));
    render(<App api={api} />);
    await editAndConfirmSave(user);
    expect(await screen.findByText("First refresh failed")).toBeInTheDocument();
    await confirm(user);
    expect(await screen.findByText("Second refresh failed")).toBeInTheDocument();
    await confirm(user);
    expect(await screen.findByText(savedAndRefreshed)).toBeInTheDocument();
    expect(api.save).toHaveBeenCalledTimes(1);
    expect(api.refresh).toHaveBeenCalledTimes(3);
  });

  it("saves further edits made after the configuration was saved but the refresh failed", async () => {
    const user = userEvent.setup();
    const { api, state } = makeServer();
    vi.mocked(api.refresh).mockRejectedValueOnce(new Error("Refresh failed"));
    render(<App api={api} />);
    await editAndConfirmSave(user);
    expect(await screen.findByText("Refresh failed")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await editAndConfirmSave(user);
    expect(await screen.findByText(savedAndRefreshed)).toBeInTheDocument();
    expect(state.properties[maximumApplicationsKey]).toBe("1000011");
    expect(api.save).toHaveBeenCalledTimes(2);
  });

  it("keeps a change made elsewhere between the save and its verification", async () => {
    const user = userEvent.setup();
    const { api, state, change } = makeServer();
    const save = vi.mocked(api.save).getMockImplementation()!;
    vi.mocked(api.save).mockImplementation(async (...args) => {
      await save(...args);
      change(delayKey, "80");
    });
    render(<App api={api} />);
    await editAndConfirmSave(user);
    expect(await screen.findByRole("alert")).toHaveTextContent("changed elsewhere afterwards");
    await user.click(screen.getByRole("button", { name: "Save and refresh" }));
    await confirm(user);
    expect(await screen.findByRole("alert")).toHaveTextContent("changed elsewhere afterwards");
    expect(state.properties[delayKey]).toBe("80");
    expect(api.save).toHaveBeenCalledTimes(1);
    expect(api.refresh).not.toHaveBeenCalled();
  });

  it("keeps a change made elsewhere after the refresh failed", async () => {
    const user = userEvent.setup();
    const { api, state, change } = makeServer();
    vi.mocked(api.refresh).mockRejectedValueOnce(new Error("Refresh failed"));
    render(<App api={api} />);
    await editAndConfirmSave(user);
    expect(await screen.findByText("Refresh failed")).toBeInTheDocument();
    change(delayKey, "80");
    await confirm(user);
    expect(await screen.findByRole("alert")).toHaveTextContent("changed elsewhere afterwards");
    expect(state.properties[delayKey]).toBe("80");
    expect(api.save).toHaveBeenCalledTimes(1);
    expect(api.refresh).toHaveBeenCalledTimes(1);
  });

  it("detects a rollback to the previous version after the save", async () => {
    const user = userEvent.setup();
    const { api, state } = makeServer();
    const previous = { ...state };
    const save = vi.mocked(api.save).getMockImplementation()!;
    vi.mocked(api.save).mockImplementation(async (...args) => {
      await save(...args);
      Object.assign(state, previous);
    });
    render(<App api={api} />);
    await editAndConfirmSave(user);
    expect(await screen.findByRole("alert")).toHaveTextContent("changed elsewhere afterwards");
    expect(api.refresh).not.toHaveBeenCalled();
  });

  it("verifies the save again instead of repeating it when the read after it failed", async () => {
    const user = userEvent.setup();
    const { api, state } = makeServer();
    const save = vi.mocked(api.save).getMockImplementation()!;
    vi.mocked(api.save).mockImplementation(async (...args) => {
      await save(...args);
      vi.mocked(api.latest).mockRejectedValueOnce(new Error("Timed out"));
    });
    render(<App api={api} />);
    await editAndConfirmSave(user);
    expect(await screen.findByRole("alert")).toHaveTextContent("Configuration was saved, but the current version could not be verified: Timed out");
    expect(api.refresh).not.toHaveBeenCalled();
    await confirm(user);
    expect(await screen.findByText(savedAndRefreshed)).toBeInTheDocument();
    expect(state.properties[maximumApplicationsKey]).toBe("100001");
    expect(api.save).toHaveBeenCalledTimes(1);
    expect(api.refresh).toHaveBeenCalledTimes(1);
  });

  it("does not repeat a save which was applied although its response was lost", async () => {
    const user = userEvent.setup();
    const { api, state } = makeServer();
    const save = vi.mocked(api.save).getMockImplementation()!;
    vi.mocked(api.save).mockImplementationOnce(async (...args) => {
      await save(...args);
      throw new Error("Timed out");
    });
    render(<App api={api} />);
    await editAndConfirmSave(user);
    expect(await screen.findByText("Timed out")).toBeInTheDocument();
    expect(api.refresh).not.toHaveBeenCalled();
    await confirm(user);
    expect(await screen.findByText(savedAndRefreshed)).toBeInTheDocument();
    expect(state.properties[maximumApplicationsKey]).toBe("100001");
    expect(api.save).toHaveBeenCalledTimes(1);
    expect(api.refresh).toHaveBeenCalledTimes(1);
  });

  it("repeats a save which was not applied", async () => {
    const user = userEvent.setup();
    const { api, state } = makeServer();
    vi.mocked(api.save).mockRejectedValueOnce(new Error("Save failed"));
    render(<App api={api} />);
    await editAndConfirmSave(user);
    expect(await screen.findByText("Save failed")).toBeInTheDocument();
    await confirm(user);
    expect(await screen.findByText(savedAndRefreshed)).toBeInTheDocument();
    expect(state.properties[maximumApplicationsKey]).toBe("100001");
    expect(api.save).toHaveBeenCalledTimes(2);
    expect(api.refresh).toHaveBeenCalledTimes(1);
  });

  it("keeps a change made elsewhere after a save whose response was lost", async () => {
    const user = userEvent.setup();
    const { api, state, change } = makeServer();
    const save = vi.mocked(api.save).getMockImplementation()!;
    vi.mocked(api.save).mockImplementationOnce(async (...args) => {
      await save(...args);
      change(delayKey, "80");
      throw new Error("Timed out");
    });
    render(<App api={api} />);
    await editAndConfirmSave(user);
    expect(await screen.findByText("Timed out")).toBeInTheDocument();
    await confirm(user);
    expect(await screen.findByRole("alert")).toHaveTextContent("The save could not be confirmed, and the configuration was changed elsewhere.");
    expect(state.properties[delayKey]).toBe("80");
    expect(api.save).toHaveBeenCalledTimes(1);
    expect(api.refresh).not.toHaveBeenCalled();
  });

  it("keeps a change saved elsewhere under the same tag as a rejected save", async () => {
    const user = userEvent.setup();
    const { api, state, change } = makeServer();
    vi.mocked(api.save).mockImplementationOnce(async (_properties, _note, tag) => {
      change(delayKey, "80");
      state.tag = tag;
      throw new Error("Duplicate tag");
    });
    render(<App api={api} />);
    await editAndConfirmSave(user);
    expect(await screen.findByText("Duplicate tag")).toBeInTheDocument();
    await confirm(user);
    expect(await screen.findByRole("alert")).toHaveTextContent("The save could not be confirmed, and the configuration was changed elsewhere.");
    expect(state.properties[delayKey]).toBe("80");
    expect(api.save).toHaveBeenCalledTimes(1);
    expect(api.refresh).not.toHaveBeenCalled();
  });

  const chooseSaveOption = async (user: ReturnType<typeof userEvent.setup>, option: string) => {
    await user.click(screen.getByRole("button", { name: "More save options" }));
    await user.click(screen.getByRole("button", { name: option }));
    await confirm(user);
  };
  const editMaximumApplications = async (user: ReturnType<typeof userEvent.setup>) => {
    await user.click(await screen.findByRole("button", { name: "Scheduler" }));
    await user.type(screen.getByLabelText("Maximum applications"), "1");
  };
  const failFirstVerification = (api: CapacityApi) => {
    const save = vi.mocked(api.save).getMockImplementation()!;
    vi.mocked(api.save).mockImplementationOnce(async (...args) => {
      await save(...args);
      vi.mocked(api.latest).mockRejectedValueOnce(new Error("Timed out"));
    });
  };

  it("offers the restart again after it failed and the dialog was closed", async () => {
    const user = userEvent.setup();
    const { api } = makeServer();
    vi.mocked(api.restart).mockRejectedValueOnce(new Error("Restart failed"));
    render(<App api={api} />);
    await editMaximumApplications(user);
    await chooseSaveOption(user, "Save and restart ResourceManager");
    expect(await screen.findByText("Restart failed")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    // Further edits must not replace the pending restart with a refresh either.
    await user.type(screen.getByLabelText("Maximum applications"), "2");
    expect(screen.getByRole("button", { name: "Save and restart" })).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "Discard" }));
    await user.click(screen.getByRole("button", { name: "Save and restart" }));
    await confirm(user);
    expect(await screen.findByText("Configuration saved and ResourceManager restart requested.")).toBeInTheDocument();
    expect(api.save).toHaveBeenCalledTimes(1);
    expect(api.restart).toHaveBeenCalledTimes(2);
    expect(api.refresh).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Save and refresh" })).toBeDisabled();
  });

  it.each([
    ["a scheduler edit", editMaximumApplications],
    ["a queue hierarchy change", async (user: ReturnType<typeof userEvent.setup>) => {
      await screen.findByRole("heading", { name: "root" });
      await user.click((await screen.findAllByTitle("Add child queue")).at(-1)!);
      await user.type(screen.getByLabelText("Queue name"), "NewQueue");
      await user.click(screen.getByRole("button", { name: "Add queue" }));
      expect(screen.getByRole("button", { name: "Save and restart" })).toBeEnabled();
    }],
  ])("only verifies again after saving %s without a refresh or restart", async (_name, edit) => {
    const user = userEvent.setup();
    const { api } = makeServer();
    // Queues can be added below a leaf queue while the ResourceManager is offline.
    vi.mocked(api.rmQueues).mockRejectedValue(new Error("Offline"));
    failFirstVerification(api);
    render(<App api={api} />);
    await edit(user);
    await chooseSaveOption(user, "Save only");
    expect(await screen.findByRole("alert")).toHaveTextContent("Timed out");
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.getByText("Saved, but the saved version could not be verified. Save again to verify it.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save only" }));
    await confirm(user);
    expect(await screen.findByText("Configuration saved.")).toBeInTheDocument();
    expect(screen.getByText("Configuration is unchanged")).toBeInTheDocument();
    expect(api.save).toHaveBeenCalledTimes(1);
    expect(api.refresh).not.toHaveBeenCalled();
    expect(api.restart).not.toHaveBeenCalled();
  });

  it.each([
    ["Save only", "Save only", "Configuration saved.", 0],
    ["Save and restart ResourceManager", "Save and restart", "Configuration saved and ResourceManager restart requested.", 1],
  ])("offers %s again after the response of the save was lost and the dialog was closed", async (option, button, notice, restarts) => {
    const user = userEvent.setup();
    const { api } = makeServer();
    const save = vi.mocked(api.save).getMockImplementation()!;
    vi.mocked(api.save).mockImplementationOnce(async (...args) => {
      await save(...args);
      throw new Error("Timed out");
    });
    render(<App api={api} />);
    await editMaximumApplications(user);
    await chooseSaveOption(user, option);
    expect(await screen.findByText("Timed out")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.getByRole("button", { name: button })).toBeEnabled();
    // A different draft is a new save, which starts with the default mode.
    await user.type(screen.getByLabelText("Maximum applications"), "2");
    expect(screen.getByRole("button", { name: "Save and refresh" })).toBeEnabled();
    await user.type(screen.getByLabelText("Maximum applications"), "{Backspace}");
    await user.click(screen.getByRole("button", { name: button }));
    await confirm(user);
    expect(await screen.findByText(notice)).toBeInTheDocument();
    expect(api.save).toHaveBeenCalledTimes(1);
    expect(api.restart).toHaveBeenCalledTimes(restarts);
    expect(api.refresh).not.toHaveBeenCalled();
  });

  it.each([true, false])("discards to the saved values and can still refresh after the save (verified: %s)", async (verified) => {
    const user = userEvent.setup();
    const { api, state } = makeServer();
    const save = vi.mocked(api.save).getMockImplementation()!;
    if (verified) vi.mocked(api.refresh).mockRejectedValueOnce(new Error("Failed"));
    else vi.mocked(api.save).mockImplementationOnce(async (...args) => {
      await save(...args);
      vi.mocked(api.latest).mockRejectedValueOnce(new Error("Failed"));
    });
    render(<App api={api} />);
    await editAndConfirmSave(user);
    expect(await screen.findByText(/Failed/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await user.type(screen.getByLabelText("Maximum applications"), "2");
    await user.click(screen.getByRole("button", { name: "Discard" }));
    expect(screen.getByLabelText("Maximum applications")).toHaveValue(100001);
    await user.click(screen.getByRole("button", { name: "Save and refresh" }));
    await confirm(user);
    expect(await screen.findByText(savedAndRefreshed)).toBeInTheDocument();
    expect(state.properties[maximumApplicationsKey]).toBe("100001");
    expect(api.save).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("button", { name: "Save and refresh" })).toBeDisabled();
  });

  // The first save is applied but its refresh fails, then further edits are submitted.
  const saveTwiceWithFailedRefresh = async (user: ReturnType<typeof userEvent.setup>, api: CapacityApi, secondSave: CapacityApi["save"]) => {
    vi.mocked(api.refresh).mockRejectedValueOnce(new Error("Refresh failed"));
    render(<App api={api} />);
    await editAndConfirmSave(user);
    expect(await screen.findByText("Refresh failed")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    vi.mocked(api.save).mockImplementationOnce(secondSave);
    await editAndConfirmSave(user);
    expect(await screen.findByText("Second save failed")).toBeInTheDocument();
  };
  const rejectSave = async () => { throw new Error("Second save failed"); };
  const cancelAndDiscard = async (user: ReturnType<typeof userEvent.setup>) => {
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await user.click(screen.getByRole("button", { name: "Discard" }));
  };

  it("can still refresh the first save after a second save was not applied and discarded", async () => {
    const user = userEvent.setup();
    const { api, state } = makeServer();
    await saveTwiceWithFailedRefresh(user, api, rejectSave);
    await cancelAndDiscard(user);
    expect(screen.getByLabelText("Maximum applications")).toHaveValue(100001);
    expect(screen.getByText(/Saved, but the last request did not complete/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save and refresh" }));
    await confirm(user);
    expect(await screen.findByText(savedAndRefreshed)).toBeInTheDocument();
    expect(state.properties[maximumApplicationsKey]).toBe("100001");
    expect(api.save).toHaveBeenCalledTimes(2);
    expect(api.refresh).toHaveBeenCalledTimes(2);
  });

  it("repeats a second save which was not applied", async () => {
    const user = userEvent.setup();
    const { api, state } = makeServer();
    await saveTwiceWithFailedRefresh(user, api, rejectSave);
    await confirm(user);
    expect(await screen.findByText(savedAndRefreshed)).toBeInTheDocument();
    expect(state.properties[maximumApplicationsKey]).toBe("1000011");
    expect(api.save).toHaveBeenCalledTimes(3);
    expect(api.refresh).toHaveBeenCalledTimes(2);
  });

  it("restores the first save if the discarded second save was applied although its response was lost", async () => {
    const user = userEvent.setup();
    const { api, state } = makeServer();
    const save = vi.mocked(api.save).getMockImplementation()!;
    await saveTwiceWithFailedRefresh(user, api, async (...args) => {
      await save(...args);
      throw new Error("Second save failed");
    });
    expect(state.properties[maximumApplicationsKey]).toBe("1000011");
    await cancelAndDiscard(user);
    await user.click(screen.getByRole("button", { name: "Save and refresh" }));
    await confirm(user);
    expect(await screen.findByText(savedAndRefreshed)).toBeInTheDocument();
    expect(screen.getByLabelText("Maximum applications")).toHaveValue(100001);
    expect(state.properties[maximumApplicationsKey]).toBe("100001");
    expect(api.save).toHaveBeenCalledTimes(3);
    expect(api.refresh).toHaveBeenCalledTimes(2);
  });

  it("keeps a change made elsewhere after a second save was not applied and discarded", async () => {
    const user = userEvent.setup();
    const { api, state, change } = makeServer();
    await saveTwiceWithFailedRefresh(user, api, rejectSave);
    await cancelAndDiscard(user);
    change(delayKey, "80");
    await user.click(screen.getByRole("button", { name: "Save and refresh" }));
    await confirm(user);
    expect(await screen.findByRole("alert")).toHaveTextContent("changed elsewhere");
    expect(state.properties[delayKey]).toBe("80");
    expect(api.save).toHaveBeenCalledTimes(2);
    expect(api.refresh).toHaveBeenCalledTimes(1);
  });

  it("does not offer a retry after the only save was not applied and discarded", async () => {
    const user = userEvent.setup();
    const { api } = makeServer();
    vi.mocked(api.save).mockRejectedValueOnce(new Error("Save failed"));
    render(<App api={api} />);
    await editAndConfirmSave(user);
    expect(await screen.findByText("Save failed")).toBeInTheDocument();
    await cancelAndDiscard(user);
    expect(screen.getByText("Configuration is unchanged")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save and refresh" })).toBeDisabled();
  });

  it("does not offer a retry for another version loaded after the refresh failed", async () => {
    const user = userEvent.setup();
    const { api, state } = makeServer();
    vi.mocked(api.refresh).mockRejectedValueOnce(new Error("Refresh failed"));
    vi.mocked(api.versions).mockResolvedValue([{ tag: "version1", version: 6 }]);
    vi.mocked(api.byTag).mockResolvedValue({ items: [{ ...(fixture as ConfigurationPayload).items![0], tag: "version1" }] });
    render(<App api={api} />);
    await editAndConfirmSave(user);
    expect(await screen.findByText("Refresh failed")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await user.click(screen.getByRole("button", { name: "Advanced" }));
    await user.click(screen.getByRole("button", { name: /v6/ }));
    await screen.findByText(/Loaded version1/);
    expect(screen.getByText("Configuration is unchanged")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save and refresh" })).toBeDisabled();
    expect(state.properties[maximumApplicationsKey]).toBe("100001");
  });

  it("refreshes when Ambari keeps the previous tag because the properties are unchanged", async () => {
    const user = userEvent.setup();
    const { api, state } = makeServer();
    const previousTag = state.tag;
    vi.mocked(api.save).mockImplementation(async (properties) => { state.properties = { ...properties }; });
    render(<App api={api} />);
    await editAndConfirmSave(user);
    expect(await screen.findByText(savedAndRefreshed)).toBeInTheDocument();
    expect(state.tag).toBe(previousTag);
    expect(api.refresh).toHaveBeenCalledTimes(1);
  });

  it("saves an older version loaded from the history as a new version", async () => {
    const user = userEvent.setup();
    const { api } = makeServer();
    vi.mocked(api.versions).mockResolvedValue([{ tag: "version1", version: 6 }]);
    vi.mocked(api.byTag).mockResolvedValue({ items: [{ ...(fixture as ConfigurationPayload).items![0], tag: "version1" }] });
    render(<App api={api} />);
    await user.click(await screen.findByRole("button", { name: "Advanced" }));
    await user.click(screen.getByRole("button", { name: /v6/ }));
    await screen.findByText(/Loaded version1/);
    await editAndConfirmSave(user);
    expect(await screen.findByText(savedAndRefreshed)).toBeInTheDocument();
    expect(api.save).toHaveBeenCalledTimes(1);
  });

  it("enforces read-only mode for users without operator privileges", async () => {
    render(<App api={makeApi(false)} />);
    expect(await screen.findByText(/only Ambari or cluster administrators and operators can edit/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Save and refresh/ })).toBeDisabled();
  });
});
