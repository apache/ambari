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

"""PostgreSQL snapshots, isolated restore proofs and a reversible name swap."""
import os
import secrets
import subprocess
import time

from contract import TABLES, Refused, check_rollback, decode, require, rollback_open, same_restore


def run(args, *, data=None, source=None, target=None, timeout=300, code="command_failed"):
    # No program output (including DNF, JDBC or pg_restore diagnostics) on the wire.
    result = subprocess.run(args, input=data, stdin=source, stdout=target or subprocess.PIPE,
                            stderr=subprocess.DEVNULL, timeout=timeout, check=False)
    require(result.returncode == 0, code)
    return result.stdout


class Database:
    def __init__(self, spec):
        conf = spec["database"]
        self.name, self.schema, self.owner = conf["name"], conf["schema"], conf["owner"]
        self.temp = "au_check_" + spec["run"]
        self.copy = "au_restore_" + spec["run"]
        self.failed = "au_failed_" + spec["run"]
        self.port = str(conf["port"])
        self.probe = "ambari_upgrade_" + secrets.token_hex(12)
        require(self.name not in {self.temp, self.copy, self.failed}, "name_collision")

    def command(self, program, *args):
        prefix = ["runuser", "-u", "postgres", "--"]
        if program == "psql":
            prefix.extend(["env", "PGAPPNAME=" + self.probe])
        return [*prefix, program, "-h", "/var/run/postgresql",
                "-p", self.port, *args]

    def query(self, sql, database="postgres", timeout=300):
        cmd = self.command("psql", "-XqAt", "-w", "-v", "ON_ERROR_STOP=1", "-d", database)
        result = run(cmd, data=sql.encode(), timeout=timeout, code="database_query")
        return decode(result)

    def inventory(self):
        return self.query("""SELECT json_object_agg(datname,oid::bigint) FROM pg_database
                          WHERE datname IN ('%s','%s','%s','%s');""" %
                          (self.name, self.temp, self.copy, self.failed)) or {}

    def idle(self):
        # Never ignore a backend: wait only for autovacuum or a local idle
        # psql backend left by this worker. All other sessions veto the operation.
        sql = """SELECT to_json(CASE WHEN count(*)=0 THEN 0
                 WHEN bool_and(coalesce(backend_type='autovacuum worker' OR
                   (backend_type='client backend' AND state='idle' AND client_addr IS NULL
                    AND usename='postgres' AND application_name='%s'),false))
                 THEN -1 ELSE 1 END) FROM pg_stat_activity
                 WHERE datname IN ('%s','%s','%s');""" % (self.probe, self.name, self.temp, self.copy)
        end = time.monotonic() + 5
        clear = disturbed = False
        for _ in range(20):
            remaining = end - time.monotonic()
            require(remaining > 0, "database_in_use")
            state = self.query(sql, timeout=remaining)
            require(type(state) is int and state in (0, -1), "database_in_use")
            if state == 0 and clear:
                require(time.monotonic() < end, "database_in_use")
                return disturbed
            clear = state == 0
            disturbed |= not clear
            time.sleep(0.2)
        raise Refused("database_in_use")

    def snapshot(self, name=None):
        name = name or self.name
        # Only identifiers constrained by validate() are interpolated here.
        sql = """
        SET search_path TO "{schema}", pg_catalog;
        SELECT json_build_object(
          'name', current_database(),
          'oid', d.oid::bigint,
          'owner', pg_get_userbyid(d.datdba),
          'grants', d.datacl::text,
          'version', (SELECT metainfo_value FROM metainfo WHERE metainfo_key='version'),
          'clusters', (SELECT json_agg(cluster_name ORDER BY cluster_id) FROM clusters),
          'hosts', (SELECT json_agg(json_build_array(host_id,host_name) ORDER BY host_id) FROM hosts),
          'memberships', (SELECT json_agg(json_build_array(cluster_id,host_id)
                          ORDER BY cluster_id,host_id) FROM clusterhostmapping),
          'roles', (SELECT json_agg(json_build_array(cluster_id,host_id,service_name,component_name)
                       ORDER BY cluster_id,host_id,service_name,component_name) FROM hostcomponentdesiredstate),
          'accounts', (SELECT json_agg(json_build_array(user_id,principal_id,active) ORDER BY user_id) FROM users),
          'permissions', (SELECT json_agg(json_build_array(principal_id,permission_id,resource_id)
                       ORDER BY principal_id,permission_id,resource_id) FROM adminprivilege),
          'config', (SELECT json_agg(json_build_array(config_id,cluster_id,type_name,version_tag,md5(config_data))::text
                       ORDER BY config_id) FROM clusterconfig),
          'active', (SELECT json_agg(config_id ORDER BY config_id) FROM clusterconfig WHERE selected=1),
          'requests', (SELECT count(*) FROM request),
          'pending', (SELECT count(*) FROM request WHERE status IN ('PENDING','QUEUED','IN_PROGRESS','HOLDING')),
          'tables', (SELECT coalesce(json_agg(table_name ORDER BY table_name),'[]'::json)
                     FROM information_schema.tables WHERE table_schema='{schema}' AND table_name IN ({tables}))
        ) FROM pg_database d WHERE d.datname=current_database();
        """.format(schema=self.schema, tables=",".join("'" + t + "'" for t in TABLES))
        result = self.query(sql, name)
        require(result["name"] == name and result["owner"] == self.owner
                and type(result["oid"]) is int, "database_identity")
        return result

    def dump(self, path):
        self.idle()
        with path.open("xb") as stream:
            run(self.command("pg_dump", "-w", "-Fc", self.name), target=stream,
                timeout=1200, code="database_backup")
            stream.flush()
            os.fsync(stream.fileno())

    def restore_copy(self, archive, target, expected):
        require(target in (self.temp, self.copy) and target not in self.inventory(),
                "restore_target_exists")
        run(self.command("createdb", "-w", "-O", self.owner, "-T", "template0", target),
            code="create_empty_copy")
        with archive.open("rb") as stream:
            run(self.command("pg_restore", "-w", "--exit-on-error", "--single-transaction", "-d", target),
                source=stream, timeout=1200, code="restore_failed")
        restored = self.snapshot(target)
        same_restore(expected, restored)
        return restored["oid"]

    def switch(self, expected, restored_oid, migrated, activated):
        ids = self.inventory()
        require(ids.get(self.name) == expected["oid"] and ids.get(self.copy) == restored_oid
                and self.failed not in ids and restored_oid != expected["oid"], "switch_identity")
        self.idle()
        for _ in range(2):
            restored = self.snapshot(self.copy)
            require(restored["oid"] == restored_oid, "restore_identity_changed")
            same_restore(expected, restored)
            check_rollback(migrated, self.snapshot(), activated)
            if not self.idle():
                break
        else:
            raise Refused("database_in_use")
        require(rollback_open(activated), "rollback_window_closed")
        # One transaction: no drop, no forced disconnect, and preserve the failed database.
        sql = """
        BEGIN;
        DO $$ BEGIN
          IF NOT EXISTS (SELECT FROM pg_database WHERE datname='{name}' AND oid={before})
             OR NOT EXISTS (SELECT FROM pg_database WHERE datname='{copy}' AND oid={after})
          THEN RAISE EXCEPTION 'identity changed'; END IF;
        END $$;
        ALTER DATABASE "{name}" RENAME TO "{failed}";
        ALTER DATABASE "{copy}" RENAME TO "{name}";
        COMMIT;
        SELECT json_object_agg(datname,oid::bigint) FROM pg_database
          WHERE datname IN ('{name}','{failed}');
        """.format(name=self.name, copy=self.copy, failed=self.failed,
                   before=expected["oid"], after=restored_oid)
        require(self.query(sql) == {self.name: restored_oid, self.failed: expected["oid"]},
                "switch_unconfirmed")
        actual = self.snapshot()
        require(actual == dict(expected, oid=restored_oid), "switched_database_mismatch")
        return actual
