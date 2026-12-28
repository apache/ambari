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

# Run with the system Python that provides yum 3, independently of Agent Python.
import hashlib
import json
import os
import stat
import sys

NAMES = {"8": "java-1.8.0-openjdk-devel", "11": "java-11-openjdk-devel",
         "17": "java-17-openjdk-devel"}
POLICY = "/etc/ambari-agent/jdk-yum.sha256"


def approved():
  # Only the node administrator can approve tested RPMs, including dependencies.
  with os.fdopen(os.open(POLICY, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)) as stream:
    info = os.fstat(stream.fileno())
    if not stat.S_ISREG(info.st_mode) or info.st_uid or info.st_mode & 0o022:
      raise ValueError("Unsafe JDK package policy")
    return set(line.split()[0] for line in stream if line.strip())


def plan_digest(major, packages, tool="yum"):
  # Use identical serialization with the Agent and the system yum interpreter.
  payload = json.dumps([tool, major, packages], separators=(",", ":"))
  return hashlib.sha256(payload.encode("ascii")).hexdigest()


def transaction(major, members, allowed):
  from yum.constants import TS_INSTALL, TS_TRUEINSTALL
  packages = []
  for member in members:
    pkg = member.po
    if member.output_state not in (TS_INSTALL, TS_TRUEINSTALL):
      raise ValueError("Only new installations are allowed")
    kind, digest = pkg.returnIdSum()
    if not pkg.repo.gpgcheck or kind != "sha256" or digest not in allowed:
      raise ValueError("Unsigned source or unapproved package: %s" % pkg.name)
    packages.append([pkg.repoid, pkg.name, pkg.epoch, pkg.version, pkg.release, pkg.arch, digest])
  if not packages:
    raise ValueError("Empty transaction")
  packages.sort()
  return {"packages": packages, "plan": plan_digest(major, packages)}


def defaults():
  result = []
  for tool in ("java", "javac"):
    binary = "/usr/bin/" + tool
    if not os.path.exists(binary):
      result.append(None)
      continue
    mode = None
    path = "/var/lib/alternatives/" + tool
    if os.path.isfile(path):
      with open(path) as stream:
        mode = stream.readline().strip()
    result.append((os.path.realpath(binary), mode))
  return result


def defaults_changed(before, after):
  return any(old is not None and old != new for old, new in zip(before, after))


def local_homes(packages, inspect):
  homes = {}
  for major, name in NAMES.items():
    matches = list(packages(name))
    if len(matches) == 1:
      try:
        homes[major] = inspect(matches[0], "present")["home"]
      except ValueError:
        continue
  return homes


def installed(pkg, state):
  homes = [path[:-10] for path in pkg.filelist
           if path.startswith("/usr/lib/jvm/") and path.endswith("/bin/javac")]
  if len(homes) != 1 or not os.path.isfile(homes[0] + "/bin/javac") or not os.access(homes[0] + "/bin/javac", os.X_OK):
    raise ValueError("Check installed OpenJDK development package and compiler")
  return {"state": state, "home": homes[0], "rpm": str(pkg)}


def candidates_for(base, name, arch, allowed):
  return [p for p in base.pkgSack.searchNevra(name=name, arch=arch)
          if p.repo.gpgcheck and p.returnIdSum()[0] == "sha256" and p.returnIdSum()[1] in allowed]


def execute(base, major, plan):
  if major == "discover" and plan == "query":
    allowed = approved()
    versions = [key for key, name in NAMES.items()
                if candidates_for(base, name, os.uname()[4], allowed)]
    existing = local_homes(lambda n: base.rpmdb.searchNevra(name=n, arch=os.uname()[4]), installed)
    return {"state": "supported", "versions": sorted(versions, key=int), "existing": existing}
  name = NAMES[major]
  arch = os.uname()[4]
  present = base.rpmdb.searchNevra(name=name, arch=arch)
  if present:
    if len(present) != 1:
      raise ValueError("Multiple installed development packages")
    return installed(present[0], "present")
  allowed = approved()
  candidates = candidates_for(base, name, arch, allowed)
  if not candidates:
    raise ValueError("No approved %s in enabled signature-checking repositories" % name)
  target = max(candidates)
  if not base.install(po=target) or base.buildTransaction()[0] != 2:
    raise ValueError("Cannot resolve dependencies for %s" % name)
  preview = transaction(major, base.tsInfo.getMembers(), allowed)
  if plan == "query":
    return dict(preview, state="available")
  if plan != preview["plan"]:
    raise ValueError("Transaction changed. Query again")
  before = defaults()
  try:
    base.processTransaction()
  finally:
    if defaults_changed(before, defaults()):
      raise ValueError("System Java default changed. Inspect alternatives before retrying")
  matches = base.rpmdb.searchPkgTuple(target.pkgtup)
  if len(matches) != 1:
    raise ValueError("Installed package does not match selection")
  return installed(matches[0], "installed")


if __name__ == "__main__":
  output = os.fdopen(os.dup(1), "w")
  os.dup2(2, 1)
  try:
    import yum
    base = yum.YumBase()
    base.preconf.init_plugins = False
    base.doLock()
    try:
      result = execute(base, sys.argv[1], sys.argv[2])
    finally:
      base.close()
      base.doUnlock()
  except (ValueError, IOError) as error:
    result = {"error": str(error)}
  except Exception as error:
    result = {"error": "Check yum 3, repository, lock and package signatures (%s)" % type(error).__name__}
  result.update(schema=1, major=sys.argv[1], selection=sys.argv[2])
  output.write(json.dumps(result))
  output.close()
