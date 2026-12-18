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
--->

# Installing OpenJDK on selected hosts with yum 3

Use **Cluster Admin → JDK Management** to select individual online hosts and
query OpenJDK 8, 11 or 17. Both actions require HOST.ADD_DELETE_COMPONENTS in
the target cluster. Installation runs with the Agent account and requires root.
Service configuration and restarts remain separate operations.

## Prepare each host

* Use a yum 3 host with the yum module available to /usr/bin/python. The helper
  disables yum plugins. Configure trusted enabled repositories, import their
  signing keys and enable gpgcheck. For offline use, mirror the development
  package and all dependencies into internal or file repositories. No RPMs are
  uploaded to Ambari. There is no standalone RPM installation fallback.
* Test the exact RPMs on a disposable matching host first. Check both java and
  javac alternatives in automatic and manual modes and on a host without Java.
  Exclude RPMs that switch defaults or overwrite existing installations.
  Package scripts can change system state. The helper compares default paths
  and alternatives modes after the transaction and reports changes as failure.
  This check cannot prevent or roll back script effects.
* On a trusted staging machine, collect only reviewed RPMs for this platform in
  an empty directory. Run `sha256sum ./*.rpm > jdk-yum.sha256` there. Distribute
  the file to /etc/ambari-agent/jdk-yum.sha256 on each target as root, mode
  0644, in a root-controlled directory. Approve all new dependencies too.
  A missing policy blocks new installations. Existing matching packages can
  still be inspected without a repository or policy.

## Run and verify

The query selects the newest approved native-architecture development package
(java-1.8.0-openjdk-devel, java-11-openjdk-devel or java-17-openjdk-devel).
An existing package with the same name and architecture is checked and skipped.
A broken installation needs manual repair. No upgrades or removals are planned.

Review the exact host list and packages for each group. The confirmation
includes repository ID, name, epoch, version, release, architecture and SHA-256
for every new package. The Agent resolves the transaction again under the yum
lock and rejects a different plan. Query again after repository changes.

Watch per-host task status or use the request ID in Background Operations.
On failure inspect the host, then query the failed subset before confirming
another installation. A failed post-install check can leave packages installed.
Verify the actual system defaults before retrying. Refresh inventory after the
next Agent report and check the full JDK path and major on every service host
before selecting it in service configuration.
