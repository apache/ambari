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

import re
import subprocess

from jdk_provider import ProviderError, enabled_providers

from ambari_agent.JavaInventory import feature
from resource_management import Script
from resource_management.core.exceptions import Fail


def valid_major(value):
  return isinstance(value, str) and re.fullmatch("[1-9][0-9]{0,2}", value)


def valid_plan(value):
  return isinstance(value, str) and re.fullmatch("[a-f0-9]{64}", value)


def execute(params, install):
  major = params.get("jdk_major")
  name = params.get("jdk_provider")
  plan = params.get("jdk_plan")
  if (install and (not valid_major(major) or not valid_plan(plan))) or (not install and plan is not None):
    raise ValueError("Invalid JDK request")
  tools = enabled_providers()
  result = {"schema": 2, "major": major, "selection": plan if install else "query"}
  if major == "providers" and name is None:
    return dict(result, state="providers", providers=list(tools))
  if not isinstance(name, str) or name not in tools:
    raise ProviderError("Select a JDK provider enabled on this host")
  provider = tools[name]()
  result["provider"] = name
  if major == "discover":
    versions = provider.capabilities()
    if (not isinstance(versions, list) or not all(valid_major(v) for v in versions)
        or len(versions) != len(set(versions))):
      raise ValueError("Invalid capabilities")
    return dict(result, state="supported", versions=versions)
  if not valid_major(major):
    raise ValueError("Invalid JDK version")
  response = provider.install(major, plan) if install else provider.preview(major)
  if not isinstance(response, dict) or "error" in response:
    raise ValueError("Invalid provider response")
  state = response.get("state")
  if not install and state == "available":
    details = response.get("details")
    if (not valid_plan(response.get("plan")) or not isinstance(details, list) or not details
        or not all(isinstance(item, str) and item.strip() for item in details)):
      raise ValueError("Incomplete preview")
    return dict(result, state=state, plan=response["plan"], details=details)
  if state != "present" and not (install and state == "installed"):
    raise ValueError("Unexpected provider state")
  home = response.get("home")
  if feature(home) != int(major):
    raise ProviderError("Check the installed JDK path and version")
  return dict(result, state=state, home=home)


class JdkQuery(Script):
  install = False

  def actionexecute(self, env):
    config = self.get_config()
    try:
      role = "jdk_install" if self.install else "jdk_query"
      if (config.get("role") != role or config.get("roleCommand") != "ACTIONEXECUTE"
          or not isinstance(config.get("commandParams"), dict)
          or config["commandParams"].get("script") != role + ".py"
          or not isinstance(config.get("roleParams"), dict)
          or not all(re.fullmatch("[1-9][0-9]*", str(config.get(key))) for key in ("taskId", "clusterId"))):
        raise ValueError("Invalid JDK action identity")
      result = execute(config["roleParams"], self.install)
    except ProviderError as error:
      result = {"schema": 2, "state": "failed", "error": str(error)}
    except (OSError, TypeError, ValueError, subprocess.CalledProcessError):
      result = {"schema": 2, "state": "failed", "error": "Check the JDK request and provider configuration"}
    if "error" in result and isinstance(config.get("roleParams"), dict):
      params = config["roleParams"]
      result.update(major=params.get("jdk_major"), provider=params.get("jdk_provider"),
                    selection=params.get("jdk_plan", "query"))
    self.put_structured_out({"jdk": result})
    if "error" in result:
      raise Fail(result["error"])


if __name__ == "__main__":
  JdkQuery().execute()
