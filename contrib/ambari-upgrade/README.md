<!--
Licensed to the Apache Software Foundation (ASF) under one or more
contributor license agreements. See the NOTICE file distributed with
this work for additional information regarding copyright ownership.
The ASF licenses this file to You under the Apache License, Version 2.0
(the "License"); you may not use this file except in compliance with
the License. You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
-->

# Ambari 3.0.0 to 3.1.0 rehearsal tool

This prototype upgrades the Ambari management packages and metadata, **not**
the stack. Use an isolated lab, not a production cluster. No remote package
downloads, blanket cleanup, certificate resets or database drops are performed.
The controller and worker are in one Python zipapp. The controller currently
supports local Docker Engine only; the worker runs inside each Rocky 8 x86_64
node as root under Python 3.9. This is not an installed Ambari command.
Use identical builds on the controller and every node. Worker and journal
protocol 2 reject the earlier rehearsal format. Do not migrate an old
journal or mix the old and new zipapps. The public JSON plan remains v1.

## Scope

Use a single Server, an Agent on every node including the Server, and a
dedicated local PostgreSQL database owned by the configured JDBC user.
The prototype assumes the local PostgreSQL socket, peer access as postgres,
the same database name in JDBC and PostgreSQL, a single Ambari cluster,
the default package paths and the platform RPM Python bindings. The target
version is 3.1.0.0, not an arbitrary newer package. Leave the workload JVM
and stack packages alone. Verify the Server's JDK 17 and custom JVM options
against the target RPM template before scheduling the outage.

Use canonical, one-line ASCII keys and `key=value` assignments in
`ambari.properties`. Comments and Java-escaped URL colons are accepted;
ambiguous separators, escaped keys, continuations and duplicate JDBC
settings are refused. This is not a general Java properties parser.
Independently verify that the JDBC host and local socket reach the same
PostgreSQL installation. The tool does not resolve or attest DNS aliases.

Keep all operators and background jobs out of the management plane until
acceptance. Check free space for two separate copies of the database, the
retained failed database, the file archives and the staged restore. Do not
point the managed directories at bind mounts. Keep backups and journals on
trusted storage; they contain sensitive configuration and host information.
The tool does not back up HDFS data or external JDBC drivers, external
keystores or custom paths. Back those up independently or do not proceed.

## Build and stage

From this directory:

```sh
python3 -B -m unittest discover -s tests
python3 -m zipapp src -p '/usr/bin/env python3' -o upgrade.pyz
sha256sum upgrade.pyz
```

The release archive also contains a ready-to-run `upgrade.pyz`. Run it with
`python3 -I upgrade.pyz --help`; no pip install or network access is needed.
Verify the archive against a digest obtained through a trusted channel
before extracting it into a new empty directory. Rebuilding the zipapp
can change its ZIP timestamps: use one byte-identical copy across the run.

An offline bundle can be assembled from an Ambari checkout. In the
following example `OUT` is a new absolute output directory outside the
checkout; run it from `contrib/ambari-upgrade`:

```sh
umask 077
mkdir -m 700 "$OUT"
python3 -m zipapp src -p '/usr/bin/env python3' -o "$OUT/upgrade.pyz"
tar -czf "$OUT/ambari-upgrade.tar.gz" README.md src/*.py tests/*.py \
  -C ../.. LICENSE.txt NOTICE.txt -C "$OUT" upgrade.pyz
sha256sum "$OUT/upgrade.pyz" "$OUT/ambari-upgrade.tar.gz"
```

Use a fresh, root-owned, mode 0700 controller directory. Install
`upgrade.pyz` on each target in `/var/lib/ambari-upgrade` (0700) and create
its `packages` directory (0700). Verify the zipapp digest independently
on every node. Place each approved RPM under
`packages/<full-sha256>.rpm`, root-owned, mode 0600. Supply both the exact
installed 3.0.0.0 package and the target 3.1.0.0 package for each role. Use
the same reviewed build on every node. Verify package signatures and
provenance independently before pinning the hashes. An offline downgrade
must already have all dependencies present locally.

For example, on each node, set `STORE=/var/lib/ambari-upgrade`, set
`ZIPAPP` and `RPM` to the local files and set `EXPECTED` to the independently
reviewed SHA-256 of that RPM. These commands are for an empty staging area.
Run the install commands only if their destinations do not exist; never
replace the worker or package inputs in the middle of an operation.

