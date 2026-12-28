#!/usr/bin/env python3

"""
Licensed to the Apache Software Foundation (ASF) under one
or more contributor license agreements.  See the NOTICE file
distributed with this work for additional information
regarding copyright ownership.  The ASF licenses this file
to you under the Apache License, Version 2.0 (the
"License"); you may not use this file except in compliance
with the License.  You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
"""

import os
from pathlib import Path


def _trusted(path):
  # Check both the configured path and the destination of any symlinks.
  for directory in (path, *path.parents):
    info = directory.stat()
    if info.st_uid != 0 or info.st_mode & 0o022:
      return False
  return True


def daemon_java_env(properties, role):
  """Resolve an explicit daemon home only for a new process."""
  for scope in (role, "hdfs"):
    home = properties.get(scope + "_jdk_home", "inherit")
    major = properties.get(scope + "_jdk_major", "inherit")
    if home == major == "inherit":
      continue
    if not isinstance(home, str) or not os.path.isabs(home) or not isinstance(major, str) or not major.isdecimal():
      raise ValueError(f"Set both {scope} JDK home and major or inherit both")
    try:
      from ambari_agent.JavaInventory import feature
    except ImportError as error:
      raise ValueError("Explicit JDK selection requires Agent JavaInventory support") from error
    executable = Path(home, "bin", "java")
    try:
      valid = (_trusted(executable) and _trusted(executable.resolve(strict=True))
               and feature(home) == int(major))
    except (OSError, RuntimeError) as error:
      raise ValueError(f"Cannot access JDK {major} at {home} on this host for {role}") from error
    if not valid:
      raise ValueError(f"Check trusted JDK {major} at {home} on this host for {role}")
    return {"AMBARI_HDFS_ROLE_JAVA_HOME": home, "AMBARI_HDFS_ROLE_JAVA_MAJOR": major}
  return {}


def java_check_command(conf_dir):
  """Check the value after loading the whole environment, including custom exports."""
  return (
    "bash", "-c",
    'readonly expected_home="$AMBARI_HDFS_ROLE_JAVA_HOME"; '
    'source "$1" && [[ "$JAVA_HOME" == "$expected_home" ]] || '
    '{ echo "Check JAVA_HOME in hadoop-env.sh" >&2; exit 1; }',
    "ambari-check-java", os.path.join(conf_dir, "hadoop-env.sh"),
  )
