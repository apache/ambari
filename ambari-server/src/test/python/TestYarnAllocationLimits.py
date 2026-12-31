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

from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from ambari_commons import import_utils


class TestYarnAllocationLimits(TestCase):
  def setUp(self):
    stacks = Path(__file__).resolve().parents[2] / "main/resources/stacks"
    for name in ("ambari_configuration", "stack_advisor"):
      path = str(stacks / (name + ".py"))
      with open(path, "rb") as source:
        module = import_utils.load_module(
          name, source, path, (".py", "rb", import_utils.PY_SOURCE)
        )
    self.advisor = module.DefaultStackAdvisor()

  def calculate(self, properties, context):
    services = {
      "services": [],
      "configurations": {"yarn-site": {"properties": properties}},
      self.advisor.ADVISOR_CONTEXT: {self.advisor.CALL_TYPE: context},
    }
    configs = {}
    host = {"total_mem": 65536000}
    summary = {
      "containers": 45,
      "ramPerContainer": 1024,
      "yarnMinContainerSize": 1024,
      "referenceNodeManagerHost": host,
    }
    with patch.object(
      self.advisor, "getConfigurationClusterSummary", return_value=summary
    ), patch.object(self.advisor, "getHostWithComponent", return_value=host):
      self.advisor.calculateYarnAllocationSizes(configs, services, {"items": []})
    return configs["yarn-site"]

  def test_new_cluster_uses_the_recommended_node_capacity_as_the_bound(self):
    for defaults in (
      {"yarn.nodemanager.resource.memory-mb": "5120",
       "yarn.nodemanager.resource.percentage-physical-cpu-limit": "80"},
      {"yarn.nodemanager.resource.percentage-physical-cpu-limit": "80"},
      {},
    ):
      with self.subTest(defaults=defaults):
        data = self.calculate(defaults, "recommendConfigurations")
        self.assertEqual("46080", data["properties"]["yarn.scheduler.maximum-allocation-mb"])
        for key in ("yarn.scheduler.maximum-allocation-mb", "yarn.scheduler.minimum-allocation-mb"):
          self.assertEqual("46080", data["property_attributes"][key]["maximum"])

  def test_an_existing_allocation_uses_the_configured_capacity(self):
    data = self.calculate({"yarn.nodemanager.resource.memory-mb": "4096"}, "validateConfigurations")
    self.assertEqual("4096", data["properties"]["yarn.scheduler.maximum-allocation-mb"])
    self.assertEqual("4096", data["property_attributes"]["yarn.scheduler.maximum-allocation-mb"]["maximum"])
