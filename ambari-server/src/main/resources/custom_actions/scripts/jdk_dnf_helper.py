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

# EL8 provides DNF 4 through platform-python, separately from Agent Python.
import json
import os
import sys

from jdk_yum_helper import NAMES, approved, defaults, defaults_changed, local_homes, plan_digest


def checksum(pkg):
  import hawkey
  kind, value = pkg.chksum
  if not pkg.repo.gpgcheck or kind != hawkey.CHKSUM_SHA256:
    return None
  return value.hex()


def transaction(major, members, allowed):
  from dnf.transaction import PKG_INSTALL
  packages = []
  for member in members:
    if member.action != PKG_INSTALL:
      raise ValueError("Only new installations are allowed")
    pkg = member.pkg
    digest = checksum(pkg)
    if digest not in allowed:
      raise ValueError("Unsigned source or unapproved package: %s" % pkg.name)
    packages.append([pkg.reponame, pkg.name, str(pkg.epoch), pkg.version,
                     pkg.release, pkg.arch, digest])
  if not packages:
    raise ValueError("Empty transaction")
  packages.sort()
  return {"packages": packages, "plan": plan_digest(major, packages, "dnf")}


def installed(pkg, state):
  homes = [path[:-10] for path in pkg.files
           if path.startswith("/usr/lib/jvm/") and path.endswith("/bin/javac")]
  if len(homes) != 1 or not os.path.isfile(homes[0] + "/bin/javac") or not os.access(homes[0] + "/bin/javac", os.X_OK):
    raise ValueError("Check installed OpenJDK development package and compiler")
  return {"state": state, "home": homes[0], "rpm": str(pkg)}


def execute(major, selection):
  import dnf
  arch = os.uname().machine
  if major != "discover":
    with dnf.Base() as local:
      local.fill_sack(load_available_repos=False)
      matches = list(local.sack.query().installed().filter(name=NAMES[major], arch=arch))
      if matches:
        if len(matches) != 1:
          raise ValueError("Ambiguous installed JDK")
        return installed(matches[0], "present")

  allowed = approved()
  with dnf.Base() as base:
    base.conf.read()
    base.read_all_repos()
    base.fill_sack()
    available = base.sack.query().available().filter(arch=arch)

    def candidates(name):
      return [p for p in available.filter(name=name) if checksum(p) in allowed]

    if major == "discover":
      versions = [key for key, name in NAMES.items() if candidates(name)]
      existing = local_homes(lambda n: base.sack.query().installed().filter(name=n, arch=arch), installed)
      return {"state": "supported", "versions": sorted(versions, key=int), "existing": existing}
    choices = candidates(NAMES[major])
    if not choices:
      raise ValueError("No approved OpenJDK package in enabled DNF repositories")
    target = max(choices)
    base.package_install(target)
    base.resolve()
    preview = transaction(major, base.transaction, allowed)
    if selection == "query":
      return dict(preview, state="available")
    if selection != preview["plan"]:
      raise ValueError("Transaction changed. Query again")
    packages = list(base.transaction.install_set)
    base.download_packages(packages)
    for pkg in packages:
      if not pkg.verifyLocalPkg() or base.package_signature_check(pkg)[0]:
        raise ValueError("Check package signature and trusted keys: %s" % pkg.name)
    before = defaults()
    try:
      base.do_transaction()
    finally:
      if defaults_changed(before, defaults()):
        raise ValueError("System Java default changed. Inspect alternatives before retrying")
    with dnf.Base() as check:
      check.fill_sack(load_available_repos=False)
      matches = [p for p in check.sack.query().installed().filter(name=target.name)
                 if p.pkgtup == target.pkgtup]
      if len(matches) != 1:
        raise ValueError("Installed package does not match selection")
      return installed(matches[0], "installed")


if __name__ == "__main__":
  output = os.fdopen(os.dup(1), "w")
  os.dup2(2, 1)
  try:
    result = execute(sys.argv[1], sys.argv[2])
  except ValueError as error:
    result = {"error": str(error)}
  except Exception as error:
    result = {"error": "Check DNF 4, repositories and package signatures (%s)" % type(error).__name__}
  result.update(schema=1, major=sys.argv[1], selection=sys.argv[2])
  output.write(json.dumps(result))
  output.close()
