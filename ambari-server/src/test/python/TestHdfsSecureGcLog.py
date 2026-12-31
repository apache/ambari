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
  def options(self, launcher, unified=True, environment=ENVIRONMENT):
    document = ET.parse(environment)
    content = next(prop.findtext("value") for prop in document.findall("property") if prop.findtext("name") == "content")
    assignment = next(line for line in content.splitlines() if line.startswith("HADOOP_DATANODE_OPTS="))
    start = content.index('if [ "$ambari_java_major" != 8 ]')
    end = content.index("\nfi", start) + len("\nfi")
    helper = "ambari_java_major=" + ("11" if unified else "8") + "\n" + content[start:end]
    rendered = Template(helper + "\n" + assignment).render(hdfs_log_dir_prefix="/var/log/hadoop", hdfs_user="data_user", dtnode_heapsize="384m")
    script = rendered + '\nexport HADOOP_DATANODE_OPTS\npython3 -c \'import json,os;print(json.dumps({"options":os.environ["HADOOP_DATANODE_OPTS"]}))\''
    result = subprocess.run(["bash", "-c", script], env={**os.environ, "USER": launcher, "HADOOP_DATANODE_OPTS": ""}, text=True, capture_output=True, check=True)
    return json.loads(result.stdout)["options"]

  def test_privileged_launcher_uses_the_configured_daemon_log_directory(self):
    options = self.options("root")
    self.assertIn("file=/var/log/hadoop/data_user/gc-datanode.log:", options)
    self.assertNotIn("/var/log/hadoop/root/", options)

  def test_bigtop_360_datanode_log_directory_does_not_depend_on_launcher(self):
    environment = ENVIRONMENT.parents[4] / "3.6.0/services/HDFS/configuration/hadoop-env.xml"
    for launcher in ("root", "data_user"):
      for unified in (True, False):
        with self.subTest(launcher=launcher, unified=unified):
          options = self.options(launcher, unified, environment)
          self.assertIn("/var/log/hadoop/data_user/gc-datanode.log", options)
          self.assertNotIn("/var/log/hadoop/root/", options)

  def test_unprivileged_launcher_uses_the_same_service_log_directory(self):
    self.assertIn("file=/var/log/hadoop/data_user/gc-datanode.log:", self.options("data_user"))

  def test_legacy_gc_logging_uses_the_same_service_log_directory(self):
    for launcher in ("root", "data_user"):
      with self.subTest(launcher=launcher):
        options = self.options(launcher, unified=False)
        self.assertIn("-Xloggc:/var/log/hadoop/data_user/gc-datanode.log", options)
        self.assertNotIn("/var/log/hadoop/root/", options)
