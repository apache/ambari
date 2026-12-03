<!---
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
--->

# BIGTOP 3.6.0

This stack extends BIGTOP 3.4.0 and updates the managed component versions
to the [Apache Bigtop 3.6.0 BOM](https://github.com/apache/bigtop/blob/rel/3.6.0/bigtop.bom).
Service scripts, configurations, components, command ordering and stack
selectors retain their existing inheritance. Ambari infrastructure and
Kerberos services continue to use their inherited definitions.

The repository definition enables the Red Hat 9 family used by Rocky Linux
9. Repository URLs may be overridden through Ambari's repository API when
using a local mirror. Reusing RPMs requires matching the target operating
system and architecture.

This stack retains the normal versioned package contract: service package
names include `${stack_version}`, component payloads live below
`/usr/bigtop/<version>/usr/lib`, and distro-select/conf-select manage the
current links and configurations. Unversioned upstream RPMs are not
interchangeable with that layout merely by changing a repository URL.

The blueprint templates provide a core HDFS, YARN, MapReduce and ZooKeeper
deployment on either one host or three hosts. The three-host template
places a DataNode, NodeManager and ZooKeeper server on every host. The
templates contain only components declared by the inherited services and
identify this stack as BIGTOP 3.6.0.

Both templates include the required AppTimelineServer and TimelineReader
roles. Timeline Service 2 uses its embedded HBase backend, whose runtime
packages must also be present in the repository. Each YARN host installs
the native HBase runtime because Hadoop 3.4.3's timeline client needs its
unshaded protobuf API. The YARN environment extends the inherited template
with that existing library on the classpath. Resource caps target test
hosts with at least 8 GiB RAM and 4 CPUs; submit host bindings with
`config_recommendation_strategy` set to
`ALWAYS_APPLY_DONT_OVERRIDE_CUSTOM_VALUES` to preserve the explicit caps.

The Tez launch defaults open `java.lang` for its reflection-based libraries
on Java 17. `IgnoreUnrecognizedVMOptions` precedes that option so the same
defaults remain usable with Java 8. Per-service JVM overrides should select
installed, component-compatible JDKs independently of the Ambari Server JVM.
