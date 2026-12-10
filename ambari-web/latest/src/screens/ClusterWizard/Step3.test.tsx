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

import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { createContext, StrictMode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ContextWrapper } from ".";

const mocks = vi.hoisted(() => ({
  getBootstrapStatus: vi.fn(),
  isHostsRegistered: vi.fn(),
  launchBootstrap: vi.fn(),
  loadAmbariProperties: vi.fn(),
  startHostCheck: vi.fn(),
  footer: vi.fn(),
  preparation: vi.fn(),
}));

vi.mock("../../api/clusterApi", () => ({
  default: { loadAmbariProperties: mocks.loadAmbariProperties },
}));
vi.mock("../../api/wizardApi", () => ({
  default: {
    getBootstrapStatus: mocks.getBootstrapStatus,
    isHostsRegistered: mocks.isHostsRegistered,
    launchBootstrap: mocks.launchBootstrap,
  },
}));
vi.mock("../../hooks/useHostChecks", () => ({
  useHostChecks: () => ({
    hostCheckResult: [],
    isHostCheckRunning: false,
    startHostCheck: mocks.startHostCheck,
  }),
}));
vi.mock("../Hosts/HostChecks", () => ({
  default: () => null,
  getHostWithIssues: () => [],
}));
vi.mock("../../components/Table", () => ({ default: () => null }));
vi.mock("../../components/Paginator", () => ({ default: () => null }));
vi.mock("../../components/Spinner", () => ({ default: () => null }));
vi.mock("../../components/StepWizard/WizardFooter", () => ({
  default: (props: any) => { mocks.footer(props); return null; },
}));
vi.mock("./JavaDefaultPreparation", () => ({
  default: (props: any) => { mocks.preparation(props); return <button onClick={() => props.onReady(true)}>Verify default JDK</button>; },
}));
vi.mock("../Hosts/AddHostWizard/AddHostJavaPreparation", () => ({
  default: (props: any) => { mocks.preparation(props); return <button onClick={() => props.onReady(true)}>Verify inherited JDK</button>; },
}));

import Step3 from "./Step3";

