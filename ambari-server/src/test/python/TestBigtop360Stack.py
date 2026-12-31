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

import json
from pathlib import Path
import unittest
import xml.etree.ElementTree as ET


STACKS = Path(__file__).resolve().parents[2] / "main/resources/stacks/BIGTOP"
STACK = STACKS / "3.6.0"
CONTRACTS = Path(__file__).resolve().parent / "resources/bigtop360"


class TestBigtop360Stack(unittest.TestCase):
  EXPECTED_VERSIONS = {
    "ALLUXIO": "2.9.6-1",
    "FLINK": "1.20.1-1",
    "HBASE": "2.6.5-1",
    "HDFS": "3.4.3-1",
    "HIVE": "4.0.1-1",
    "KAFKA": "3.4.1-1",
    "LIVY": "0.9.0-1",
    "MAPREDUCE2": "3.4.3-1",
    "RANGER": "2.8.0-1",
    "RANGER_KMS": "2.8.0-1",
    "SOLR": "8.11.4-1",
    "SPARK": "3.5.8-1",
    "TEZ": "0.10.5-1",
    "YARN": "3.4.3-1",
    "ZEPPELIN": "0.11.2-1",
    "ZOOKEEPER": "3.8.4-1",
  }

  @classmethod
  def setUpClass(cls):
    cls.stack_chain = []
    version = "3.6.0"
    while version:
      if version in cls.stack_chain:
        raise AssertionError("Stack inheritance contains a cycle")
      cls.stack_chain.append(version)
      metadata = ET.parse(STACKS / version / "metainfo.xml").getroot()
      version = metadata.findtext("extends")

  def service_layer_entries(self, name):
    for version in self.stack_chain:
      for path in sorted((STACKS / version / "services").glob("*/metainfo.xml")):
        for service in ET.parse(path).findall("services/service"):
          if service.findtext("name") == name:
            yield service, path.parent

  def service_layers(self, name):
    for service, _ in self.service_layer_entries(name):
      yield service
      parent = service.findtext("extends")
      if parent and parent.startswith("common-services/"):
        common = ET.parse(STACKS.parents[1] / parent / "metainfo.xml")
        yield common.find(f"services/service[name='{name}']")

  def effective_service_field(self, name, field):
    for service in self.service_layers(name):
      value = service.find(field)
      if value is not None:
        return value
    self.fail("Missing inherited {} field for {}".format(field, name))

  def blueprint(self, name):
    with (STACK / "blueprints" / name).open(encoding="utf-8") as source:
      return json.load(source)

  def test_active_stack_inherits_existing_service_implementations(self):
    metadata = ET.parse(STACK / "metainfo.xml")
    self.assertEqual("true", metadata.findtext("versions/active"))
    self.assertEqual(["3.6.0", "3.4.0", "3.3.0", "3.2.0"], self.stack_chain)

  def test_all_stack_xml_resources_are_well_formed(self):
    for path in sorted(STACK.rglob("*.xml")):
      with self.subTest(resource=str(path.relative_to(STACK))):
        ET.parse(path)

  def test_service_versions_match_bigtop_360_bom(self):
    versions = {}
    inherited = set()
    for path in sorted((STACK / "services").glob("*/metainfo.xml")):
      for service in ET.parse(path).findall("services/service"):
        name = service.findtext("name")
        self.assertNotIn(name, versions.keys() | inherited)
        if service.find("version") is None:
          self.assertEqual(["name", "osSpecifics"], [child.tag for child in service])
          inherited.add(name)
        else:
          versions[name] = service.findtext("version")
    self.assertEqual({"AMBARI_INFRA_SOLR", "KERBEROS", "VICTORIAMETRICS"}, inherited)
    self.assertEqual(self.EXPECTED_VERSIONS, versions)

  def test_service_scripts_resolve_through_inheritance(self):
    for name in self.EXPECTED_VERSIONS:
      with self.subTest(service=name):
        components = self.effective_service_field(name, "components")
        self.assertTrue(components.findall("component"))
        package = next(
          directory / "package"
          for _, directory in self.service_layer_entries(name)
          if (directory / "package").is_dir()
        )
        for component in components.findall("component"):
          command = component.find("commandScript/script")
          if command is not None:
            self.assertTrue((package / command.text).is_file(), command.text)

  def test_versioned_rpm_package_contract_is_preserved(self):
    expected_packages = {
      "ALLUXIO": "alluxio_${stack_version}",
      "HDFS": "hadoop_${stack_version}",
      "HIVE": "hive_${stack_version}",
      "LIVY": "livy_${stack_version}",
      "MAPREDUCE2": "hadoop_${stack_version}-mapreduce",
      "RANGER": "ranger_${stack_version}-admin",
      "RANGER_KMS": "ranger_${stack_version}-kms",
      "SPARK": "spark_${stack_version}-core",
      "YARN": "hadoop_${stack_version}-yarn",
    }
    for name, expected in expected_packages.items():
      with self.subTest(service=name):
        os_specifics = self.effective_service_field(name, "osSpecifics")
        packages = {
          package.findtext("name")
          for os_specific in os_specifics.findall("osSpecific")
          if "redhat9" in os_specific.findtext("osFamily", "").split(",")
          for package in os_specific.findall("packages/package")
        }
        self.assertIn(expected, packages)

  def test_versioned_ubuntu_package_contract_resolves_through_inheritance(self):
    expected_packages = {
      "ALLUXIO": {"alluxio-${stack_version}"},
      "FLINK": {"flink-${stack_version}"},
      "HBASE": {
        "hbase-${stack_version}", "hadoop-${stack_version}-client",
        "phoenix-${stack_version}", "ranger-${stack_version}-hbase-plugin",
      },
      "HDFS": {
        "hadoop-${stack_version}", "hadoop-${stack_version}-client",
        "libhdfs0-${stack_version}", "ranger-${stack_version}-hdfs-plugin",
      },
      "HIVE": {
        "hive-${stack_version}", "hive-${stack_version}-hcatalog",
        "hive-${stack_version}-webhcat", "mariadb-server",
        "ranger-${stack_version}-hive-plugin",
      },
      "KAFKA": {"kafka-${stack_version}", "ranger-${stack_version}-kafka-plugin"},
      "LIVY": {
        "spark-${stack_version}-core", "spark-${stack_version}-python",
        "livy-${stack_version}",
      },
      "MAPREDUCE2": {"hadoop-${stack_version}-mapreduce"},
      "RANGER": {
        "ranger-${stack_version}-admin", "ranger-${stack_version}-usersync",
        "ranger-${stack_version}-tagsync",
      },
      "RANGER_KMS": {"ranger-${stack_version}-kms"},
      "SOLR": {"solr-${stack_version}", "curl"},
      "SPARK": {
        "spark-${stack_version}-core", "spark-${stack_version}-python",
        "spark-${stack_version}-history-server", "spark-${stack_version}-thriftserver",
        "spark-${stack_version}-datanucleus",
      },
      "TEZ": {"tez-${stack_version}"},
      "YARN": {
        "hadoop-${stack_version}-yarn", "hadoop-${stack_version}-mapreduce",
        "hadoop-${stack_version}-hdfs", "ranger-${stack_version}-yarn-plugin",
        "hbase-${stack_version}",
      },
      "ZEPPELIN": {"zeppelin-${stack_version}"},
      "ZOOKEEPER": {"zookeeper-${stack_version}"},
    }
    self.assertEqual(set(self.EXPECTED_VERSIONS), set(expected_packages))
    expected_packages.update({
      "AMBARI_INFRA_SOLR": {"ambari-infra-solr-client", "ambari-infra-solr"},
      "KERBEROS": {"krb5-user", "krb5-config"},
      "VICTORIAMETRICS": {"ambari-metrics"},
    })
    for name, expected in expected_packages.items():
      for os_family in ("ubuntu22", "ubuntu24"):
        with self.subTest(service=name, family=os_family):
          platform = self.platform(name, os_family)
          packages = [p.findtext("name") for p in platform.findall("packages/package")]
          self.assertEqual(expected, set(packages))
          self.assertEqual(len(packages), len(set(packages)))

  def platform(self, name, family):
    platforms = [
      os for os in self.effective_service_field(name, "osSpecifics").findall("osSpecific")
      if family in os.findtext("osFamily", "").split(",")
    ]
    self.assertEqual(1, len(platforms), (name, family))
    return platforms[0]

  def test_package_overlays_retain_inherited_rules(self):
    # A child osSpecifics replaces the entire parent field. Only these three
    # services already have a different package contract in BIGTOP 3.6.
    overrides = {"YARN", "RANGER", "LIVY"}
    for path in (STACK / "services").glob("*/metainfo.xml"):
      for child in ET.parse(path).findall("services/service"):
        name = child.findtext("name")
        if name in overrides:
          continue
        with self.subTest(service=name):
          layers = self.service_layers(name)
          next(layers)
          inherited = next(
            item.find("osSpecifics") for item in layers if item.find("osSpecifics") is not None
          )
          actual = child.find("osSpecifics")
          for family in actual.iter("osFamily"):
            family.text = ",".join(f for f in family.text.split(",") if f != "ubuntu24")
          self.assertEqual(
            ET.canonicalize(ET.tostring(inherited), strip_text=True),
            ET.canonicalize(ET.tostring(actual), strip_text=True),
          )

  def test_ubuntu_yarn_keeps_ats_client_and_optional_ranger_dependency(self):
    for family in ("ubuntu22", "ubuntu24"):
      ubuntu = self.platform("YARN", family)
      hbase = ubuntu.find("packages/package[name='hbase-${stack_version}']")
      self.assertIsNone(hbase.find("condition"))
      ranger = ubuntu.find("packages/package[name='ranger-${stack_version}-yarn-plugin']")
      self.assertEqual("should_install_ranger_yarn_plugin", ranger.findtext("condition"))

  def test_child_yarn_services_do_not_claim_each_others_configuration_files(self):
    directory = STACK / "services/YARN"
    services = ET.parse(directory / "metainfo.xml").findall("services/service")
    owners = {}
    for service in services:
      # ServiceInfo defaults an omitted child directory to "configuration"
      # before inheritance, so MAPREDUCE2 must repeat its nondefault directory.
      config_dir = service.findtext("configuration-dir", "configuration")
      for config_file in (directory / config_dir).glob("*.xml"):
        self.assertNotIn(config_file.stem, owners)
        owners[config_file.stem] = service.findtext("name")
    self.assertEqual("YARN", owners["yarn-env"])
    mapreduce = next(service for service in services if service.findtext("name") == "MAPREDUCE2")
    self.assertEqual("configuration-mapred", mapreduce.findtext("configuration-dir"))

  def test_repository_targets_redhat9_and_this_stack_release(self):
    repositories = ET.parse(STACK / "repos/repoinfo.xml").getroot()
    platforms = repositories.findall("os")
    self.assertEqual({"redhat9", "ubuntu22", "ubuntu24"}, {platform.get("family") for platform in platforms})
    self.assertEqual(3, len(platforms))
    repository = repositories.find("os[@family='redhat9']/repo")
    self.assertEqual("BIGTOP-3.6.0", repository.findtext("repoid"))
    self.assertEqual("bigtop", repository.findtext("reponame"))
    self.assertEqual(
      "http://repos.bigtop.apache.org/releases/3.6.0/rocky/9/$basearch",
      repository.findtext("baseurl"),
    )

  def test_ubuntu_repositories_use_the_matching_suite_and_require_a_managed_mirror(self):
    repositories = ET.parse(STACK / "repos/repoinfo.xml").getroot()
    for family, suite in (("ubuntu22", "jammy"), ("ubuntu24", "noble")):
      repository = repositories.find(f"os[@family='{family}']/repo")
      self.assertIsNotNone(repository, family)
      self.assertEqual("BIGTOP-3.6.0", repository.findtext("repoid"))
      self.assertEqual(suite, repository.findtext("reponame"))
      self.assertEqual(suite, repository.findtext("distribution", suite))
      self.assertEqual("main", repository.findtext("components", "main"))
      self.assertEqual("https://repo.invalid/bigtop/", repository.findtext("baseurl"))

  def test_noble_is_not_advertised_by_earlier_stack_versions(self):
    for version in self.stack_chain[1:]:
      repos = ET.parse(STACKS / version / "repos/repoinfo.xml")
      self.assertIsNone(repos.find("os[@family='ubuntu24']"), version)
      for path in (STACKS / version / "services").glob("*/metainfo.xml"):
        for family in ET.parse(path).iter("osFamily"):
          self.assertNotIn("ubuntu24", family.text.split(","), path)

  def test_tez_module_options_preserve_defaults_and_java8_compatibility(self):
    inherited = ET.parse(STACKS / "3.2.0/services/TEZ/configuration/tez-site.xml")
    defaults = {prop.findtext("name"): prop.findtext("value") for prop in inherited.findall("property")}
    overrides = ET.parse(STACK / "services/TEZ/configuration/tez-site.xml")
    self.assertEqual(2, len(overrides.findall("property")))
    for prop in overrides.findall("property"):
      self.assertEqual(
        defaults[prop.findtext("name")]
        + " -XX:+IgnoreUnrecognizedVMOptions --add-opens=java.base/java.lang=ALL-UNNAMED",
        prop.findtext("value"),
      )

  def test_native_selector_contract_includes_solr_and_ats_client(self):
    definition = ET.parse(STACK / "configuration/cluster-env.xml")
    self.assertEqual("stack_packages", definition.findtext("property/name"))
    filename = definition.findtext("property/value-attributes/property-file-name")
    with (STACK / "properties" / filename).open() as source:
      selectors = json.load(source)["BIGTOP"]["stack-select"]
    solr = selectors["SOLR"]["SOLR_SERVER"]
    self.assertEqual("solr-server", solr["STACK-SELECT-PACKAGE"])
    for scope in ("INSTALL", "PATCH", "STANDARD"):
      self.assertEqual(["solr-server"], solr[scope])
    for component in selectors["YARN"].values():
      self.assertIn("hbase-client", component["INSTALL"])

  def test_inherited_stack_tools_share_the_native_selector_package(self):
    with (STACKS / "3.2.0/properties/stack_tools.json").open() as source:
      tools = json.load(source)["BIGTOP"]
    for key, command in (("stack_selector", "distro-select"), ("conf_selector", "conf-select")):
      with self.subTest(tool=key):
        self.assertEqual(
          [command, "/usr/lib/bigtop-select/" + command, "bigtop-select"], tools[key]
        )

  def test_all_managed_selector_scopes_match_native_bigtop_360(self):
    with (CONTRACTS / "native-selector-packages.json").open() as source:
      supported = set(json.load(source)["selector_packages"])
    with (STACK / "properties/stack_packages.json").open() as source:
      selectors = json.load(source)["BIGTOP"]["stack-select"]
    for service in self.EXPECTED_VERSIONS:
      for component, scopes in selectors.get(service, {}).items():
        for scope, names in scopes.items():
          if scope not in {"STACK-SELECT-PACKAGE", "INSTALL", "PATCH", "STANDARD"}:
            continue
          names = [names] if isinstance(names, str) else names
          for name in names:
            with self.subTest(service=service, component=component, scope=scope):
              self.assertIn(name, supported)

  def test_required_managed_rpm_names_match_native_bigtop_360(self):
    with (CONTRACTS / "native-rpm-packages.json").open() as source:
      supported = set(json.load(source)["rpm_packages"])
    os_packages = {"curl", "mariadb-server", "snappy"}
    for service in self.EXPECTED_VERSIONS:
      for platform in self.effective_service_field(service, "osSpecifics").findall("osSpecific"):
        if "redhat9" not in platform.findtext("osFamily", "").split(","):
          continue
        for package in platform.findall("packages/package"):
          if package.find("condition") is not None:
            continue
          name = package.findtext("name").replace("${stack_version}", "3_6_0")
          with self.subTest(service=service, package=name):
            self.assertIn(name, supported | os_packages)

  def test_flink_legacy_configuration_keeps_paths_unquoted(self):
    template = ET.parse(STACK / "services/FLINK/configuration/flink-conf.xml").findtext("property/value")
    self.assertIn("env.java.home: {{java_home}}", template)
    self.assertIn("historyserver.archive.fs.dir: {{historyserver_archive_fs_dir}}", template)
    self.assertNotIn("_yaml}}", template)

  def test_solr_quorum_default_resolves_in_the_stack_formatter(self):
    template = ET.parse(STACK / "services/SOLR/configuration/solr-env.xml").findtext("property/value")
    self.assertEqual("zk1.example:2181", template.format(zookeeper_quorum="zk1.example:2181"))

  def test_yarn_installs_ats_client_dependency_on_each_host(self):
    packages = self.effective_service_field("YARN", "osSpecifics").findall(
      "osSpecific/packages/package"
    )
    hbase = [package for package in packages if package.findtext("name") == "hbase_${stack_version}"]
    self.assertEqual(1, len(hbase))
    self.assertIsNone(hbase[0].find("condition"))
    inherited = ET.parse(STACKS / "3.2.0/services/YARN/configuration/yarn-env.xml")
    inherited_template = next(
      prop.findtext("value") for prop in inherited.findall("property")
      if prop.findtext("name") == "content"
    )
    template = ET.parse(STACK / "services/YARN/configuration/yarn-env.xml").findtext("property/value")
    self.assertTrue(template.startswith(inherited_template.rstrip()))
    self.assertIn(
      "{{stack_root}}/{{version}}/usr/lib/hbase/lib/protobuf-java-2.5.0.jar",
      template,
    )

  def test_blueprints_only_reference_available_components(self):
    components = set()
    for name in self.EXPECTED_VERSIONS:
      for service in self.service_layers(name):
        components.update(
          component.text for component in service.findall("components/component/name")
        )
    for filename in ("singlenode-default.json", "multinode-default.json"):
      with self.subTest(blueprint=filename):
        blueprint = self.blueprint(filename)
        self.assertEqual("BIGTOP", blueprint["Blueprints"]["stack_name"])
        self.assertEqual("3.6.0", blueprint["Blueprints"]["stack_version"])
        for group in blueprint["host_groups"]:
          for component in group["components"]:
            self.assertIn(component["name"], components)

  def test_three_host_blueprint_has_storage_compute_and_quorum(self):
    groups = self.blueprint("multinode-default.json")["host_groups"]
    self.assertEqual(3, sum(int(group["cardinality"]) for group in groups))
    for group in groups:
      components = {component["name"] for component in group["components"]}
      self.assertTrue({"DATANODE", "NODEMANAGER", "ZOOKEEPER_SERVER"} <= components)
    masters = [
      group for group in groups
      if "NAMENODE" in {component["name"] for component in group["components"]}
    ]
    self.assertEqual(1, len(masters))

  def test_single_host_blueprint_uses_one_replica(self):
    blueprint = self.blueprint("singlenode-default.json")
    self.assertEqual(1, sum(int(group["cardinality"]) for group in blueprint["host_groups"]))
    self.assertEqual(
      "1", blueprint["configurations"][0]["hdfs-site"]["properties"]["dfs.replication"]
    )

  def test_blueprints_include_required_yarn_timeline_components(self):
    for filename in ("singlenode-default.json", "multinode-default.json"):
      with self.subTest(blueprint=filename):
        components = [
          component["name"]
          for group in self.blueprint(filename)["host_groups"]
          for component in group["components"]
        ]
        self.assertEqual(1, components.count("APP_TIMELINE_SERVER"))
        self.assertEqual(1, components.count("TIMELINE_READER"))

  def test_blueprints_bound_resources_for_eight_gib_hosts(self):
    expected = {
      "hadoop-env": {"namenode_heapsize": "768", "dtnode_heapsize": "384"},
      "zookeeper-env": {"zk_server_heapsize": "256"},
      "yarn-env": {
        "resourcemanager_heapsize": "512",
        "nodemanager_heapsize": "384",
        "apptimelineserver_heapsize": "512",
      },
      "yarn-site": {
        "yarn.nodemanager.resource.memory-mb": "1536",
        "yarn.nodemanager.linux-container-executor.cgroups.hierarchy": "yarn",
      },
      "yarn-hbase-env": {
        "use_external_hbase": "false",
        "yarn_hbase_master_memory": "512",
        "yarn_hbase_regionserver_memory": "512",
      },
      "mapred-site": {"mapreduce.task.io.sort.mb": "128"},
      "mapred-env": {"jobhistory_heapsize": "512"},
      "container-executor": {"yarn_hierarchy": "yarn"},
    }
    for filename in ("singlenode-default.json", "multinode-default.json"):
      with self.subTest(blueprint=filename):
        configurations = {
          name: value["properties"]
          for entry in self.blueprint(filename)["configurations"]
          for name, value in entry.items()
        }
        for name, properties in expected.items():
          for key, value in properties.items():
            self.assertEqual(value, configurations[name][key])


if __name__ == "__main__":
  unittest.main()
