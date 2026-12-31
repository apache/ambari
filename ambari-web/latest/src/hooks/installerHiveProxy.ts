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

import type { ConfigPropertiesType } from "../screens/CommonConfigs/types";

export type InstallerMaster = {
  host_name: string;
  masterServices: { component: string }[];
};

export const isCustomProxySetting = (category: string, name: string) =>
  category === "Custom core-site" && /^hadoop\.proxyuser\..+\.(hosts|groups|users)$/.test(name);

// These account-specific keys have no stack XML property. The installer posts
// the configuration model, not the separate list of suggested changes.
export function addInstallerHiveProxySettings(
  configs: ConfigPropertiesType,
  recommended: Record<string, unknown> | undefined,
  hosts: string[] | undefined,
  deleted: ReadonlySet<string>,
  masters: InstallerMaster[] = [],
) {
  const custom = configs.HDFS?.["Custom core-site"];
  if (!custom || !hosts?.length) return;

  const accounts = new Map<string, Set<string>>();
  const existing = new Set<string>();
  for (const service of Object.values(configs)) {
    for (const section of Object.values(service)) {
      for (const property of Object.values(section.properties)) {
        if (property.type === "core-site") existing.add(property.propertyName);
        if (
          property.type === "hive-env" &&
          ["hive_user", "webhcat_user"].includes(property.propertyName) &&
          typeof property.value === "string" && /^[a-zA-Z_][a-zA-Z0-9_.-]*$/.test(property.value)
        ) {
          const allowed = accounts.get(property.value) ?? new Set<string>();
          const roles = property.propertyName === "hive_user"
            ? ["HIVE_SERVER", "HIVE_SERVER_INTERACTIVE"]
            : ["WEBHCAT_SERVER"];
          for (const row of masters ?? []) {
            if (hosts.includes(row.host_name) &&
                row.masterServices?.some((service) => roles.includes(service.component))) {
              allowed.add(row.host_name);
            }
          }
          accounts.set(property.value, allowed);
        }
      }
    }
  }

  // Going back to change the service account or its placement must not
  // leave an installer-created grant on the previous host. A user edit to
  // either field makes the entire pair an explicit policy.
  for (const [name, property] of Object.entries(custom.properties)) {
    const account = /^hadoop\.proxyuser\.(.+)\.hosts$/.exec(name)?.[1];
    if (!account || typeof property.installerHiveProxyDefault !== "string") continue;
    const prefix = `hadoop.proxyuser.${account}.`;
    const groupKey = prefix + "groups";
    const group = custom.properties[groupKey];
    if (
      typeof group?.installerHiveProxyDefault !== "string" ||
      existing.has(prefix + "users") ||
      [property, group].some((p) => p.value !== p.installerHiveProxyDefault || p.final === "true")
    ) continue;
    const allowed = accounts.get(account);
    if (allowed && property.value.split(",").every((host: string) => allowed.has(host))) continue;
    for (const key of [name, groupKey]) {
      delete custom.properties[key];
      existing.delete(key);
    }
  }

  if (!configs.HIVE || !recommended) return;
  for (const [account, allowed] of accounts) {
    const prefix = `hadoop.proxyuser.${account}.`;
    const names = ["hosts", "groups", "users"].map((suffix) => prefix + suffix);
    if (names.some((name) => existing.has(name) || deleted.has(name + "_core-site"))) continue;
    const [hostKey, groupKey, userKey] = names;
    if (Object.prototype.hasOwnProperty.call(recommended, userKey)) continue;
    const placement = recommended[hostKey];
    const groups = recommended[groupKey];
    if (
      typeof placement !== "string" ||
      !placement.split(",").every((host) => host !== "*" && allowed.has(host)) ||
      typeof groups !== "string" || !groups.trim()
    ) continue;

    for (const [name, value] of [[hostKey, placement], [groupKey, groups]]) {
      custom.properties[name] = {
        propertyName: name,
        propertyDisplayname: name,
        type: "core-site",
        fileName: "core-site.xml",
        serviceName: "HDFS",
        propertyAttributes: { type: "string" },
        propertyType: ["TEXT"],
        final: "false",
        previousValue: "",
        installerHiveProxyDefault: value,
        propertyValue: value,
        recommendedValue: value,
        value,
        isEditable: true,
        isVisible: true,
      };
    }
  }
}
