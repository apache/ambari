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
"""Pure validation for managed service Java selections; no install side effects."""
import copy
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import posixpath
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
import urllib.request
from urllib.parse import urlsplit
import uuid


class JavaRuntimeValidationError(ValueError):
  def __init__(self, code, message):
    self.code = code
    super().__init__(message)


def _fail(code, message):
  raise JavaRuntimeValidationError(code, message)


def _object(value, code):
  if not isinstance(value, dict):
    _fail(code, "Expected an object")
  return value


def _text(value, code):
  if not isinstance(value, str) or not value or value != value.strip():
    _fail(code, "Expected a nonempty string without surrounding whitespace")
  return value


def _document(value, code):
  if isinstance(value, str):
    try:
      value = json.loads(value)
    except ValueError:
      _fail(code, "Invalid JSON")
  _object(value, code)
  if type(value.get("schema_version")) is not int or value["schema_version"] != 1:
    _fail(code, "Unsupported schema_version")
  return value


def normalize_architecture(value):
  aliases = {"amd64": "x86_64", "x86_64": "x86_64",
             "arm64": "aarch64", "aarch64": "aarch64"}
  if not isinstance(value, str) or value not in aliases:
    _fail("PLATFORM_UNSUPPORTED", "Unsupported Java target architecture")
  return aliases[value]


def _archive_path(value):
  _text(value, "CATALOG_INVALID")
  path = PurePosixPath(value)
  if path.is_absolute() or "\\" in value or ":" in value or any(
    part in ("", ".", "..") for part in value.split("/")
  ):
    _fail("CATALOG_INVALID", "Unsafe archive path")
  return value


def validate_catalog(value):
  """Return a detached validated catalog, rejecting ambiguous artifact targets."""
  catalog = copy.deepcopy(_document(value, "CATALOG_INVALID"))
  _text(catalog.get("catalog_revision"), "CATALOG_INVALID")
  runtimes = {}
  for name in ("runtimes", "artifacts", "compatibility"):
    if not isinstance(catalog.get(name), list):
      _fail("CATALOG_INVALID", "Catalog collections must be lists")
  for runtime in catalog["runtimes"]:
    _object(runtime, "CATALOG_INVALID")
    key = _text(runtime.get("runtime_id"), "CATALOG_INVALID")
    if key in runtimes:
      _fail("CATALOG_INVALID", "Duplicate runtime_id")
    major = runtime.get("feature_version")
    if type(major) is not int or major < 1:
      _fail("CATALOG_INVALID", "Invalid Java feature version")
    for field in ("vendors", "releases"):
      if not isinstance(runtime.get(field), list) or not runtime[field]:
        _fail("CATALOG_INVALID", "Runtime needs explicit vendors and releases")
      for item in runtime[field]:
        _text(item, "CATALOG_INVALID")
    runtimes[key] = runtime
  ids, targets = set(), set()
  for artifact in catalog["artifacts"]:
    _object(artifact, "CATALOG_INVALID")
    for field in ("artifact_id", "runtime_id", "os_family", "architecture",
                  "release", "vendor", "download_url"):
      _text(artifact.get(field), "CATALOG_INVALID")
    key = artifact["artifact_id"]
    runtime = runtimes.get(artifact["runtime_id"])
    if key in ids or runtime is None:
      _fail("CATALOG_INVALID", "Duplicate artifact or unknown runtime")
    ids.add(key)
    try:
      artifact["architecture"] = normalize_architecture(artifact["architecture"])
    except JavaRuntimeValidationError:
      _fail("CATALOG_INVALID", "Invalid artifact architecture")
    target = (artifact["runtime_id"], artifact["os_family"], artifact["architecture"])
    if target in targets:
      _fail("CATALOG_INVALID", "Ambiguous artifact target")
    targets.add(target)
    if artifact["vendor"] not in runtime["vendors"] or artifact["release"] not in runtime["releases"]:
      _fail("CATALOG_INVALID", "Artifact does not satisfy runtime policy")
    if not isinstance(artifact.get("sha256"), str) or not re.fullmatch(r"[0-9a-fA-F]{64}", artifact["sha256"]):
      _fail("CATALOG_INVALID", "Invalid SHA-256")
    artifact["sha256"] = artifact["sha256"].lower()
    _archive_path(artifact.get("archive_name"))
    if "/" in artifact["archive_name"]:
      _fail("CATALOG_INVALID", "archive_name must be a basename")
    _archive_path(artifact.get("archive_root"))
    try:
      url = urlsplit(artifact["download_url"])
      if url.scheme not in ("https", "http", "file") or url.username or url.password or url.fragment:
        raise ValueError()
      if url.scheme != "file" and not url.hostname:
        raise ValueError()
      if url.scheme == "file" and (url.netloc or not url.path.startswith("/")):
        raise ValueError()
    except ValueError:
      _fail("CATALOG_INVALID", "Invalid artifact URL")
  for rule in catalog["compatibility"]:
    _object(rule, "CATALOG_INVALID")
    for field in ("stack_name", "stack_version", "service", "service_version",
                  "runtime_id", "os_family", "architecture"):
      _text(rule.get(field), "CATALOG_INVALID")
    if rule["runtime_id"] not in runtimes:
      _fail("CATALOG_INVALID", "Compatibility references unknown runtime")
    rule["architecture"] = normalize_architecture(rule["architecture"])
  return catalog


