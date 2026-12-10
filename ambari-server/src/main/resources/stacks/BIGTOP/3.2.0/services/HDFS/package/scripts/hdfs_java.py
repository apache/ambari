# Licensed to the Apache Software Foundation (ASF) under one or more
# contributor license agreements. See the NOTICE file distributed with
# this work for additional information regarding copyright ownership.
# The ASF licenses this file to You under the Apache License, Version 2.0
# (the "License"); you may not use this file except in compliance with
# the License. You may obtain a copy of the License at
# http://www.apache.org/licenses/LICENSE-2.0
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Render the task's Java selection without evaluating a shell or JVM banner."""
import os
import shlex


def java_runtime_context(parameters):
  home = parameters["java_home"]
  if not isinstance(home, str) or not os.path.isabs(home) or "\x00" in home:
    raise ValueError("HDFS Java home must be an absolute path")
  version = parameters.get("java_version")
  feature = None
  if isinstance(version, (str, int)) and not isinstance(version, bool):
    parts = str(version).split(".")
    candidate = parts[1] if parts[0] == "1" and len(parts) > 1 else parts[0]
    if candidate.isascii() and candidate.isdecimal() and int(candidate) > 0:
      feature = int(candidate)
  return {"java_home": home, "java_home_shell": shlex.quote(home),
          "java_exec": os.path.join(home, "bin", "java"), "java_feature_version": feature}
