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
# limitations under the License

"""Validate packaged Ubuntu payloads against Maven's checksum-verified staging area."""

import hashlib
from pathlib import Path
import subprocess
import sys
import tarfile

PROGRAMS = {
    "victoria-metrics-prod", "vmagent-prod", "vmauth-prod",
    "vminsert-prod", "vmselect-prod", "vmstorage-prod",
}


def verify(deb):
    stage = deb.parent / "package-root"
    expected = {path.relative_to(stage): path for path in stage.rglob("*") if path.is_file()}
    project = Path(__file__).resolve().parents[3]
    docs = Path("usr/share/doc/ambari-metrics")
    expected[docs / "copyright"] = project / "LICENSE.txt"
    expected[docs / "NOTICE.txt"] = project / "NOTICE.txt"
    binaries = {Path("usr/lib/ambari-metrics/providers/victoriametrics/bin") / name
                for name in PROGRAMS}
    if not binaries <= expected.keys():
        raise ValueError("Incomplete staged provider")
    seen = set()
    with subprocess.Popen(["dpkg-deb", "--fsys-tarfile", deb], stdout=subprocess.PIPE) as proc:
        with tarfile.open(mode="r|", fileobj=proc.stdout) as archive:
            for member in archive:
                path = Path(member.name)
                if member.isdir():
                    continue
                if not member.isfile() or path not in expected or path in seen:
                    raise ValueError(f"Unexpected payload: {path}")
                mode = 0o755 if path in binaries else 0o644
                if (member.uid, member.gid, member.mode) != (0, 0, mode):
                    raise ValueError(f"Invalid file permissions: {path}")
                digest = hashlib.sha256()
                with archive.extractfile(member) as source:
                    for chunk in iter(lambda: source.read(1024 * 1024), b""):
                        digest.update(chunk)
                if digest.digest() != hashlib.sha256(expected[path].read_bytes()).digest():
                    raise ValueError(f"Payload mismatch: {path}")
                seen.add(path)
        if proc.wait() != 0 or seen != expected.keys():
            raise ValueError("Incomplete DEB payload")


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
