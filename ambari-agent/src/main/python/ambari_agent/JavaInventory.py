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

import json
import os
import re
import stat
import subprocess


def _el7_openjdk8(home):
  """Some EL7 development RPMs omit release. Require both registered tools."""
  if not re.fullmatch(r"/usr/lib/jvm/java-1\.8\.0-openjdk-[a-zA-Z0-9_.+-]+", home):
    return None
  tools = [os.path.join(home, "bin", tool) for tool in ("java", "javac")]
  try:
    for path in tools:
      info = os.lstat(path)
      if (not stat.S_ISREG(info.st_mode) or info.st_uid or info.st_mode & 0o022
          or not os.access(path, os.X_OK) or os.path.realpath(path) != path):
        return None
    owners = subprocess.check_output(
      ["/usr/bin/rpm", "-qf", "--qf", "%{NAME}\\n"] + tools,
      stderr=subprocess.DEVNULL, timeout=3)
    if owners.splitlines() == [b"java-1.8.0-openjdk-devel"] * 2:
      return 8
  except (OSError, subprocess.SubprocessError):
    pass
  return None


def feature(home):
  """Read the JDK release file without invoking a discovered executable."""
  if not isinstance(home, str) or not re.fullmatch(r"/[a-zA-Z0-9_+./-]+", home):
    return None
  if os.path.normpath(home) != home or home.startswith("//"):
    return None
  java = os.path.join(home, "bin", "java")
  if not os.path.isfile(java) or not os.access(java, os.X_OK):
    return None
  try:
    release = os.path.join(home, "release")
    metadata = os.stat(release)
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_mode & 0o022:
      return None
    with open(release, "rb", opener=lambda path, flags: os.open(path, flags | os.O_NONBLOCK)) as stream:
      match = re.search(rb'^JAVA_VERSION="(?:1\.)?([1-9][0-9]{0,2})(?:[._+-][^"\r\n]+)?"\r?$', stream.read(65536), re.M)
      return int(match.group(1)) if match else None
  except FileNotFoundError:
    return None if os.path.lexists(release) else _el7_openjdk8(home)
  except OSError:
    return None


def installed_jdks(roots=("/usr/lib/jvm", "/usr/java", "/opt/java", "/var/lib/ambari-agent/java"), extra=()):
  result = {}
  for home in extra[:64]:
    version = feature(home)
    if version:
      result[home] = version
  for root in roots:
    try:
      with os.scandir(root) as entries:
        for entry in entries:
          if len(result) >= 64:
            return result
          version = feature(entry.path)
          if version:
            result[entry.path] = version
    except OSError:
      continue
  return result


def validate_selection(command):
  """Validate only the effective override for this start, including missing homes."""
  raw = command.get("configurations", {}).get("cluster-env", {}).get("java_home_overrides")
  if not raw:
    return
  overrides = json.loads(raw)
  if not isinstance(overrides, dict):
    raise ValueError("Expected a Java home override map")
  overrides = {k.upper(): v for k, v in overrides.items()}
  for key in (command.get("role"), command.get("serviceName")):
    if not key or key.upper() not in overrides:
      continue
    choice = overrides[key.upper()]
    params = command.get("ambariLevelParams", {})
    if isinstance(choice, dict):
      home = choice.get("home")
      actual = feature(home)
      if (actual and str(actual) == str(choice.get("version"))
          and home == params.get("java_home") and str(actual) == str(params.get("java_version"))):
        return
    raise ValueError(f"Check the installed Java home and major version for {key} on this host")
