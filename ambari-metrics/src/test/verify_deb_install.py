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


"""Exercise the actual package in an empty, disposable, network-disabled Ubuntu container."""
import grp
import os
from pathlib import Path
import pwd
import stat
import subprocess
import sys
import tempfile
import unittest


class MetricsInstall(unittest.TestCase):
    def test_install_reinstall_and_unsafe_directories(self):
        name = "ambari-metrics"
        data = Path("/var/lib/ambari-metrics/victoriametrics")
        roots = [Path(base) / name for base in ("/etc", "/var/lib", "/var/log", "/run")]
        self.assertTrue(Path("/.dockerenv").exists())
        self.assertEqual(os.environ.get("DISPOSABLE_METRICS_TEST"), "yes")
        self.assertEqual(os.getuid(), 0)
        self.assertEqual(os.listdir("/sys/class/net"), ["lo"])
        self.assertFalse(any(os.path.lexists(p) for p in roots))
        self.assertFalse(Path("/var/lib/dpkg/info/ambari-metrics.postinst").exists())
        self.assertEqual(subprocess.check_output(["dpkg-deb", "-f", DEB, "Package"]).strip(), b"ambari-metrics")
        with self.assertRaises(KeyError):
            pwd.getpwnam(name)

        def install():
            subprocess.run(["dpkg", "-i", DEB], capture_output=True, check=True)
            user = pwd.getpwnam(name)
            self.assertGreater(user.pw_uid, 0)
            self.assertLess(user.pw_uid, 1000)
            self.assertEqual(user.pw_gid, grp.getgrnam(name).gr_gid)
            self.assertNotEqual(user.pw_gid, 0)
            for path in [*roots, data]:
                info = path.lstat()
                self.assertTrue(stat.S_ISDIR(info.st_mode))
                self.assertEqual((info.st_uid, info.st_gid), (user.pw_uid, user.pw_gid))
                self.assertEqual(stat.S_IMODE(info.st_mode), 0o750)
            return user.pw_uid, user.pw_gid, data.stat().st_ino

        def refused():
            result = subprocess.run(["/var/lib/dpkg/info/ambari-metrics.postinst", "configure"],
                                    capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"unsafe service identity or directory", result.stderr)

        initial = install()
        marker = data / "retained"
        marker.write_bytes(b"retained")
        self.assertEqual(initial, install())
        self.assertEqual(marker.read_bytes(), b"retained")
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp)
            before = target.stat()
            for path in (data, roots[0]):
                saved = path.with_name(path.name + ".saved")
                path.rename(saved)
                try:
                    path.symlink_to(target)
                    refused()
                    self.assertTrue(path.is_symlink())
                    self.assertEqual(before, target.stat())
                    self.assertEqual([], list(target.iterdir()))
                    path.unlink()
                    path.touch()
                    refused()
                    self.assertTrue(path.is_file())
                finally:
                    path.unlink(missing_ok=True)
                    saved.rename(path)
        self.assertEqual(marker.read_bytes(), b"retained")


if __name__ == "__main__":
    DEB = sys.argv.pop(1)
    unittest.main()
