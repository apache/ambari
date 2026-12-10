# Licensed to the Apache Software Foundation (ASF) under one or more
# contributor license agreements. See the NOTICE file distributed with
# this work for additional information regarding copyright ownership.
# The ASF licenses this file to You under the Apache License, Version 2.0
# (the "License"); you may not use this file except in compliance with
# the License. You may obtain a copy of the License at
# http://www.apache.org/licenses/LICENSE-2.0
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Exercise actual service environment templates through Bash and JSON observations."""
import importlib.util
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

from jinja2 import Template

SERVICES = Path(__file__).resolve().parents[2] / "main/resources/stacks/BIGTOP/3.2.0/services"
spec = importlib.util.spec_from_file_location("bigtop_hdfs_java", SERVICES / "HDFS/package/scripts/hdfs_java.py")
HDFS_JAVA = importlib.util.module_from_spec(spec)
spec.loader.exec_module(HDFS_JAVA)


def content(service, file_name, property_name):
  tree = ET.parse(SERVICES / service / "configuration" / file_name)
  return next(prop.findtext("value") for prop in tree.getroot().findall("property")
              if prop.findtext("name") == property_name)


class TestServiceJavaEnvironments(unittest.TestCase):
  def observe(self, template, context, directory):
    path = directory / "service-env.sh"
    path.write_text(Template(template).render(**context))
    script = 'set -e; source "$1"; exec "$2" -c \'import json,os; print(json.dumps(dict(os.environ)))\''
    result = subprocess.run(["bash", "-c", script, "service-java-test", str(path), sys.executable],
                            check=True, capture_output=True, text=True, timeout=15,
                            env={"PATH": os.environ["PATH"]}, cwd=directory)
    return json.loads(result.stdout)

  def test_hdfs_template_uses_the_selected_home_and_typed_version(self):
    template = content("HDFS", "hadoop-env.xml", "content")
    with tempfile.TemporaryDirectory() as temporary:
      root = Path(temporary)
      sentinel = root / "unexpected-command"
      home = str(root / "jdk space'$(touch unexpected-command)")
      executable = Path(home) / "bin/java"
      executable.parent.mkdir(parents=True)
      probe_marker = root / "unexpected-version-probe"
      executable.write_text("#!/bin/sh\n: > " + shlex.quote(str(probe_marker)) + "\nexit 1\n")
      executable.chmod(0o755)
      for feature in (8, 11, 17):
        with self.subTest(feature=feature):
          context = HDFS_JAVA.java_runtime_context({"java_home": home, "java_version": str(feature)})
          observed = self.observe(template, context, root)
          self.assertEqual(home, observed["JAVA_HOME"])
          self.assertEqual(feature == 17, "--add-opens=java.base/java.lang=ALL-UNNAMED" in observed["HADOOP_OPTS"])
          self.assertFalse(sentinel.exists())
          self.assertFalse(probe_marker.exists())

  def test_hdfs_declared_feature_accepts_legacy_version_numbers_without_using_a_banner(self):
    for version, expected in (("1.8.0_411", 8), ("11.0.21", 11), (17, 17), (None, None), (True, None), ("invalid", None)):
      with self.subTest(version=version):
        self.assertEqual(expected, HDFS_JAVA.java_runtime_context({"java_home": "/opt/jdk", "java_version": version})["java_feature_version"])
    with self.assertRaises(ValueError):
      HDFS_JAVA.java_runtime_context({"java_home": "relative", "java_version": "11"})

  def test_zookeeper_template_keeps_its_selected_home_and_executable(self):
    template = content("ZOOKEEPER", "zookeeper-env.xml", "content")
    with tempfile.TemporaryDirectory() as temporary:
      root = Path(temporary)
      home = str(root / "java8 space'home")
      context = {"java64_home_shell": shlex.quote(home), "java_executable_shell": shlex.quote(home + "/bin/java")}
      observed = self.observe(template, context, root)
      self.assertEqual(home, observed["JAVA_HOME"])
      self.assertEqual(home + "/bin/java", observed["JAVA"])
