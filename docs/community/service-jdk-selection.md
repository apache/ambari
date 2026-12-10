<!--
Licensed to the Apache Software Foundation (ASF) under one or more
contributor license agreements. See the NOTICE file distributed with
this work for additional information regarding copyright ownership.
The ASF licenses this file to You under the Apache License, Version 2.0
(the "License"); you may not use this file except in compliance with
the License. You may obtain a copy of the License at
http://www.apache.org/licenses/LICENSE-2.0
Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
-->

# Managed service JDK selection

Tracking issue: [AMBARI-26696](https://issues.apache.org/jira/browse/AMBARI-26696).
This extends the pre-installed runtime overrides introduced by AMBARI-26641.

## Selection and activation

The React installer prepares a cluster-default service runtime after host
registration and before service deployment. Individual services can inherit
that default or explicitly select a compatible runtime. An explicit service
selection takes precedence when the cluster default changes.

The current default configuration group of an existing service exposes the
same selection workflow. Saving a selection does not restart the service.
Its next start or restart validates or prepares the selected runtime before
executing Java-dependent operations. Ambari's own Java settings are independent.
Legacy services without a managed policy retain their existing behavior.

The default preparation panel prepares the cluster default, rather than every
explicit service selection. A successful preparation receipt is not evidence
that the service itself started successfully. Unconfirmed submissions must be
recovered using the original operation identity rather than a new request.

## Runtime catalog

Configure `java.runtime.catalog.path` on the Server to reference the catalog.
The JSON document contains `schema_version`, `catalog_revision`, `runtimes`,
`artifacts` and `compatibility`. Use schema version 1 and change the revision
when changing catalog contents.

A runtime specifies its `runtime_id`, `feature_version`, allowed `vendors`
and `releases`. An artifact specifies `runtime_id`, `artifact_id`, `os_family`,
`architecture`, `vendor`, `release`, `archive_name`, `archive_root`, `sha256`
and `download_url`. A compatibility entry binds `stack_name`, `stack_version`,
`service`, `service_version`, `runtime_id`, `os_family` and `architecture`.
Artifact checksums and the JVM's structured runtime observations must match.
No catalog entry by itself proves service compatibility.

Agents need the managed runtime preparer and its packaged Java probe.
Administrators may register candidate installations through the Agent's
`managed_java` configuration, using JSON arrays in `candidate_homes` or
`candidate_roots`. Preparation validates candidates before reuse. Unsafe
archives, checksum mismatches and runtime identity mismatches fail explicitly;
an explicit selection must not silently fall back to another Java installation.

## Permissions and recovery

Service configuration changes require the corresponding service configuration
permission. Default runtime changes and preparation additionally require the
cluster configuration permission. Historical versions, non-default groups,
unsaved ordinary configuration and competing scoped workflows prevent editing.
Configuration updates use the current configuration tag and preserve other
service policies and configuration properties.

The managed React flow adds explicit preparation and persistent recovery to
the classic configuration workflow. It does not replace classic configuration
saving, automatically restart services, or change the Ambari Server runtime.

## Verification and limitations

After a requested service restart, verify actual daemon executable paths and
run the service's own checks. The pilot covered HDFS 3.3.4-1 with site-specific
BIGTOP metadata, Zulu Java 11 and Temurin Java 11. Cluster default preparation
also exercised Java 17 independently of the HDFS selection. This is not a
blanket compatibility declaration for HDFS on Java 17 or for other services.
Expansion, additional failure/concurrency scenarios and comprehensive data I/O
were not all verified in the physical pilot.

Focused tests cover catalog and runtime identity validation, real archive
handling, task completion lineage, persistence, publication recovery and UI
configuration boundaries. The browser fixture under
`ambari-web/latest/browser-tests/java-default` uses controlled API data and
does not install software or prove physical-host compatibility.
