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

"""The controller owns ordering, confirmation and the append-only operation journal."""
import fcntl
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

from contract import PROTOCOL, ROLLBACK_SECONDS, check_rollback, rollback_open
from contract import (HEX, ROOT, Refused, canonical, checksum, decode, digest, exclusive,
                      heartbeat, matches, protected, require, validate)


def docker(args, data=None):
    result = subprocess.run(["docker", "--host=unix:///var/run/docker.sock", *args],
                            input=data, capture_output=True, timeout=2100)
    require(result.returncode == 0, "docker_operation")
    return decode(result.stdout)


def inspect_container(cid):
    require(matches(HEX, cid), "full_container_id_required")
    info, = docker(["inspect", "--type", "container", cid])
    require(info["Id"] == cid and info["State"]["Status"] == "running", "container_not_running")
    rows = sorted((m["Type"], m["Source"], m["Destination"], m["RW"]) for m in info["Mounts"])
    return digest(rows)


def validate_reply(request, response):
    require(type(response) is dict and response.get("schema") == PROTOCOL
            and response.get("nonce") == request["nonce"]
            and response.get("request") == digest(request), "foreign_reply")
    if "failure" in response:
        require(matches("[a-z_]+", response["failure"]), "bad_failure")
        raise Refused(response["failure"])
    require("result" in response and response["result"] is not None, "missing_result")
    return response["result"]


def invoke(cid, op, **fields):
    request = dict(schema=PROTOCOL, op=op, nonce=secrets.token_hex(16), **fields)
    response = docker(["exec", "-i", "--user", "0", cid, "/usr/bin/python3.9", "-I",
                       str(ROOT / "upgrade.pyz"), "worker"], canonical(request))
    return validate_reply(request, response)


def discovery(cid):
    mounts = inspect_container(cid)
    return dict(invoke(cid, "identity"), container=cid, mounts=mounts)


