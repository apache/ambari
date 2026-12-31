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
import { buildConfigsJSON } from "../screens/CommonConfigs/ConfigUtils";
import type { ConfigPropertiesType } from "../screens/CommonConfigs/types";
import { addInstallerHiveProxySettings } from "./installerHiveProxy";

const hosts = ["worker1", "worker2", "worker3"];
const masters = hosts.slice(0, 2).map((host_name) => ({
  host_name, masterServices: [{ component: "HIVE_SERVER" }],
}));
const hostKey = "hadoop.proxyuser.analytics.hosts";
const groupKey = "hadoop.proxyuser.analytics.groups";
const suggestion = { [hostKey]: "worker1,worker2", [groupKey]: "analysts" };

function wizard(): ConfigPropertiesType {
  const hiveUser = {
    propertyName: "hive_user", propertyDisplayname: "Hive User", type: "hive-env",
    propertyAttributes: {}, propertyValue: "analytics", previousValue: "analytics",
    value: "analytics", isEditable: true, final: "false",
  };
  return {
    HDFS: { "Custom core-site": { errors: 0, properties: {} } },
    HIVE: { "hive-env": { errors: 0, properties: { hive_user: hiveUser } } },
  };
}

describe("Hive proxy users in new clusters", () => {
  it("includes the assigned hosts and groups in the payload sent to Ambari", () => {
    const configs = wizard();
    addInstallerHiveProxySettings(configs, {
      ...suggestion,
      "hadoop.proxyuser.unrelated.hosts": "worker3",
      "hadoop.proxyuser.unrelated.groups": "*",
    }, hosts, new Set(), masters);
    expect(buildConfigsJSON(configs)["core-site"].properties).toEqual(suggestion);
  });

  it("preserves an operator's restriction across recommendations", () => {
    const configs = wizard();
    addInstallerHiveProxySettings(configs, suggestion, hosts, new Set(), masters);
    configs.HDFS["Custom core-site"].properties[hostKey].value = "worker1";
    addInstallerHiveProxySettings(configs, { ...suggestion, [groupKey]: "*" }, hosts, new Set(), masters);
    expect(buildConfigsJSON(configs)["core-site"].properties)
      .toEqual({ ...suggestion, [hostKey]: "worker1" });
  });

  it("drops the old automatic grant when a master moves in a restored draft", () => {
    const configs = wizard();
    addInstallerHiveProxySettings(configs, suggestion, hosts, new Set(), masters);
    const draft = structuredClone(configs);
    const moved = [{ ...masters[0], host_name: "worker3" }];
    const next = { ...suggestion, [hostKey]: "worker3" };
    addInstallerHiveProxySettings(draft, next, hosts, new Set(), moved);
    expect(buildConfigsJSON(draft)["core-site"].properties).toEqual(next);
    draft.HIVE["hive-env"].properties.hive_user.value = "new_account";
    addInstallerHiveProxySettings(draft, next, hosts, new Set(), moved);
    expect(buildConfigsJSON(draft)["core-site"]).toBeUndefined();
  });

  it("keeps explicitly edited groups when the placement changes", () => {
    const configs = wizard();
    addInstallerHiveProxySettings(configs, suggestion, hosts, new Set(), masters);
    configs.HDFS["Custom core-site"].properties[groupKey].value = "restricted";
    addInstallerHiveProxySettings(configs, { ...suggestion, [hostKey]: "worker1" }, hosts, new Set(), masters.slice(0, 1));
    expect(buildConfigsJSON(configs)["core-site"].properties)
      .toEqual({ ...suggestion, [groupKey]: "restricted" });
  });

  it.each(["*", "worker3", "worker1,outside", "", null])("rejects incomplete or foreign placements: %s", (value) => {
    const configs = wizard();
    addInstallerHiveProxySettings(configs, { ...suggestion, [hostKey]: value }, hosts, new Set(), masters);
    expect(buildConfigsJSON(configs)["core-site"]).toBeUndefined();
  });

  it("does not restore a deleted rule or install half of a pair", () => {
    const configs = wizard();
    addInstallerHiveProxySettings(configs, suggestion, hosts, new Set([hostKey + "_core-site"]), masters);
    addInstallerHiveProxySettings(configs, { [hostKey]: "worker1" }, hosts, new Set(), masters);
    expect(buildConfigsJSON(configs)["core-site"]).toBeUndefined();
  });

  it("limits a shared account to the assigned HiveServer2 and WebHCat hosts", () => {
    const configs = wizard();
    const hive = configs.HIVE["hive-env"].properties;
    hive.webhcat_user = { ...hive.hive_user, propertyName: "webhcat_user" };
    const placement = [
      masters[0],
      { host_name: "worker2", masterServices: [{ component: "WEBHCAT_SERVER" }] },
      { host_name: "worker3", masterServices: [{ component: "HIVE_METASTORE" }] },
    ];
    addInstallerHiveProxySettings(configs, { ...suggestion, [hostKey]: "worker3" }, hosts, new Set(), placement);
    expect(buildConfigsJSON(configs)["core-site"]).toBeUndefined();
    addInstallerHiveProxySettings(configs, suggestion, hosts, new Set(), placement);
    expect(buildConfigsJSON(configs)["core-site"].properties).toEqual(suggestion);
  });

  it("never expands a user-specific policy into a wildcard group rule", () => {
    const configs = wizard();
    const userKey = "hadoop.proxyuser.analytics.users";
    addInstallerHiveProxySettings(configs, {
      ...suggestion, [userKey]: "reader", [groupKey]: "*",
    }, hosts, new Set(), masters);
    expect(buildConfigsJSON(configs)["core-site"]).toBeUndefined();
    const custom = configs.HDFS["Custom core-site"].properties;
    custom[userKey] = {
      ...configs.HIVE["hive-env"].properties.hive_user,
      type: "core-site", propertyName: userKey, value: "reader",
    };
    addInstallerHiveProxySettings(configs, suggestion, hosts, new Set(), masters);
    expect(Object.keys(custom)).toEqual([userKey]);
  });
});
