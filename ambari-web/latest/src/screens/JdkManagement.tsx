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

type Host = {
  host_name: string;
  host_state: string;
  last_agent_env?: { installedJdks?: Record<string, number> };
};
type Result = {
  schema?: number;
  major?: string;
  selection?: string;
  state: "available" | "installed" | "present" | "failed";
  plan?: string;
  packages?: string[][];
  home?: string;
  rpm?: string;
  error?: string;
};
type Task = { host_name: string; status: string; structured_out?: { jdk_yum?: Result } };
type Job = { id: number; hosts: string[]; major: string; plan?: string };

export function outcomes(job: Job, tasks: Task[]) {
  const results = new Map<string, Result>();
  for (const host of job.hosts) {
    const matches = tasks.filter(task => task.host_name === host);
    const task = matches[0];
    const result = task?.structured_out?.jdk_yum;
    const valid = result?.schema === 1 && result.major === job.major && result.selection === (job.plan ?? "query")
      && (result.state === "available"
        ? !job.plan && Array.isArray(result.packages) && result.packages.length > 0
          && result.packages.every(row => Array.isArray(row) && row.length === 7 && row.every(v => typeof v === "string"))
          && /^[a-f0-9]{64}$/.test(result.plan ?? "")
        : (result.state === "present" || (job.plan && result.state === "installed")) && result.home && result.rpm);
    results.set(host, matches.length === 1 && task.status === "COMPLETED" && valid && result
      ? result : { state: "failed", error: result?.error });
  }
  return results;
}

export default function JdkManagement() {
  const { clusterName } = useContext(AppContext);
  return clusterName ? <Installer key={clusterName} cluster={clusterName} /> : null;
}