```sh
install -d -m 0700 "$STORE" "$STORE/packages"
test ! -e "$STORE/upgrade.pyz" && install -m 0600 "$ZIPAPP" "$STORE/upgrade.pyz"
rpm -K "$RPM"
rpm -qp --qf '%{NAME} %{VERSION}-%{RELEASE} %{ARCH}\n' "$RPM"
printf '%s  %s\n' "$EXPECTED" "$RPM" | sha256sum -c -
test ! -e "$STORE/packages/$EXPECTED.rpm" && install -m 0600 "$RPM" "$STORE/packages/$EXPECTED.rpm"
```

Stop at any failed check. Repeat only the RPM checks and copy for each
remaining approved package. The Agent and Server need the installed
interpreter, RPM bindings, tar with ACL/xattr support, DNF, OpenSSL and
systemd. The Server also needs the PostgreSQL client tools, including a
compatible pg_dump and pg_restore. Do not store unencrypted database dumps
or exported directories in the distribution.

On the Server only, provision `access.json` in that directory from the
secret manager, with fields `username` and `password` for an account allowed
to read all cluster hosts. It must be a root-owned regular file with mode
0600. The endpoint is contacted **from the Server**, without redirects.
Use HTTPS with a trusted certificate or a loopback HTTP endpoint in the
isolated lab. Do not pass secrets on the command line.

## Pin the inputs

```sh
python3 upgrade.pyz identify "$FULL_DOCKER_ID"
```

Compare the returned host, container, identity and mount fingerprint with
your inventory. Add the host's numeric `host_id` from the 3.0.0 hosts table.
Use a distinct entry for each host; list the pilot first. The controller
requires all host records to match the original database. The following is
a template; replace every placeholder with verified inputs. Save it as
`plan.json` (0600) under the protected controller directory.

```json
{
  "schema": 1,
  "run": "trial01",
  "cluster": "example",
  "server": "one.example.org",
  "database": {"name":"ambari", "owner":"ambari", "schema":"ambari", "port":5432},
  "jdk": "/usr/lib/jvm/java-17-openjdk",
  "api": "http://127.0.0.1:8080",
  "nodes": [
    {"host":"one.example.org", "host_id":1, "identity":"<digest>",
     "container":"<full-id>", "mounts":"<digest>"}
  ],
  "artifacts": {
    "server":{"old":"<sha256>", "new":"<sha256>"},
    "agent":{"old":"<sha256>", "new":"<sha256>"}
  }
}
```

A run ID is a lowercase letter followed by 5 to 23 lowercase letters or
digits. Use a new run ID for each new rehearsal. The controller keeps a
journal beside the plan; never edit its files or reuse a run ID on disk.

## Run one operation at a time

```sh
python3 upgrade.pyz plan "$PLAN"
python3 upgrade.pyz status "$PLAN"
python3 upgrade.pyz checkpoint "$PLAN" --confirm "$CHECKPOINT_CONFIRMATION"
python3 upgrade.pyz export "$PLAN" --confirm "$EXPORT_CONFIRMATION"
python3 upgrade.pyz migrate "$PLAN" --confirm "$MIGRATE_CONFIRMATION"
python3 upgrade.pyz prepare "$PLAN" --confirm "$PREPARE_CONFIRMATION"
python3 upgrade.pyz start "$PLAN" --confirm "$START_CONFIRMATION"
```

Set `PLAN` to the absolute plan path. Read each command's JSON result,
review the next target and use its exact `confirmations` value only for that
operation. These values are state acknowledgements, not authentication.
The default inspection operations (`identify`, `plan`, `status`) make no
changes to cluster state. Exit status 1 means failure or unresolved evidence.

1. **checkpoint** stops all Agents, then the Server. It backs up each host's
   Ambari directories and dumps PostgreSQL. An independent restore into
   `au_check_<run>` must match the original database before continuing.
2. **export** makes and checks off-node copies of all archives and receipts.
   Keep the original files available on every node. A missing original stops
   automatic recovery and requires operator intervention.
   The controller directory is `<plan-directory>/<run>/<full-container-id>`.
   Check that each directory contains its own `host.tar` and `checkpoint.json`,
   and the Server additionally has `db.dump`. Compare their digests with the
   per-node receipts. Protect the whole directory including the journal.
