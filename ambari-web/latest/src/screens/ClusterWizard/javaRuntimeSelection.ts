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
import type { JavaPolicy, JavaRuntimeOptions, JavaSelection } from "../../api/javaRuntimeApi";
import { JavaRuntimeError } from "../../api/javaRuntimeApi";

export type JavaRuntimeDraft = {
  schema_version: 1;
  baseConfigTag: string;
  catalogRevision: string;
  policy: JavaPolicy;
};

export function updateJavaSelection(
  current: JavaRuntimeDraft | null,
  basePolicy: JavaPolicy | null,
  options: JavaRuntimeOptions,
  service: string | null,
  value: string,
): JavaRuntimeDraft {
  if (current && (current.baseConfigTag !== options.base_config_tag
      || current.catalogRevision !== options.catalog_revision)) throw new JavaRuntimeError("POLICY_CONFLICT");
  const policy = structuredClone(current?.policy || basePolicy);
  const runtimeId = service && value === "cluster_default" ? policy?.cluster_default.runtime_id
    : service && value.startsWith("runtime:") ? value.slice(8) : service ? "" : value;
  if (!runtimeId || !options.items.some(item => item.runtime_id === runtimeId && item.eligible)) {
    throw new JavaRuntimeError("PLATFORM_UNSUPPORTED");
  }
  const next = policy || { schema_version: 1 as const, cluster_default: { runtime_id: runtimeId }, services: {} };
  if (service) {
    if (!policy) throw new JavaRuntimeError("DEFAULT_REQUIRED");
    const choice: JavaSelection = value === "cluster_default" ? { mode: "cluster_default" }
      : { mode: "runtime", runtime_id: runtimeId };
    next.services = { ...next.services, [service]: choice };
  } else {
    next.cluster_default = { ...next.cluster_default, runtime_id: runtimeId };
  }
  return { schema_version: 1, baseConfigTag: options.base_config_tag,
    catalogRevision: options.catalog_revision, policy: next };
}

export function javaSelectionValue(policy: JavaPolicy | null, service?: string): string {
  if (!policy) return "";
  if (!service) return policy.cluster_default.runtime_id;
  const choice = policy.services[service];
  return choice?.mode === "runtime" ? `runtime:${choice.runtime_id}` : "cluster_default";
}

export function javaSelectionIsValid(policy: JavaPolicy | null, options: JavaRuntimeOptions, service?: string): boolean {
  if (!policy) return true;
  if (service && !options.managed_supported) return !policy.services[service];
  const choice = service ? policy.services[service] : undefined;
  const id = choice?.mode === "runtime" ? choice.runtime_id : policy.cluster_default.runtime_id;
  return options.items.some(item => item.runtime_id === id && item.eligible);
}