function Installer({ cluster }: { cluster: string }) {
  const { t } = useTranslation("translation", { keyPrefix: "jdkManagement" });
  const base = "/clusters/" + apiPathSegment(cluster);
  const [hosts, setHosts] = useState<Host[]>([]);
  const [major, setMajor] = useState("11");
  const [selected, setSelected] = useState<string[]>([]);
  const [results, setResults] = useState(new Map<string, Result>());
  const [job, setJob] = useState<Job>();
  const [progress, setProgress] = useState(new Map<string, string>());
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [revision, refresh] = useState(0);
  const busy = pending || !!job;
  useEffect(() => {
    let active = true;
    ambariApi.request({ method: "GET", url: base + "/hosts",
      params: { fields: "Hosts/host_name,Hosts/host_state,Hosts/last_agent_env" }
    }).then(({ data }) => {
      if (active) setHosts(data.items.map((item: { Hosts: Host }) => item.Hosts));
    }).catch(() => { if (active) setError(t("loadError")); });
    return () => { active = false; };
  }, [base, revision, t]);

  useEffect(() => {
    if (!job) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function poll(current: Job) {
      try {
        const { data } = await ambariApi.request({ method: "GET", url: base + "/requests/" + current.id,
          params: { fields: "Requests/id,Requests/request_status,tasks/Tasks/host_name,tasks/Tasks/status,tasks/Tasks/structured_out/jdk_yum" } });
        if (!active) return;
        if (data.Requests.id !== current.id) throw new Error();
        if (!["COMPLETED", "FAILED", "ABORTED", "TIMEDOUT", "SKIPPED_FAILED"].includes(data.Requests.request_status)) {
          setProgress(new Map(data.tasks.map(({ Tasks }: { Tasks: Task }) => [Tasks.host_name, Tasks.status])));
          timer = setTimeout(() => poll(current), 3000);
          return;
        }
        const done = outcomes(current, data.tasks.map((item: { Tasks: Task }) => item.Tasks));
        setResults(previous => new Map([...previous, ...done]));
        if (current.plan) refresh(n => n + 1);
        setJob(undefined);
      } catch {
        if (active) {
          setError(t("checkTask", { id: current.id }));
          setJob(undefined);
        }
      }
    }
    poll(job);
    return () => { active = false; clearTimeout(timer); };
  }, [base, job, t]);

  async function run(names: string[], plan?: string) {
    if (busy || !names.length) return;
    if (plan) {
      const packages = results.get(names[0])?.packages?.map(row => row.join(" ")).join("\n");
      if (!window.confirm([t("confirm"), names.join(", "), packages].join("\n\n"))) return;
    }
    setError("");
    setPending(true);
    setProgress(new Map());
    setResults(previous => new Map([...previous].filter(([name]) => !names.includes(name))));
    const action = plan ? "jdk_yum_install" : "jdk_yum_query";
    try {
      const { data } = await ambariApi.request({ method: "POST", url: base + "/requests",
        data: { RequestInfo: { action, context: action + " OpenJDK " + major,
          parameters: { jdk_major: major, ...(plan ? { jdk_plan: plan } : {}) } },
          "Requests/resource_filters": [{ hosts: names.join(",") }] } });
      if (!Number.isSafeInteger(data?.Requests?.id) || data.Requests.id <= 0) throw new Error();
      setJob({ id: data.Requests.id, hosts: names, major, plan });
    } catch {
      setError(t("requestError"));
    } finally {
      setPending(false);
    }
  }

  const online = (host: Host) => host.host_state !== "HEARTBEAT_LOST";
  const targets = hosts.filter(h => online(h) && selected.includes(h.host_name)).map(h => h.host_name);
  const failed = targets.filter(name => results.get(name)?.state === "failed");
  const groups = new Map<string, string[]>();
  for (const name of targets) {
    const result = results.get(name);
    if (result?.state === "available" && result.plan) {
      groups.set(result.plan, [...(groups.get(result.plan) ?? []), name]);
    }
  }

  return <section className="card p-3">
    <h3>{t("title")}</h3>
    <p>{t("hint")}</p>
    {error && <div role="alert" className="alert alert-danger">{error}</div>}
    <div className="d-flex gap-2 flex-wrap mb-3">
      <select aria-label="OpenJDK" className="form-select w-auto" value={major} disabled={busy}
        onChange={e => { setMajor(e.target.value); setResults(new Map()); }}>
        {["8", "11", "17"].map(value => <option key={value} value={value}>OpenJDK {value}</option>)}
      </select>
      <button className="btn btn-primary" disabled={busy || !targets.length} onClick={() => run(targets)}>{t("query")}</button>
      <button className="btn btn-outline-secondary" disabled={busy} onClick={() => {
        setError(""); refresh(n => n + 1);
      }}>{t("refresh")}</button>
      {!!failed.length && <button className="btn btn-outline-secondary" disabled={busy}
        onClick={() => run(failed)}>{t("retry")}</button>}
      {job && <span role="status">{t("running", { id: job.id })}</span>}
    </div>
    <div className="table-responsive">
      <table className="table">
        <thead><tr><th>{t("host")}</th><th>{t("inventory")}</th><th>{t("result")}</th></tr></thead>
        <tbody>{hosts.map(host => {
          const name = host.host_name;
          const r = results.get(name);
          const inventory = host.last_agent_env?.installedJdks;
          return <tr key={name}>
            <td><label><input type="checkbox" disabled={busy || !online(host)}
              checked={targets.includes(name)} onChange={event => {
                setSelected(event.target.checked ? [...targets, name] : targets.filter(n => n !== name));
                setResults(new Map());
              }} /> {name}</label></td>
            <td>{!online(host) ? t("offline") : !inventory ? "—" : Object.entries(inventory).map(([path, version]) =>
              <div key={path}>{version} · {path}</div>)}</td>
            <td>{job?.hosts.includes(name) && progress.get(name)}{r && online(host) && <>
              {t(r.state)} {r.error} {r.rpm} {r.home} {r.home && inventory?.[r.home] !== Number(major) && t("waiting")}
              {r.packages?.map(row => <div key={row.join(" ")}>{row.slice(0, 6).join(" ")}</div>)}
            </>}</td>
          </tr>;
        })}</tbody>
      </table>
    </div>
    {[...groups].map(([plan, names]) => <button className="btn btn-primary mb-2" key={plan} disabled={busy}
      onClick={() => run(names, plan)}>{t("install", { count: names.length })} · {names.join(", ")}</button>)}
  </section>;
}
