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
import { JavaRuntimeApi, JavaRuntimeError, parseJavaPolicy } from "../../../api/javaRuntimeApi";
import JavaDefaultPreparation, { type JavaDefaultPreparationState } from "../../ClusterWizard/JavaDefaultPreparation";

type Props = {
  clusterName: string;
  hosts: string[];
  scopeKey: string;
  initial: JavaDefaultPreparationState;
  canEdit: boolean;
  onSave: (value: JavaDefaultPreparationState) => Promise<unknown>;
  onReady: (ready: boolean) => void;
};

/** Existing clusters inherit their saved default; onboarding never changes it. */
export default function AddHostJavaPreparation(props: Props) {
  const { t } = useTranslation();
  const [loaded, setLoaded] = useState<{ legacy: boolean; initial: JavaDefaultPreparationState; key: string } | null>(null);
  const [error, setError] = useState(false);
  const [retry, setRetry] = useState(0);
  const [settled, setSettled] = useState(false);
  const [releasing, setReleasing] = useState(false);
  const releasedOperation = useRef<string | null>(null);
  const callbacks = useRef(props);
  callbacks.current = props;
  const key = JSON.stringify([props.scopeKey, props.clusterName, [...props.hosts].sort(), retry]);
  const activeKey = useRef(key);
  activeKey.current = key;
  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    setLoaded(null); setError(false); setSettled(false); setReleasing(false); callbacks.current.onReady(false);
    const load = async () => {
      if (!props.clusterName || !props.hosts.length) throw new JavaRuntimeError("POLICY_INVALID");
      const initial = callbacks.current.initial;
      if (initial.job && initial.job.plan.operationId !== releasedOperation.current) {
        // Observe/cancel the old operation even if the policy changed or its read fails.
        setLoaded({ legacy: false, key, initial });
        return;
      }
      const config = await JavaRuntimeApi.clusterEnv(props.clusterName);
      const policy = parseJavaPolicy(config.properties.java_runtime_policy);
      if (!active) return;
      if (!policy) {
        setLoaded({ legacy: true, initial: { draft: null, job: null }, key });
        callbacks.current.onReady(true);
        return;
      }
      const options = await JavaRuntimeApi.options({ clusterName: props.clusterName, newHosts: true, hosts: props.hosts }, controller.signal);
      if (!options.policy_enabled || options.base_config_tag !== config.tag
          || options.cluster_default?.runtime_id !== policy.cluster_default.runtime_id) throw new JavaRuntimeError("POLICY_CONFLICT");
      if (!active) return;
      setLoaded({ legacy: false, key, initial: {
        draft: { schema_version: 1, baseConfigTag: config.tag, catalogRevision: options.catalog_revision, policy }, job: null,
      } });
    };
    void load().catch(() => { if (active) setError(true); });
    return () => { active = false; controller.abort(); callbacks.current.onReady(false); };
    // Serialized workflow identity includes the complete new-host scope.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  const refreshDefault = async () => {
    const job = props.initial.job;
    if (!settled || releasing || !props.canEdit || !job?.receipt) return;
    const save = props.onSave;
    setReleasing(true); setError(false); props.onReady(false);
    try {
      // Forget the identity only after every original host acknowledged execution end.
      await save({ draft: null, job: null });
      if (activeKey.current !== key) return;
      releasedOperation.current = job.plan.operationId;
      setRetry(value => value + 1);
    } catch { if (activeKey.current === key) setError(true); }
    finally { if (activeKey.current === key) setReleasing(false); }
  };

  if (error) return <Alert variant="danger">{t("javaRuntime.preparation.error")}
    <Button className="ms-2" size="sm" onClick={() => setRetry(value => value + 1)}>{t("javaRuntime.retry")}</Button>
  </Alert>;
  if (!loaded || loaded.key !== key) return <Spinner size="sm" />;
  if (loaded.legacy) return null;
  return <>
    <JavaDefaultPreparation key={key} query={{ clusterName: props.clusterName, hosts: props.hosts, newHosts: true }}
      scopeKey={key} initial={loaded.initial} canEdit={props.canEdit && !releasing} onSave={props.onSave}
      onReady={ready => props.onReady(!releasing && ready)} onSettled={setSettled} />
    {settled && props.initial.job?.receipt && <Button className="mt-2" variant="outline-secondary"
      disabled={!props.canEdit || releasing} onClick={() => void refreshDefault()}>
      {t("javaRuntime.preparation.reloadDefault")}
    </Button>}
  </>;
}
