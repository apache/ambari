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
import ClusterDeploymentApi from "../../../api/clusterDeployment";
import { JavaRuntimeApi, JavaRuntimeError, parseJavaPolicy } from "../../../api/javaRuntimeApi";
import { JavaRuntimePreparationApi, validateJavaPreparationReceipt } from "../../../api/javaRuntimePreparationApi";
import type { JavaDefaultPreparationState } from "../../ClusterWizard/JavaDefaultPreparation";
import { withJavaRuntimePolicy } from "../../ClusterWizard/javaRuntimePayload";

/** Verify the original operation and append its reference before component installation. */
export async function prepareAddHostJava(clusterName: string, hosts: string[], saved?: JavaDefaultPreparationState) {
  const current = await JavaRuntimeApi.clusterEnv(clusterName);
  const policy = parseJavaPolicy(current.properties.java_runtime_policy);
  if (!policy) return;
  const draft = saved?.draft;
  const job = saved?.job;
  if (!draft || !job?.receipt || !job.plan.newHosts || job.plan.clusterName !== clusterName
      || !isEqual([...job.plan.hosts].sort(), [...hosts].sort())
      || job.plan.policyTag !== draft.baseConfigTag
      || job.plan.runtimeId !== policy.cluster_default.runtime_id
      || job.plan.catalogRevision !== draft.catalogRevision
      || !isEqual(policy, draft.policy)) throw new JavaRuntimeError("DEFAULT_JAVA_NOT_READY");
  validateJavaPreparationReceipt(job.receipt, job.plan.operationId);
  const options = await JavaRuntimeApi.options({ clusterName, newHosts: true, hosts });
  if (!options.policy_enabled || options.base_config_tag !== current.tag
      || options.catalog_revision !== draft.catalogRevision
      || options.cluster_default?.runtime_id !== job.plan.runtimeId) throw new JavaRuntimeError("POLICY_CONFLICT");
  const status = await JavaRuntimePreparationApi.status(job.plan, job.receipt);
  if (!status.ready) throw new JavaRuntimeError("DEFAULT_JAVA_NOT_READY");

  let references: unknown;
  try { references = JSON.parse(current.properties.java_runtime_preparations || "[]"); }
  catch { throw new JavaRuntimeError("DEFAULT_JAVA_NOT_READY"); }
  if (!Array.isArray(references)) throw new JavaRuntimeError("DEFAULT_JAVA_NOT_READY");
  const verified = references.map(reference => {
    if (!reference || typeof reference !== "object" || Array.isArray(reference)
        || !isEqual(Object.keys(reference).sort(), ["operation_id", "request_id"])
        || typeof reference.operation_id !== "string"
        || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(reference.operation_id)) {
      throw new JavaRuntimeError("DEFAULT_JAVA_NOT_READY");
    }
    return validateJavaPreparationReceipt({ schema_version: 1, ...reference }, reference.operation_id);
  });
  const existing = verified.find(reference => reference.request_id === job.receipt!.request_id);
  if (existing) {
    if (existing.operation_id !== job.receipt.operation_id) throw new JavaRuntimeError("DEFAULT_JAVA_NOT_READY");
    // A previous submission may have saved the reference but lost the response.
    return;
  }
  if (current.tag !== draft.baseConfigTag) throw new JavaRuntimeError("POLICY_CONFLICT");
  const payload = await withJavaRuntimePolicy([], draft, clusterName, false, job);
  await ClusterDeploymentApi.applyClusterConfigs(clusterName, payload);
}
