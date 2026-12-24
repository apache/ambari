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

import { useContext, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { AppContext } from "../store/context";
import { ambariApi } from "../api/config/axiosConfig";
import { apiPathSegment } from "../api/apiPath";
import { hasHeartbeat, readInstalledJdks } from "../api/jdkInventory";

type Host = {
  host_name: string;
  host_state: string;
  last_agent_env?: unknown;
};

export default function JdkManagement() {
  const { clusterName } = useContext(AppContext);
  return clusterName ? <Inventory key={clusterName} cluster={clusterName} /> : null;
}

function Inventory({ cluster }: { cluster: string }) {
  const { t } = useTranslation("translation", { keyPrefix: "jdkManagement" });
  const [hosts, setHosts] = useState<Host[]>();
  const [failed, setFailed] = useState(false);
  const [revision, refresh] = useState(0);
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
      <button className="btn btn-outline-secondary" disabled={!hosts && !failed}
        onClick={() => refresh(n => n + 1)}>{t("refresh")}</button>
    </div>
    {failed ? <p role="alert">{t("loadError")}</p> : !hosts ? <p role="status">{t("loading")}</p> :
      !rows.length ? <p>{t("empty")}</p> : <>
        <p>{t("distribution")} {Array.from(counts).sort(([a], [b]) => a - b)
          .map(([major, count]) => "JDK " + major + " × " + count).join(" · ") || "—"}</p>
        <div className="table-responsive">
          <table className="table">
            <thead><tr><th>{t("host")}</th><th>{t("inventory")}</th></tr></thead>
            <tbody>{rows.map(({ name, online, jdks }) => <tr key={name}>
              <th scope="row">{name}</th>
              <td>{!online ? t("offline") : !jdks ? t("unknown") : !jdks.length ? t("none") :
                jdks.map(jdk => <div key={jdk.home}>
                  {["JDK " + jdk.major, jdk.version, jdk.vendor].filter(Boolean).join(" · ")} <code>{jdk.home}</code>
                </div>)}</td>
            </tr>)}</tbody>
          </table>
        </div>
      </>}
  </section>;
}
