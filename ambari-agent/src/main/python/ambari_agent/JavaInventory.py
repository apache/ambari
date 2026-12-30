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

import logging
import os
import re
import stat
from pathlib import Path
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
  except subprocess.TimeoutExpired:
    raise
  except (OSError, subprocess.SubprocessError):
    pass
  return None


def _installation(home, fallback=_el7_openjdk8):
  """Read release metadata without executing anything from the installation."""
  if not isinstance(home, str) or not re.fullmatch(r"/[a-zA-Z0-9_+./-]+", home):
    return None
  if os.path.normpath(home) != home or home.startswith("//"):
    return None
  for name in ("java", "javac"):
    tool = os.path.join(home, "bin", name)
    if not os.path.isfile(tool) or not os.access(tool, os.X_OK):
      return None
  release = os.path.join(home, "release")
  try:
    with open(release, "rb", opener=lambda path, flags: os.open(path, flags | os.O_NONBLOCK)) as stream:
      metadata = os.fstat(stream.fileno())
      if not stat.S_ISREG(metadata.st_mode) or metadata.st_mode & 0o022:
        return None
      data = stream.read(65537)
      if len(data) > 65536:
        return None
  except FileNotFoundError:
    major = None if os.path.lexists(release) else fallback(home)
    return {"home": home, "major": major} if major else None
  except OSError:
    return None

  versions = set(re.findall(rb'^JAVA_VERSION=([^\n]*)$', data.replace(b"\r\n", b"\n"), re.M))
  if len(versions) != 1:
    return None
  match = re.fullmatch(
    rb'"((?:1\.)?([1-9][0-9]{0,2})(?:[._+-][a-zA-Z0-9._+-]{1,96})?)"', versions.pop()
  )
  if not match:
    return None
  record = {"home": home, "major": int(match[2]), "version": match[1].decode("ascii")}
  vendor = re.search(rb'^IMPLEMENTOR="([^"\x00-\x1f]{1,128})"\r?$', data, re.M)
  if vendor:
    record["vendor"] = vendor[1].decode("utf-8", errors="replace")
  return record


def feature(home):
  """Return the locally verified JDK major version, or None."""
  try:
    record = _installation(home)
  except subprocess.TimeoutExpired:
    return None
  return record["major"] if record else None


def installed_jdks(roots=("/usr/lib/jvm", "/usr/java", "/opt/java", "/var/lib/ambari-agent/java"), extra=()):
  """Prefer configured homes and keep reports stable across directory reordering."""
  found = {}
  attempted = set()
  rpm_enabled = True

  def fallback(home):
    nonlocal rpm_enabled
    if rpm_enabled:
      try:
        return _el7_openjdk8(home)
      except subprocess.TimeoutExpired:
        rpm_enabled = False
        logging.getLogger(__name__).warning("RPM timed out; skipping RPM for this scan")
    return None

  def add(home):
    if home not in attempted:
      attempted.add(home)
      record = _installation(home, fallback)
      if record:
        java = Path(home, "bin", "java")
        try:
          for path in (java, java.resolve(strict=True)):
            for part in (path, *path.parents):
              info = part.stat()
              if info.st_uid or info.st_mode & 0o022:
                record["unsafePath"] = True
                break
        except (OSError, RuntimeError):
          record["unsafePath"] = True
        found[home] = record

  for home in extra[:64]:
    add(home)
  for root in roots:
    try:
      with os.scandir(root) as entries:
        for entry in sorted(entries, key=lambda item: item.path):
          if len(found) >= 64:
            break
          add(entry.path)
    except FileNotFoundError:
      continue
    except OSError as error:
      logging.getLogger(__name__).warning("Cannot scan JDK directory %s: %s", root, error)
      return None
  return [found[home] for home in sorted(found)]
