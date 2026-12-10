/**
 * Licensed to the Apache Software Foundation (ASF) under one or more
 * contributor license agreements. See the NOTICE file distributed with
 * this work for additional information regarding copyright ownership.
 * The ASF licenses this file to You under the Apache License, Version 2.0
 * (the "License"); you may not use this file except in compliance with
 * the License. You may obtain a copy of the License at
 * http://www.apache.org/licenses/LICENSE-2.0
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */
import { useEffect, useRef, useState } from "react";
import { Alert, Button, Table } from "react-bootstrap";
import { useTranslation } from "react-i18next";
import JavaRuntimeSettings from "./JavaRuntimeSettings";
import type { JavaRuntimeDraft } from "./javaRuntimeSelection";
import type { JavaRuntimeQuery } from "../../api/javaRuntimeApi";
import { createSecureUuid } from "../../Utils/uuid";
import { JavaRuntimePreparationApi, type JavaPreparationPlan, type JavaPreparationReceipt,
  type JavaPreparationStatus } from "../../api/javaRuntimePreparationApi";

export type JavaDefaultPreparationState = {
  draft: JavaRuntimeDraft | null;
  job: { plan: JavaPreparationPlan; receipt: JavaPreparationReceipt | null; cancelRequested?: boolean } | null;
};
type Props = {
  query: Omit<JavaRuntimeQuery, "serviceName">;
  scopeKey: string;
  initial: JavaDefaultPreparationState;
  canEdit: boolean;
  defaultSelectionLocked?: boolean;
  onSave: (value: JavaDefaultPreparationState) => Promise<unknown>;
  onReady: (ready: boolean) => void;
  onSettled?: (settled: boolean) => void;
};
const settled = new Set(["COMPLETED", "FAILED", "TIMEDOUT", "ABORTED", "SKIPPED_FAILED"]);

