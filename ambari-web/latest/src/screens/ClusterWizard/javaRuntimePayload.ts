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
import { isEqual } from "lodash";
import { JavaRuntimeApi, JavaRuntimeError, parseJavaPolicy } from "../../api/javaRuntimeApi";
import type { buildClusterConfigurationPayload } from "./clusterConfigPayload";
import type { JavaRuntimeDraft } from "./javaRuntimeSelection";
import { validateJavaPreparationReceipt, type JavaPreparationPlan, type JavaPreparationReceipt } from "../../api/javaRuntimePreparationApi";

export async function withJavaRuntimePolicy(
  payload: ReturnType<typeof buildClusterConfigurationPayload>,
  draft: JavaRuntimeDraft | null,
  clusterName: string,
  newCluster: boolean,
  preparation?: { plan: JavaPreparationPlan; receipt: JavaPreparationReceipt | null } | null,
): Promise<ReturnType<typeof buildClusterConfigurationPayload>> {
  if (!draft) return payload;
  if (draft.schema_version !== 1 || typeof draft.baseConfigTag !== "string"
      || !draft.catalogRevision || !parseJavaPolicy(draft.policy)) throw new JavaRuntimeError("POLICY_INVALID");
  if (newCluster && (!preparation?.receipt
      || preparation.plan.runtimeId !== draft.policy.cluster_default.runtime_id
      || preparation.plan.catalogRevision !== draft.catalogRevision
      || (preparation.plan.clusterName != null && preparation.plan.clusterName !== clusterName))) {
    throw new JavaRuntimeError("DEFAULT_JAVA_NOT_READY");
  }
  if (preparation?.receipt) validateJavaPreparationReceipt(preparation.receipt, preparation.plan.operationId);
  const current = await JavaRuntimeApi.clusterEnv(clusterName, newCluster && draft.baseConfigTag === "");
  const currentPolicy = parseJavaPolicy(current.properties.java_runtime_policy);
  const defaultChanged = currentPolicy?.cluster_default.runtime_id !== draft.policy.cluster_default.runtime_id;
  if (preparation?.receipt && (preparation.plan.runtimeId !== draft.policy.cluster_default.runtime_id
      || preparation.plan.catalogRevision !== draft.catalogRevision
      || (preparation.plan.clusterName !== clusterName && !(newCluster && preparation.plan.clusterName == null)))) {
    throw new JavaRuntimeError("DEFAULT_JAVA_NOT_READY");
  }
  if (draft.baseConfigTag !== current.tag) {
    // A successful PUT can lose its response. Observe the already saved state;
    // never rebase the stale draft or rewrite unrelated concurrent properties.
    const sameBase = current.properties.java_runtime_policy_base_tag === draft.baseConfigTag;
    const bootstrap = newCluster && draft.baseConfigTag === "" && !!preparation?.receipt;
    const submittedProperties = Object.assign({}, ...payload.flatMap(entry => entry.Clusters.desired_config
      .filter(config => config.type === "cluster-env").map(config => config.properties)));
    const propertiesSaved = Object.entries(submittedProperties)
      .every(([name, value]) => isEqual(current.properties[name], value));
    let receiptSaved = !preparation?.receipt;
    if (preparation?.receipt) {
      try {
        const references: unknown = JSON.parse(current.properties.java_runtime_preparations);
        receiptSaved = Array.isArray(references) && references.length > 0
          && references.every(reference => reference && Number.isSafeInteger(reference.request_id)
            && reference.request_id > 0 && typeof reference.operation_id === "string"
            && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(reference.operation_id))
          && new Set(references.map(reference => reference.request_id)).size === references.length
          && references.some(reference => reference.request_id === preparation.receipt!.request_id
            && reference.operation_id === preparation.receipt!.operation_id);
      } catch { receiptSaved = false; }
    }
    if ((sameBase || bootstrap) && isEqual(currentPolicy, draft.policy) && propertiesSaved && receiptSaved) {
      const remaining = structuredClone(payload);
      for (const entry of remaining) {
        entry.Clusters.desired_config = entry.Clusters.desired_config.filter(config => config.type !== "cluster-env");
      }
      return remaining.filter(entry => entry.Clusters.desired_config.length > 0);
    }
    const savedPolicy = parseJavaPolicy(current.properties.java_runtime_policy);
    // A new cluster can acquire its initial legacy cluster-env during resource creation.
    // Rebase only that initialization, never an existing cluster edit or a foreign policy.
    if (!newCluster || draft.baseConfigTag !== "" || savedPolicy) {
      throw new JavaRuntimeError("POLICY_CONFLICT");
    }
  }
  if (defaultChanged && !preparation?.receipt) throw new JavaRuntimeError("DEFAULT_JAVA_NOT_READY");
  const result = structuredClone(payload);
  const properties: Record<string, unknown> = { ...current.properties };
  for (const entry of result) {
    entry.Clusters.desired_config = entry.Clusters.desired_config.filter(config => {
      if (config.type !== "cluster-env") return true;
      Object.assign(properties, config.properties);
      return false;
    });
  }
  properties.java_runtime_policy = JSON.stringify(draft.policy);
  properties.java_runtime_policy_base_tag = current.tag;
  if (preparation?.receipt) {
    let references: Array<{ request_id: number; operation_id: string }>;
    try {
      // Observations for the old default cannot prove preparation of its replacement.
      // Whole-cluster preparation replaces observations from earlier catalog revisions.
      // Host additions cover only new targets and must retain existing coverage.
      const raw = defaultChanged || !preparation.plan.newHosts ? undefined : current.properties.java_runtime_preparations;
      const parsed: unknown = raw ? JSON.parse(raw) : [];
      if (!Array.isArray(parsed)) throw new Error();
      references = parsed.map(reference => {
        if (!reference || typeof reference.operation_id !== "string") throw new Error();
        const verified = validateJavaPreparationReceipt({ ...reference, schema_version: 1 }, reference.operation_id);
        return { request_id: verified.request_id, operation_id: verified.operation_id };
      });
    } catch { throw new JavaRuntimeError("DEFAULT_JAVA_NOT_READY"); }
    const receipt = preparation.receipt;
    if (references.some(reference => reference.request_id === receipt.request_id && reference.operation_id !== receipt.operation_id)) {
      throw new JavaRuntimeError("DEFAULT_JAVA_NOT_READY");
    }
    if (!references.some(reference => reference.request_id === receipt.request_id)) {
      references.push({ request_id: receipt.request_id, operation_id: receipt.operation_id });
    }
    properties.java_runtime_preparations = JSON.stringify(references);
  }
  const remaining = result.filter(entry => entry.Clusters.desired_config.length > 0);
  remaining.push({ Clusters: { desired_config: [{ type: "cluster-env", properties,
    service_config_version_note: "Service Java runtime selection" }] } });
  return remaining;
}
