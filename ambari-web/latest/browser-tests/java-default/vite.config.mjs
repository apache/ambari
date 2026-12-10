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
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
export default defineConfig({ plugins: [react(), {
  name: "isolated-java-fixture",
  configureServer(server) {
    let plan;
    let phase = "running";
    let requestId = 123;
    server.middlewares.use(async (req, res, next) => {
      const url = new URL(req.url, "http://localhost");
      if (!url.pathname.startsWith("/api/v1/java_runtimes/") && !url.pathname.startsWith("/fixture/")) return next();
      const reply = (status, data) => { res.statusCode = status; res.setHeader("Content-Type", "application/json"); res.end(JSON.stringify(data)); };
      const receipt = () => ({ schema_version: 1, request_id: requestId, operation_id: plan.operation_id });
      if (url.pathname === "/fixture/reset") { plan = undefined; return reply(200, {}); }
      if (url.pathname === "/fixture/complete") { phase = "completed"; return reply(200, {}); }
      if (url.pathname === "/fixture/fail") { phase = "failed"; return reply(200, {}); }
      if (url.pathname.endsWith("/options")) return reply(200, {
        schema_version: 1, catalog_revision: "fixture-1", base_config_tag: "", policy_enabled: false,
        managed_supported: true, stack_name: "BIGTOP", stack_version: "3.3.0", service_name: null,
        service_version: null, cluster_default: null, current_selection: { mode: "legacy" }, manual_overrides: [],
        target_hosts: [{ hostname: "fixture-host", os_family: "redhat7", architecture: "x86_64" }],
        items: [11, 17].map(version => ({ runtime_id: `java${version}`, feature_version: version,
          vendors: ["fixture"], releases: [`${version}.fixture`], eligible: true, issues: [] })),
      });
      if (url.pathname === "/api/v1/java_runtimes/preparations" && req.method === "POST") {
        let body = "";
        for await (const part of req) { body += part; if (body.length > 65536) return reply(413, {}); }
        try { plan = JSON.parse(body); phase = "running"; requestId++; return reply(202, receipt()); }
        catch { return reply(400, { schema_version: 1, error_code: "POLICY_INVALID" }); }
      }
      if (!plan) return reply(404, { schema_version: 1, error_code: "OPERATION_NOT_FOUND" });
      if (url.pathname.includes("/operations/")) return url.pathname.endsWith(plan.operation_id)
        ? reply(200, receipt()) : reply(404, { schema_version: 1, error_code: "OPERATION_NOT_FOUND" });
      if (!url.pathname.startsWith(`/api/v1/java_runtimes/preparations/${requestId}`)
          || url.searchParams.get("operation_id") !== plan.operation_id) return reply(400, { schema_version: 1, error_code: "RESULT_IDENTITY_MISMATCH" });
      if (url.pathname.endsWith("/cancel") && req.method === "POST") { phase = "cancelled"; return reply(202, receipt()); }
      const finished = phase !== "running";
      const ready = phase === "completed";
      return reply(200, { ...receipt(), cluster_name: null, runtime_id: plan.runtime_id,
        policy_tag: plan.policy_tag, catalog_revision: "fixture-1", target_hosts: plan.hosts, ready,
        hosts: plan.hosts.map(hostname => ({ hostname, task_id: requestId + 400,
          task_status: { running: "IN_PROGRESS", failed: "FAILED", cancelled: "ABORTED", completed: "COMPLETED" }[phase],
          ...(phase === "failed" ? { error_code: "CHECKSUM_MISMATCH" } : {}),
          preparation_finished: finished, ...(ready ? { result: { status: "READY", source: "EXISTING",
            runtime_id: plan.runtime_id, artifact_id: null, resolved_home: `/fixture/${plan.runtime_id}` } } : {}) })),
      });
    });
  },
}], server: { host: "0.0.0.0", port: 4173, strictPort: true } });
