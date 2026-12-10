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
import { useEffect, useState } from "react";
import { Alert, Button, Form, Spinner } from "react-bootstrap";
import { useTranslation } from "react-i18next";
import { isAxiosError } from "axios";
import { JavaRuntimeApi, JavaRuntimeError, type JavaPolicy, type JavaRuntimeOptions, type JavaRuntimeQuery } from "../../api/javaRuntimeApi";
import { javaSelectionIsValid, javaSelectionValue, updateJavaSelection, type JavaRuntimeDraft } from "./javaRuntimeSelection";

type Props = {
  query: Omit<JavaRuntimeQuery, "serviceName">;
  services: string[];
  scopeKey: string;
  draft: JavaRuntimeDraft | null;
  canEditDefault: boolean;
  canEditServices: boolean;
  allowReset?: boolean;
  onChange: (draft: JavaRuntimeDraft | null) => void;
  onBlocked: (blocked: boolean) => void;
};
type Loaded = { options: JavaRuntimeOptions[]; policy: JavaPolicy | null; key: string };

export default function JavaRuntimeSettings(props: Props) {
  const { t } = useTranslation();
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  const services = [...new Set(props.services)].sort();
  const query = { ...props.query, hosts: [...new Set(props.query.hosts)].sort() };
  const key = JSON.stringify([props.scopeKey, query, services, retry]);
  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    setError(null);
    setLoaded(null);
    const run = async () => {
      const options = await Promise.all([
        JavaRuntimeApi.options(query, controller.signal),
        ...services.map(serviceName => JavaRuntimeApi.options({ ...query, serviceName }, controller.signal)),
      ]);
      const first = options[0];
      if (!options.every(value => value.base_config_tag === first.base_config_tag
          && value.catalog_revision === first.catalog_revision)) throw new JavaRuntimeError("POLICY_CONFLICT");
      const policy = query.clusterName && first.policy_enabled
        ? await JavaRuntimeApi.policy(query.clusterName, first.base_config_tag, controller.signal) : null;
      if (Boolean(policy) !== first.policy_enabled) throw new JavaRuntimeError("POLICY_CONFLICT");
      if (active) setLoaded({ options, policy, key });
    };
    void run().catch(caught => {
      if (!active) return;
      setError(caught instanceof JavaRuntimeError ? caught.code
        : isAxiosError(caught) && typeof caught.response?.data?.error_code === "string"
          ? caught.response.data.error_code : "OPTIONS_FAILED");
    });
    return () => { active = false; controller.abort(); };
    // The serialized scope deliberately includes targets and the workflow identity.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  const current = loaded?.key === key ? loaded : null;
  const policy = props.draft?.policy || current?.policy || null;
  const conflict = Boolean(props.draft && current && (props.draft.baseConfigTag !== current.options[0].base_config_tag
    || props.draft.catalogRevision !== current.options[0].catalog_revision));
  const blocked = Boolean(props.draft && (!current || error)) || conflict
    || Boolean(current && policy && current.options.some(option => !javaSelectionIsValid(policy, option, option.service_name || undefined)));
  useEffect(() => { props.onBlocked(blocked); }, [blocked, props.onBlocked]);

  const choose = (option: JavaRuntimeOptions, value: string) => {
    try {
      props.onChange(updateJavaSelection(props.draft, current?.policy || null, option, option.service_name, value));
      setError(null);
    } catch (caught) { setError(caught instanceof JavaRuntimeError ? caught.code : "OPTIONS_FAILED"); }
  };
  return <section className="border rounded p-3 mb-4" aria-labelledby="service-java-heading">
    <h3 id="service-java-heading" className="h5">{t("javaRuntime.heading")}</h3>
    <p>{t("javaRuntime.description")}</p>
    {!current && !error && <div role="status"><Spinner size="sm" /> {t("javaRuntime.loading")}</div>}
    {(error || conflict) && <Alert variant={props.draft ? "danger" : "warning"}>
      {t(`javaRuntime.errors.${conflict ? "POLICY_CONFLICT" : error}`, { defaultValue: t("javaRuntime.unavailable") })}
      <Button className="ms-2" size="sm" variant="outline-secondary" onClick={() => setRetry(value => value + 1)}>{t("javaRuntime.retry")}</Button>
    </Alert>}
    {current && current.options.map(option => {
      const service = option.service_name || undefined;
      const label = service || t("javaRuntime.clusterDefault");
      const value = javaSelectionValue(policy, service);
      const eligibleDefault = Boolean(policy && option.items.some(item => item.runtime_id === policy.cluster_default.runtime_id && item.eligible));
      const unsupported = service && !option.managed_supported;
      return <Form.Group className="mb-3" key={service || "default"} controlId={`java-runtime-${service || "default"}`}>
        <Form.Label>{label}{option.service_version ? ` (${option.service_version})` : ""}</Form.Label>
        <Form.Select value={unsupported ? "" : value} disabled={conflict || Boolean(unsupported) || (service ? !props.canEditServices || !policy : !props.canEditDefault)}
          onChange={event => choose(option, event.target.value)}>
          <option value="" disabled={Boolean(policy)}>{unsupported ? t("javaRuntime.unsupported") : t("javaRuntime.legacy")}</option>
          {service && policy && <option value="cluster_default" disabled={!eligibleDefault}>{t("javaRuntime.clusterDefault")} ({policy.cluster_default.runtime_id})</option>}
          {option.items.map(item => <option key={item.runtime_id} value={service ? `runtime:${item.runtime_id}` : item.runtime_id} disabled={!item.eligible}>
            JDK {item.feature_version} · {item.runtime_id} · {item.releases.join(", ")}
          </option>)}
        </Form.Select>
        {!service && !props.canEditDefault && !policy && <Form.Text>{t("javaRuntime.defaultPermission")}</Form.Text>}
        {option.manual_overrides.map((override, index) => <div className="small text-warning" key={index}>
          {t("javaRuntime.override", { scope: override.scope || service, home: override.home || "" })}
        </div>)}
        {policy && !javaSelectionIsValid(policy, option, service) && <Alert variant="danger" className="mt-2 py-2">{t("javaRuntime.incompatible", { service: label })}</Alert>}
        <details className="small mt-1"><summary>{t("javaRuntime.compatibility")}</summary>
          {option.items.filter(item => !item.eligible).map(item => <div key={item.runtime_id}>
            {item.runtime_id}: {item.issues.map(issue => `${issue.hostname || ""} ${t(`javaRuntime.errors.${issue.error_code}`, { defaultValue: issue.error_code })}`).join("; ")}
          </div>)}
        </details>
      </Form.Group>;
    })}
    {props.draft && props.allowReset !== false && <Button variant="outline-secondary" size="sm" onClick={() => { props.onChange(null); setRetry(value => value + 1); }}>{t("javaRuntime.reset")}</Button>}
  </section>;
}
