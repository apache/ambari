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

"""Versioned, local-root node protocol for Ambari management operations."""
import base64
import fcntl
import http.client
import os
import ssl
from urllib.parse import urlsplit

from contract import (ROOT, SOURCE, TARGET, Refused, check_db, decode, digest, matches, protected,
                      require, validate)
from contract import PROTOCOL
from node import Node, SERVER_CA, checksum, db_endpoint, identity, run, stopped, verify_identity


def hosts(spec):
    auth = decode(protected(ROOT / "access.json").read_bytes())
    endpoint = urlsplit(spec["api"])
    require(endpoint.hostname in ("127.0.0.1", "localhost", spec["server"]), "foreign_api")
    if endpoint.scheme == "https":
        conn = http.client.HTTPSConnection(endpoint.hostname, endpoint.port, timeout=10,
                                             context=ssl.create_default_context())
    else:
        conn = http.client.HTTPConnection(endpoint.hostname, endpoint.port, timeout=10)
    # Direct connection only. Never follow a redirect with a privileged credential.
    value = base64.b64encode((auth["username"] + ":" + auth["password"]).encode()).decode()
    try:
        fields = ["host_name", "host_state", "last_registration_time", "last_heartbeat_time"]
        url = "/api/v1/clusters/" + spec["cluster"] + "/hosts?fields=" + ",".join("Hosts/" + f for f in fields)
        conn.request("GET", url, headers={"Authorization": "Basic " + value})
        response = conn.getresponse()
        require(response.status == 200, "api_status")
        rows = decode(response.read())["items"]
        result = {r["Hosts"]["host_name"]: {k: r["Hosts"].get(k) for k in fields} for r in rows}
        require(len(rows) == len(result) and set(result) == {n["host"] for n in spec["nodes"]},
                "api_membership")
        return result
    finally:
        conn.close()


def execute(node, op, options):
    if op == "probe":
        return node.before()
    if op == "hosts":
        require(node.server, "server_only")
        return hosts(node.spec)
    if op in ("stop-agent", "stop-server"):
        is_server = op == "stop-server"
        require(not is_server or node.server, "server_only")
        try:
            stopped(is_server)
        except Refused as exc:
            if is_server:
                require(str(exc) == "server_running", "server_state_unconfirmed")
            run(["ambari-server" if is_server else "ambari-agent", "stop"], code="stop_failed")
            stopped(is_server)
        if is_server:
            node.db.idle()
        return True
    if op == "backup":
        return node.backup(options["baseline"])
    if op == "offline":
        stopped(node.server)
        return True
    if op == "source-check":
        from node import endpoint, identity_files, rpm
        baseline = options["baseline"]
        stopped(node.server)
        endpoint(node.spec)
        require(identity_files() == baseline["agent_identity"], "source_keys_changed")
        for role in node.roles:
            require(rpm(role) == baseline["packages"][role]["old"], "source_package_changed")
        if node.server:
            db_endpoint(node.spec)
            node.db.idle()
            require(node.db.snapshot() == baseline["database"] and
                    checksum(SERVER_CA) == baseline["ca"], "source_database_changed")
        return True
    baseline = node.verify(options["seal"])
    if op == "verify":
        return True
    if op in ("migrate", "server-start", "switch", "database"):
        require(node.server, "server_only")
        if op == "migrate":
            return node.migrate(baseline)
        db_endpoint(node.spec)
        if op == "switch":
            stopped(True)
            return node.db.switch(baseline["database"], options["oid"],
                                  options["expected"], options["activated"])
        new = options["version"] == "new"
        snapshot = node.db.snapshot()
        check_db(node.spec, snapshot, TARGET if new else SOURCE,
                 baseline["database"] if new else None)
        require(snapshot["oid"] == options["oid"] and checksum(SERVER_CA) == baseline["ca"],
                "wrong_server")
        if op == "server-start":
            from node import rpm
            stopped(True)
            node.db.idle()
            require(rpm("server") == baseline["packages"]["server"][options["version"]],
                    "server_rpm")
            require(snapshot == options["expected"] and node.db.snapshot() == snapshot,
                    "pre_start_drift")
            db_endpoint(node.spec)
            run(["ambari-server", "start"], code="start_server")
        return snapshot
    if op == "prepare-agent":
        return node.prepare_agent(baseline, options["ca"])
    if op == "agent-start":
        return node.launch_agent(baseline, options["version"], options["ca"])
    if op == "agent-trust":
        return verify_identity(baseline["agent_identity"], options["ca"])
    if op == "stage-restore":
        return node.stage(baseline)
    if op == "restore":
        return node.restore(baseline)
    require(False, "unknown_operation")


def respond(request):
    require(os.geteuid() == 0 and request["schema"] == PROTOCOL, "root_and_protocol_required")
    nonce = request["nonce"]
    require(matches("[a-f0-9]{32}", nonce), "bad_nonce")
    if request["op"] == "identity":
        result = identity()
    else:
        spec = validate(request["plan"])
        target = request["target"]
        require(target in spec["nodes"], "unbound_target")
        node = Node(spec, target)
        # Lock the directory, so read-only preflight creates no files.
        fd = os.open(ROOT, os.O_DIRECTORY | os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = execute(node, request["op"], request["args"])
        finally:
            os.close(fd)
    return {"schema": PROTOCOL, "nonce": nonce, "request": digest(request), "result": result}
