# Licensed to the Apache Software Foundation (ASF) under one or more
# contributor license agreements. See the NOTICE file distributed with
# this work for additional information regarding copyright ownership.
# The ASF licenses this file to You under the Apache License, Version 2.0
# (the "License"); you may not use this file except in compliance with
# the License. You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Shared validation and workflow invariants. Only fixed error codes go to stdout."""
import hashlib
import json
import os
import re
import stat
import time
from pathlib import Path

SOURCE = "3.0.0"
PROTOCOL = 2
ROLLBACK_SECONDS = 1800
TARGET = "3.1.0"
TABLES = sorted(["board", "board_payload", "chart_share", "datasource", "mpack_record"])
ROOT = Path("/var/lib/ambari-upgrade")
NAME = r"[a-z][a-z0-9_]{0,30}"
HOST = r"[a-z0-9](?:[a-z0-9.-]{0,250}[a-z0-9])?"
HEX = r"[0-9a-f]{64}"


class Refused(Exception):
    """An operation cannot be proven safe or successful."""


def require(condition, code):
    if not condition:
        raise Refused(code)


def matches(pattern, value):
    return type(value) is str and re.fullmatch(pattern, value) is not None


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def checksum(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def unique(pairs):
    value = dict(pairs)
    require(len(value) == len(pairs), "duplicate_json_key")
    return value


def decode(data):
    return json.loads(data, object_pairs_hook=unique)


def protected(path, directory=False):
    info = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    require(expected(info.st_mode) and info.st_uid == os.geteuid()
            and not info.st_mode & 0o077 and path.resolve() == path.absolute(),
            "unprotected_path")
    return path


def exclusive(path, obj):
    with path.open("xb") as stream:
        stream.write(canonical(obj))
        stream.flush()
        os.fsync(stream.fileno())
    sync(path.parent)


def sync(folder):
    fd = os.open(folder, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def validate(spec):
    require(type(spec) is dict and set(spec) == {
        "schema", "run", "cluster", "server", "nodes", "artifacts", "database", "jdk", "api"
    }, "plan_fields")
    require(type(spec["schema"]) is int and spec["schema"] == 1
            and matches(r"[a-z][a-z0-9]{5,23}", spec["run"]), "plan_version_or_run")
    require(matches(r"[a-zA-Z0-9_-]{1,100}", spec["cluster"]), "cluster_name")
    require(matches(r"/[a-zA-Z0-9/_+.-]+", spec["jdk"]) and ".." not in spec["jdk"], "jdk_path")
    require(matches(r"https?://(?:localhost|127\.0\.0\.1|[a-z0-9.-]+):[0-9]{1,5}", spec["api"])
            and (spec["api"].startswith("https://") or
                 spec["api"].split(":")[1] in ("//localhost", "//127.0.0.1")), "api_tls_required")
    db = spec["database"]
    require(set(db) == {"name", "schema", "owner", "port"} and
            all(matches(NAME, db[key]) for key in ("name", "schema", "owner"))
            and db["name"] not in ("postgres", "template0", "template1")
            and type(db["port"]) is int and 1 <= db["port"] <= 65535, "database_fields")
    nodes = spec["nodes"]
    require(type(nodes) is list and nodes, "nodes_required")
    for node in nodes:
        require(set(node) == {"host", "host_id", "identity", "container", "mounts"}
                and matches(HOST, node["host"]) and matches(HEX, node["identity"])
                and matches(HEX, node["container"]) and matches(HEX, node["mounts"])
                and type(node["host_id"]) is int and node["host_id"] > 0, "node_fields")
    for key in ("host", "container", "host_id"):
        require(len({n[key] for n in nodes}) == len(nodes), "duplicate_node")
    require(spec["server"] in {n["host"] for n in nodes}, "unknown_server")
    packages = spec["artifacts"]
    require(set(packages) == {"server", "agent"}, "artifact_roles")
    for pair in packages.values():
        require(set(pair) == {"old", "new"} and pair["old"] != pair["new"]
                and all(matches(HEX, value) for value in pair.values()), "artifact_digest")
    return spec


def check_db(spec, snapshot, version, previous=None):
    require(snapshot["version"] == version and snapshot["name"] == spec["database"]["name"],
            "schema_version_or_name")
    require(snapshot["clusters"] == [spec["cluster"]], "cluster_binding")
    require(snapshot["hosts"] == sorted([[n["host_id"], n["host"]] for n in spec["nodes"]]),
            "database_host_mapping")
    require(snapshot["roles"] and snapshot["config"] and snapshot["accounts"], "empty_baseline")
    require(snapshot["tables"] == (TABLES if version == TARGET else []), "partial_schema")
    if previous is not None:
        for key in ("oid", "hosts", "memberships", "roles", "accounts", "clusters", "owner"):
            require(snapshot[key] == previous[key], "metadata_changed")
        require(set(previous["config"]).issubset(snapshot["config"]), "lost_config_history")


def rollback_open(activated):
    return type(activated) is int and 0 < activated <= time.time() < activated + ROLLBACK_SECONDS


def check_rollback(expected, live, activated):
    require(rollback_open(activated), "rollback_window_closed")
    fields = {"name", "oid", "owner", "grants", "version", "clusters", "hosts", "memberships", "roles",
              "accounts", "permissions", "config", "active", "requests", "pending", "tables"}
    require(type(expected) is dict and fields <= expected.keys()
            and expected["version"] == TARGET and expected["pending"] == 0
            and live == expected, "rollback_database_changed")


def same_restore(original, restored):
    require(original["oid"] != restored["oid"] and original["name"] != restored["name"],
            "original_not_a_copy")
    ignore = {"oid", "name"}
    require({k: v for k, v in original.items() if k not in ignore}
            == {k: v for k, v in restored.items() if k not in ignore}, "restore_mismatch")


def heartbeat(previous, current, now_ms):
    require(type(current) is dict and current["host_name"] == previous["host_name"],
            "foreign_host")
    for field in ("last_registration_time", "last_heartbeat_time"):
        require(type(current[field]) is int and type(previous[field]) is int, "invalid_clock")
    return (current["host_state"] == "HEALTHY"
            and current["last_registration_time"] > previous["last_registration_time"]
            and current["last_heartbeat_time"] > previous["last_heartbeat_time"]
            and 0 <= now_ms - current["last_heartbeat_time"] <= 180000)
