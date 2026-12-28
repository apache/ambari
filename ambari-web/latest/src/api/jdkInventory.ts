/**
 * Licensed to the Apache Software Foundation (ASF) under one
 * or more contributor license agreements.  See the NOTICE file
 * distributed with this work for additional information
 * regarding copyright ownership.  The ASF licenses this file
 * to you under the Apache License, Version 2.0 (the
 * "License"); you may not use this file except in compliance
 * with the License.  You may obtain a copy of the License at
 *
 *     http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

export type InstalledJdk = {
  home: string;
  major: number;
  version?: string;
  vendor?: string;
  unsafePath?: boolean;
};

// Old agents omit the field. Only an explicit, valid empty array means no JDKs.
export function readInstalledJdks(env: unknown): InstalledJdk[] | undefined {
  if (!env || typeof env !== "object" || !("jdkInventory" in env)) return;
  const rows = env.jdkInventory;
  if (!Array.isArray(rows)) return;
  const homes = new Set<string>();
  for (const row of rows) {
    if (!row || typeof row.home !== "string" || !row.home.startsWith("/") ||
        homes.has(row.home) || !Number.isSafeInteger(row.major) || row.major <= 0 ||
        (row.version != null && typeof row.version !== "string") ||
        (row.unsafePath != null && typeof row.unsafePath !== "boolean") ||
        (row.vendor != null && typeof row.vendor !== "string")) return;
    homes.add(row.home);
  }
  return rows;
}

export function hasHeartbeat(state: string): boolean {
  return state === "HEALTHY" || state === "UNHEALTHY";
}
