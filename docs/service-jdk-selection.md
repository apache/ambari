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

# Selecting an installed JDK for a service

Open **Services > HDFS > Configs** in Ambari's React UI. Pick an installed
JDK for the service or an individual daemon. Save the service configuration
and restart the affected daemons when convenient. Check the actual Java
executable with `readlink -f /proc/<pid>/exe`.

The selector reads [host inventory](jdk-inventory.md) using the existing
cluster hosts endpoint. It updates only the open configuration form. No
provider, automatic installation, service restart or separate save is involved.
The Stack decides how to use the saved values, including which JDK versions
are compatible with its distribution.

## Configuration groups and precedence

A selectable JDK must have the **same absolute path and major version** on
every host that would use it. A target without a current heartbeat or a valid
inventory cannot confirm an installation. Refresh the inventory after hosts
report changes. A saved path remains visible even if a host stops reporting it.

For example, if two DataNodes have Java 11 at `/opt/jdk11` and `/srv/jdk11`,
create a configuration group for the second host and set its DataNode path
to `/srv/jdk11`. Then choose `/opt/jdk11` in Default. Hosts with their own
override no longer constrain the default choice. Group members without an
override still inherit the default group's value for that property.

* **Use the default group setting** removes both keys from this group.
* **Use service default** explicitly sets the component pair to `inherit`.
  This can override a component pinned in Default.
* **Use existing configuration** sets the service pair to `inherit`.

For BIGTOP HDFS, Ambari first applies the normal configuration group overlay.
At start, the effective component pair takes precedence over the HDFS pair.
When both inherit, the existing task Java home applies. This includes the
existing `cluster-env/java_home_overrides` handling (component before service).
The selector leaves that mapping and Ambari's own runtime unchanged.
A missing or invalid explicit JDK fails that daemon's start. It never silently
falls back or causes an installation.

## Opting a custom service in

In the service's own configuration XML, declare two properties per scope.
For example, a service with a component named `QUERY_NODE` can declare:

```xml
<property>
  <name>query_node_jdk_home</name>
  <value>inherit</value>
  <display-name>Query Node JDK</display-name>
  <value-attributes>
    <type>jdk-selector</type>
    <overridable>true</overridable>
  </value-attributes>
</property>
<property>
  <name>query_node_jdk_major</name>
  <value>inherit</value>
  <display-name>Query Node JDK major</display-name>
  <value-attributes>
    <type>string</type>
    <overridable>true</overridable>
  </value-attributes>
</property>
```

Use the service name as the prefix for a service default. Put the home
and major properties in the same file. Component matching ignores case and
underscores, so avoid ambiguous names. With only a service pair, the selector
checks every host running the service. When the same file also declares
component pairs, the service default applies to the declared components
that inherit it. A service with no selector metadata makes no inventory request.

Read the effective pair from the command's `configurations` in the service's
own Python script. Check the installation locally and pass its path into the
daemon environment or template. The service requires no extra Server call at
start. See BIGTOP HDFS `package/scripts/hdfs_java.py` and `utils.py` for an
example. New services need no changes to Ambari's core code.

## BIGTOP HDFS templates and existing clusters

The initial integration covers NameNode, DataNode and SecondaryNameNode.
For each new process the Stack checks the local JDK, including executable
`java`, `javac`, the reported major and trusted ownership of the Java
executable and its parent directories. Keep these paths root-owned and
not writable by group or others. A matching major alone does not guarantee
that the Hadoop distribution supports that JDK.

Review customized `hadoop-env` content before opting in. Preserve local
changes and replace the Java export with the two lines from the stack:

```bash
export JAVA_HOME="${AMBARI_HDFS_ROLE_JAVA_HOME:-{{java_home}}}"
unset AMBARI_HDFS_ROLE_JAVA_HOME
```

The service supplies a process-local variable so daemons on one host can use
different JDKs with the same rendered file. A customized launcher must retain
the variable until it sources that file. Verify this with your distribution,
especially when switching users.

For Java 8 targets, also migrate the `ambari_gc_log` function and its three
call sites from the matching stack template. The Java 9+ unified logging
options prevent Java 8 from starting. Check local JVM options before restarting.
