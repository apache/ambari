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
import { ambariApi } from "../api/config/axiosConfig";
import { apiPathSegment } from "../api/apiPath";

type Result = {
  schema: number;
  major: string;
  provider?: string;
  selection: string;
  state: "providers" | "supported" | "available" | "installed" | "present";
  providers?: string[];
  versions?: string[];
  plan?: string;
  details?: string[];
  home?: string;
  error?: string;
};
type FailedResult = Pick<Result, "schema" | "major" | "provider" | "selection" | "error"> & { state: "failed" };
type Task = { host_name: string; status: string; structured_out?: { jdk?: Result | FailedResult } };
type Job = { id: number; hosts: string[]; major: string; provider?: string; plan?: string };
type Outcome = Result | { state: "failed"; diagnostic?: string };

function valid(job: Job, result?: Result | FailedResult): result is Result {
  if (!result || typeof result !== "object" || result.state === "failed" || result.schema !== 2 || "error" in result || result.major !== job.major ||
      result.provider !== job.provider || result.selection !== (job.plan ?? "query")) return false;
  const strings = (values: unknown, pattern: RegExp) => Array.isArray(values) &&
    values.every(v => typeof v === "string" && pattern.test(v));
  if (job.major === "providers") {
    return result.state === "providers" && strings(result.providers, /^[a-z][a-z0-9_-]{0,31}$/);
  }
  if (job.major === "discover") {
    return result.state === "supported" && strings(result.versions, /^[1-9]\d{0,2}$/);
  }
  if (!job.plan && result.state === "available") {
    return typeof result.plan === "string" && /^[a-f0-9]{64}$/.test(result.plan) &&
      !!result.details?.length && strings(result.details, /\S/);
  }
  return (result.state === "present" || (!!job.plan && result.state === "installed")) &&
    typeof result.home === "string" && result.home.startsWith("/");
}

export function outcomes(job: Job, tasks: Task[]) {
  const done = new Map<string, Outcome>();
  for (const host of job.hosts) {
    const matches = tasks.filter(task => task.host_name === host);
    const result = matches[0]?.structured_out?.jdk;
    if (matches.length === 1 && matches[0].status === "FAILED" && result?.schema === 2 &&
        result.state === "failed" && result.major === job.major && result.provider === job.provider &&
        result.selection === (job.plan ?? "query") && typeof result.error === "string" &&
        /^[\x20-\x7e]{1,320}$/.test(result.error) && result.error.trim()) {
      done.set(host, { state: "failed", diagnostic: result.error });
      continue;
    }
    done.set(host, matches.length === 1 && matches[0].status === "COMPLETED" &&
      valid(job, result) ? result : { state: "failed" });
  }
  return done;
}

function common(results: Map<string, Outcome>, key: "providers" | "versions") {
  const lists = Array.from(results.values(), r => r.state === "failed" ? [] : r[key] ?? []);
  return [...new Set(lists[0])].filter(value => lists.every(list => list.includes(value)));
}

