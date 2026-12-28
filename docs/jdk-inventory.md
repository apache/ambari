<!---
   Licensed to the Apache Software Foundation (ASF) under one or more
   contributor license agreements.  See the NOTICE file distributed with
   this work for additional information regarding copyright ownership.
   The ASF licenses this file to You under the Apache License, Version 2.0
   (the "License"); you may not use this file except in compliance with
   the License.  You may obtain a copy of the License at

       http://www.apache.org/licenses/LICENSE-2.0

   Unless required by applicable law or agreed to in writing, software
   distributed under the License is distributed on an "AS IS" BASIS,
   WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
   See the License for the specific language governing permissions and
   limitations under the License.
-->

# JDK inventory

Open **Cluster Admin > JDK Management** in the React UI to compare installed
JDKs by host. The page requires `HOST.VIEW_STATUS_INFO`. Inventory
itself uses the existing host API with its normal read permissions. Discovery
works with preinstalled JDKs, even when no installation provider is enabled.

## What the Linux agent discovers

The agent checks immediate children of `/usr/lib/jvm`, `/usr/java`, `/opt/java`
and `/var/lib/ambari-agent/java`. For other installations, list absolute
JDK homes separated by colons in the existing `[agent]` section of
`ambari-agent.ini`. Restart the agent after changing this setting.

```ini
[agent]
java_home_paths=/opt/company/jdk-11:/srv/java/jdk-17
```

The agent considers the first 64 configured paths before scanning the
standard directories in order, sorting entries by path within each directory.
Missing directories are skipped. Other directory scan errors are logged and
make the inventory unknown for that report, even if some paths were readable.
The agent reports at most 64 distinct paths. Aliases remain
available because a common path can resolve to different directories on
different hosts. Version distribution counts a host once per major version.

Discovery requires executable `bin/java` and `bin/javac`. The agent reads
`JAVA_VERSION` and optional `IMPLEMENTOR` from a regular `release` file
without executing the discovered binaries. It skips unsupported paths,
unreadable or malformed metadata, and group- or world-writable release files.
For EL7 OpenJDK 8 packages without a release file, it checks ownership of
both tools against the local RPM database. This exception reports only the
major version and home. No repository or installation history is needed.

## Reading the last report

Request `GET /api/v1/clusters/{cluster}/hosts?fields=Hosts/host_name,Hosts/host_state,Hosts/last_agent_env`.
Each reporting host supplies `Hosts.last_agent_env.jdkInventory`, for example

```json
[
  {"home": "/opt/company/jdk-11", "major": 11, "version": "11.0.23", "vendor": "Eclipse Adoptium"},
  {"home": "/usr/lib/jvm/java-1.8.0-openjdk-1.8.0.412.el7.x86_64", "major": 8}
]
```

An empty array means the scan found no eligible JDK in these locations.
A missing or null field means inventory is unknown. Offline hosts do not count
toward the distribution. Refreshing the page reads the latest server
snapshot. Changes on disk appear after registration or the next changed
host status report. A service should validate the selected home on the
target host before using it.

An unsafePath flag identifies Java executables or parent directories that
are writable by group or others, not root-owned, or could not be verified.
These entries remain visible. A timeout stops only RPM fallback probes
for that scan. Regular release-file discovery continues.

Upgrade the server and Web UI, then update Linux agents to enable reporting.
Older released agents omit this field. The server ignores the experimental
`installedJdks` map from earlier preview agents. Their inventory remains
unknown until an updated agent sends a `jdkInventory` array.
