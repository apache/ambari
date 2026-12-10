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
import { describe, expect, it } from "vitest";
import { updateJavaSelection, javaSelectionIsValid, javaSelectionValue } from "./javaRuntimeSelection";
import type { JavaPolicy, JavaRuntimeOptions } from "../../api/javaRuntimeApi";

const base: JavaPolicy = { schema_version: 1, cluster_default: { runtime_id: "java11" }, services: { HIVE: { mode: "runtime", runtime_id: "java8" } } };
const options = { base_config_tag: "tag-1", catalog_revision: "catalog-1", managed_supported: true,
  items: [{ runtime_id: "java11", eligible: true }, { runtime_id: "java8", eligible: true }] } as JavaRuntimeOptions;
describe("service Java selections", () => {
  it("preserves unrelated services without mutating the loaded policy", () => {
    const draft = updateJavaSelection(null, base, options, "HDFS", "runtime:java8");
    expect(draft.policy.services).toEqual({ HIVE: base.services.HIVE, HDFS: { mode: "runtime", runtime_id: "java8" } });
    expect(base.services.HDFS).toBeUndefined();
    expect(javaSelectionValue(draft.policy, "HDFS")).toBe("runtime:java8");
  });
  it("explicitly inherits the cluster default", () => {
    expect(updateJavaSelection(null, base, options, "HDFS", "cluster_default").policy.services.HDFS).toEqual({ mode: "cluster_default" });
  });
  it("requires compatible choices and never silently replaces one", () => {
    expect(() => updateJavaSelection(null, base, options, "HDFS", "runtime:missing")).toThrow();
    expect(javaSelectionIsValid({ ...base, cluster_default: { runtime_id: "missing" } }, options, "HDFS")).toBe(false);
  });
  it("rejects stale catalog or configuration versions", () => {
    const draft = updateJavaSelection(null, base, options, "HDFS", "runtime:java8");
    expect(() => updateJavaSelection(draft, base, { ...options, base_config_tag: "tag-2" }, "HDFS", "cluster_default")).toThrow();
    expect(() => updateJavaSelection(draft, base, { ...options, catalog_revision: "catalog-2" }, "HDFS", "cluster_default")).toThrow();
  });
  it("creates the default before selecting a service and survives JSON persistence", () => {
    const draft = updateJavaSelection(null, null, options, null, "java11");
    expect(JSON.parse(JSON.stringify(draft))).toEqual(draft);
    expect(javaSelectionValue(draft.policy, "HDFS")).toBe("cluster_default");
    expect(javaSelectionIsValid(null, options)).toBe(true);
  });
  it("leaves unsupported implicit services on their existing behavior", () => {
    expect(javaSelectionIsValid(base, { ...options, managed_supported: false }, "OTHER")).toBe(true);
    expect(javaSelectionIsValid(base, { ...options, managed_supported: false }, "HIVE")).toBe(false);
  });
});