3. **migrate** checks the frozen baseline, installs the target Server RPM,
   validates the saved properties, runs the schema helper and verifies the
   database, five tables, existing host IDs and cluster memberships, role
   placements, Ambari privilege mappings and configuration history before
   starting the Server. The worker checks JDBC settings, stopped processes,
   database idleness, expected RPM and snapshot again before launch.
   Do not retry migration if it fails.
4. **prepare** upgrades one Agent. If its CA is absent, securely stage a copy
   of the approved Server **public** CA certificate in the worker directory
   as `ca.crt` (0600) **before** preparing that host. Existing keys or
   certificates are never replaced during enrollment.
5. If preparation reports `needs_enrollment`, use your existing secret
   delivery system to place the current enrollment value in the Agent's
   `AMBARI_PASSPHRASE` entry in `/var/lib/ambari-agent/ambari-env.sh`
   (0600, Agent running as root). Do not copy a private key or log this value.
   **start** checks certificate trust, consumption of the temporary entry,
   original host identity, newer registration and two increasing heartbeats.
6. Repeat **prepare** and **start** one host at a time. Check HDFS file
   identity, authorization and a fresh YARN job independently. The phase
   `upgraded` describes the management plane, not workload acceptance.

## Failure and explicit rollback

A failed operation does not authorize advancing the journal. Inspect
`status`. If a stop was interrupted before any backup, `resume-freeze`
rechecks the baseline first. Never edit the metadata version, create missing
tables by hand or rerun a migration on a partially modified database.

The explicit rollback action is offered only after a successful migration
and Server activation with a recorded target snapshot. The window is 30
minutes from activation, not from the last Agent action. Check the
`rollback_deadline` Unix time and use synchronized clocks. An interrupted
migration, expired window, missing baseline or unexpected drift requires
manual reconciliation. Preserve the current database and all artifacts;
do not fabricate confirmations. In particular, a failed migration with no
successful baseline no longer offers the rollback exercised in early drills.

```sh
python3 upgrade.pyz rollback "$PLAN" --confirm "$ROLLBACK_CONFIRMATION"
```

Use this **only after** explicitly choosing the displayed rollback action.
Compare the proposed loss of post-checkpoint changes with the operator
records. Keep management writes disabled. The controller compares the
recorded target snapshot before and after stopping management services.
The worker repeats that check and verifies the staged copy before switching.
Each idle check requires two consecutive empty samples. On PostgreSQL 10+
the worker allows up to five seconds per check for autovacuum or its own
tagged, local idle psql session to disappear. Other clients veto immediately.
After a transient backend in the final check, both snapshots are checked
once more; another disturbance or an expired window prevents switching.
The tool does not interrupt backends or disable database maintenance.
The checks cover database identity, owner and database ACL, version, required
tables, cluster names, host IDs/names and memberships, desired role placement,
account IDs/principal IDs/active flags, Ambari privilege mappings, config
IDs/tags/data checksums and selected IDs, request count and pending count.
They do not compare every row, secret, role setting, table ACL, request
payload or external workload. They are not an atomic write fence. Even a
new legitimate request can prevent a rollback. A retained database does
not carry later changes into the restored copy.

The controller verifies the checkpoint and off-node copies, stops management
processes and checks for active database sessions. It stages each original
file tree separately, restores and compares `au_restore_<run>`, and swaps
database names under OID guards. The failed database is retained as
`au_failed_<run>`. Exact old RPMs and matching host directories are restored
before restarting management. Recheck the original host IDs, configuration
history, HDFS file, authorization and YARN job.

If interrupted during staging, switching or file restoration, **stop**.
Do not restart the old Server on an uncertain database. Preserve the
journal and archives, compare database OIDs and the retained
`.before-recovery-<run>` directories, and resolve the interruption with
the DBA. No automatic destructive retries or cleanup are provided.

If only the external backup survives, use a separate maintenance window.
Have the DBA restore `db.dump` into another empty database with
`pg_restore --single-transaction --exit-on-error`. Compare the source OID,
schema version, host records, ACLs and configuration revisions before
switching. Verify every archive digest, inspect `tar -tf host.tar`, and
extract into a fresh staging directory with numeric ownership, ACLs and
extended attributes. Compare the staged tree against the archive before
replacing the matching host's Ambari directories. Never extract an
unverified archive into the live root, overwrite a different host's keys
or roll back Hadoop data directories.
