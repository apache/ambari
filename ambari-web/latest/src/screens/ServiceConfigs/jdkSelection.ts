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

import type { ConfigPropertiesType } from "../CommonConfigs/types";

type Field = ConfigPropertiesType[string][string]["properties"][string];
export type Scope = {
  home: Field;
  major?: Field;
  role: string;
  serviceDefault: boolean;
};

// Some stacks use the daemon name without underscores in their property names.
export const roleKey = (name: string) => name.replaceAll("_", "").toUpperCase();
const homePattern = /^([a-zA-Z0-9_]+)_jdk_home$/;
export const validHome = (home: string) => /^\/[-\w+./]+$/.test(home) &&
  home.slice(1).split("/").every(part => part && part !== "." && part !== "..");

export function getJdkScopes(configs: ConfigPropertiesType, service: string, incomplete?: string[]): Scope[] {
  const fields = Object.values(configs[service] ?? {}).flatMap(s => Object.values(s.properties));
  const scopes: Scope[] = [];
  for (const home of fields) {
    if (home.propertyAttributes?.type !== "jdk-selector") continue;
    const prefix = home.propertyName.match(homePattern)?.[1];
    if (!prefix) { incomplete?.push(home.propertyName); continue; }
    const major = fields.find(p => p.fileName === home.fileName && p.propertyName === prefix + "_jdk_major");
    if (!major) { incomplete?.push(home.propertyName); continue; }
    scopes.push({ home, major, role: roleKey(prefix), serviceDefault: prefix.toUpperCase() === service });
  }
  return scopes;
}

export function override(field: Field, group: string) {
  return field.overrideValues?.find(item => item.groupName === group);
}

export function readSelection(scope: Scope, group: string) {
  const home = override(scope.home, group)?.value;
  const major = scope.major && override(scope.major, group)?.value;
  const inherited = group !== "Default" && home == null && major == null;
  return {
    inherited,
    partial: (home == null) !== (major == null),
    home: home ?? scope.home.value ?? "inherit",
    major: major ?? scope.major?.value ?? "inherit",
  };
}

export function validJdkPairs(scopes: Scope[], group: string) {
  return scopes.every(scope => {
    const { home, major, partial } = readSelection(scope, group);
    return scope.major && !partial && (
      (home === "inherit" && major === "inherit") ||
      (typeof home === "string" && validHome(home) && /^[1-9][0-9]{0,2}$/.test(major))
    );
  });
}
