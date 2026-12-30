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

import { useEffect, useState, type Dispatch, type SetStateAction } from "react";
import { useTranslation } from "react-i18next";
import { cloneDeep } from "lodash";
import { ambariApi } from "../../api/config/axiosConfig";
import { apiPathSegment } from "../../api/apiPath";
import { hasHeartbeat, readInstalledJdks, type InstalledJdk } from "../../api/jdkInventory";
import type { ConfigPropertiesType } from "../CommonConfigs/types";
import { getJdkScopes, override, readSelection, roleKey, validHome, type Scope } from "./jdkSelection";

type Host = {
  Hosts: { host_name: string; host_state: string; last_agent_env?: unknown };
  host_components?: { HostRoles: { service_name: string; component_name: string } }[];
};
type Props = {
  cluster: string;
  service: string;
  editable: boolean;
  scopes: Scope[];
  group: string;
  groups: { ConfigGroup: { group_name: string; hosts: { host_name: string }[] } }[];
  onUnavailable?: (blocked: boolean) => void;
  update: Dispatch<SetStateAction<ConfigPropertiesType>>;
};

const id = (jdk: InstalledJdk) => JSON.stringify([jdk.home, jdk.major]);

export default function JdkSelector({ cluster, service, editable, scopes, update, group, groups, onUnavailable }: Props) {
  const { t } = useTranslation();
  const [items, setItems] = useState<Host[]>();
  const [failed, setFailed] = useState(false);
  const [revision, refresh] = useState(0);
  useEffect(() => {
    let active = true;
    setFailed(false);
    setItems(undefined);
    ambariApi.request({
      method: "GET", url: "/clusters/" + apiPathSegment(cluster) + "/hosts",
      params: { fields: "Hosts/host_name,Hosts/host_state,Hosts/last_agent_env,host_components/HostRoles/service_name,host_components/HostRoles/component_name" },
    }).then(response => {
      if (!Array.isArray(response.data.items)) throw new Error("Missing host list");
      if (active) setItems(response.data.items);
    }).catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [cluster, revision]);

  function select(scope: Scope, value: string, choice?: InstalledJdk) {
    update(current => {
      const next = cloneDeep(current);
      const pair = getJdkScopes(next, service).find(s =>
        s.home.fileName === scope.home.fileName && s.home.propertyName === scope.home.propertyName);
      if (!pair?.major) return current;
      for (const field of [pair.home, pair.major]) {
        const setting = choice ? String(field === pair.home ? choice.home : choice.major) : "inherit";
        // Older config versions may not have these properties yet.
        if (field.value == null) field.isVisible = true;
        if (group === "Default") {
          field.value = setting;
        } else {
          const item = override(field, group);
          if (value === "group") {
            if (item?.previousValue == null) {
              field.overrideValues = field.overrideValues?.filter(v => v.groupName !== group);
            } else {
              item.value = null;
            }
          } else if (item) {
            item.value = setting;
          } else {
            (field.overrideValues ??= []).push({ groupName: group, value: setting, final: "false", savedFinal: "false" });
          }
        }
      }
      return next;
    });
  }

  const membership = new Map<string, string>();
  for (const { ConfigGroup } of groups) {
    if (ConfigGroup.group_name === "Default") continue;
    for (const host of ConfigGroup.hosts ?? []) membership.set(host.host_name, ConfigGroup.group_name);
  }
  const roles = new Map<string, Set<string>>();
  const targets = (items ?? []).flatMap(({ Hosts, host_components }) => {
    const name = Hosts.host_name;
    const hostGroup = membership.get(name) ?? "Default";
    const jdks = hasHeartbeat(Hosts.host_state) ? readInstalledJdks(Hosts.last_agent_env) : undefined;
    return (host_components ?? []).filter(c => c.HostRoles.service_name === service).map(({ HostRoles }) => {
      const role = roleKey(HostRoles.component_name);
      if (!roles.has(role)) roles.set(role, new Set());
      roles.get(role)!.add(HostRoles.component_name);
      return { name, hostGroup, jdks, role };
    });
  });

  // Recheck the resulting daemon selection, including inheritance through both scopes.
  const changed = (scope: Scope) => [scope.home, scope.major].some(field => {
    if (!field) return false;
    const value = group === "Default" ? field : override(field, group);
    return (value?.value ?? null) !== (value?.previousValue ?? null);
  });
  const blocked = new Set<string>();
  for (const host of targets) {
    if (group !== "Default" && host.hostGroup !== group) continue;
    for (const scope of scopes) {
      if (!scope.serviceDefault && host.role !== scope.role) continue;
      const siblings = scopes.filter(s => !s.serviceDefault && s.home.fileName === scope.home.fileName);
      if (scope.serviceDefault && siblings.length) continue;
      const serviceScope = scopes.find(s => s.serviceDefault && s.home.fileName === scope.home.fileName);
      const direct = readSelection(scope, host.hostGroup);
      const effective = direct.home === "inherit" && serviceScope ? serviceScope : scope;
      const affects = (s: Scope) => changed(s) && (host.hostGroup === group || readSelection(s, host.hostGroup).inherited);
      if (!affects(scope) && !affects(effective)) continue;
      const pair = readSelection(effective, host.hostGroup);
      if (pair.home !== "inherit" && !host.jdks?.some(jdk => !jdk.unsafePath &&
          jdk.home === pair.home && jdk.major === Number(pair.major))) blocked.add(host.name);
    }
  }
  const unavailable = !!blocked.size || (!items && scopes.some(changed));
  useEffect(() => { onUnavailable?.(unavailable); }, [onUnavailable, unavailable]);

  return <fieldset className="border rounded p-3 my-3">
    <legend className="fs-6">{t("serviceJdk.title")}</legend>
    <p>{t("serviceJdk.help")}</p>
    <p>{t("serviceJdk.precedence")}</p>
    {!!blocked.size && <p role="alert">{t("serviceJdk.unavailable")} {[...blocked].join(", ")}</p>}
    {failed && <p role="alert">{t("serviceJdk.error")}</p>}
    {scopes.map(scope => {
      const { home, major, serviceDefault, role } = scope;
      const siblings = scopes.filter(s => s.home.fileName === home.fileName && !s.serviceDefault);
      const ambiguous = !serviceDefault &&
        ((roles.get(role)?.size ?? 0) > 1 || siblings.filter(s => s.role === role).length > 1);
      const hosts = targets.filter(host => {
        if (group === "Default") {
          // Group members without an override still consume the default group value.
          if (host.hostGroup !== group && !readSelection(scope, host.hostGroup).inherited) return false;
        } else if (host.hostGroup !== group) return false;
        if (!serviceDefault) return host.role === role;
        if (!siblings.length) return true;
        const component = siblings.find(s => s.role === host.role);
        return component && readSelection(component, host.hostGroup).home === "inherit";
      });
      const choices = new Map<string, InstalledJdk>();
      const selected = readSelection(scope, group);
      const current = selected.home === "inherit" ? null : { home: selected.home, major: Number(selected.major) };
      for (const host of hosts) {
        for (const jdk of host.jdks ?? []) {
          if (validHome(jdk.home)) choices.set(id(jdk), jdk);
        }
      }
      if (current) choices.set(id(current), current);
      const missing = (choice: InstalledJdk) => [...new Set(hosts.filter(h =>
        !h.jdks?.some(jdk => !jdk.unsafePath && jdk.home === choice.home && jdk.major === choice.major)).map(h => h.name))];
      const locked = [home, major].some(p => !p?.isEditable || (group !== "Default" &&
        (p.final === "true" || String(p.propertyAttributes?.overridable) === "false")));
      const value = selected.inherited ? "group" : current ? id(current) : "";
      const unverified = current ? missing(current) : [...new Set(hosts.filter(h => !h.jdks).map(h => h.name))];
      return <div className="mb-2" key={home.fileName + "/" + home.propertyName}>
        <label>{home.propertyDisplayname || home.propertyName}
          <select className="form-select" disabled={!editable || locked || ambiguous}
            value={value} onChange={e => select(scope, e.target.value, choices.get(e.target.value))}>
            {group !== "Default" && <option value="group">{t("serviceJdk.groupDefault")}</option>}
            <option value="">{t(serviceDefault ? "serviceJdk.default" : "serviceJdk.inherit")}</option>
            {[...choices].map(([key, c]) =>
              <option key={key} value={key} disabled={!hosts.length || !!missing(c).length}>
                Java {c.major} · {c.home}
              </option>)}
          </select>
        </label>
        {ambiguous && <span role="alert">{t("serviceJdk.ambiguous")}</span>}
        {items && unverified.length > 0 && <span role="status">
          {t("serviceJdk.unknown")} {unverified.join(", ")}
        </span>}
        {hosts.length > 1 && hosts.every(h => h.jdks?.length) &&
          ![...choices.values()].some(c => !missing(c).length) &&
          <span role="status">{t("serviceJdk.paths")}</span>}
      </div>;
    })}
    <button type="button" className="btn btn-outline-secondary" onClick={() => refresh(n => n + 1)}>
      {t("serviceJdk.refresh")}
    </button>
  </fieldset>;
}
