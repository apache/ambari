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
import { JavaRuntimeApi, JavaRuntimeError, parseJavaPolicy } from "../../api/javaRuntimeApi";
import JavaDefaultPreparation, { type JavaDefaultPreparationState } from "./JavaDefaultPreparation";
import type { JavaRuntimeDraft } from "./javaRuntimeSelection";

type Props = {
  clusterName: string;
  hosts: string[];
  scopeKey: string;
  draft: JavaRuntimeDraft | null;
  saved: JavaDefaultPreparationState | null;
  canPrepare: boolean;
  onSave: (value: JavaDefaultPreparationState) => Promise<unknown>;
  onReady: (ready: boolean) => void;
};

/** Add Service must prepare a newly selected cluster default before deployment. */
export default function ExistingClusterJavaPreparation(props: Props) {
  const { t } = useTranslation();
  const [loaded, setLoaded] = useState<{ key: string; required: boolean } | null>(null);
  const [error, setError] = useState(false);
  const [retry, setRetry] = useState(0);
  const [settledKey, setSettledKey] = useState<string | null>(null);
  const [releasingKey, setReleasingKey] = useState<string | null>(null);
  const [released, setReleased] = useState<string | null>(null);
  const callbacks = useRef(props);
  callbacks.current = props;
  const operationKey = JSON.stringify([props.scopeKey, props.clusterName, props.saved?.job?.plan.operationId]);
  const job = released === operationKey ? null : props.saved?.job || null;
  // Service-only edits do not change the default preparation identity.
  const key = JSON.stringify([props.scopeKey, props.clusterName, [...props.hosts].sort(), props.draft?.baseConfigTag,
    props.draft?.catalogRevision, props.draft?.policy.cluster_default.runtime_id, job?.plan.operationId, retry]);
  const activeKey = useRef(key);
  activeKey.current = key;
  const settled = settledKey === key;
  const releasing = releasingKey === key;
  useEffect(() => {
    let active = true;
    setLoaded(null); setError(false); callbacks.current.onReady(false);
    const check = async () => {
      // Current metadata must not hide an operation that may still execute.
      if (job) { setLoaded({ key, required: true }); return; }
      if (!props.draft) {
        if (active) { setLoaded({ key, required: false }); callbacks.current.onReady(true); }
        return;
      }
      const current = await JavaRuntimeApi.clusterEnv(props.clusterName);
      if (!active) return;
      if (current.tag !== props.draft.baseConfigTag) throw new JavaRuntimeError("POLICY_CONFLICT");
      const policy = parseJavaPolicy(current.properties.java_runtime_policy);
      let required = policy?.cluster_default.runtime_id !== props.draft.policy.cluster_default.runtime_id;
      if (!required) {
        const options = await JavaRuntimeApi.options({ clusterName: props.clusterName, hosts: props.hosts });
        if (!active) return;
        if (options.base_config_tag !== props.draft.baseConfigTag || options.catalog_revision !== props.draft.catalogRevision
            || typeof options.default_preparation_ready !== "boolean") throw new JavaRuntimeError("POLICY_CONFLICT");
        required = !options.default_preparation_ready;
      }
      setLoaded({ key, required });
      if (!required) callbacks.current.onReady(true);
    };
    void check().catch(() => { if (active) setError(true); });
    return () => { active = false; callbacks.current.onReady(false); };
    // Selection scope deliberately excludes service choices and preparation progress.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  const release = async () => {
    if (!job?.receipt || !settled || releasing || !props.canPrepare) return;
    const originalKey = key;
    setReleasingKey(key); setError(false);
    try {
      await callbacks.current.onSave({ draft: props.draft, job: null });
      if (activeKey.current !== originalKey) return;
      setReleased(operationKey); setSettledKey(null); setRetry(value => value + 1);
    } catch { if (activeKey.current === originalKey) setError(true); }
    finally { setReleasingKey(value => value === originalKey ? null : value); }
  };
  const preparation = <>
    <JavaDefaultPreparation key={key} query={{ clusterName: props.clusterName, hosts: props.hosts }}
      scopeKey={key} initial={{ draft: props.draft, job }} canEdit={props.canPrepare && !releasing}
      defaultSelectionLocked onSave={props.onSave}
      onReady={ready => props.onReady(ready && !!props.draft && !releasing)}
      onSettled={value => setSettledKey(value ? key : null)} />
    {job && <Button className="mt-2" variant="outline-secondary" disabled={!props.canPrepare || !settled || !job.receipt || releasing}
      onClick={() => void release()}>{t("javaRuntime.preparation.useCurrentSelection")}</Button>}
  </>;
  if (job) return <>{preparation}{error && <Alert variant="danger">{t("javaRuntime.preparation.error")}</Alert>}</>;
  if (error) return <Alert variant="danger">{t("javaRuntime.preparation.error")}
    <Button className="ms-2" size="sm" onClick={() => setRetry(value => value + 1)}>{t("javaRuntime.retry")}</Button>
  </Alert>;
  if (!loaded || loaded.key !== key) return <Spinner size="sm" />;
  if (!loaded.required || !props.draft) return null;
  return preparation;
}
