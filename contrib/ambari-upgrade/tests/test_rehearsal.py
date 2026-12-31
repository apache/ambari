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

"""Safety tests for the local protocol, checkpoint gates and database boundary."""

from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from contract import (
  PROTOCOL,
  ROLLBACK_SECONDS,
  Refused,
  SOURCE,
  TARGET,
  TABLES,
  check_db,
  check_rollback,
  checksum,
  decode,
  digest,
  heartbeat,
  protected,
  same_restore,
  validate,
)
from control import Workflow, validate_reply
from node import Node, no_bind, verify_identity
from postgres import Database


def spec():
  pair = dict(old="1" * 64, new="2" * 64)
  return dict(
    schema=1,
    run="proof01",
    cluster="sample",
    server="one.example",
    jdk="/opt/jdk17",
    api="http://127.0.0.1:8080",
    database=dict(name="ambari", owner="ambari", schema="ambari", port=5432),
    artifacts={"server": pair.copy(), "agent": pair.copy()},
    nodes=[
      dict(
        host="one.example",
        host_id=1,
        identity="c" * 64,
        container="d" * 64,
        mounts="e" * 64,
      )
    ],
  )


def snapshot(version=SOURCE):
  return dict(
    version=version,
    name="ambari",
    oid=123,
    owner="ambari",
    hosts=[[1, "one.example"]],
    memberships=[[1, 1]],
    active=[1],
    requests=10,
    grants=None,
    clusters=["sample"],
    tables=[] if version == SOURCE else TABLES[:],
    roles=[[1, 1, "S", "C"]],
    config=["v1"],
    accounts=[[1, 1, 1]],
    permissions=[[1, 2, 3]],
    pending=0,
  )