export default function JavaDefaultPreparation(props: Props) {
  const { t } = useTranslation();
  const [value, setValue] = useState(props.initial);
  const [blocked, setBlocked] = useState(true);
  const [saving, setSaving] = useState(false);
  const [status, setStatus] = useState<JavaPreparationStatus | null>(null);
  const [error, setError] = useState(false);
  const [retry, setRetry] = useState(0);
  const busy = useRef(false);
  const mounted = useRef(true);
  const callbacks = useRef(props);
  callbacks.current = props;
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const plan = value.job?.plan;
  const receipt = value.job?.receipt;
  const canObserve = !!plan && (plan.clusterName ?? null) === (props.query.clusterName || null)
    && Boolean(plan.newHosts) === Boolean(props.query.newHosts);
  const scopeMatches = !!plan && (plan.clusterName ?? null) === (props.query.clusterName || null)
    && Boolean(plan.newHosts) === Boolean(props.query.newHosts)
    && (!props.query.newHosts || plan.policyTag === value.draft?.baseConfigTag)
    && plan.runtimeId === value.draft?.policy.cluster_default.runtime_id
    && plan.catalogRevision === value.draft?.catalogRevision
    && JSON.stringify([...plan.hosts].sort()) === JSON.stringify([...props.query.hosts].sort());
  const terminal = !!status && !!plan && status.hosts.length === plan.hosts.length
    && status.hosts.every(host => settled.has(host.task_status) && host.preparation_finished);
  useEffect(() => {
    callbacks.current.onSettled?.(terminal);
    return () => callbacks.current.onSettled?.(false);
  }, [terminal]);
  // An incomplete publication has no safe retry until its request identity is recovered.
  const locked = saving || (!!value.job && (!terminal || !canObserve));
  const ready = scopeMatches && !blocked && !saving && !error && status?.ready === true;
  useEffect(() => { callbacks.current.onReady(ready); return () => callbacks.current.onReady(false); }, [ready]);

  useEffect(() => {
    setStatus(null); setError(false);
    if (!plan || !receipt || !canObserve) return;
    const controller = new AbortController();
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const poll = async () => {
      try {
        const current = await JavaRuntimePreparationApi.status(plan, receipt, controller.signal);
        if (!active) return;
        setStatus(current);
        if (!current.ready && (current.hosts.length !== plan.hosts.length
            || !current.hosts.every(host => settled.has(host.task_status) && host.preparation_finished))) timer = setTimeout(poll, 2000);
      } catch {
        if (active) setError(true);
      }
    };
    void poll();
    return () => { active = false; controller.abort(); clearTimeout(timer); };
  }, [JSON.stringify(plan), JSON.stringify(receipt), canObserve, retry]);

  const save = async (next: JavaDefaultPreparationState) => {
    await callbacks.current.onSave(next);
    if (mounted.current) setValue(next);
  };
  const choose = async (draft: JavaRuntimeDraft | null) => {
    if (busy.current || locked || props.query.newHosts || props.defaultSelectionLocked) return;
    busy.current = true; setSaving(true); setError(false);
    try { await save({ draft, job: null }); }
    catch { if (mounted.current) setError(true); }
    finally { busy.current = false; if (mounted.current) setSaving(false); }
  };
  const prepare = async () => {
    if (busy.current || locked || blocked || !value.draft || !props.canEdit) return;
    busy.current = true; setSaving(true); setError(false); setStatus(null);
    try {
      const next: JavaDefaultPreparationState = { draft: value.draft, job: {
        plan: { operationId: createSecureUuid(), clusterName: props.query.clusterName || null,
          runtimeId: value.draft.policy.cluster_default.runtime_id,
          policyTag: props.query.newHosts ? value.draft.baseConfigTag : createSecureUuid(),
          catalogRevision: value.draft.catalogRevision, hosts: [...props.query.hosts].sort(),
          ...(props.query.newHosts ? { newHosts: true } : {}) }, receipt: null,
      } };
      // Persist the intent before publication, then persist the durable request identity.
      await save(next);
      if (!mounted.current) return;
      const accepted = await JavaRuntimePreparationApi.create(next.job!.plan);
      await save({ ...next, job: { ...next.job!, receipt: accepted } });
    } catch { if (mounted.current) setError(true); }
    finally { busy.current = false; if (mounted.current) setSaving(false); }
  };

  const recover = async () => {
    if (busy.current || saving || !value.job || receipt || !canObserve || !props.canEdit) return;
    busy.current = true; setSaving(true); setError(false);
    const outstanding = value.job;
    try {
      let found = await JavaRuntimePreparationApi.recover(outstanding.plan);
      if (!mounted.current) return;
      // Only an exact OPERATION_NOT_FOUND permits replay with the original identity.
      if (!found) found = await JavaRuntimePreparationApi.create(outstanding.plan);
      await save({ ...value, job: { ...outstanding, receipt: found } });
    } catch { if (mounted.current) setError(true); }
    finally { busy.current = false; if (mounted.current) setSaving(false); }
  };

  const cancel = async () => {
    if (busy.current || saving || !value.job || !receipt || !canObserve || !props.canEdit || terminal) return;
    busy.current = true; setSaving(true); setError(false);
    try {
      await save({ ...value, job: { ...value.job, cancelRequested: true } });
      if (!mounted.current) return;
      await JavaRuntimePreparationApi.cancel(value.job.plan, receipt);
    } catch { if (mounted.current) setError(true); }
    finally {
      busy.current = false;
      if (mounted.current) { setSaving(false); setRetry(count => count + 1); }
    }
  };

  return <section aria-label={t("javaRuntime.preparation.heading")}>
    <h3 className="h5">{t("javaRuntime.preparation.heading")}</h3>
    <p>{t("javaRuntime.preparation.description")}</p>
    <JavaRuntimeSettings query={props.query} services={[]} scopeKey={props.scopeKey} draft={value.draft}
      canEditDefault={props.canEdit && !locked && !props.query.newHosts && !props.defaultSelectionLocked} canEditServices={false}
      allowReset={props.canEdit && !locked && !props.query.newHosts && !props.defaultSelectionLocked}
      onChange={next => void choose(next)} onBlocked={setBlocked} />
    <Button onClick={() => void prepare()} disabled={!props.canEdit || blocked || !value.draft || locked || ready}>
      {t("javaRuntime.preparation.prepare")}
    </Button>
    {receipt && canObserve && !terminal && <Button className="ms-2" variant="outline-danger"
      disabled={!props.canEdit || saving} onClick={() => void cancel()}>
      {t(value.job?.cancelRequested ? "javaRuntime.preparation.retryCancel" : "javaRuntime.preparation.cancel")}
    </Button>}
    {value.job?.cancelRequested && !terminal && <Alert variant="info" className="mt-2">{t("javaRuntime.preparation.cancelling")}</Alert>}
    {value.job && !receipt && <Alert variant="warning" className="mt-2">{t("javaRuntime.preparation.unresolved")}
      <Button className="ms-2" size="sm" disabled={saving || !canObserve || !props.canEdit} onClick={() => void recover()}>
        {t("javaRuntime.preparation.recover")}
      </Button>
    </Alert>}
    {value.job && !scopeMatches && <Alert variant="warning">{t("javaRuntime.preparation.scopeChanged")}</Alert>}
    {error && <Alert variant="danger" className="mt-2">{t("javaRuntime.preparation.error")}
      {receipt && canObserve && <Button size="sm" className="ms-2" onClick={() => setRetry(count => count + 1)}>{t("javaRuntime.retry")}</Button>}
    </Alert>}
    {status && <Table className="mt-3"><thead><tr><th>{t("javaRuntime.preparation.host")}</th><th>{t("javaRuntime.preparation.status")}</th></tr></thead>
      <tbody>{(plan?.hosts || props.query.hosts).map(hostname => {
        const host = status.hosts.find(item => item.hostname === hostname);
        return <tr key={hostname}><td>{hostname}</td><td>{host ? t(`javaRuntime.preparation.states.${host.task_status}`) : t("javaRuntime.preparation.waiting")}
          {host && settled.has(host.task_status) && !host.preparation_finished && <span className="ms-2">{t("javaRuntime.preparation.waitingForFinish")}</span>}
          {host?.error_code && <span className="ms-2" title={host.error_code}>
            {t(`javaRuntime.preparationErrors.${host.error_code}`, { defaultValue: host.error_code })}</span>}
          {host?.result && <span className="ms-2">{host.result.resolved_home}</span>}</td></tr>;
      })}</tbody></Table>}
    {ready && <Alert variant="success" className="mt-2">{t("javaRuntime.preparation.ready")}</Alert>}
  </section>;
}
