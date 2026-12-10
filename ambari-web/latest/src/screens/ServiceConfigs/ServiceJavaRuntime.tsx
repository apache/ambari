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
import { Alert, Button, Spinner } from "react-bootstrap";
import { useTranslation } from "react-i18next";
import WorkflowStateApi, { type ScopedWorkflowState } from "../../api/workflowStateApi";
import { HostsApi } from "../../api/hostsApi";
import ConfigsApi from "../../api/configsApi";
import JavaRuntimeSettings from "../ClusterWizard/JavaRuntimeSettings";
import ExistingClusterJavaPreparation from "../ClusterWizard/ExistingClusterJavaPreparation";
import type { JavaDefaultPreparationState } from "../ClusterWizard/JavaDefaultPreparation";
import { withJavaRuntimePolicy } from "../ClusterWizard/javaRuntimePayload";

type Props = { clusterName: string; clusterId: number; serviceName: string;
  canEdit: boolean; canEditDefault: boolean; current: boolean; onSaved?: () => void };
const WORKFLOW = "SERVICE_JAVA_CONFIG";

export default function ServiceJavaRuntime(props: Props) {
  const { t } = useTranslation();
  const [loaded, setLoaded] = useState<{ hosts: string[]; value: JavaDefaultPreparationState } | null>(null);
  const [blocked, setBlocked] = useState(true);
  const [prepared, setPrepared] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const [saved, setSaved] = useState(false);
  const [retry, setRetry] = useState(0);
  const scope = { type: "clusters" as const, id: String(props.clusterId) };
  const checkpoint = useRef<ScopedWorkflowState | null>(null);
  const writing = useRef(false);
  const active = useRef(true);
  const editable = props.canEdit && props.current && !busy
    && (checkpoint.current?.workflow === "IDLE" || (checkpoint.current?.workflow === WORKFLOW
      && checkpoint.current.values.serviceJavaRuntimeOwner === props.serviceName));
  useEffect(() => {
    active.current = true;
    setLoaded(null); setError(false); setPrepared(false);
    Promise.all([WorkflowStateApi.get(scope), HostsApi.getAllHosts(props.clusterName)]).then(([state, response]) => {
      if (!active.current) return;
      const hosts = response.items.map((item: any) => item.Hosts.host_name);
      if (!hosts.length || hosts.some((host: unknown) => typeof host !== "string")
          || new Set(hosts).size !== hosts.length) throw new Error("Invalid host scope");
      checkpoint.current = state;
      const value = state.values.serviceJavaRuntimeEdits?.[props.serviceName] || { draft: null, job: null };
      setLoaded({ hosts: hosts.sort(), value });
    }).catch(() => { if (active.current) setError(true); });
    return () => { active.current = false; };
    // The parent keys this component by the immutable cluster/service context.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [retry]);
  const persist = async (value: JavaDefaultPreparationState, release = false) => {
    if (!props.canEdit || !props.current || !checkpoint.current
        || !["IDLE", WORKFLOW].includes(checkpoint.current.workflow) || writing.current
        || (checkpoint.current.workflow === WORKFLOW && checkpoint.current.values.serviceJavaRuntimeOwner !== props.serviceName)) throw new Error("Read-only or busy scope");
    writing.current = true;
    try {
      const state = checkpoint.current;
      const next = await WorkflowStateApi.put(scope, {
        expected_revision: state.revision, workflow: release ? "IDLE" : WORKFLOW, phase: "CONFIGURE",
        values: { ...state.values, serviceJavaRuntimeOwner: props.serviceName, serviceJavaRuntimeEdits: {
          ...state.values.serviceJavaRuntimeEdits, [props.serviceName]: value,
        } },
      });
      checkpoint.current = next;
      if (active.current) setLoaded(previous => previous && { ...previous, value });
    } finally { writing.current = false; }
  };
  const save = async () => {
    if (!loaded?.value.draft || blocked || !prepared || !editable || writing.current) return;
    setBusy(true); setError(false); setSaved(false);
    try {
      const payload = await withJavaRuntimePolicy([], loaded.value.draft, props.clusterName, false, loaded.value.job);
      for (const entry of payload) await ConfigsApi.saveConfigs(props.clusterName, entry);
      // Clear only after the policy PUT has succeeded or its exact saved state was recovered.
      await persist({ draft: null, job: null }, true);
      if (active.current) { setSaved(true); setRetry(value => value + 1); props.onSaved?.(); }
    } catch { if (active.current) setError(true); }
    finally { if (active.current) setBusy(false); }
  };
  if (!Number.isSafeInteger(props.clusterId) || props.clusterId <= 0) return null;
  return <section className="m-3" aria-label={t("javaRuntime.heading")}>
    {error && <Alert variant="danger">{t("javaRuntime.preparation.error")}
      <Button className="ms-2" disabled={busy} onClick={() => setRetry(value => value + 1)}>{t("javaRuntime.retry")}</Button>
    </Alert>}
    {saved && <Alert variant="success">{t("javaRuntime.existing.saved")}</Alert>}
    {!props.current && <Alert variant="info">{t("javaRuntime.existing.currentOnly")}</Alert>}
    {checkpoint.current?.workflow === WORKFLOW && checkpoint.current.values.serviceJavaRuntimeOwner !== props.serviceName
      && <Alert variant="warning">{t("javaRuntime.existing.otherService")}: {checkpoint.current.values.serviceJavaRuntimeOwner}</Alert>}
    {!loaded && !error && <Spinner size="sm" />}
    {loaded && <>
      <JavaRuntimeSettings query={{ clusterName: props.clusterName, hosts: loaded.hosts }} services={[props.serviceName]}
        scopeKey={`${props.clusterId}:${props.serviceName}:${retry}`} draft={loaded.value.draft}
        canEditDefault={editable && props.canEditDefault && !loaded.value.job}
        canEditServices={editable && (!loaded.value.job || prepared)} allowReset={false}
        onBlocked={setBlocked} onChange={value => {
          setSaved(false); setBusy(true); setError(false);
          void persist({ draft: value, job: loaded.value.job }).catch(() => setError(true)).finally(() => setBusy(false));
        }} />
      <ExistingClusterJavaPreparation clusterName={props.clusterName} hosts={loaded.hosts}
        scopeKey={`${props.clusterId}:${props.serviceName}`} draft={loaded.value.draft} saved={loaded.value}
        canPrepare={editable && props.canEditDefault} onReady={setPrepared} onSave={persist} />
      <Button disabled={!editable || blocked || !prepared || !loaded.value.draft} onClick={() => void save()}>
        {t("javaRuntime.existing.save")}
      </Button>
      <Button className="ms-2" variant="outline-secondary"
        disabled={!editable || (!loaded.value.draft && !loaded.value.job) || (!!loaded.value.job && !prepared)}
        onClick={() => {
          setBusy(true); setError(false);
          void persist({ draft: null, job: null }, true).then(() => setRetry(value => value + 1))
            .catch(() => setError(true)).finally(() => setBusy(false));
        }}>{t("javaRuntime.existing.discard")}</Button>
      <p className="text-muted mt-2">{t("javaRuntime.existing.restart")}</p>
    </>}
  </section>;
}
