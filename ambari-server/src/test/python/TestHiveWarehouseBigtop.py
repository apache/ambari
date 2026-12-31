#!/usr/bin/env python3
"""
Licensed to the Apache Software Foundation (ASF) under one
or more contributor license agreements.  See the NOTICE file
distributed with this work for additional information
regarding copyright ownership.  The ASF licenses this file
to you under the Apache License, Version 2.0 (the
"License"); you may not use this file except in compliance
with the License.  You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
"""

import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch


SCRIPTS = (
  Path(__file__).resolve().parents[2]
  / "main/resources/stacks/BIGTOP/3.2.0/services/HIVE/package/scripts"
)


class TestHiveWarehouseBigtop(TestCase):
  def setUp(self):
    spec = importlib.util.spec_from_file_location("hive", SCRIPTS / "hive.py")
    self.hive = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(self.hive)

  def server_setup(self, root, protocol=""):
    params = SimpleNamespace(
      hive_user="hive",
      user_group="hadoop",
      hive_conf_dir="/etc/hive/conf",
      start_hiveserver2_path="/tmp/start",
      config={"configurations": {"hiveserver2-site": {}},
              "configurationAttributes": {"hiveserver2-site": {}}},
      whs_dir_protocol=protocol,
      default_fs="hdfs://example",
      hive_metastore_warehouse_external_dir=root,
      tez_hook_proto_base_directory=root + "/sys.db/",
      hive_hook_proto_base_directory=None,
      hive_exec_scratchdir="/tmp/hive",
      hive_repl_rootdir=None,
      hive_repl_cmrootdir=None,
      HdfsResource=Mock(),
    )
    runtime = SimpleNamespace(stage_tez_runtime=Mock(return_value={}))
    with patch.dict(sys.modules, {"params": params, "hive_tez_runtime": runtime}), patch.multiple(
      self.hive, File=Mock(), Template=Mock(), XmlConfig=Mock(),
      format=Mock(), generate_logfeeder_input_config=Mock(),
    ):
      self.hive.setup_hiveserver2()
    return params.HdfsResource.call_args_list

  def test_external_warehouse_precedes_hook_subdirectory(self):
    root = "/warehouse/tablespace/external/hive"
    requests = self.server_setup(root)
    self.assertEqual([root, root + "/sys.db/"], [r.args[0] for r in requests[:2]])
    self.assertEqual({
      "type": "directory", "action": "create_on_execute",
      "owner": "hive", "group": "hadoop", "mode": 0o1777,
    }, requests[0].kwargs)
    self.assertEqual("execute", requests[-1].kwargs["action"])

  def test_foreign_warehouse_is_not_managed(self):
    requests = self.server_setup("s3a://warehouse/external", "s3a")
    self.assertEqual([None], [r.args[0] for r in requests])

  def test_does_not_claim_a_remote_filesystem_root(self):
    for root in ("hdfs://another-nameservice/ext", "s3a://other/bucket", "/"):
      with self.subTest(root=root):
        requests = self.server_setup(root)
        self.assertNotIn(root, [r.args[0] for r in requests])
