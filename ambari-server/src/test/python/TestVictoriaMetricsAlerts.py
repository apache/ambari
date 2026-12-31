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

import json
import unittest
from pathlib import Path
from xml.etree import ElementTree


class TestVictoriaMetricsAlerts(unittest.TestCase):
  def test_provider_roles_do_not_claim_a_bigtop_repository_version(self):
    stack = Path(__file__).resolve().parents[2] / "main/resources/stacks/BIGTOP/3.2.0"
    metadata = ElementTree.parse(stack / "services/VICTORIAMETRICS/metainfo.xml")
    packages = metadata.findall(".//packages/package/name")
    self.assertEqual({"ambari-metrics"}, {item.text for item in packages})
    selectors = json.loads((stack / "properties/stack_packages.json").read_text())
    self.assertNotIn("VICTORIAMETRICS", selectors["BIGTOP"]["stack-select"])
    roles = {
      item.findtext("name"): item.findtext("versionAdvertised")
      for item in metadata.findall(".//components/component")
    }
    self.assertEqual(
      {"VICTORIAMETRICS_SERVER", "VMAGENT", "VMAUTH", "VMSELECT", "VMSTORAGE", "VMINSERT"},
      set(roles),
    )
    for role, advertised in roles.items():
      with self.subTest(role=role):
        self.assertEqual("false", advertised)

  def test_each_deployed_role_checks_its_own_configured_health_endpoint(self):
    service = (
      Path(__file__).resolve().parents[2]
      / "main/resources/stacks/BIGTOP/3.2.0/services/VICTORIAMETRICS"
    )
    components = ElementTree.parse(service / "metainfo.xml").findall(
      ".//components/component/name"
    )
    definitions = json.loads((service / "alerts.json").read_text())["VICTORIAMETRICS"]
    self.assertEqual({component.text for component in components}, set(definitions))
    names = set()
    for role, alerts in definitions.items():
      with self.subTest(role=role):
        self.assertEqual(1, len(alerts))
        alert = alerts[0]
        self.assertNotIn(alert["name"], names)
        names.add(alert["name"])
        self.assertTrue(alert["enabled"])
        self.assertEqual("ANY", alert["scope"])
        self.assertEqual(1, alert["interval"])
        source = alert["source"]
        self.assertEqual("WEB", source["type"])
        self.assertEqual({"ok", "warning", "critical"}, set(source["reporting"]))
        prefix = "server" if role == "VICTORIAMETRICS_SERVER" else role.lower()
        key = prefix + "_http_port"
        sites = [
          path.stem for path in (service / "configuration").glob("*.xml")
          if ElementTree.parse(path).find(f"./property[name='{key}']") is not None
        ]
        self.assertEqual(1, len(sites))
        self.assertEqual(
          "http://0.0.0.0:{{" + sites[0] + "/" + key + "}}/health",
          source["uri"]["http"],
        )
