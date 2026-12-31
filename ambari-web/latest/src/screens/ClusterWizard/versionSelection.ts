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

function versionParts(value: string): number[] {
  return value.split(/[^0-9]+/).filter(Boolean).map(Number);
}

export function compareVersions(left: string, right: string): number {
  const leftParts = versionParts(left);
  const rightParts = versionParts(right);
  const length = Math.max(leftParts.length, rightParts.length);
  for (let index = 0; index < length; index += 1) {
    const difference = (leftParts[index] || 0) - (rightParts[index] || 0);
    if (difference !== 0) {
      return difference < 0 ? -1 : 1;
    }
  }
  return 0;
}

export function sortVersionDefinitions<T extends {
  VersionDefinition: { repository_version?: string; stack_version?: string };
}>(definitions: T[]): T[] {
  return [...definitions].sort((left, right) => compareVersions(
    right.VersionDefinition.repository_version || right.VersionDefinition.stack_version || "",
    left.VersionDefinition.repository_version || left.VersionDefinition.stack_version || "",
  ));
}

type StackIdentity = {
  id: string | number;
  stack_name: string;
  stack_version: string;
  repository_version: string;
};

export function registeredRepository<T extends { VersionDefinition: StackIdentity }>(
  definitions: T[], selected: StackIdentity,
): T | undefined {
  const matches = definitions.filter(({ VersionDefinition: current }) =>
    /^\d+$/.test(String(current.id))
    && current.stack_name === selected.stack_name
    && current.stack_version === selected.stack_version
    && current.repository_version === selected.repository_version,
  );
  return matches.length === 1 ? matches[0] : undefined;
}

function jdkFeatureVersion(value: string): number | undefined {
  const parts = versionParts(value);
  return parts[0] === 1 ? parts[1] : parts[0];
}

export function isJdkCompatible(
  currentVersion: string | undefined,
  minimumVersion: string | undefined,
  maximumVersion: string | undefined,
): boolean {
  if (!currentVersion || (!minimumVersion && !maximumVersion)) {
    return true;
  }
  const minimum = minimumVersion || maximumVersion || "";
  const maximum = maximumVersion || minimumVersion || "";
  const currentFeature = jdkFeatureVersion(currentVersion);
  const minimumFeature = jdkFeatureVersion(minimum);
  const maximumFeature = jdkFeatureVersion(maximum);
  if (currentFeature === undefined || minimumFeature === undefined || maximumFeature === undefined) {
    return true;
  }
  return currentFeature >= minimumFeature && currentFeature <= maximumFeature;
}
