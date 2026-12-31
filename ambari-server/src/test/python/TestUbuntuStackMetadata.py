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

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
"""

from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
import xml.etree.ElementTree as ET

from ambari_commons import OSCheck, os_check
from resource_management.core.exceptions import Fail
from resource_management.libraries.functions.repository_util import CommandRepositoryItem
from resource_management.libraries.script import Script


RESOURCES = Path(__file__).resolve().parents[2] / "main/resources"


class TestUbuntuStackMetadata(TestCase):
  def test_supported_ubuntu_releases_match_the_production_os_registry(self):
    path = Path(os_check.RESOURCES_DIR) / os_check.OSFAMILY_JSON_RESOURCE
    ubuntu = os_check._load_os_family_data(path)["mapping"]["ubuntu"]
    self.assertEqual(["ubuntu"], ubuntu["distro"])
    self.assertTrue({20, 22, 24}.issubset(ubuntu["versions"]))

    schema = ET.parse(RESOURCES / "version_definition.xsd")
    families = {
      item.get("value")
      for item in schema.findall(
        "xs:simpleType[@name='family-type']/xs:restriction/xs:enumeration",
        {"xs": "http://www.w3.org/2001/XMLSchema"},
      )
    }
    for version in ubuntu["versions"]:
      self.assertIn(f"ubuntu{version}", families)

  @patch.object(os_check, "_is_oracle_linux", lambda: False)
  def test_host_release_selects_the_corresponding_apt_suite(self):
    repos = ET.parse(RESOURCES / "stacks/BIGTOP/3.6.0/repos/repoinfo.xml")
    for release, suite in (("22.04", "jammy"), ("24.04", "noble")):
      with self.subTest(release=release), patch.object(
        OSCheck, "os_distribution", return_value=("ubuntu", release, suite)
      ):
        self.assertTrue(OSCheck.is_ubuntu_family())
        family = OSCheck.get_os_family() + OSCheck.get_os_major_version()
        self.assertEqual(suite, OSCheck.get_os_release_name())
        repo = repos.find(f"os[@family='{family}']/repo")
        self.assertIsNotNone(repo)
        item = CommandRepositoryItem(None, {
          "repoId": repo.findtext("repoid"),
          "repoName": repo.findtext("reponame"),
          "distribution": repo.findtext("distribution"),
          "components": repo.findtext("components"),
        })
        self.assertEqual([suite, "main"], item.ubuntu_components)

  @patch.object(os_check, "_is_oracle_linux", lambda: False)
  def test_versioned_deb_names_do_not_match_rpm_candidates(self):
    template = "hadoop-${stack_version}-client"
    with patch.object(Script, "instance", None), patch.object(Script, "config", {}):
      script = Script()
      for release, suite in (("22.04", "jammy"), ("24.04", "noble")):
        with self.subTest(release=release), patch.object(
          OSCheck, "os_distribution", return_value=("ubuntu", release, suite)
        ):
          self.assertEqual(
            "hadoop-3-6-0-client",
            script.get_package_from_available(template, ["hadoop-3-6-0-client"]),
          )
          with self.assertRaises(Fail):
            script.get_package_from_available(template, ["hadoop_3_6_0-client"])
