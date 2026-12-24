# Licensed to the Apache Software Foundation (ASF) under one
# or more contributor license agreements. See the NOTICE file
# distributed with this work for additional information
# regarding copyright ownership. The ASF licenses this file
# to you under the Apache License, Version 2.0 (the
# "License"); you may not use this file except in compliance
# with the License. You may obtain a copy of the License at
#
# http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing,
# software distributed under the License is distributed on an
# "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY
# KIND, either express or implied. See the License for the
# specific language governing permissions and limitations
# under the License.

import json
import os
from pathlib import Path
import subprocess
import unittest
import xml.etree.ElementTree as ET

from jinja2 import Template


ENVIRONMENT = (
  Path(__file__).resolve().parents[2]
  / "main/resources/stacks/BIGTOP/3.2.0/services/HDFS/configuration/hadoop-env.xml"
)


class TestHdfsSecureGcLog(unittest.TestCase):
  def options(self, launcher, unified=True):
    document = ET.parse(ENVIRONMENT)
    content = next(prop.findtext("value") for prop in document.findall("property") if prop.findtext("name") == "content")
    assignment = next(line for line in content.splitlines() if line.startswith("HADOOP_DATANODE_OPTS="))
    # Include the template's GC helper and control only the JVM capability probe.
    start = content.index('if "$JAVA_HOME/bin/java" -Xlog:gc')
    end = content.index("\nfi", start) + len("\nfi")
    helper = content[start:end].replace('"$JAVA_HOME/bin/java"', "true" if unified else "false")
    rendered = Template(helper + "\n" + assignment).render(hdfs_log_dir_prefix="/var/log/hadoop", hdfs_user="data_user", dtnode_heapsize="384m")
    script = rendered + '\nexport HADOOP_DATANODE_OPTS\npython3 -c \'import json,os;print(json.dumps({"options":os.environ["HADOOP_DATANODE_OPTS"]}))\''
    result = subprocess.run(["bash", "-c", script], env={**os.environ, "USER": launcher, "HADOOP_DATANODE_OPTS": ""}, text=True, capture_output=True, check=True)
    return json.loads(result.stdout)["options"]

  def test_privileged_launcher_uses_the_configured_daemon_log_directory(self):
    options = self.options("root")
    self.assertIn("file=/var/log/hadoop/data_user/gc-datanode.log:", options)
    self.assertNotIn("/var/log/hadoop/root/", options)

  def test_unprivileged_launcher_uses_the_same_service_log_directory(self):
    self.assertIn("file=/var/log/hadoop/data_user/gc-datanode.log:", self.options("data_user"))

  def test_legacy_gc_logging_uses_the_same_service_log_directory(self):
    for launcher in ("root", "data_user"):
      with self.subTest(launcher=launcher):
        options = self.options(launcher, unified=False)
        self.assertIn("-Xloggc:/var/log/hadoop/data_user/gc-datanode.log", options)
        self.assertNotIn("/var/log/hadoop/root/", options)
