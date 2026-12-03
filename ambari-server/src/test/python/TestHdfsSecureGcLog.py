# Licensed to the Apache Software Foundation (ASF) under one or more
# contributor license agreements. See the NOTICE file distributed with this
# work for additional information regarding copyright ownership. The ASF
# licenses this file to You under the Apache License, Version 2.0.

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
  def options(self, launcher):
    document = ET.parse(ENVIRONMENT)
    content = next(prop.findtext("value") for prop in document.findall("property") if prop.findtext("name") == "content")
    assignment = next(line for line in content.splitlines() if line.startswith("HADOOP_DATANODE_OPTS="))
    rendered = Template(assignment).render(hdfs_log_dir_prefix="/var/log/hadoop", hdfs_user="data_user", dtnode_heapsize="384m")
    script = rendered + '\nexport HADOOP_DATANODE_OPTS\npython3 -c \'import json,os;print(json.dumps({"options":os.environ["HADOOP_DATANODE_OPTS"]}))\''
    result = subprocess.run(["bash", "-c", script], env={**os.environ, "USER": launcher, "HADOOP_DATANODE_OPTS": ""}, text=True, capture_output=True, check=True)
    return json.loads(result.stdout)["options"]

  def test_privileged_launcher_uses_the_configured_daemon_log_directory(self):
    options = self.options("root")
    self.assertIn("file=/var/log/hadoop/data_user/gc-datanode.log:", options)
    self.assertNotIn("/var/log/hadoop/root/", options)

  def test_unprivileged_launcher_uses_the_same_service_log_directory(self):
    self.assertIn("file=/var/log/hadoop/data_user/gc-datanode.log:", self.options("data_user"))