class Policy(unittest.TestCase):
  def test_wrong_mount_never_invokes_worker(self):
    worker = Workflow(spec(), Path("unused"))
    with (
      patch("control.inspect_container", return_value="changed"),
      patch("control.invoke") as invoke,
    ):
      with self.assertRaisesRegex(Refused, "mounts_changed"):
        worker.call(worker.server, "migrate")
      invoke.assert_not_called()

  def test_invalid_or_ambiguous_artifact_hash(self):
    for value in ("1" * 64, "x" * 64, "../server.rpm"):
      plan = spec()
      plan["artifacts"]["server"]["new"] = value
      with self.assertRaisesRegex(Refused, "artifact_digest"):
        validate(plan)

  def test_offline_package_change_refuses_before_dnf(self):
    node = object.__new__(Node)
    node.roles = ["agent"]
    node.spec = spec()
    with tempfile.TemporaryDirectory() as d:
      root = Path(d)
      (root / "packages").mkdir()
      pkg = root / "packages" / ("2" * 64 + ".rpm")
      pkg.write_bytes(b"not an approved package")
      pkg.chmod(0o600)
      with patch("node.ROOT", root), patch("node.run") as invoke:
        with self.assertRaisesRegex(Refused, "package_checksum"):
          node.package("agent", "new")
        invoke.assert_not_called()

  def test_corrupt_off_node_copy_cannot_be_used(self):
    from contract import canonical

    with tempfile.TemporaryDirectory() as d:
      workflow = Workflow(spec(), Path(d))
      node = workflow.server
      folder = Path(d) / node["container"]
      folder.mkdir(mode=0o700)
      meta = folder / "checkpoint.json"
      meta.write_bytes(
        canonical(
          {
            "node": node,
            "plan": digest(workflow.plan),
            "archive": "a" * 64,
            "dump": "b" * 64,
          }
        )
      )
      meta.chmod(0o600)
      workflow.record["seals"] = {node["host"]: checksum(meta)}
      archive = folder / "host.tar"
      archive.write_bytes(b"changed")
      archive.chmod(0o600)
      with patch("control.inspect_container", return_value=node["mounts"]):
        with self.assertRaisesRegex(Refused, "escrow_checksum"):
          workflow.escrow()

  def test_export_is_mandatory_and_confirmation_is_phase_specific(self):
    flow = Workflow(spec(), Path("unused"))
    flow.record.update(phase="verified")
    self.assertEqual(flow.choices(), ["export"])
    stale = flow.token("migrate")
    flow.record.update(phase="exported")
    self.assertNotEqual(stale, flow.token("migrate"))
    self.assertNotEqual(flow.token("rollback"), flow.token("migrate"))
    with self.assertRaisesRegex(Refused, "not_confirmed"):
      flow.dispatch("rollback", flow.token("migrate"))

  def test_database_with_connections_cannot_switch(self):
    db = Database(spec())
    with (
      patch.object(db, "inventory", return_value={db.name: 123, db.copy: 321}),
      patch.object(db, "query", return_value=1) as query,
    ):
      with self.assertRaisesRegex(Refused, "database_in_use"):
        db.switch(snapshot(), 321, snapshot(TARGET), 100)
      self.assertEqual(query.call_count, 1)
      self.assertIn("pg_stat_activity", query.call_args.args[0])

  def test_transient_backend_must_clear_twice_and_remain_bounded(self):
    db = Database(spec())
    with patch("postgres.time.sleep"), patch.object(db, "query") as query:
      query.side_effect = [-1, 0, -1, 0, 0]
      self.assertTrue(db.idle())
      self.assertEqual(query.call_count, 5)
      query.side_effect = [-1] * 20
      with self.assertRaisesRegex(Refused, "database_in_use"):
        db.idle()
      query.side_effect = [0, 1]
      with self.assertRaisesRegex(Refused, "database_in_use"):
        db.idle()

  def test_wait_does_not_authorize_drift_or_extend_deadline(self):
    db = Database(spec())
    original, live = snapshot(), snapshot(TARGET)
    copy = dict(original, name=db.copy, oid=321)
    with (
      patch.object(db, "inventory", return_value={db.name: 123, db.copy: 321}),
      patch.object(db, "query") as query,
      patch.object(db, "idle") as idle,
      patch.object(db, "snapshot") as observe,
      patch("contract.time.time") as now,
    ):
      now.return_value = 101
      idle.side_effect = [False, True]
      observe.side_effect = [copy, live, copy, dict(live, pending=1)]
      with self.assertRaisesRegex(Refused, "rollback_database_changed"):
        db.switch(original, 321, live, 100)
      now.side_effect = [101, 100 + ROLLBACK_SECONDS]
      idle.side_effect = [False, False]
      observe.side_effect = [copy, live]
      with self.assertRaisesRegex(Refused, "rollback_window_closed"):
        db.switch(original, 321, live, 100)
      query.assert_not_called()

  def test_missing_journal_entry_cannot_be_skipped(self):
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "000002.json"
      path.write_text("{}")
      with self.assertRaisesRegex(Refused, "journal_gap"):
        Workflow(spec(), Path(d)).load()

  def test_jdbc_colons_escaped_by_java_are_still_bound_to_local_database(self):
    from node import db_endpoint

    with tempfile.TemporaryDirectory() as folder:
      file = Path(folder) / "ambari.properties"
      for host, valid in (("one.example", True), ("other.example", False)):
        url = ("jdbc:postgresql://" + host + ":5432/ambari").replace(":", r"\:")
        file.write_text("server.jdbc.url=" + url + "\nserver.jdbc.user.name=ambari\n")
        if valid:
          db_endpoint(spec(), file)
        else:
          with self.assertRaisesRegex(Refused, "unsupported_jdbc"):
            db_endpoint(spec(), file)

  def test_upgrade_uses_the_rpm_saved_properties_not_a_fresh_template(self):
    from node import verify_upgrade_source

    with tempfile.TemporaryDirectory() as d:
      properties = Path(d) / "ambari.properties"
      saved = Path(d) / "ambari.properties.rpmsave"
      properties.write_text("# fresh template\n")
      saved.write_text(
        "server.jdbc.url=jdbc:postgresql://localhost:5432/ambari\n"
        "server.jdbc.user.name=ambari\n"
      )
      expected = checksum(saved)
      with patch("node.PROPERTIES", properties):
        verify_upgrade_source(spec(), expected)
        saved.write_text("server.jdbc.url=jdbc:postgresql://localhost:5432/foreign\n")
        with self.assertRaisesRegex(Refused, "properties_changed"):
          verify_upgrade_source(spec(), expected)
        with self.assertRaisesRegex(Refused, "unsupported_jdbc"):
          verify_upgrade_source(spec(), checksum(saved))

  def test_server_jvm_with_nul_separated_arguments_is_not_stopped(self):
    from node import stopped

    with patch("node.Path.glob") as paths:
      paths.return_value = [
        type(
          "Proc",
          (),
          {
            "read_bytes": lambda _: bytes([0]).join(
              [
                b"java",
                b"-Xmx1g",
                b"org.apache.ambari.server.controller.AmbariServer",
                b"",
              ]
            )
          },
        )()
      ]
      with self.assertRaisesRegex(Refused, "server_running"):
        stopped(True)

  def test_resume_freeze_refuses_a_changed_plan_before_stopping(self):
    work = Workflow(spec(), Path("unused"))
    work.record.update(phase="freezing", baseline={"a": "original"})
    with (
      patch.object(work, "plan_only", return_value={"a": "new"}),
      patch.object(work, "freeze") as stop,
    ):
      with self.assertRaisesRegex(Refused, "stale_checkpoint_request"):
        work.finish_freeze()
      stop.assert_not_called()

  def test_plan_identity(self):
    for bad in ("/tmp", "release1;DROP", "../orig"):
      with self.assertRaises(Refused):
        validate(dict(spec(), run=bad))
    plan = spec()
    plan["nodes"] *= 2
    with self.assertRaisesRegex(Refused, "duplicate_node"):
      validate(plan)
    with self.assertRaisesRegex(Refused, "api_tls"):
      validate(dict(spec(), api="http://example.org:8080"))
    self.assertEqual(validate(spec()), spec())

  def test_duplicate_json_or_diagnostic_noise(self):
    with self.assertRaises(Refused):
      decode('{"oid":1,"oid":2}')
    with self.assertRaises(ValueError):
      decode('{"oid":1} another message')

  def test_foreign_or_missing_receipt(self):
    req = dict(nonce="123", op="backup")
    reply = dict(schema=PROTOCOL, request=digest(req), nonce="123", result=True)
    self.assertTrue(validate_reply(req, reply))
    for change in (
      dict(request="foreign"),
      dict(nonce="previous"),
      dict(result=None),
      dict(schema=1),
      dict(failure="a secret in diagnostics"),
    ):
      with self.assertRaises(Refused):
        validate_reply(req, dict(reply, **change))

  def test_partial_ddl_even_with_old_version(self):
    for count in (2, 5):
      with self.assertRaisesRegex(Refused, "partial_schema"):
        check_db(spec(), dict(snapshot(), tables=TABLES[:count]), SOURCE)
    with self.assertRaises(Refused):
      check_db(spec(), dict(snapshot(TARGET), tables=TABLES[:-1]), TARGET, snapshot())
    with self.assertRaises(Refused):
      check_db(spec(), dict(snapshot(TARGET), config=["v2"]), TARGET, snapshot())
    check_db(spec(), dict(snapshot(TARGET), config=["v1", "v2"]), TARGET, snapshot())

  def test_wrong_metadata(self):
    for change in (
      dict(oid=124),
      dict(hosts=[[2, "one.example"]]),
      dict(clusters=["other"]),
      dict(roles=[[1, 1, "S", "X"]]),
      dict(accounts=[]),
    ):
      with self.assertRaises(Refused):
        check_db(spec(), dict(snapshot(TARGET), **change), TARGET, snapshot())

  def test_copy_is_independent_and_matches(self):
    new = dict(snapshot(), oid=300, name="copy")
    same_restore(snapshot(), new)
    for change in (
      dict(oid=123),
      dict(name="ambari"),
      dict(permissions=[]),
      dict(config=["changed"]),
    ):
      with self.assertRaises(Refused):
        same_restore(snapshot(), dict(new, **change))

  def test_no_switch_if_identity_changed(self):
    db = Database(spec())
    for observed in (
      {db.name: 124, db.copy: 321},
      {db.name: 123, db.copy: 321, db.failed: 333},
    ):
      with (
        patch.object(db, "inventory", return_value=observed),
        patch.object(db, "query") as query,
      ):
        with self.assertRaisesRegex(Refused, "switch_identity"):
          db.switch(snapshot(), 321, snapshot(TARGET), 100)
        query.assert_not_called()

  def test_never_restore_into_original(self):
    db = Database(spec())
    with self.assertRaisesRegex(Refused, "restore_target"):
      db.restore_copy(Path("missing"), db.name, snapshot())

  def test_mount_and_symlink(self):
    for path in ("/etc/ambari-agent", "/etc/ambari-agent/conf"):
      with self.assertRaisesRegex(Refused, "mount_in"):
        no_bind([Path("/etc/ambari-agent")], "1 2 3 4 " + path + " rw")
    no_bind([Path("/etc/ambari-agent")], "1 2 3 4 /data/volume1 rw")
    with tempfile.TemporaryDirectory() as d:
      link = Path(d) / "link"
      link.symlink_to(d)
      with self.assertRaises(Refused):
        protected(link, True)

  def test_existing_agent_identity_must_not_change(self):
    with patch("node.identity_files", return_value={"old.key": "different"}):
      with self.assertRaisesRegex(Refused, "identity_changed"):
        verify_identity({"old.key": "original"}, "unused")

  def test_stale_heartbeat_or_registration(self):
    before = dict(
      host_name="one",
      host_state="HEALTHY",
      last_registration_time=1,
      last_heartbeat_time=2,
    )
    after = dict(before, last_registration_time=3, last_heartbeat_time=4)
    self.assertTrue(heartbeat(before, after, 5))
    self.assertFalse(heartbeat(before, before, 5))
    self.assertFalse(heartbeat(before, after, 300000))
    with self.assertRaises(Refused):
      heartbeat(before, dict(after, host_name="foreign"), 5)

  def test_corrupt_archive_or_seal(self):
    with tempfile.TemporaryDirectory() as d:
      node = object.__new__(Node)
      node.work = Path(d)
      node.meta = Path(d) / "checkpoint.json"
      node.spec = spec()
      node.host = node.spec["nodes"][0]
      node.archive = Path(d) / "archive"
      node.archive.write_bytes(b"not the original")
      node.archive.chmod(0o600)
      from contract import canonical

      node.meta.write_bytes(
        canonical(dict(schema=1, node=node.host, plan=digest(node.spec), archive="bad"))
      )
      node.meta.chmod(0o600)
      with self.assertRaisesRegex(Refused, "seal"):
        node.verify("foreign")
      with self.assertRaisesRegex(Refused, "checkpoint_files"):
        node.verify(checksum(node.meta))

  def test_interrupted_migration_requires_manual_reconciliation(self):
    with tempfile.TemporaryDirectory() as d:
      workflow = Workflow(spec(), Path(d) / "job")
      workflow.folder.mkdir(mode=0o700)
      mask = os.umask(0o077)
      try:
        workflow.persist(
          phase="verified",
          seals={"one.example": "a" * 64},
          baseline={"one.example": {"database": snapshot()}},
        )

        def failed_target(_, op, **kw):
          if op == "source-check":
            return True
          return dict(snapshot(TARGET), tables=[])

        with patch.object(workflow, "call", side_effect=failed_target):
          with self.assertRaisesRegex(Refused, "partial_schema"):
            workflow.migrate()
        resumed = Workflow(spec(), workflow.folder)
        resumed.load()
        self.assertEqual(resumed.choices(), [])
        with self.assertRaises(Refused):
          resumed.dispatch("rollback", "wrong")
        with self.assertRaises(Refused):
          Workflow(dict(spec(), cluster="other"), workflow.folder).load()
      finally:
        os.umask(mask)