export function useJdkActions(cluster: string, refresh: () => void) {
  const { t } = useTranslation("translation", { keyPrefix: "jdkManagement" });
  const base = "/clusters/" + apiPathSegment(cluster) + "/requests";
  const [targets, setTargets] = useState<string[]>([]);
  const [providers, setProviders] = useState<string[]>([]);
  const [provider, setProvider] = useState("");
  const [versions, setVersions] = useState<string[]>([]);
  const [major, setMajor] = useState("");
  const [results, setResults] = useState(new Map<string, Outcome>());
  const [progress, setProgress] = useState(new Map<string, string>());
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const [job, setJob] = useState<Job>();

  function chooseVersion(version: string) {
    setMajor(version);
    setResults(new Map());
    setError("");
  }

  function chooseProvider(name: string) {
    setProvider(name);
    setVersions([]);
    chooseVersion("");
  }

  function select(hosts: string[]) {
    setTargets(hosts);
    setProviders([]);
    chooseProvider("");
  }

  useEffect(() => {
    if (!job) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function poll(current: Job) {
      try {
        const { data } = await ambariApi.request({ method: "GET", url: base + "/" + current.id,
          params: { fields: "Requests/id,Requests/request_status,tasks/Tasks/host_name,tasks/Tasks/status,tasks/Tasks/structured_out/jdk" } });
        if (!active) return;
        if (data.Requests.id !== current.id) throw new Error();
        const status = data.Requests.request_status;
        const tasks: Task[] = (data.tasks ?? []).map(({ Tasks }: { Tasks: Task }) => Tasks);
        if (["PENDING", "QUEUED", "IN_PROGRESS", "HOLDING", "HOLDING_FAILED", "HOLDING_TIMEDOUT"].includes(status)) {
          setProgress(new Map(tasks.map(task => [task.host_name, task.status])));
          timer = setTimeout(() => poll(current), 3000);
          return;
        }
        if (!["COMPLETED", "FAILED", "ABORTED", "TIMEDOUT", "SKIPPED_FAILED"].includes(status)) throw new Error();
        const done = outcomes(current, tasks);
        if (current.major === "providers") {
          const names = common(done, "providers");
          setProviders(names);
          setProvider(names[0] ?? "");
          if (!names.length) setError(t("noTools"));
        } else if (current.major === "discover") {
          const available = common(done, "versions");
          setVersions(available);
          if (!available.length) setError(t("noVersions"));
        }
        setResults(previous => new Map([...previous, ...done]));
        setJob(undefined);
        if (current.plan) refresh();
      } catch {
        if (active) {
          setError(t("checkTask", { id: current.id }));
        }
      }
    }
    poll(job);
    return () => { active = false; clearTimeout(timer); };
  }, [base, job, refresh, t]);

  async function run(version: string, hosts = targets, plan?: string) {
    const tool = version === "providers" ? undefined : provider;
    if (pending || job || !hosts.length || !version || (version !== "providers" && !tool)) return;
    if (plan) {
      const preview = results.get(hosts[0]);
      if (preview?.state !== "available" || preview.plan !== plan || hosts.some(host => {
        const result = results.get(host);
        return result?.state !== "available" || result.plan !== plan ||
          JSON.stringify(result.details) !== JSON.stringify(preview.details);
      })) {
        setError(t("planMismatch"));
        return;
      }
      const message = [t("confirm"), tool + " / JDK " + version, hosts.join(", "), ...preview.details!];
      if (!window.confirm(message.join("\n"))) return;
    }
    if (version === "providers") select(hosts);
    if (version === "discover") chooseProvider(provider);
    setError("");
    setPending(true);
    setProgress(new Map());
    setResults(previous => new Map([...previous].filter(([host]) => !hosts.includes(host))));
    const action = plan ? "jdk_install" : "jdk_query";
    try {
      const { data } = await ambariApi.request({ method: "POST", url: base, data: {
        RequestInfo: { action, context: action + " JDK " + version,
          parameters: { jdk_major: version, ...(tool && { jdk_provider: tool }), ...(plan && { jdk_plan: plan }) } },
        "Requests/resource_filters": [{ hosts: hosts.join(",") }],
      } });
      const id = data.Requests.id;
      if (!Number.isSafeInteger(id) || id <= 0) throw new Error();
      setJob({ id, hosts, major: version, provider: tool, plan });
    } catch {
      setError(t("requestError"));
    } finally {
      setPending(false);
    }
  }

  const groups = new Map<string, string[]>();
  const failed: string[] = [];
  for (const name of targets) {
    const result = results.get(name);
    if (result?.state === "failed") failed.push(name);
    if (result?.state === "available" && result.plan) {
      groups.set(result.plan, [...(groups.get(result.plan) ?? []), name]);
    }
  }
  return { targets, select, providers, provider, chooseProvider, versions, major, chooseVersion,
    retryStatus: () => { setError(""); setJob(current => current && { ...current }); },
    busy: pending || !!job, job, progress, results, groups, failed, error, run };
}
