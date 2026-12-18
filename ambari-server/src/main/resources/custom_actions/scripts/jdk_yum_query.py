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
import subprocess

from ambari_agent.JavaInventory import feature
from resource_management import Script
from resource_management.core.exceptions import Fail


class JdkQuery(Script):
  install = False

  def actionexecute(self, env):
    config = self.get_config()
    params = config.get("roleParams") or config["commandParams"]
    major = params.get("jdk_major")
    plan = params.get("jdk_plan", "")
    if major not in ("8", "11", "17") or (self.install and not re.fullmatch("[a-f0-9]{64}", plan)):
      raise Fail("Invalid JDK request")
    helper = os.path.join(os.path.dirname(__file__), "jdk_yum_helper.py")
    selection = plan if self.install else "query"
    try:
      proc = subprocess.run(["/usr/bin/python", "-Es", helper, major, selection],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True)
      result = json.loads(proc.stdout)
      if (not isinstance(result, dict) or result.get("schema") != 1
          or result.get("selection") != selection or result.get("major") != major):
        raise ValueError("Unexpected response")
      if "error" not in result:
        if result.get("state") == "available" and not self.install:
          if not result.get("packages") or not re.fullmatch("[a-f0-9]{64}", result.get("plan", "")):
            raise ValueError("Incomplete transaction")
        elif (result.get("state") not in ("present", "installed") or not result.get("rpm")
              or feature(result.get("home")) != int(major)):
          result["error"] = "Check installed Java executable and release version"
    except (OSError, TypeError, ValueError, subprocess.CalledProcessError):
      result = {"error": "Check system Python and yum 3 availability"}
    if "error" in result:
      result["state"] = "failed"
    self.put_structured_out({"jdk_yum": result})
    if "error" in result:
      raise Fail(result["error"])


if __name__ == "__main__":
  JdkQuery().execute()
