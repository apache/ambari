#!/usr/bin/env python3
"""
Licensed to the Apache Software Foundation (ASF) under one
or more contributor license agreements. See the NOTICE file
distributed with this work for additional information
regarding copyright ownership. The ASF licenses this file
to you under the Apache License, Version 2.0 (the
"License"); you may not use this file except in compliance
with the License. You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing,
software distributed under the License is distributed on an
"AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY
KIND, either express or implied. See the License for the
specific language governing permissions and limitations
under the License.
"""

from itertools import product
from pathlib import Path
import unittest
import xml.etree.ElementTree as ET


RESOURCES = Path(__file__).resolve().parents[2] / "main/resources"
STACKS = RESOURCES / "stacks/BIGTOP"
DEPENDENCY = "AMBARI_INFRA_SOLR/INFRA_SOLR_CLIENT"
XSI_TYPE = "{http://www.w3.org/2001/XMLSchema-instance}type"


def ranger_service(version):
  return ET.parse(STACKS / version / "services/RANGER/metainfo.xml").find(
    "services/service"
  )


def admin_dependencies(service):
  return service.findall(
    "components/component[name='RANGER_ADMIN']/dependencies/dependency"
  )


class TestBigtop360RangerDependencies(unittest.TestCase):
  def setUp(self):
    self.parent = ranger_service("3.3.0")
    self.child = ranger_service("3.6.0")

  def test_child_overrides_the_existing_dependency_without_deleting_it(self):
    parent = admin_dependencies(self.parent)
    child = admin_dependencies(self.child)
    self.assertEqual([DEPENDENCY], [item.findtext("name") for item in parent])
    self.assertEqual([DEPENDENCY], [item.findtext("name") for item in child])
    self.assertEqual(2, len(parent[0].findall("conditions/condition")))
    self.assertEqual("host", child[0].findtext("scope"))
    self.assertEqual("true", child[0].findtext("auto-deploy/enabled"))
    self.assertEqual([], self.child.findall(".//deleted"))
    self.assertEqual("2.8.0-1", self.child.findtext("version"))

  def test_infra_dependency_requires_both_runtime_solr_flags(self):
    self.assertEqual(
      ET.tostring(admin_dependencies(self.parent)[0].find("conditions")),
      ET.tostring(admin_dependencies(self.child)[0].find("conditions")),
    )
    conditions = admin_dependencies(self.child)[0].findall("conditions/condition")
    self.assertEqual(2, len(conditions))
    properties = set()
    for condition in conditions:
      self.assertEqual("propertyValueEquals", condition.get(XSI_TYPE))
      self.assertEqual("ranger-env", condition.findtext("configType"))
      self.assertEqual("true", condition.findtext("propertyValue"))
      properties.add(condition.findtext("property"))
    self.assertEqual(
      {"xasecure.audit.destination.solr", "is_solrCloud_enabled"}, properties
    )
    for audit, cloud in product(("false", "true"), repeat=2):
      with self.subTest(audit=audit, cloud=cloud):
        configuration = {
          "xasecure.audit.destination.solr": audit,
          "is_solrCloud_enabled": cloud,
        }
        required = all(
          configuration[condition.findtext("property")]
          == condition.findtext("propertyValue")
          for condition in conditions
        )
        self.assertEqual(audit == "true" and cloud == "true", required)

  def test_native_package_lists_preserve_every_ranger_package(self):
    inherited = {
      item.findtext("osFamily"): [
        (package.findtext("name"), package.findtext("condition"))
        for package in item.findall("packages/package")
      ]
      for item in self.parent.findall("osSpecifics/osSpecific")
    }
    overrides = {
      item.findtext("osFamily"): [
        (package.findtext("name"), package.findtext("condition"))
        for package in item.findall("packages/package")
      ]
      for item in self.child.findall("osSpecifics/osSpecific")
    }
    self.assertEqual(set(inherited), set(overrides))
    for family, packages in inherited.items():
      with self.subTest(os_family=family):
        self.assertNotIn("ambari-infra-solr-client", [item[0] for item in packages])
        self.assertEqual(
          packages,
          overrides[family],
        )
        self.assertEqual(3, len(overrides[family]))

  def test_conditional_client_component_owns_its_real_package(self):
    infra = ET.parse(
      RESOURCES / "common-services/AMBARI_INFRA_SOLR/3.0.0/metainfo.xml"
    ).find("services/service")
    client = infra.find("components/component[name='INFRA_SOLR_CLIENT']")
    self.assertEqual("CLIENT", client.findtext("category"))
    for platform in infra.findall("osSpecifics/osSpecific"):
      packages = platform.findall("packages/package")
      client_packages = [
        package for package in packages
        if package.findtext("name") == "ambari-infra-solr-client"
      ]
      self.assertEqual(1, len(client_packages))
      self.assertIsNone(client_packages[0].find("condition"))


if __name__ == "__main__":
  unittest.main()