def resolve_service_runtime(catalog, policy, context, legacy_overrides=None):
  """Resolve a managed intent for one service host; None preserves legacy mode."""
  if policy is None or policy == "":
    return None
  policy = _document(policy, "POLICY_INVALID")
  catalog = validate_catalog(catalog)
  _object(context, "POLICY_INVALID")
  fields = ("stack_name", "stack_version", "service", "service_version", "os_family", "architecture")
  for field in fields:
    _text(context.get(field), "POLICY_INVALID")
  context = dict(context, architecture=normalize_architecture(context["architecture"]))
  default = _object(policy.get("cluster_default"), "POLICY_INVALID")
  default_id = _text(default.get("runtime_id"), "POLICY_INVALID")
  services = _object(policy.get("services"), "POLICY_INVALID")
  selected = _object(services.get(context["service"], {"mode": "cluster_default"}), "POLICY_INVALID")
  if selected.get("mode") == "cluster_default":
    runtime_id = default_id
  elif selected.get("mode") == "runtime":
    runtime_id = _text(selected.get("runtime_id"), "POLICY_INVALID")
  else:
    _fail("POLICY_INVALID", "Unknown service Java selection mode")
  runtime = next((r for r in catalog["runtimes"] if r["runtime_id"] == runtime_id), None)
  if runtime is None:
    _fail("POLICY_INVALID", "Unknown selected runtime")
  if legacy_overrides:
    if isinstance(legacy_overrides, str):
      try:
        legacy_overrides = json.loads(legacy_overrides)
      except ValueError:
        _fail("OVERRIDE_CONFLICT", "Invalid legacy override mapping")
    _object(legacy_overrides, "OVERRIDE_CONFLICT")
    names = {context["service"].upper(), str(context.get("component", "")).upper()}
    if any(str(key).upper() in names for key in legacy_overrides):
      _fail("OVERRIDE_CONFLICT", "Resolve existing manual override before managed selection")
  if not any(all(rule[field] == context[field] for field in fields)
             and rule["runtime_id"] == runtime_id for rule in catalog["compatibility"]):
    _fail("PLATFORM_UNSUPPORTED", "Service runtime/platform combination is not declared compatible")
  artifact = next((a for a in catalog["artifacts"] if a["runtime_id"] == runtime_id
                   and a["os_family"] == context["os_family"]
                   and a["architecture"] == context["architecture"]), None)
  if artifact is None:
    _fail("ARTIFACT_MISSING", "No approved artifact for the selected runtime and host")
  return {"schema_version": 1, "catalog_revision": catalog["catalog_revision"],
          "runtime": copy.deepcopy(runtime), "artifact": copy.deepcopy(artifact),
          "selection": copy.deepcopy(selected)}


def validate_runtime_observation(observation, probe_id, home, expected):
  """Accept only the current probe's structured JVM properties and home."""
  value = _document(observation, "RUNTIME_MISMATCH")
  if value.get("probe_id") != probe_id:
    _fail("RESULT_IDENTITY_MISMATCH", "Java probe identity does not match")
  feature = value.get("feature_version")
  if type(feature) is not int or feature != expected["feature_version"]:
    _fail("RUNTIME_MISMATCH", "Java feature version does not match")
  for field, choices in (("vendor", "vendors"), ("release", "releases")):
    _text(value.get(field), "RUNTIME_MISMATCH")
    if value[field] not in expected[choices]:
      _fail("RUNTIME_MISMATCH", "Java " + field + " is not approved")
  observed_arch = normalize_architecture(value.get("architecture"))
  if observed_arch != normalize_architecture(expected["architecture"]):
    _fail("RUNTIME_MISMATCH", "Java architecture does not match host target")
  observed_home = Path(_text(value.get("java_home"), "RUNTIME_MISMATCH"))
  candidate = Path(home).resolve()
  # Java 8 reports a JDK's embedded jre as java.home.
  if not observed_home.is_absolute() or observed_home.resolve() not in (
    candidate, (candidate / "jre").resolve()
  ):
    _fail("RUNTIME_MISMATCH", "Java probe executed from another home")
  result = copy.deepcopy(value)
  result["resolved_home"] = str(candidate)
  result["architecture"] = observed_arch
  return result


