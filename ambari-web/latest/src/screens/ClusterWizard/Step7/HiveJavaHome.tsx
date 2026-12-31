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
import { ambariApi } from "../../../api/config/axiosConfig";
import { hasHeartbeat, readInstalledJdks } from "../../../api/jdkInventory";
import { validHome } from "../../ServiceConfigs/jdkSelection";

type Overrides = Record<string, unknown>;
type Inventory = { Hosts: { host_name: string; host_state: string; last_agent_env?: unknown } };

const object = (value: unknown): value is Overrides =>
  Boolean(value) && typeof value === "object" && !Array.isArray(value);

export function hiveJavaSelection(value: unknown) {
  try {
    const all: unknown = typeof value === "string" ? JSON.parse(value || "{}") : value;
    if (!object(all)) return;
    const hive = all.HIVE;
    if (hive === undefined) return { all, home: "", valid: true };
    if (!object(hive) || typeof hive.home !== "string") return;
    return { all, home: hive.home, valid: validHome(hive.home) && hive.version === 8 };
  } catch {
    return;
  }
}

export function setHiveHome(all: Overrides, home: string) {
  const result = { ...all };
  if (!home) delete result.HIVE;
  else result.HIVE = { ...(object(all.HIVE) ? all.HIVE : {}), home, version: 8 };
  return JSON.stringify(result);
}

export function commonJava8(rows: Inventory[], hosts: string[]) {
  if (!hosts.length || !Array.isArray(rows)) return [];
  const inventories = hosts.map((name) => {
    const matches = rows.filter((row) => row?.Hosts?.host_name === name);
    if (matches.length !== 1 || !hasHeartbeat(matches[0].Hosts.host_state)) return [];
    return (readInstalledJdks(matches[0].Hosts.last_agent_env) ?? [])
      .filter((jdk) => jdk.major === 8 && !jdk.unsafePath && validHome(jdk.home))
      .map((jdk) => jdk.home);
  });
  return inventories[0].filter((home) => inventories.every((paths) => paths.includes(home)));
}

type Props = {
  hosts: string[];
  raw: string;
  onChange: (value: string) => void;
};

export default function HiveJavaHome({ hosts, raw, onChange }: Props) {
  const { t } = useTranslation();
  const [rows, setRows] = useState<Inventory[]>([]);
  const selection = hiveJavaSelection(raw);
  const hostKey = JSON.stringify(hosts);
  useEffect(() => {
    let active = true;
    setRows([]);
    ambariApi.request({
      method: "GET", url: "/hosts",
      params: { fields: "Hosts/host_name,Hosts/host_state,Hosts/last_agent_env" },
    }).then(({ data }) => {
      if (active && Array.isArray(data?.items)) setRows(data.items);
    }).catch(() => {
      // An older Agent may not report JDK inventory. Manual paths remain editable.
    });
    return () => { active = false; };
  }, [hostKey]);
  const paths = commonJava8(rows, hosts);
  return (
    <div className="mb-3">
      <label className="form-label" htmlFor="hive-java-home">{t("hiveJava.title")}</label>
      {selection ? (
        <>
          <input
            id="hive-java-home" className="form-control"
            aria-describedby="hive-java-help" aria-invalid={!selection.valid}
            list="hive-java-paths" value={selection.home}
            onChange={(event) => onChange(setHiveHome(selection.all, event.target.value))}
          />
          <datalist id="hive-java-paths">
            {paths.map((home) => <option value={home} key={home} />)}
          </datalist>
          <div className="form-text" id="hive-java-help">{t("hiveJava.help")}</div>
          {!selection.valid && <div role="alert">{t("hiveJava.invalid")}</div>}
          {selection.valid && selection.home && !paths.includes(selection.home) &&
            <div role="status">{t("hiveJava.unconfirmed")}</div>}
        </>
      ) : (
        <>
          <textarea id="hive-java-home" className="form-control" value={raw}
            onChange={(event) => onChange(event.target.value)} />
          <div role="alert">{t("hiveJava.malformed")}</div>
        </>
      )}
    </div>
  );
}
