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

"""Code executed on a single Rocky 8 node. No shell, arbitrary command or path RPC."""
import configparser
import os
import platform
import re
import shutil
import socket
import stat
import subprocess
from pathlib import Path

from contract import (ROOT, SOURCE, TARGET, check_db, checksum, decode, digest,
                      exclusive, protected, require, sync)
from postgres import Database, run

AGENT = Path("/etc/ambari-agent/conf/ambari-agent.ini")
KEYS = Path("/var/lib/ambari-agent/keys")
ENV = Path("/var/lib/ambari-agent/ambari-env.sh")
SERVER_CA = Path("/var/lib/ambari-server/keys/ca.crt")
PROPERTIES = Path("/etc/ambari-server/conf/ambari.properties")
RPM = """
import json,rpm,sys
ts = rpm.TransactionSet()
if sys.argv[1] == "disk":
    headers = list(ts.dbMatch("name", sys.argv[2]))
else:
    with open(sys.argv[1], "rb") as f:
        headers = [ts.hdrFromFdno(f.fileno())]
print(json.dumps([{k:h[k] for k in ('name','epoch','version','release','arch')} for h in headers]))
"""


def rpm(role, path="disk"):
    name = "ambari-" + role
    values = decode(run(["/usr/libexec/platform-python", "-c", RPM, str(path), name], code="rpm_query"))
    require(len(values) == 1 and values[0]["name"] == name and values[0]["arch"] == "x86_64",
            "rpm_identity")
    return values[0]


def no_bind(paths, mountinfo):
    for line in mountinfo.splitlines():
        mount = Path(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), line.split()[4]))
        for path in paths:
            require(path != mount and path not in mount.parents, "mount_in_managed_tree")


def identity():
    system = dict(line.split("=", 1) for line in Path("/etc/os-release").read_text().splitlines()
                  if "=" in line)
    require(system["ID"].strip('"') == "rocky"
            and system["VERSION_ID"].strip('"').split(".")[0] == "8"
            and platform.machine() == "x86_64", "unsupported_platform")
    machine = Path("/etc/machine-id").read_text().strip()
    require(re.fullmatch("[0-9a-f]{32}", machine) is not None, "machine_identity")
    return {"host": socket.getfqdn(), "identity": digest([machine, socket.getfqdn()])}


def endpoint(spec):
    conf = configparser.ConfigParser(interpolation=None)
    conf.read(AGENT)
    require(conf.get("server", "hostname") == spec["server"], "wrong_agent_server")
    require(Path(conf.get("security", "keysdir")) == KEYS
            and Path(conf.get("security", "ca_cert_path", fallback="") or KEYS / "ca.crt") == KEYS / "ca.crt"
            and conf.get("security", "server_crt", fallback="ca.crt") == "ca.crt", "custom_keys_path")


def db_endpoint(spec, path=None):
    cfg = {}
    for line in (path or PROPERTIES).read_text().split("\n"):
        if not line.strip() or line.lstrip(" \t").startswith(("#", "!")):
            continue
        # Only the package's single-line key=value format. Do not approximate
        # Java Properties continuations, escaped keys or alternate separators.
        key, sep, value = line.partition("=")
        require(sep and re.fullmatch(r"[A-Za-z0-9_.-]+", key)
                and not line.endswith("\\"), "ambiguous_properties")
        if key.startswith("server.jdbc."):
            require(key not in cfg, "duplicate_jdbc_property")
            cfg[key] = value
    db = spec["database"]
    valid = {"jdbc:postgresql://%s:%d/%s" % (host, db["port"], db["name"])
             for host in (spec["server"], "localhost", "127.0.0.1")}
    # java.util.Properties escapes ':' when rewriting this property on upgrade.
    jdbc = cfg.get("server.jdbc.url", "").replace(r"\:", ":")
    require(jdbc in valid
            and cfg.get("server.jdbc.postgres.schema", db["name"]) == db["schema"]
            and cfg.get("server.jdbc.user.name") == db["owner"], "unsupported_jdbc_target")


