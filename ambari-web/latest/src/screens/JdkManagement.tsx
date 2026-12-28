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

import { useCallback, useContext, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { AppContext } from "../store/context";
import { ambariApi } from "../api/config/axiosConfig";
import { apiPathSegment } from "../api/apiPath";
import { hasHeartbeat, readInstalledJdks } from "../api/jdkInventory";
import useAuthorizationPolicy from "../hooks/useAuthorizationPolicy";
import { useJdkActions } from "./useJdkActions";

type Host = {
  host_name: string;
  host_state: string;
  last_agent_env?: unknown;
};

export default function JdkManagement() {
  const { clusterName } = useContext(AppContext);
  const { isAuthorized } = useAuthorizationPolicy();
  const canInstall = isAuthorized("HOST.ADD_DELETE_COMPONENTS");
  return clusterName ? <Inventory key={clusterName + ":" + canInstall} cluster={clusterName} canInstall={canInstall} /> : null;
}

function Inventory({ cluster, canInstall }: { cluster: string; canInstall: boolean }) {
  const { t } = useTranslation("translation", { keyPrefix: "jdkManagement" });
  const [hosts, setHosts] = useState<Host[]>();
  const [failed, setFailed] = useState(false);
  const [revision, refresh] = useState(0);
  const reload = useCallback(() => refresh(n => n + 1), []);
  const actions = useJdkActions(cluster, reload);
  useEffect(() => {
    let active = true;
    setFailed(false);
    setHosts(undefined);
    ambariApi.request({
      method: "GET", url: "/clusters/" + apiPathSegment(cluster) + "/hosts",
      params: { fields: "Hosts/host_name,Hosts/host_state,Hosts/last_agent_env" },
    }).then(({ data }) => {
      if (active) setHosts(data.items.map((item: { Hosts: Host }) => item.Hosts));
    }).catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [cluster, revision]);

  const counts = new Map<number, number>();
  const rows = (hosts ?? []).map(host => {
    const online = hasHeartbeat(host.host_state);
    const jdks = online ? readInstalledJdks(host.last_agent_env) : undefined;
    for (const major of new Set(jdks?.map(jdk => jdk.major))) {
      counts.set(major, (counts.get(major) ?? 0) + 1);
    }
    return { name: host.host_name, online, jdks };
  });

  return <section className="card p-3">
    <div className="d-flex justify-content-between align-items-center">
      <h3>{t("title")}</h3>
      <button className="btn btn-outline-secondary" disabled={actions.busy || (!hosts && !failed)}
        onClick={() => { actions.select([]); reload(); }}>{t("refresh")}</button>
    </div>
    {failed ? <p role="alert">{t("loadError")}</p> : !hosts ? <p role="status">{t("loading")}</p> :
      !rows.length ? <p>{t("empty")}</p> : <>
        <p>{t("distribution")} {Array.from(counts).sort(([a], [b]) => a - b)
          .map(([major, count]) => "JDK " + major + " × " + count).join(" · ") || "—"}</p>
        {canInstall && <>
          <p>{t("hint")}</p>
          <fieldset disabled={actions.busy} className="d-flex flex-wrap gap-2 mb-3">
            <button className="btn btn-outline-primary" disabled={!actions.targets.length}
              onClick={() => actions.run("providers")}>{t("tools")}</button>
            {!!actions.providers.length && <>
              <select className="form-select w-auto" aria-label={t("provider")} value={actions.provider}
                onChange={e => actions.chooseProvider(e.target.value)}>
                {actions.providers.map(name => <option key={name}>{name}</option>)}
              </select>
              <button className="btn btn-outline-primary" onClick={() => actions.run("discover")}>{t("discover")}</button>
            </>}
            {!!actions.versions.length && <>
              <select className="form-select w-auto" aria-label="JDK" value={actions.major}
                onChange={e => actions.chooseVersion(e.target.value)}>
                <option value="">{t("choose")}</option>
                {actions.versions.map(v => <option key={v} value={v}>JDK {v}</option>)}
              </select>
              <button className="btn btn-primary" disabled={!actions.major}
                onClick={() => actions.run(actions.major)}>{t("preview")}</button>
            </>}
            {actions.major && !!actions.failed.length &&
              <button className="btn btn-outline-secondary" onClick={() => actions.run(actions.major, actions.failed)}>
                {t("retry")}
              </button>}
          </fieldset>
          {actions.error && <p role="alert">{actions.error}</p>}
          {actions.job && actions.error && <button type="button" onClick={actions.retryStatus}
            className="btn btn-outline-primary">{t("retryStatus")}</button>}
          {actions.job && !actions.error && <p role="status">{t("running", { id: actions.job.id })}</p>}
        </>}
        <div className="table-responsive">
          <table className="table">
            <thead><tr><th>{t("host")}</th><th>{t("inventory")}</th>{canInstall && <th>{t("result")}</th>}</tr></thead>
            <tbody>{rows.map(({ name, online, jdks }) => {
              const result = actions.results.get(name);
              return <tr key={name}>
                <th scope="row">{canInstall ? <label>
                  <input type="checkbox" disabled={actions.busy || !online} checked={actions.targets.includes(name)}
                    onChange={e => actions.select(e.target.checked ? [...actions.targets, name] :
                      actions.targets.filter(host => host !== name))} /> {name}
                </label> : name}</th>
                <td>{!online ? t("offline") : !jdks ? t("unknown") : !jdks.length ? t("none") :
                  jdks.map(jdk => <div key={jdk.home}>
                    {["JDK " + jdk.major, jdk.version, jdk.vendor].filter(Boolean).join(" · ")} <code>{jdk.home}</code>
                  </div>)}</td>
                {canInstall && <td className="text-break">
                  {actions.job && actions.progress.get(name)}
                  {result && t(result.state)}
                  {result?.state === "failed" && result.diagnostic && <div>{result.diagnostic}</div>}
                  {result?.state === "providers" && " " + result.providers?.join(", ")}
                  {result?.state === "supported" && " " + result.versions?.join(", ")}
                  {result?.state === "available" && result.details?.map((line, index) => <div key={index}>{line}</div>)}
                  {(result?.state === "installed" || result?.state === "present") && <>
                    <code className="ms-2">{result.home}</code>
                    {!jdks?.some(j => j.home === result.home && j.major === Number(result.major)) && <div>{t("waiting")}</div>}
                  </>}
                </td>}
              </tr>;
            })}</tbody>
          </table>
        </div>
        {canInstall && [...actions.groups].map(([plan, names]) =>
          <button key={plan} className="btn btn-success mb-2" disabled={actions.busy ||
            names.some(name => !rows.some(host => host.name === name && host.online))}
            onClick={() => actions.run(actions.major, names, plan)}>
            {t("install", { count: names.length })} · {names.join(", ")}
          </button>)}
      </>}
  </section>;
}