class Workflow:
    def __init__(self, plan, folder):
        self.plan = validate(plan)
        self.nodes = plan["nodes"]
        self.server = next(n for n in self.nodes if n["host"] == plan["server"])
        self.folder = folder
        self.record = {"schema": PROTOCOL, "plan": digest(plan), "phase": "new", "done": []}
        self.index = 0

    def call(self, node, op, **kwargs):
        cid = node["container"]
        require(inspect_container(cid) == node["mounts"], "container_mounts_changed")
        if "seals" in self.record:
            kwargs["seal"] = self.record["seals"][node["host"]]
        return invoke(cid, op, plan=self.plan, target=node, args=kwargs)

    def token(self, op):
        return op + ":" + self.plan["run"] + ":" + digest(self.record)

    def load(self):
        if not self.folder.exists():
            return
        protected(self.folder, True)
        for index, path in enumerate(sorted(self.folder.glob("*.json")), 1):
            require(path.name == "%06d.json" % index, "journal_gap")
            row = decode(protected(path).read_bytes())
            require(row["previous"] == digest(self.record)
                    and row["state"]["plan"] == digest(self.plan)
                    and row["state"]["schema"] == PROTOCOL, "journal_mismatch")
            self.record = row["state"]
            self.index = index

    def persist(self, **changes):
        updated = dict(self.record, **changes)
        exclusive(self.folder / ("%06d.json" % (self.index + 1)),
                  {"previous": digest(self.record), "state": updated})
        self.record = updated
        self.index += 1

    def plan_only(self):
        baselines = {n["host"]: self.call(n, "probe") for n in self.nodes}
        server = baselines[self.server["host"]]
        for row in baselines.values():
            require(row["agent_identity"].get("ca.crt", server["ca"]) == server["ca"],
                    "agent_trust_mismatch")
        return baselines

    def verify_all(self):
        for n in self.nodes:
            require(self.call(n, "verify") is True, "checkpoint_unconfirmed")

    def escrow(self, copy=False):
        for node in self.nodes:
            cid = node["container"]
            require(inspect_container(cid) == node["mounts"], "container_mounts_changed")
            destination = self.folder / cid
            if copy:
                destination.mkdir(mode=0o700, exist_ok=True)
            protected(destination, True)
            expected = {"checkpoint.json": self.record["seals"][node["host"]]}
            for name in ["checkpoint.json", "host.tar"] + (["db.dump"] if node == self.server else []):
                path = destination / name
                if copy and not os.path.lexists(path):
                    remote = str(ROOT / self.plan["run"] / name)
                    tmp = path.with_suffix(".partial")
                    with tmp.open("xb") as stream:
                        result = subprocess.run(["docker", "--host=unix:///var/run/docker.sock", "exec",
                                                 "--user", "0", cid, "cat", remote], stdout=stream,
                                                stderr=subprocess.DEVNULL, timeout=1800)
                        require(result.returncode == 0, "export_failed")
                        stream.flush()
                        os.fsync(stream.fileno())
                    require(checksum(tmp) == expected[name], "bad_export")
                    os.link(tmp, path)
                    tmp.unlink()
                require(checksum(protected(path)) == expected[name], "escrow_checksum")
                if name == "checkpoint.json":
                    seal = decode(path.read_bytes())
                    require(seal["node"] == node and seal["plan"] == digest(self.plan), "foreign_backup")
                    expected.update({"host.tar": seal["archive"], "db.dump": seal.get("dump")})

    def freeze(self):
        for n in self.nodes:
            require(self.call(n, "stop-agent") is True, "agent_stop_unconfirmed")
        require(self.call(self.server, "stop-server") is True, "server_stop_unconfirmed")
        for n in self.nodes:
            require(self.call(n, "offline") is True, "still_active")

    def checkpoint(self):
        baseline = self.plan_only()
        previous = self.call(self.server, "hosts")
        require(all(row["host_state"] == "HEALTHY" and
                    0 <= time.time()*1000 - row["last_heartbeat_time"] < 180000
                    for row in previous.values()), "unhealthy_baseline")
        self.persist(phase="freezing", baseline=baseline, hosts=previous)
        self.finish_freeze()

    def finish_freeze(self):
        baseline = self.record["baseline"]
        # Never resume over any partially published per-host archive.
        require(self.plan_only() == baseline, "stale_checkpoint_request")
        self.freeze()
        self.persist(phase="backing_up")
        seals = {}
        for node in self.nodes:
            seal = self.call(node, "backup", baseline=baseline[node["host"]])
            require(matches(HEX, seal), "missing_checkpoint")
            seals[node["host"]] = seal
        self.persist(phase="verified", seals=seals)

    def wait_server(self):
        for _ in range(60):
            try:
                return self.call(self.server, "hosts")
            except Refused as exc:
                if str(exc) not in ("worker_error", "api_status"):
                    raise
                time.sleep(3)
        raise Refused("server_not_ready")

    def activate(self, database, version):
        observed = self.call(self.server, "server-start", version=version,
                             oid=database["oid"], expected=database)
        require(observed == database, "pre_start_drift")
        self.wait_server()

    def migrate(self):
        for n in self.nodes:
            require(self.call(n, "source-check", baseline=self.record["baseline"][n["host"]]) is True,
                    "source_drift")
        self.persist(phase="migrating")
        result = self.call(self.server, "migrate")
        from contract import TARGET, check_db
        check_db(self.plan, result, TARGET, self.record["baseline"][self.server["host"]]["database"])
        self.activate(result, "new")
        self.persist(phase="migrated", migrated=result, activated=int(time.time()))

    def observe(self, node, previous):
        first = None
        for _ in range(90):
            now = self.call(self.server, "hosts")[node["host"]]
            if heartbeat(previous, now, int(time.time()*1000)):
                if first is not None and now["last_heartbeat_time"] > first:
                    return now
                first = now["last_heartbeat_time"]
            time.sleep(3)
        raise Refused("heartbeat_not_confirmed")

    def verify_current(self, version, oid):
        return self.call(self.server, "database", version=version, oid=oid)

    def next_node(self):
        return self.nodes[len(self.record["done"])]

    def agent(self, op):
        node = self.next_node()
        name = node["host"]
        ca = self.record["baseline"][self.server["host"]]["ca"]
        oid = self.record["migrated"]["oid"]
        self.verify_current("new", oid)
        if op == "prepare":
            self.persist(phase="preparing", pilot=name)
            mode = self.call(node, "prepare-agent", ca=ca)
            require(mode in ("existing", "needs_enrollment"), "identity_not_confirmed")
            self.persist(phase="prepared", enrollment=mode)
            return
        self.persist(phase="registering")
        require(self.call(node, "agent-start", version="new", ca=ca) is True, "launch_unconfirmed")
        current = self.observe(node, self.record["hosts"][name])
        trust = self.call(node, "agent-trust", ca=ca)
        require(trust["ca.crt"] == ca, "untrusted_agent")
        self.verify_current("new", oid)
        done = self.record["done"] + [name]
        self.persist(phase="upgraded" if len(done) == len(self.nodes) else "migrated",
                     done=done, pilot=None, enrollment=None,
                     latest=dict(self.record.get("latest", {}), **{name: current}))

    def rollback(self):
        activated = self.record.get("activated")
        expected = self.record.get("migrated")
        require(rollback_open(activated) and expected, "rollback_window_closed")
        check_rollback(expected, self.verify_current("new", expected["oid"]), activated)
        self.persist(phase="recovering")
        self.freeze()
        check_rollback(expected, self.verify_current("new", expected["oid"]), activated)
        for node in self.nodes:
            if node != self.server:
                require(self.call(node, "stage-restore") is True, "restore_stage")
        oid = self.call(self.server, "stage-restore")
        require(type(oid) is int and oid > 0, "missing_restored_database")
        self.persist(phase="switching", restored_oid=oid)
        restored = self.call(self.server, "switch", oid=oid, expected=expected, activated=activated)
        original = self.record["baseline"][self.server["host"]]["database"]
        require(restored == dict(original, oid=oid), "wrong_recovered_database")
        self.persist(phase="restoring")
        for node in [self.server, *(n for n in self.nodes if n != self.server)]:
            require(self.call(node, "restore") is True, "host_restore")
        self.activate(restored, "old")
        returned = {}
        for node in self.nodes:
            name = node["host"]
            require(self.call(node, "agent-start", version="old", ca=None) is True, "agent_restore")
            prev = self.record.get("latest", {}).get(name, self.record["hosts"][name])
            returned[name] = self.observe(node, prev)
        current = self.verify_current("old", oid)
        require(all(current[k] == v for k, v in restored.items() if k not in ("requests", "pending")),
                "rollback_metadata_changed")
        self.persist(phase="restored", returned=returned)

    def choices(self):
        phase = self.record["phase"]
        actions = {"new": ["checkpoint"], "verified": ["export"], "exported": ["migrate"], "migrated": ["prepare"],
                   "prepared": ["start"], "freezing": ["resume-freeze"]}.get(phase, [])
        if (phase in ("migrated", "preparing", "prepared", "registering", "upgraded")
                and self.record.get("migrated") and rollback_open(self.record.get("activated"))):
            actions.append("rollback")
        return actions

    def dispatch(self, op, confirm):
        self.load()
        if op == "plan":
            require(self.record["phase"] == "new", "existing_run")
            self.plan_only()
        elif op != "status":
            require(op in self.choices() and confirm == self.token(op), "operation_not_confirmed")
            if op == "checkpoint":
                self.folder.mkdir(mode=0o700)
                self.checkpoint()
            elif op == "resume-freeze":
                self.finish_freeze()
            else:
                self.verify_all()
                if op == "export":
                    self.escrow(copy=True)
                    self.persist(phase="exported")
                elif op == "migrate":
                    self.escrow()
                    self.migrate()
                elif op == "rollback":
                    self.escrow()
                    self.rollback()
                else:
                    self.agent(op)
        return {"schema": 1, "run": self.plan["run"], "phase": self.record["phase"],
                "rollback_deadline": (self.record["activated"] + ROLLBACK_SECONDS
                                      if "activated" in self.record else None),
                "done": self.record["done"], "enrollment": self.record.get("enrollment"),
                "next_host": self.next_node()["host"] if self.record["phase"] in ("migrated","prepared") else None,
                "confirmations": {a: self.token(a) for a in self.choices()}}


def handle(file, op, confirm):
    plan = validate(decode(protected(file).read_bytes()))
    parent = protected(file.parent, True)
    descriptor = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Refused("operation_in_progress") from None
        return Workflow(plan, parent / plan["run"]).dispatch(op, confirm)
    finally:
        os.close(descriptor)
