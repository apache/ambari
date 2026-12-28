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

# Installing a JDK on selected hosts

**Cluster Admin → JDK Management** lists installations from each Agent's
`Hosts/last_agent_env.jdkInventory` report. Inventory works without an
installation tool or a repository. It includes JDKs discovered on disk
regardless of who installed them. Installation leaves service configuration
and service restarts to operators.

## Select tools and hosts

1. On each target, configure `/etc/ambari-agent/jdk-provider.conf` as a regular
   root-owned file, mode 0644, with one registered tool ID per line. A missing
   file defaults to `yum`. On Rocky Linux 8, specify `dnf` instead. An empty file
   disables installation. Unknown IDs or unsafe file permissions fail the task.
2. Prepare the tool on each host. For RPM tools, follow the instructions below.
3. Select online hosts in **JDK Management** and click **Find tools**. Pick a
   common tool and click **Find versions**. Both lists show the intersection
   across selected hosts. Check individual task results if the list is empty.
4. Choose a major version and click **Preview installation**. Review the hosts
   and changes for each plan. Hosts that already have a matching installation
   report its location and do not need an install task.
5. Click **Install on …** for a plan and confirm. Follow the per-host tasks in
   Background Operations. After failure, inspect affected hosts and preview
   again before retrying. Refresh inventory after the next Agent report.

Both actions require `HOST.ADD_DELETE_COMPONENTS` in the target cluster and
explicit member hosts. They can run before services are configured. Installation
runs under the Agent account and requires root for yum and DNF.

## Prepare yum 3 or DNF 4

For Rocky Linux 8, use DNF 4 with the system DNF bindings in
`/usr/libexec/platform-python`. The `yum` command on EL8 can be a DNF alias.
Enable `dnf` explicitly. The provider uses the DNF API without loading plugins.
Both tools use the same root-owned RPM approval file described below. DNF
resolves the transaction again on confirmation, accepts new installs only,
and checks downloaded package hashes and signatures before committing.
Plans include the tool ID and cannot be reused across tools. After changing
repositories or tools, preview again. Default Java changes cannot be rolled back.

* For yum, use a yum 3 host with the yum module available to /usr/bin/python. The helper
  disables yum plugins. Configure trusted enabled repositories, import their
  signing keys and enable gpgcheck. For offline use, mirror the development
  package and all dependencies into internal or file repositories. No RPMs are
  uploaded to Ambari. There is no standalone RPM installation fallback.
* Test the exact RPMs on a disposable matching host first. Check both java and
  javac alternatives in automatic and manual modes and on a host without Java.
  Exclude RPMs that switch defaults or overwrite existing installations.
  Package scripts can change system state. The helper compares default paths
  and alternatives modes after the transaction for previously present tools.
  This check cannot prevent or roll back script effects.
* On a trusted staging machine, collect only reviewed RPMs for this platform in
  an empty directory. Run `sha256sum ./*.rpm > jdk-yum.sha256` there. Distribute
  the file to /etc/ambari-agent/jdk-yum.sha256 on each target as root, mode
  0644, in a root-controlled directory. Approve all new dependencies too.
  A missing policy blocks new installations. Existing matching packages can
  still be inspected without a repository or policy.

## Verify an RPM plan

The query selects the newest approved native-architecture development package
(java-1.8.0-openjdk-devel, java-11-openjdk-devel or java-17-openjdk-devel).
An existing package with the same name and architecture is checked and skipped.
A broken installation needs manual repair. No upgrades or removals are planned.

The confirmation includes repository ID, name, epoch, version, release,
architecture and SHA-256 for every new package. The Agent resolves the
transaction again and rejects a different plan. Query again after repository changes.

A failed post-install check can leave packages installed. Verify the actual
system defaults before retrying.

## Example for Rocky Linux 8

On a host where an administrator has already approved the RPMs and dependencies,
set the contents of `/etc/ambari-agent/jdk-provider.conf` to a single line:

```text
dnf
```

Check that `/usr/libexec/platform-python -c "import dnf, hawkey"` succeeds.
Select that host in JDK Management and use **Find tools**. If DNF appears
but no versions are offered, compare the enabled repositories and their
package checksums with `/etc/ambari-agent/jdk-yum.sha256`. The approval
file keeps its original name for both providers. A mixed host selection
with no common provider must be split into separate requests.

## Add a provider

Implement `RuntimeProvider` and register its class in `jdk_provider.PROVIDERS`.
Use a lowercase tool ID matching `[a-z][a-z0-9_-]{0,31}`. Only administrators
can enable that ID on a host. Requests cannot supply commands or module paths.
The action layer returns structured results under `jdk` with schema 2.

| Action | Parameters | Result |
| --- | --- | --- |
| `jdk_query` | `jdk_major=providers` | Enabled tool IDs in `providers` |
| `jdk_query` | `jdk_provider`, `jdk_major=discover` | `capabilities()` returns supported major versions as decimal strings |
| `jdk_query` | `jdk_provider`, numeric `jdk_major` | `preview(major)` returns `present` with `home` or `available` with `plan` and display-only `details` |
| `jdk_install` | Same provider and major, plus `jdk_plan` | `install(major, plan)` returns `installed` or `present` with `home` |

Each provider validates its native results, binds a 64-character lowercase
SHA-256 digest to the tool, major version and proposed changes, and rechecks
the plan before making changes. The digest confirms the proposed transaction.
Cluster authorization and host policy control permission to install.
The action validates the returned home and major with the same local checks
used by inventory. See the non-RPM provider fixture in `TestJdkYum.py` for
the complete action flow.

### Inventory after installation

Providers must install under a [scanned directory](jdk-inventory.md) or
return a home explicitly listed in the Agent's `java_home_paths` setting.
The next host report discovers that home independently of the installer.
Discovery includes verified installed development packages even when no
repository offers them. New transactions still require package approval.
Creating a previously missing java or javac default is allowed. Replacing
an existing default is reported as a failure after the transaction.
