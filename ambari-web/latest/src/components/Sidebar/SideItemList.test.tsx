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

import { describe, expect, it } from "vitest";
import { getSideItemList, SideItemLabels } from "./SideItemList";

const havePermissions = (authorization: string) =>
  authorization.split(",").map((value) => value.trim())
    .includes("CLUSTER.TOGGLE_KERBEROS");

const hasKerberosItem = (isNonWizardUser: boolean) => {
  const isAuthorized = (authorization: string) => (
    !isNonWizardUser && havePermissions(authorization)
  );
  const items = getSideItemList(
    havePermissions,
    isAuthorized,
    { enableToggleKerberos: true },
  );
  return Boolean(items
    .find((item) => item.id === SideItemLabels.CLUSTER_ADMIN)
    ?.children.some((item) => item.id === SideItemLabels.KERBEROS));
};

describe("Kerberos sidebar ownership", () => {
  it("translates navigation labels without changing route identifiers or permissions", () => {
    const supports = { enableToggleKerberos: true, serviceAutoStart: true };
    const original = getSideItemList(() => true, () => true, supports);
    const localized = getSideItemList(
      () => true,
      () => true,
      supports,
      (key) => `translated:${key}`,
    );
    expect(localized.map(({ id, path }) => ({ id, path })))
      .toEqual(original.map(({ id, path }) => ({ id, path })));
    expect(localized.find(({ id }) => id === SideItemLabels.DASHBOARD)?.name)
      .toBe("translated:menu.item.dashboard");
    expect(localized.find(({ id }) => id === SideItemLabels.MONITORING)?.name)
      .toBe("translated:menu.monitoring");
    for (const item of localized) {
      expect(item.children.map(({ id, path }) => ({ id, path })))
        .toEqual(original.find(({ id }) => id === item.id)
          ?.children.map(({ id, path }) => ({ id, path })));
    }
  });

  it("shows Kerberos to the wizard owner", () => {
    expect(hasKerberosItem(false)).toBe(true);
  });

  it("hides Kerberos while another user owns a wizard", () => {
    expect(hasKerberosItem(true)).toBe(false);
  });

  it("keeps read-only Stack and Versions visible when mutations are blocked", () => {
    const items = getSideItemList(
      (authorization) => authorization.includes("CLUSTER.VIEW_STACK_DETAILS"),
      () => false,
      { enableToggleKerberos: true },
    );

    expect(items
      .find((item) => item.id === SideItemLabels.CLUSTER_ADMIN)
      ?.children.some((item) => item.id === SideItemLabels.STACK_AND_VERSIONS))
      .toBe(true);
  });
});

describe("Monitoring sidebar permissions", () => {
  const monitoringItem = (...authorizations: string[]) => {
    const haveAnyPermission = (expression: string) => expression
      .split(",")
      .map((value) => value.trim())
      .some((authorization) => authorizations.includes(authorization));
    return getSideItemList(
      haveAnyPermission,
      haveAnyPermission,
      {},
    ).find((item) => item.id === SideItemLabels.MONITORING);
  };

  it("shows only cluster metric pages with cluster metric permission", () => {
    expect(monitoringItem("CLUSTER.VIEW_METRICS")?.children.map(({ id }) => id))
      .toEqual([
        "monitoring_dashboards",
        "monitoring_explore",
        "monitoring_datasources",
      ]);
  });

  it("keeps the Monitoring entry and Targets for host-only access", () => {
    expect(monitoringItem("HOST.VIEW_METRICS")?.children.map(({ id }) => id))
      .toEqual(["monitoring_targets"]);
  });

  it("hides Monitoring without either metrics permission", () => {
    expect(monitoringItem()).toBeUndefined();
  });
});

describe("JDK management access", () => {
  it("requires host management independently of unrelated admin permissions", () => {
    const hasEntry = (permission: string) => {
      const allowed = (keys: string) => keys.split(",").some(key => key.trim() === permission);
      return getSideItemList(allowed, allowed, {})
        .some(item => item.children.some(child => child.path === "/main/admin/jdks"));
    };
    expect(hasEntry("HOST.ADD_DELETE_COMPONENTS")).toBe(true);
    expect(hasEntry("CLUSTER.VIEW_STACK_DETAILS")).toBe(false);
  });
});