describe("Confirm Hosts registration polling", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.useFakeTimers();
    mocks.loadAmbariProperties.mockResolvedValue({});
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  it("survives Strict Mode and schedules the next registration poll only after the current request settles", async () => {
    let completeFirstPoll: (response: unknown) => void = () => undefined;
    mocks.isHostsRegistered
      .mockReturnValueOnce(new Promise((resolve) => {
        completeFirstPoll = resolve;
      }))
      .mockResolvedValue({ items: [] });
    const contextValue = {
      dispatch: vi.fn(),
      flushStateToDb: vi.fn(),
      state: {
        addHostSteps: {
          HOSTS: {
            data: {
              installedHosts: [],
              isSshRegistration: false,
              targetHosts: ["host1"],
            },
          },
        },
      },
      stepWizardUtilities: {
        currentStep: { name: "HOST_STATUS" },
        handleBackImperitive: vi.fn(),
        handleNextImperitive: vi.fn(),
      },
    };
    const WizardContext = createContext(contextValue);

    render(
      <StrictMode><ContextWrapper.Provider value={{ Context: WizardContext }}>
        <WizardContext.Provider value={contextValue}>
          <Step3 wizardName="addHost" />
        </WizardContext.Provider>
      </ContextWrapper.Provider></StrictMode>,
    );
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(mocks.isHostsRegistered).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });
    expect(mocks.isHostsRegistered).toHaveBeenCalledTimes(1);

    await act(async () => {
      completeFirstPoll({ items: [] });
      await Promise.resolve();
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });
    expect(mocks.isHostsRegistered).toHaveBeenCalledTimes(2);
  });

  it("resumes a persisted bootstrap request instead of launching another one", async () => {
    mocks.getBootstrapStatus.mockResolvedValue({
      hostsStatus: [{ hostName: "host1", status: "RUNNING", log: "Installing" }],
      status: "RUNNING",
    });
    const contextValue = {
      dispatch: vi.fn(),
      flushStateToDb: vi.fn(),
      state: {
        addHostSteps: {
          HOSTS: {
            data: {
              installedHosts: [],
              isSshRegistration: true,
              targetHosts: ["host1"],
            },
          },
          HOST_STATUS: {
            data: {
              bootstrapRequestId: "23",
              hostsStatus: [{
                bootLog: "Installing",
                bootStatus: "RUNNING",
                isChecked: false,
                name: "host1",
              }],
            },
          },
        },
      },
      stepWizardUtilities: {
        currentStep: { name: "HOST_STATUS" },
        handleBackImperitive: vi.fn(),
        handleNextImperitive: vi.fn(),
      },
    };
    const WizardContext = createContext(contextValue);

    render(
      <ContextWrapper.Provider value={{ Context: WizardContext }}>
        <WizardContext.Provider value={contextValue}>
          <Step3 wizardName="addHost" />
        </WizardContext.Provider>
      </ContextWrapper.Provider>,
    );
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(mocks.getBootstrapStatus).toHaveBeenCalledWith("23");
    expect(mocks.launchBootstrap).not.toHaveBeenCalled();
  });

  it("blocks new-cluster navigation until the current host preparation is verified", async () => {
    const contextValue = {
      draftId: "draft-a", dispatch: vi.fn(), flushStateToDb: vi.fn().mockResolvedValue(undefined),
      storeStepDataAndFlush: vi.fn().mockResolvedValue(undefined),
      state: { clusterCreationSteps: {
        VERSION: { data: { selectedStack: { stack_name: "BIGTOP" }, selectedVersion: { stack_version: "3.3.0" } } },
        HOSTS: { data: { targetHosts: ["n1"], isSshRegistration: false } },
        HOST_STATUS: { data: { hostCheckCompleted: true, registrationStartedAt: 1,
          hostsStatus: [{ name: "n1", bootStatus: "REGISTERED", isChecked: false, bootLog: "" }] } },
      } },
      stepWizardUtilities: { currentStep: { name: "HOST_STATUS" }, handleBackImperitive: vi.fn(), handleNextImperitive: vi.fn() },
    };
    const WizardContext = createContext(contextValue);
    render(<ContextWrapper.Provider value={{ Context: WizardContext }}><WizardContext.Provider value={contextValue}>
      <Step3 />
    </WizardContext.Provider></ContextWrapper.Provider>);
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    let footer = mocks.footer.mock.calls.at(-1)![0];
    expect(footer.isNextEnabled).toBe(false);
    await act(async () => footer.onNext());
    expect(contextValue.stepWizardUtilities.handleNextImperitive).not.toHaveBeenCalled();
    const preparation = mocks.preparation.mock.calls.at(-1)![0];
    expect(preparation.query).toEqual({ stackName: "BIGTOP", stackVersion: "3.3.0", hosts: ["n1"] });
    const saved = { draft: null, job: null };
    await act(async () => preparation.onSave(saved));
    expect(contextValue.storeStepDataAndFlush).toHaveBeenCalledWith("HOST_STATUS",
      expect.objectContaining({ javaDefaultPreparation: saved }));
    fireEvent.click(screen.getByRole("button", { name: "Verify default JDK" }));
    footer = mocks.footer.mock.calls.at(-1)![0];
    expect(footer.isNextEnabled).toBe(true);
    await act(async () => footer.onNext());
    expect(contextValue.flushStateToDb).toHaveBeenCalledWith("next");
    expect(contextValue.stepWizardUtilities.handleNextImperitive).toHaveBeenCalledTimes(1);
  });
  it("blocks Add Host navigation until inherited-default preparation is verified", async () => {
    const contextValue = {
      dispatch: vi.fn(), flushStateToDb: vi.fn().mockResolvedValue(undefined),
      storeStepDataAndFlush: vi.fn().mockResolvedValue(undefined),
      state: { addHostSteps: {
        NAME: { data: { clusterName: "existing-a" } },
        HOSTS: { data: { targetHosts: ["n2"], isSshRegistration: false } },
        HOST_STATUS: { data: { hostCheckCompleted: true, registrationStartedAt: 1,
          hostsStatus: [{ name: "n2", bootStatus: "REGISTERED", isChecked: false, bootLog: "" }] } },
      } },
      stepWizardUtilities: { currentStep: { name: "HOST_STATUS" }, handleBackImperitive: vi.fn(), handleNextImperitive: vi.fn() },
    };
    const WizardContext = createContext(contextValue);
    render(<ContextWrapper.Provider value={{ Context: WizardContext }}><WizardContext.Provider value={contextValue}>
      <Step3 wizardName="addHost" />
    </WizardContext.Provider></ContextWrapper.Provider>);
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    let footer = mocks.footer.mock.calls.at(-1)![0];
    expect(footer.isNextEnabled).toBe(false);
    await act(async () => footer.onNext());
    expect(contextValue.stepWizardUtilities.handleNextImperitive).not.toHaveBeenCalled();
    expect(mocks.preparation.mock.calls.at(-1)![0]).toMatchObject({ clusterName: "existing-a", hosts: ["n2"] });
    fireEvent.click(screen.getByRole("button", { name: "Verify inherited JDK" }));
    footer = mocks.footer.mock.calls.at(-1)![0];
    expect(footer.isNextEnabled).toBe(true);
    await act(async () => footer.onNext());
    expect(contextValue.stepWizardUtilities.handleNextImperitive).toHaveBeenCalledTimes(1);
  });
});