def verify_upgrade_source(spec, expected):
    # The RPM moves the original file before the helper imports these settings.
    saved = PROPERTIES.with_suffix(".properties.rpmsave")
    source = saved if os.path.lexists(saved) else PROPERTIES
    require(stat.S_ISREG(source.lstat().st_mode) and checksum(source) == expected,
            "upgrade_properties_changed")
    db_endpoint(spec, source)


def stopped(server):
    # A missing pidfile by itself is not proof that no JVM or Agent remains.
    for path in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            argv = path.read_bytes().split(bytes([0]))
        except FileNotFoundError:
            continue
        require(not any(x.endswith(b"/ambari_agent/main.py") for x in argv), "agent_running")
        if server:
            require(b"org.apache.ambari.server.controller.AmbariServer" not in argv
                    and b"org.apache.ambari.server.upgrade.SchemaUpgradeHelper" not in argv,
                    "server_running")
    result = subprocess.run(["ambari-agent", "status"], stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, timeout=30)
    require(result.returncode == 3, "agent_not_confirmed_stopped")


def guard_dirs(paths):
    no_bind(paths, Path("/proc/self/mountinfo").read_text())
    for path in paths:
        require(path.is_dir() and path.resolve() == path and path.stat().st_dev == path.parent.stat().st_dev,
                "managed_directory")


def identity_files():
    require(KEYS.resolve() == KEYS, "unsafe_key_directory")
    result = {}
    for path in KEYS.glob("*"):
        if path.suffix in (".crt", ".key"):
            require(stat.S_ISREG(path.lstat().st_mode), "unsafe_key_path")
            result[path.name] = checksum(path)
    return result


def verify_identity(before, ca):
    observed = identity_files()
    require(all(observed.get(k) == v for k, v in before.items()), "agent_identity_changed")
    require(observed.get("ca.crt") == ca, "wrong_agent_ca")
    certs = [name for name in observed if name.endswith(".crt") and name != "ca.crt"]
    require(len(certs) == 1, "agent_certificate_missing")
    run(["openssl", "verify", "-CAfile", str(KEYS / "ca.crt"), str(KEYS / certs[0])],
        code="agent_certificate_invalid")
    require(not re.search(r"(?m)^\s*(?:export\s+)?AMBARI_PASSPHRASE\s*=", ENV.read_text()),
            "bootstrap_not_consumed")
    return observed