def probe_java_home(home, probe_jar, expected, timeout=15, cancel_event=None):
  """Probe an administrator-trusted candidate with a bounded subprocess."""
  home = Path(home).resolve()
  executable = home / "bin" / ("java.exe" if os.name == "nt" else "java")
  if not executable.is_file() or not os.access(str(executable), os.X_OK):
    _fail("JAVA_NOT_EXECUTABLE", "No executable Java at " + str(executable))
  jar = Path(probe_jar).resolve()
  if not jar.is_file():
    _fail("JAVA_NOT_EXECUTABLE", "Java probe JAR is not installed")
  if type(timeout) not in (int, float) or timeout <= 0:
    _fail("POLICY_INVALID", "Probe timeout must be positive")
  if cancel_event is not None and cancel_event.is_set():
    _fail("PREPARATION_CANCELLED", "Java probe was cancelled")
  probe_id = uuid.uuid4().hex
  environment = dict(os.environ)
  for key in ("JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "JDK_JAVA_OPTIONS", "CLASSPATH"):
    environment.pop(key, None)
  try:
    process = subprocess.Popen([str(executable), "-cp", str(jar),
                                "org.apache.ambari.tools.java.JavaRuntimeProbe", probe_id],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               env=environment)
  except OSError:
    _fail("JAVA_NOT_EXECUTABLE", "Cannot execute Java at " + str(executable))
  deadline = time.monotonic() + timeout
  try:
    while True:
      if cancel_event is not None and cancel_event.is_set():
        _fail("PREPARATION_CANCELLED", "Java probe was cancelled")
      remaining = deadline - time.monotonic()
      if remaining <= 0:
        _fail("PREPARATION_TIMEOUT", "Java probe timed out")
      try:
        stdout, stderr = process.communicate(timeout=min(remaining, 0.1))
        break
      except subprocess.TimeoutExpired:
        continue
    if process.returncode != 0 or len(stdout) > 16384:
      _fail("RUNTIME_MISMATCH", "Java probe failed or returned excessive output")
    try:
      observation = stdout.decode("utf-8")
    except UnicodeDecodeError:
      _fail("RUNTIME_MISMATCH", "Java probe did not return UTF-8 JSON")
    return validate_runtime_observation(observation, probe_id, home, expected)
  finally:
    if process.poll() is None:
      process.kill()
      process.communicate()


def find_existing_runtime(candidates, trusted_roots, probe_jar, expected,
                          timeout=15, cancel_event=None):
  """Try only bounded, trusted homes. Never modify an existing installation."""
  roots = [Path(root).resolve() for root in trusted_roots]
  deadline = time.monotonic() + timeout
  seen, failures = set(), []
  for candidate in candidates:
    _check_deadline(deadline, cancel_event)
    home = Path(candidate).resolve()
    if home in seen:
      continue
    seen.add(home)
    if len(seen) > 128:
      _fail("POLICY_INVALID", "Too many candidate Java homes")
    if not any(home == root or root in home.parents for root in roots):
      failures.append({"home": str(home), "error_code": "POLICY_INVALID"})
      continue
    if not home.is_dir():
      continue
    if os.name != "nt" and home.stat().st_mode & 0o022:
      failures.append({"home": str(home), "error_code": "POLICY_INVALID"})
      continue
    try:
      observation = probe_java_home(home, probe_jar, expected,
                                     max(0.001, deadline - time.monotonic()), cancel_event)
      return {"source": "EXISTING", "observation": observation, "rejected": failures}
    except JavaRuntimeValidationError as error:
      if error.code in ("PREPARATION_CANCELLED", "PREPARATION_TIMEOUT"):
        raise
      failures.append({"home": str(home), "error_code": error.code})
  return {"source": None, "observation": None, "rejected": failures}


def _check_deadline(deadline, cancel_event):
  if cancel_event is not None and cancel_event.is_set():
    _fail("PREPARATION_CANCELLED", "Java preparation was cancelled")
  if time.monotonic() >= deadline:
    _fail("PREPARATION_TIMEOUT", "Java preparation timed out")


@contextmanager
def _installation_lock(path, deadline, cancel_event):
  if os.name != "posix":
    _fail("PLATFORM_UNSUPPORTED", "Managed Java installation requires POSIX locks")
  import fcntl
  descriptor = os.open(str(path), os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
  try:
    while True:
      _check_deadline(deadline, cancel_event)
      try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        break
      except BlockingIOError:
        time.sleep(0.05)
    yield
  finally:
    os.close(descriptor)
  # The lock inode must remain: unlinking it permits concurrent lock domains.


def _download_archive(artifact, destination, deadline, cancel_event, max_bytes):
  digest, size = hashlib.sha256(), 0
  opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
  try:
    _check_deadline(deadline, cancel_event)
    with opener.open(artifact["download_url"], timeout=min(10, deadline - time.monotonic())) as source:
      with destination.open("xb") as output:
        while True:
          _check_deadline(deadline, cancel_event)
          chunk = source.read(1024 * 1024)
          if not chunk:
            break
          size += len(chunk)
          if size > max_bytes:
            _fail("DOWNLOAD_FAILED", "Java archive exceeds configured size limit")
          digest.update(chunk)
          output.write(chunk)
  except JavaRuntimeValidationError:
    raise
  except (OSError, ValueError):
    _fail("DOWNLOAD_FAILED", "Cannot download approved Java archive")
  if digest.hexdigest() != artifact["sha256"]:
    _fail("CHECKSUM_MISMATCH", "Java archive checksum does not match")


def _extract_archive(archive_path, destination, archive_root, deadline,
                     cancel_event, max_bytes):
  """Extract regular entries before internal links; never use extractall."""
  prefix = archive_root + "/"
  try:
    with tarfile.open(str(archive_path), "r:gz") as archive:
      entries, names, total = [], set(), 0
      for member in archive:
        _check_deadline(deadline, cancel_event)
        name = member.name.rstrip("/")
        while name.startswith("./"):
          name = name[2:]
        if (not name or name.startswith("/") or "\\" in name or ":" in name
            or any(p in ("", ".", "..") for p in name.split("/"))
            or (name != archive_root and not name.startswith(prefix))):
          _fail("ARCHIVE_UNSAFE", "Java archive contains an unsafe path")
        if name in names or len(entries) >= 200000:
          _fail("ARCHIVE_UNSAFE", "Duplicate or excessive Java archive entries")
        names.add(name)
        if not (member.isfile() or member.isdir() or member.issym() or member.islnk()):
          _fail("ARCHIVE_UNSAFE", "Java archive contains a special file")
        total += member.size
        if member.size < 0 or total > max_bytes:
          _fail("ARCHIVE_UNSAFE", "Java archive exceeds expanded size limit")
        if member.issym() or member.islnk():
          link = member.linkname
          target = posixpath.normpath(posixpath.join(posixpath.dirname(name), link)
                                     if member.issym() else link)
          if (link.startswith("/") or "\\" in link or ":" in link
              or (target != archive_root and not target.startswith(prefix))):
            _fail("ARCHIVE_UNSAFE", "Java archive link escapes its root")
        entries.append((member, name))
      # A regular entry must never have a link or non-directory ancestor.
      by_name = {name: member for member, name in entries}
      for member, name in entries:
        for parent in PurePosixPath(name).parents:
          entry = by_name.get(str(parent))
          if entry is not None and not entry.isdir():
            _fail("ARCHIVE_UNSAFE", "Java archive writes through a non-directory")
      for member, name in entries:
        _check_deadline(deadline, cancel_event)
        target = destination / name
        if member.isdir():
          target.mkdir(parents=True, exist_ok=True, mode=0o755)
        elif member.isfile():
          target.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
          source = archive.extractfile(member)
          if source is None:
            _fail("ARCHIVE_UNSAFE", "Java archive file has no data")
          with source, target.open("xb") as output:
            while True:
              _check_deadline(deadline, cancel_event)
              data = source.read(1024 * 1024)
              if not data:
                break
              output.write(data)
          target.chmod(member.mode & 0o755)
      for member, name in entries:
        _check_deadline(deadline, cancel_event)
        target = destination / name
        if member.issym() or member.islnk():
          target.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
          if member.issym():
            target.symlink_to(member.linkname)
          else:
            source = destination / posixpath.normpath(member.linkname)
            if not source.is_file() or source.is_symlink():
              _fail("ARCHIVE_UNSAFE", "Java archive hard link has no regular target")
            os.link(str(source), str(target))
  except JavaRuntimeValidationError:
    raise
  except (OSError, ValueError, tarfile.TarError):
    _fail("ARCHIVE_UNSAFE", "Cannot safely extract Java archive")


def prepare_managed_runtime(resolution, install_root, probe_jar, timeout=300,
                            cancel_event=None, max_download_bytes=1024 ** 3,
                            max_expanded_bytes=4 * 1024 ** 3):
  """Prepare a pinned artifact under an administrator-controlled install root."""
  if type(timeout) not in (int, float) or timeout <= 0:
    _fail("POLICY_INVALID", "Preparation timeout must be positive")
  for limit in (max_download_bytes, max_expanded_bytes):
    if type(limit) is not int or limit <= 0:
      _fail("POLICY_INVALID", "Archive limits must be positive integers")
  checked = validate_catalog({"schema_version": 1, "catalog_revision": resolution["catalog_revision"],
                              "runtimes": [resolution["runtime"]],
                              "artifacts": [resolution["artifact"]], "compatibility": []})
  artifact = checked["artifacts"][0]
  if normalize_architecture(artifact["architecture"]) != normalize_architecture(platform.machine()):
    _fail("PLATFORM_UNSUPPORTED", "Java artifact architecture does not match this host")
  identity = artifact.get("artifact_id")
  if not isinstance(identity, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", identity):
    _fail("CATALOG_INVALID", "Unsafe artifact identity")
  # Include the hash in the destination so replacing catalog bytes cannot
  # overwrite a runtime which another service still uses.
  parent = Path(install_root)
  if not parent.is_absolute() or parent.is_symlink():
    _fail("POLICY_INVALID", "Managed Java root must be an absolute non-symlink path")
  parent.mkdir(parents=True, exist_ok=True, mode=0o755)
  parent = parent.resolve()
  if parent.stat().st_mode & 0o022:
    _fail("POLICY_INVALID", "Managed Java root is writable by other users")
  target = parent / (identity + "-" + artifact["sha256"])
  expected = dict(resolution["runtime"], architecture=artifact["architecture"])
  marker_name = ".ambari-java-runtime.json"
  metadata = {"schema_version": 1, "artifact_id": identity,
              "sha256": artifact["sha256"], "runtime_id": artifact["runtime_id"]}
  deadline = time.monotonic() + timeout
  with _installation_lock(parent / (target.name + ".lock"), deadline, cancel_event):
    _check_deadline(deadline, cancel_event)
    if target.exists() or target.is_symlink():
      if target.is_symlink() or not target.is_dir():
        _fail("RUNTIME_MISMATCH", "Managed Java destination is not a directory")
      try:
        marker = json.loads((target / marker_name).read_text())
      except (OSError, ValueError):
        _fail("RUNTIME_MISMATCH", "Existing Java installation has no valid marker")
      if marker != metadata:
        _fail("RUNTIME_MISMATCH", "Existing Java installation has another artifact identity")
      observation = probe_java_home(target, probe_jar, expected,
                                     max(0.001, deadline - time.monotonic()), cancel_event)
      return {"source": "EXISTING", "observation": observation, "artifact_id": identity}
    staging = Path(tempfile.mkdtemp(prefix=".java-stage-", dir=str(parent)))
    try:
      archive = staging / "archive.tar.gz"
      _download_archive(artifact, archive, deadline, cancel_event, max_download_bytes)
      extracted = staging / "extracted"
      extracted.mkdir()
      _extract_archive(archive, extracted, artifact["archive_root"], deadline,
                       cancel_event, max_expanded_bytes)
      home = extracted / artifact["archive_root"]
      if not home.is_dir() or home.is_symlink():
        _fail("ARCHIVE_UNSAFE", "Archive root is not a regular directory")
      probe_java_home(home, probe_jar, expected,
                      max(0.001, deadline - time.monotonic()), cancel_event)
      marker = home / marker_name
      if marker.exists() or marker.is_symlink():
        _fail("ARCHIVE_UNSAFE", "Java archive contains a reserved installation marker")
      with marker.open("x") as stream:
        json.dump(metadata, stream, sort_keys=True)
        stream.flush()
        os.fsync(stream.fileno())
      _check_deadline(deadline, cancel_event)
      os.rename(str(home), str(target))
      try:
        observation = probe_java_home(target, probe_jar, expected,
                                       max(0.001, deadline - time.monotonic()), cancel_event)
      except BaseException:
        # This invocation just published it while holding the target lock.
        shutil.rmtree(str(target))
        raise
      return {"source": "MANAGED_INSTALL", "observation": observation, "artifact_id": identity}
    finally:
      shutil.rmtree(str(staging))
