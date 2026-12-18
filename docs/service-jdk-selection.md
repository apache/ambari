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

# Selecting an installed JDK for BIGTOP

On the React service configuration page, open the current default group.
Select a service or component and choose a reported JDK. Component overrides
take priority. Choose Inherit to clear just the selected override. Services
inherit the cluster default. Restart affected components and verify their
Java executables. Services must consume the task Java home for this to work.

This extends the classic configuration screen with a separate save for
cluster-env/java_home_overrides. Finish other edits first. The control requires
service and cluster configuration permissions. The page rechecks the active
tag before saving. Coordinate concurrent edits because this check is client-side.

Linux agents report up to 64 homes directly below /usr/lib/jvm, /usr/java,
/opt/java and /var/lib/ambari-agent/java. Add other trusted absolute homes
as a colon-separated java_home_paths setting in [agent] in ambari-agent.ini.
Restart the agent to refresh registration, then reload the page. Use paths
containing letters, digits, underscores, periods, plus signs, hyphens and slashes.

Check service compatibility before saving. For explicit overrides the agent
checks executable availability and the major version from a regular release
file without group or world write access at START. If verification fails,
repair the installation or clear the override. No installation history is
required. A matching major version alone cannot certify service compatibility.