class Node:
    def __init__(self, spec, host):
        observed = identity()
        require(observed["host"] == host["host"] and observed["identity"] == host["identity"],
                "foreign_node")
        self.spec, self.host = spec, host
        self.server = spec["server"] == host["host"]
        self.db = Database(spec) if self.server else None
        self.work = ROOT / spec["run"]
        self.roles = ["agent"] + (["server"] if self.server else [])
        self.paths = [Path(root, "ambari-" + role)
                      for role in self.roles for root in ("/etc", "/var/lib")]
        guard_dirs(self.paths)
        require(ROOT.resolve() == ROOT, "unsafe_store")
        protected(ROOT, True)
        self.archive = self.work / "host.tar"
        self.dump = self.work / "db.dump"
        self.meta = self.work / "checkpoint.json"

    def package(self, role, direction):
        require(role in self.roles, "unknown_role")
        sha = self.spec["artifacts"][role][direction]
        path = protected(ROOT / "packages" / (sha + ".rpm"))
        require(checksum(path) == sha, "package_checksum")
        header = rpm(role, path)
        version = SOURCE if direction == "old" else TARGET
        require(header["version"] == version + ".0", "package_version")
        return path, header

    def before(self):
        endpoint(self.spec)
        require(not os.path.lexists(self.work), "run_directory_exists")
        result = {"packages": {}, "agent_identity": identity_files()}
        for role in self.roles:
            _, old = self.package(role, "old")
            _, new = self.package(role, "new")
            require(rpm(role) == old, "installed_package_mismatch")
            result["packages"][role] = {"old": old, "new": new}
        if self.server:
            db_endpoint(self.spec)
            result["properties"] = checksum(PROPERTIES)
            require((Path(self.spec["jdk"]) / "bin/java").is_file(), "missing_jdk")
            result["ca"] = checksum(SERVER_CA)
            result["database"] = self.db.snapshot()
            check_db(self.spec, result["database"], SOURCE)
            require(result["database"]["pending"] == 0, "outstanding_requests")
            require(not set(self.db.inventory()).intersection({self.db.temp, self.db.copy, self.db.failed}),
                    "occupied_database_name")
        return result

    def backup(self, baseline):
        stopped(self.server)
        require(self.before() == baseline, "stale_plan")
        self.work.mkdir(mode=0o700)
        with self.archive.open("xb") as stream:
            run(["tar", "--numeric-owner", "--acls", "--xattrs", "--selinux", "-C", "/", "-cf", "-",
                 *[str(p.relative_to("/")) for p in self.paths]], target=stream,
                timeout=1800, code="archive_creation")
            stream.flush()
            os.fsync(stream.fileno())
        run(["tar", "--numeric-owner", "--acls", "--xattrs", "--selinux", "-C", "/",
             "--compare", "-f", str(self.archive)], timeout=1800, code="archive_compare")
        record = {"schema": 1, "plan": digest(self.spec), "node": self.host,
                  "baseline": baseline, "archive": checksum(self.archive)}
        if self.server:
            self.db.dump(self.dump)
            record["dump"] = checksum(self.dump)
            record["validated_oid"] = self.db.restore_copy(self.dump, self.db.temp, baseline["database"])
        exclusive(self.meta, record)
        return checksum(self.meta)

    def verify(self, seal):
        protected(self.work, True)
        require(checksum(protected(self.meta)) == seal, "checkpoint_seal")
        record = decode(self.meta.read_bytes())
        require(record["schema"] == 1 and record["plan"] == digest(self.spec)
                and record["node"] == self.host, "checkpoint_identity")
        require(checksum(protected(self.archive)) == record["archive"], "checkpoint_files")
        if self.server:
            require(checksum(protected(self.dump)) == record["dump"], "checkpoint_dump")
            require(self.db.inventory().get(self.db.temp) == record["validated_oid"], "proof_database")
        return record["baseline"]

    def replace(self, role, direction, baseline):
        path, expected = self.package(role, direction)
        versions = baseline["packages"][role]
        require(expected == versions[direction] and rpm(role) in versions.values(), "unexpected_package")
        if rpm(role) != expected:
            action = "upgrade" if direction == "new" else "downgrade"
            run(["dnf", "--disablerepo=*", "-y", action, str(path)], timeout=900, code="dnf_failed")
            require(rpm(role) == expected, "installed_nevra")
            run(["systemctl", "daemon-reload"], code="reload_failed")

    def migrate(self, baseline):
        stopped(True)
        db_endpoint(self.spec)
        self.db.idle()
        require(self.db.snapshot() == baseline["database"], "source_database_changed")
        self.replace("server", "new", baseline)
        stopped(True)
        verify_upgrade_source(self.spec, baseline["properties"])
        require(checksum(SERVER_CA) == baseline["ca"], "server_ca_changed")
        run(["ambari-server", "upgrade", "--silent", "--ambari-java-home=" + self.spec["jdk"]],
            timeout=1800, code="migration_unconfirmed")
        db_endpoint(self.spec)
        snapshot = self.db.snapshot()
        check_db(self.spec, snapshot, TARGET, baseline["database"])
        require(snapshot["permissions"] == baseline["database"]["permissions"], "privilege_drift")
        return snapshot

    def stage(self, baseline):
        stopped(self.server)
        target = self.work / "restore"
        target.mkdir(mode=0o700)
        run(["tar", "--numeric-owner", "--acls", "--xattrs", "--selinux",
             "-xf", str(self.archive), "-C", str(target)], timeout=1800, code="extract_failed")
        run(["tar", "--compare", "-f", str(self.archive), "-C", str(target)], timeout=1800,
            code="extract_compare")
        for path in self.paths:
            restored = target / path.relative_to("/")
            require(restored.resolve() == restored and restored.is_dir()
                    and restored.stat().st_dev == path.parent.stat().st_dev
                    and not os.path.lexists(self.retained(path)), "unsafe_restore_target")
        if self.server:
            self.db.idle()
            require(self.db.inventory().get(self.db.name) == baseline["database"]["oid"], "foreign_database")
            return self.db.restore_copy(self.dump, self.db.copy, baseline["database"])
        return True

    def retained(self, path):
        return path.with_name(path.name + ".before-recovery-" + self.spec["run"])

    def restore(self, baseline):
        stopped(self.server)
        for role in reversed(self.roles):
            self.replace(role, "old", baseline)
        stopped(self.server)
        guard_dirs(self.paths)
        for path in self.paths:
            restored = self.work / "restore" / path.relative_to("/")
            require(restored.is_dir() and restored.resolve() == restored and
                    not os.path.lexists(self.retained(path)), "restore_path_changed")
            path.rename(self.retained(path))
            restored.rename(path)
            sync(path.parent)
        run(["tar", "--compare", "-f", str(self.archive), "-C", "/"], timeout=1800,
            code="restored_files_mismatch")
        require(identity_files() == baseline["agent_identity"], "restored_identity")
        if self.server:
            db_endpoint(self.spec)
            require(checksum(SERVER_CA) == baseline["ca"], "restored_server_ca")
        return True

    def prepare_agent(self, baseline, ca):
        stopped(False)
        endpoint(self.spec)
        require(identity_files() == baseline["agent_identity"], "pre_upgrade_identity_changed")
        self.replace("agent", "new", baseline)
        stopped(False)
        endpoint(self.spec)
        current = identity_files()
        require(current == baseline["agent_identity"], "packaging_changed_agent_keys")
        if "ca.crt" not in current:
            incoming = protected(ROOT / "ca.crt")
            require(checksum(incoming) == ca, "untrusted_ca")
            KEYS.mkdir(mode=0o700, exist_ok=True)
            require(KEYS.resolve() == KEYS, "unsafe_key_directory")
            with (KEYS / "ca.crt").open("xb") as f:
                f.write(incoming.read_bytes())
                os.fchmod(f.fileno(), 0o644)
        require(checksum(KEYS / "ca.crt") == ca, "unexpected_ca")
        before = baseline["agent_identity"]
        existing = [name for name in before if name != "ca.crt"]
        if existing:
            require(sum(k.endswith(".key") for k in existing) == 1 and
                    sum(k.endswith(".crt") for k in existing) == 1, "incomplete_agent_identity")
            return "existing"
        return "needs_enrollment"

    def launch_agent(self, baseline, version, ca):
        endpoint(self.spec)
        require(rpm("agent") == baseline["packages"]["agent"][version], "agent_version")
        if version == "new":
            before = baseline["agent_identity"]
            current = identity_files()
            require(current == dict(before, **{"ca.crt": ca}), "unverified_identity")
            existing = [name for name in before if name != "ca.crt"]
            if existing:
                cert = next(name for name in existing if name.endswith(".crt"))
                key = next(name for name in existing if name.endswith(".key"))
                run(["openssl","verify","-CAfile",str(KEYS/"ca.crt"),str(KEYS/cert)],code="bad_certificate")
                cert_pub = run(["openssl","x509","-pubkey","-noout","-in",str(KEYS/cert)])
                key_pub = run(["openssl","pkey","-pubout","-in",str(KEYS/key)],data=b"")
                require(cert_pub == key_pub, "agent_keypair_mismatch")
            else:
                env = protected(ENV).read_text()
                require(len(re.findall(r"(?m)^\s*(?:export\s+)?AMBARI_PASSPHRASE\s*=\s*[^\s'\"].*|^\s*(?:export\s+)?AMBARI_PASSPHRASE\s*=\s*['\"][^'\"]+['\"]\s*$", env)) == 1,
                        "enrollment_not_provisioned")
        run(["ambari-agent", "start"], code="start_agent")
        return True
