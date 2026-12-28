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
from abc import ABC, abstractmethod
from os import fstat


class RuntimeProvider(ABC):
  """Tool implementations validate native results before returning neutral data."""

  @abstractmethod
  def capabilities(self):
    """Return the supported major versions as decimal strings."""

  @abstractmethod
  def preview(self, major):
    """Return a present home or an available plan with display-only details."""

  @abstractmethod
  def install(self, major, plan):
    """Revalidate the tool- and version-bound plan. Return a verified home."""


class RpmProvider(RuntimeProvider):
  """Shared protocol for the two RPM-based system interpreters."""

  def capabilities(self):
    result = self._run("discover", "query")
    if result.get("state") != "supported":
      raise ValueError("Unexpected RPM discovery result")
    from ambari_agent.JavaInventory import feature
    versions = result.get("versions")
    if not isinstance(versions, list):
      raise ValueError("Invalid RPM versions")
    for major, home in result.get("existing", {}).items():
      if str(feature(home)) == major and major not in versions:
        versions.append(major)
    return sorted(versions, key=int)

  def preview(self, major):
    return self._run(major, "query")

  def install(self, major, plan):
    return self._run(major, plan)

  def _run(self, major, selection):
    from jdk_yum_helper import plan_digest

    helper = os.path.join(os.path.dirname(__file__), "jdk_%s_helper.py" % self.tool)
    proc = subprocess.run([self.interpreter, "-Es", helper, major, selection],
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True)
    result = json.loads(proc.stdout)
    if (not isinstance(result, dict) or type(result.get("schema")) is not int or result["schema"] != 1
        or result.get("selection") != selection or result.get("major") != major):
      raise ValueError("Unexpected RPM response")
    if "error" in result:
      if not isinstance(result["error"], str) or not result["error"].strip():
        raise ValueError("Invalid RPM error")
      raise ProviderError(result["error"])
    state = result.get("state")
    if state == "available" and selection == "query":
      packages = result.get("packages")
      if (not isinstance(packages, list) or not packages
          or not all(isinstance(row, list) and len(row) == 7 and
                     all(isinstance(v, str) and v.strip() for v in row) and
                     re.fullmatch("[a-f0-9]{64}", row[-1]) for row in packages)
          or result.get("plan") != plan_digest(major, packages, self.tool)):
        raise ValueError("Incomplete RPM transaction")
      return {"state": state, "plan": result["plan"],
              "details": [" ".join(row) for row in packages]}
    if (state in ("present", "installed") and isinstance(result.get("rpm"), str)
        and result["rpm"].strip()):
      return {"state": state, "home": result.get("home")}
    if state == "supported" and major == "discover":
      return {"state": state, "versions": result.get("versions"), "existing": result.get("existing", {})}
    raise ValueError("Invalid RPM result")


class YumProvider(RpmProvider):
  tool = "yum"
  interpreter = "/usr/bin/python"


class DnfProvider(RpmProvider):
  tool = "dnf"
  interpreter = "/usr/libexec/platform-python"


class ProviderError(Exception):
  """A diagnostic suitable for the operator."""


PROVIDERS = {"yum": YumProvider, "dnf": DnfProvider}
CONFIG = "/etc/ambari-agent/jdk-provider.conf"


def enabled_providers():
  # A request can only select a registered name explicitly allowed by this host.
  try:
    with open(CONFIG, opener=lambda path, flags: os.open(path, flags | os.O_NONBLOCK | os.O_NOFOLLOW)) as stream:
      info = fstat(stream.fileno())
      if not stat.S_ISREG(info.st_mode) or info.st_uid or info.st_mode & 0o022:
        raise ValueError("Unsafe provider configuration")
      names = [line.strip() for line in stream if line.strip()]
  except FileNotFoundError:
    names = ["yum"]
  if any(not re.fullmatch("[a-z][a-z0-9_-]{0,31}", name) or name not in PROVIDERS for name in names):
    raise ValueError("Unsupported JDK provider")
  return {name: PROVIDERS[name] for name in names}
