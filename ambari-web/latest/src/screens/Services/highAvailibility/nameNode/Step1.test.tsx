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


import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppContext } from "../../../../store/context";
import { EnableHighAvailibilityContext } from "./store/context";
import Step1 from "./Step1";
import Step8 from "./Step8";

vi.mock("../../../../components/StepWizard/WizardFooter", () => ({
  default: () => null,
}));
vi.mock("../../../../hooks/useKDCSessionState", () => ({
  default: () => ({ getKDCSessionState: vi.fn() }),
}));
vi.mock("../../../../components/ConfirmationModal", () => ({
  default: () => null,
}));

function renderWizard(services: string[], metadata = false) {
  const state = {
    enableHighAvailibilitySteps: {
      GET_STARTED: { data: { nameserviceId: "east", hdfsUser: "hdfs" } },
      SELECT_HOSTS: {
        data: {
          masterComponentHosts: [
            { component: "NAMENODE", hostName: "nn1", isInstalled: true },
            { component: "NAMENODE", hostName: "nn2", isInstalled: false },
          ],
        },
      },
    },
  };
  return render(
    <AppContext.Provider
      value={{
        clusterName: "",
        services: services.map((service_name) => ({ ServiceInfo: { service_name } })),
      } as never}
    >
      <EnableHighAvailibilityContext.Provider
        value={{
          state,
          stepWizardUtilities: { currentStep: { name: "GET_STARTED" } },
        } as never}
      >
        {metadata ? <Step8 /> : <Step1 />}
      </EnableHighAvailibilityContext.Provider>
    </AppContext.Provider>,
  );
}

describe("NameNode HA manual steps", () => {
  afterEach(cleanup);

  it("warns about existing Hive locations before the operator starts", () => {
    renderWizard(["HDFS", "HIVE"]);
    expect(screen.getByText(/back up the Hive metastore/i)).toBeTruthy();
    expect(screen.getByText(/catalog, database, table, and partition/i)).toBeTruthy();
    expect(screen.getByText(/stop HBase first/i)).toBeTruthy();
  });

  it("does not show Hive instructions to a non-Hive cluster", () => {
    renderWizard(["HDFS", "HAWQ"]);
    expect(screen.queryByText(/Hive metastore/i)).toBeNull();
    expect(screen.getByText(/HAWQ filespace/i)).toBeTruthy();
  });

  it("uses the saved nameservice and distinguishes metadata from a checkpoint", () => {
    renderWizard(["HDFS", "HIVE"], true);
    expect(screen.getByText(/Initialize NameNode HA Metadata/)).toBeTruthy();
    expect(screen.getByText("hdfs://east")).toBeTruthy();
    expect(screen.queryByText(/Create Checkpoint on NameNode/)).toBeNull();
  });
});
