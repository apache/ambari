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

import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { ambariApi } from "../../api/config/axiosConfig";
import { apiPathSegment } from "../../api/apiPath";
import ConfigsApi from "../../api/configsApi";

type Choice = { home: string; version: number };
type Host = {
  Hosts: { host_name: string; host_state: string; last_agent_env?: { installedJdks?: Record<string, number> } };
  host_components?: { HostRoles: { service_name: string; component_name: string } }[];
};
type Props = { cluster: string; service: string; editable: boolean };

export function parseOverrides(raw: string): Record<string, Choice> {
  const map = JSON.parse(raw || "{}");
  if (!map || typeof map !== "object" || Array.isArray(map)) throw Error();
  const entries = Object.entries(map);
  if (new Set(Object.keys(map).map(k => k.toUpperCase())).size !== entries.length) throw Error();
  for (const [, value] of entries) {
    const item = value as Choice;
    if (!item || typeof item.home !== "string" || !item.home.startsWith("/") ||
        !/^[1-9][0-9]*$/.test(String(item.version))) throw Error();
  }
  return map;
}

function existingKey(map: Record<string, Choice>, name: string) {
  return Object.keys(map).find(k => k.toUpperCase() === name) ?? name;
}

async function config(cluster: string) {
  const tag = (await ConfigsApi.loadConfigTags(cluster)).Clusters.desired_configs["cluster-env"].tag;
  if (!tag) throw Error();
  const { items } = await ConfigsApi.getConfigsByTags(cluster, "(type=cluster-env&tag=" + encodeURIComponent(tag) + ")");
  if (items.length !== 1 || items[0].tag !== tag || items[0].type !== "cluster-env") throw Error();
  const { properties, properties_attributes } = items[0];
  return { tag, properties, properties_attributes, map: parseOverrides(properties.java_home_overrides) };
}

async function load(cluster: string, service: string) {
  const [env, response] = await Promise.all([
    config(cluster),
    ambariApi.request({
      method: "GET",
      url: "/clusters/" + apiPathSegment(cluster) + "/hosts",
      params: { fields: "Hosts/host_name,Hosts/host_state,Hosts/last_agent_env,host_components/HostRoles/service_name,host_components/HostRoles/component_name" },
    }),
  ]);
  const targets = (response.data.items as Host[]).flatMap(({ Hosts, host_components }) =>
    (host_components ?? []).filter(c => c.HostRoles.service_name === service)
      .map(c => ({ name: Hosts.host_name, role: c.HostRoles.component_name,
        jdks: Hosts.host_state === "HEARTBEAT_LOST" ? undefined : Hosts.last_agent_env?.installedJdks })));
  return { env, targets };
}

export default function ServiceJavaRuntime({ cluster, service, editable }: Props) {
  const { t } = useTranslation();
  const [data, setData] = useState<Awaited<ReturnType<typeof load>>>();
  const [scope, setScope] = useState(service);
  const [draft, setDraft] = useState<Choice | null>();
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [revision, reload] = useState(0);
  useEffect(() => {
    let active = true;
    setData(undefined);
    setDraft(undefined);
    load(cluster, service).then(result => {
      if (active) setData(result);
    }).catch(() => { if (active) setNotice("error"); });
    return () => { active = false; };
  }, [cluster, service, revision]);

  if (!data && !notice) return null;
  const { env, targets = [] } = data ?? {};
  const map = env?.map ?? {};
  const key = existingKey(map, scope);
  const selected = draft === undefined ? map[key] : draft;
  const inherited = scope === service ? undefined : map[existingKey(map, service)];
  const effective = selected ?? inherited;
  const roles = [...new Set(targets.map(h => h.role))].filter(role => role !== service);
  const hosts = targets.filter(h => scope === service
    ? h.role === service || !map[existingKey(map, h.role)] : h.role === scope);
  const choices = new Map<string, Choice>();
  for (const host of hosts) {
    for (const [home, version] of Object.entries(host.jdks ?? {})) {
      if (Number.isInteger(version) && version > 0 && /^\/[\w+./-]+$/.test(home)) {
        choices.set(JSON.stringify([home, version]), { home, version });
      }
    }
  }
  const id = (choice: Choice) => JSON.stringify([choice.home, Number(choice.version)]);
  if (selected) choices.set(id(selected), selected);
  const missing = hosts.filter(h => effective && h.jdks?.[effective.home] !== Number(effective.version));
  async function save() {
    if (!env || draft === undefined || busy || !editable) return;
    setBusy(true);
    try {
      const latest = await config(cluster);
      if (latest.tag !== env.tag) return setNotice("conflict");
      const next = { ...latest.map };
      if (draft) next[key] = draft;
      else delete next[key];
      await ConfigsApi.updateServiceConfigurations(cluster, { desired_config: [{
        type: "cluster-env", tag: "version" + Date.now(),
        properties: { ...latest.properties, java_home_overrides: JSON.stringify(next) },
        properties_attributes: latest.properties_attributes,
        service_config_version_note: "Update Java selection for " + scope,
      }] });
      setNotice("saved");
      reload(n => n + 1);
    } catch { setNotice("error"); }
    finally { setBusy(false); }
  }

  return <fieldset className="border rounded p-3 my-3" disabled={busy}>
    <legend className="fs-6">{t("serviceJdk.title")}</legend>
    {notice && <p role="status">{t("serviceJdk." + notice)}</p>}
    {env && <>
      <p>{t("serviceJdk.help")}</p>
      <label>{t("serviceJdk.scope")}
        <select className="form-select" value={scope} onChange={e => {
          setScope(e.target.value);
          setDraft(undefined);
        }}>
          {[service, ...roles].map(name => <option key={name}>{name}</option>)}
        </select>
      </label>
      <label className="mx-2">JDK
        <select className="form-select" disabled={!editable} value={selected ? id(selected) : ""}
          onChange={e => setDraft(choices.get(e.target.value) ?? null)}>
          <option value="">{t("serviceJdk.inherit")} ({inherited?.home ?? t("serviceJdk.default")})</option>
          {[...choices].map(([value, choice]) =>
            <option key={value} value={value}>Java {choice.version} · {choice.home}</option>)}
        </select>
      </label>
      <button type="button" className="btn btn-primary"
        disabled={!editable || draft === undefined || (!!draft && (!hosts.length || !!missing.length))}
        onClick={save}>{t("serviceJdk.save")}</button>
      <ul className="mt-2">
        {targets.filter(h => scope === service || h.role === scope).map(h => {
          const choice = hosts.includes(h) ? effective : map[existingKey(map, h.role)];
          return <li key={h.name + "/" + h.role}>{h.name} · {h.role} · {
            choice ? choice.home + " · " + t(h.jdks?.[choice.home] === Number(choice.version)
              ? "serviceJdk.present" : "serviceJdk.unknown") : t("serviceJdk.default")
          }</li>;
        })}
      </ul>
    </>}
    <button type="button" className="btn btn-outline-secondary" onClick={() => {
      setNotice("");
      setScope(service);
      reload(n => n + 1);
    }}>{t("serviceJdk.refresh")}</button>
  </fieldset>;
}