class RecoveryGuards(unittest.TestCase):
  def test_refuses_noncanonical_properties_and_duplicate_targets(self):
    from node import db_endpoint

    source = ("server.jdbc.url=jdbc:postgresql://localhost:5432/ambari\n"
              "server.jdbc.user.name=ambari\n")
    with tempfile.TemporaryDirectory() as folder:
      path = Path(folder) / "ambari.properties"
      for extra in (
        " server.jdbc.url=second", "server.jdbc.url:second", "server.jdbc.url second",
        r"server.jdbc.\u0075rl=second", "other=continued\\\nserver.jdbc.url=second",
        "server.jdbc.user.name=other", "server.jdbc.url=second", "server.jdbc.url =second",
      ):
        with self.subTest(extra=extra), self.assertRaises(Refused):
          path.write_text(source + extra)
          db_endpoint(spec(), path)

  def server(self):
    node = Mock(server=True)
    node.spec = spec()
    node.verify.return_value = dict(database=snapshot(), ca="ca",
                                    packages={"server": {"new": "rpm", "old": "old"}})
    return node

  def test_activation_requires_matching_state_before_start(self):
    from worker import execute

    for version, current, package in (("new", snapshot(TARGET), "rpm"),
                                      ("old", dict(snapshot(), oid=321), "old")):
      node = self.server()
      opts = dict(seal="seal", expected=current, oid=current["oid"], version=version)
      with (
        patch("worker.db_endpoint") as endpoint,
        patch("worker.stopped"),
        patch("worker.checksum", return_value="ca"),
        patch("node.rpm", return_value=package),
        patch("worker.run") as launch,
      ):
        node.db.snapshot.side_effect = [current, dict(current, active=[4])]
        with self.assertRaisesRegex(Refused, "pre_start_drift"):
          execute(node, "server-start", opts)
        launch.assert_not_called()
        node.db.snapshot.side_effect = None
        node.db.snapshot.return_value = current
        endpoint.side_effect = [None, Refused("unsupported_jdbc_target")]
        with self.assertRaisesRegex(Refused, "unsupported_jdbc"):
          execute(node, "server-start", opts)
        launch.assert_not_called()
        endpoint.side_effect = None
        self.assertEqual(current, execute(node, "server-start", opts))
        launch.assert_called_once_with(["ambari-server", "start"], code="start_server")

  def test_rollback_expiry_and_missing_baseline(self):
    flow = Workflow(spec(), Path("unused"))
    flow.record.update(phase="upgraded", activated=100)
    with patch("contract.time.time", return_value=101):
      self.assertEqual([], flow.choices())
      flow.record["migrated"] = snapshot(TARGET)
      token = flow.token("rollback")
      self.assertEqual(["rollback"], flow.choices())
    for clock in (99, 100 + ROLLBACK_SECONDS):
      with patch("contract.time.time", return_value=clock), patch.object(flow, "freeze") as stop:
        self.assertEqual([], flow.choices())
        with self.assertRaises(Refused):
          flow.dispatch("rollback", token)
        stop.assert_not_called()

  def test_rollback_detects_each_observed_change(self):
    original = snapshot(TARGET)
    with patch("contract.time.time", return_value=101):
      check_rollback(original, original, 100)
      for key in original:
        with self.subTest(key=key), self.assertRaises(Refused):
          check_rollback(original, dict(original, **{key: "changed"}), 100)
      for invalid in (dict(original, pending=1), {"version": TARGET}):
        with self.assertRaises(Refused):
          check_rollback(invalid, invalid, 100)

  def test_pre_and_post_freeze_comparisons(self):
    original = snapshot(TARGET)
    changed = dict(original, requests=11)
    for samples in ([changed], [original, changed]):
      flow = Workflow(spec(), Path("unused"))
      flow.record.update(phase="upgraded", activated=100, migrated=original)
      with (
        patch("contract.time.time", return_value=101),
        patch.object(flow, "persist"),
        patch.object(flow, "verify_current", side_effect=samples),
        patch.object(flow, "freeze") as stop,
        patch.object(flow, "call") as work,
      ):
        with self.assertRaisesRegex(Refused, "rollback_database_changed"):
          flow.rollback()
        self.assertEqual(stop.call_count, len(samples) - 1)
        work.assert_not_called()

  def test_last_guard_checks_both_databases_before_rename(self):
    db = Database(spec())
    original, live = snapshot(), snapshot(TARGET)
    copy = dict(original, name=db.copy, oid=321)
    restored = dict(original, oid=321)
    with (
      patch("contract.time.time", return_value=101),
      patch.object(db, "inventory", return_value={db.name: 123, db.copy: 321}),
      patch.object(db, "idle", return_value=False),
      patch.object(db, "snapshot") as observe,
      patch.object(db, "query", return_value={db.name: 321, db.failed: 123}) as query,
    ):
      for samples, activated in (([dict(copy, active=[2])], 100),
                                 ([copy, dict(live, roles=[])], 100), ([copy, live], 102)):
        observe.side_effect = samples
        with self.assertRaises(Refused):
          db.switch(original, 321, live, activated)
        query.assert_not_called()
      observe.side_effect = [copy, live, restored]
      self.assertEqual(restored, db.switch(original, 321, live, 100))
      query.assert_called_once()
      self.assertIn("ALTER DATABASE", query.call_args.args[0])

  def test_worker_rejects_old_protocol_before_operations(self):
    from worker import respond

    with patch("worker.os.geteuid", return_value=0), patch("worker.execute") as execute:
      with self.assertRaisesRegex(Refused, "root_and_protocol_required"):
        respond({"schema": 1, "op": "switch"})
      execute.assert_not_called()

  def test_control_passes_snapshots_and_deadline_to_worker(self):
    flow = Workflow(spec(), Path("unused"))
    host = flow.server["host"]
    old, live = snapshot(), snapshot(TARGET)
    restored = dict(old, oid=321)
    flow.record.update(phase="upgraded", activated=100, migrated=live,
                       baseline={host: {"database": old}}, hosts={host: {}})
    calls = []

    def invoke(node, op, **args):
      calls.append(op)
      if op == "database":
        return restored if args["version"] == "old" else live
      if op == "stage-restore":
        return 321
      if op == "switch":
        self.assertEqual(dict(oid=321, expected=live, activated=100), args)
        return restored
      if op == "server-start":
        self.assertEqual(dict(oid=321, expected=restored, version="old"), args)
        return restored
      self.assertIn(op, ("restore", "agent-start"))
      return True

    with (
      patch("contract.time.time", return_value=101),
      patch.object(flow, "persist", side_effect=flow.record.update),
      patch.object(flow, "call", side_effect=invoke),
      patch.object(flow, "freeze"),
      patch.object(flow, "wait_server"),
      patch.object(flow, "observe", return_value={}),
    ):
      flow.rollback()
      self.assertEqual("restored", flow.record["phase"])
      self.assertEqual(["database", "database", "stage-restore", "switch", "restore",
                        "server-start", "agent-start", "database"], calls)
      self.assertEqual([], flow.choices())


if __name__ == "__main__":
  unittest.main()
