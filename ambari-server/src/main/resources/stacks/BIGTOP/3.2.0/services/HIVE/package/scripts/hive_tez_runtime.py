# Licensed to the Apache Software Foundation (ASF) under one or more
# contributor license agreements.  See the NOTICE file distributed with
# this work for additional information regarding copyright ownership.
# The ASF licenses this file to You under the Apache License, Version 2.0
# (the "License"); you may not use this file except in compliance with
# the License.  You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

from pathlib import Path
import hashlib
import os
import pwd
import tempfile
import time

from resource_management.libraries.providers.hdfs_resource import WebHDFSCallException

TEZ_DIR = "/bigtop/apps/3.6.0/tez"
COLLECTIONS = "commons-collections-3.2.2.jar"


def _sha256(stream):
  digest = hashlib.sha256()
  for block in iter(lambda: stream.read(1024 * 1024), b""):
    digest.update(block)
  return digest.digest()


def _status(web, target, user, length):
  try:
    result = web.run_command(
      target, "GETFILESTATUS", method="GET", assertable_result=False
    )
  except WebHDFSCallException as error:
    if error.status_code == "404" and error.get_exception_name() == "FileNotFoundException":
      return None
    raise
  item = result.get("FileStatus") if isinstance(result, dict) else None
  if not (
    isinstance(item, dict)
    and item.get("type") == "FILE"
    and item.get("pathSuffix") == ""
    and item.get("owner") == user
    and item.get("permission") in ("444", "644")
    and type(item.get("length")) is int and item["length"] == length
    and type(item.get("fileId")) is int and item["fileId"] > 0
    and type(item.get("modificationTime")) is int and item["modificationTime"] > 0
  ):
    raise ValueError(f"Unverified Tez resource metadata: {target}")
  return item["fileId"], item["modificationTime"]


def _publish(dfs, web, user, source):
  target = TEZ_DIR + "/" + source.name
  length = source.stat().st_size
  if not length:
    raise ValueError(f"Empty Tez runtime file: {source}")
  identity = _status(web, target, user, length)
  if identity is None:
    if dfs("-mkdir", "-p", TEZ_DIR):
      raise RuntimeError(f"Cannot prepare Tez resource directory: {TEZ_DIR}")
    # No -f. A concurrent HS2 may win the race; require the same readback
    # regardless of which uploader returned success.
    dfs("-put", str(source), target)
    for attempt in range(4):
      if attempt:
        time.sleep(2)
      identity = _status(web, target, user, length)
      if identity is not None:
        break
    else:
      raise RuntimeError(f"Cannot publish Tez runtime file: {target}")

  with tempfile.NamedTemporaryFile() as local, source.open("rb") as packaged:
    os.fchown(local.fileno(), pwd.getpwnam(user).pw_uid, -1)
    web.run_command(
      target, "OPEN", method="GET", file_to_put=local.name, assertable_result=False
    )
    if _sha256(local) != _sha256(packaged):
      raise ValueError(f"Tez resource digest mismatch: {target}")
  if identity != _status(web, target, user, length):
    raise ValueError(f"Tez resource changed during verification: {target}")


def configure_hive3_tez_java(params, server, hive, tez):
  # Tez containers are launched by YARN, not by the HiveServer2 JVM.
  # Keep this override in hiveserver2-site so standalone Tez jobs do not inherit it.
  override = getattr(params, "hive_java_override", None)
  if not override or override["version"] != 8:
    return
  for role in ("am", "task"):
    name = f"tez.{role}.launch.env"
    if name in server or name in hive:
      continue
    env = tez.get(name, "")
    if any(entry.partition("=")[0].strip() == "JAVA_HOME" for entry in env.split(",")):
      continue
    env = env.replace("{{hadoop_home}}", params.hadoop_home)
    server[name] = "JAVA_HOME=" + override["home"] + ("," + env if env else "")


def stage_tez_runtime(params, dfs, web):
  configs = params.config["configurations"]
  server = dict(configs["hiveserver2-site"])
  hive = configs.get("hive-site", {})
  tez = configs.get("tez-site", {})
  if params.stack_version_formatted_major == "3.3.0":
    configure_hive3_tez_java(params, server, hive, tez)
    return server
  if (
    params.stack_version_formatted_major != "3.6.0"
    or not params.default_fs.startswith("hdfs://")
    or str(params.sysprep_skip_copy_tarballs_hdfs).lower() == "true"
    or tez.get("tez.lib.uris") != "{{tez_lib_uris}}"
    or "tez.lib.uris" in hive
    or "tez.lib.uris" in server
  ):
    return server

  current = Path(params.stack_root) / "current"
  client = web()
  _publish(dfs, client, params.hdfs_user, current / "tez-client/lib/tez.tar.gz")
  # Hive 4 needs Commons Collections 3 on Tez workers. Localize the packaged
  # jar from HS2 rather than requiring a Hive installation on every NM.
  if not any("tez.aux.uris" in config for config in (tez, hive, server)):
    _publish(dfs, client, params.hdfs_user, current / "hive-client/lib" / COLLECTIONS)
    server["tez.aux.uris"] = TEZ_DIR + "/" + COLLECTIONS
  return server
