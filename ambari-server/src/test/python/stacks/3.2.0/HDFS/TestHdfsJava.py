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
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

from jinja2 import Template

ROOT = next(parent for parent in Path(__file__).parents if parent.name == "ambari-server")
STACK = ROOT / "src/main/resources/stacks/BIGTOP"
SCRIPTS = STACK / "3.2.0/services/HDFS/package/scripts"
with patch.object(sys, "path", [str(SCRIPTS), str(ROOT.parent / "ambari-agent/src/main/python")] + sys.path):
  from hdfs_java import daemon_java_env, java_check_command
  import ambari_agent.JavaInventory


def template(version):
  xml = ElementTree.parse(STACK / version / "services/HDFS/configuration/hadoop-env.xml")
  return xml.findtext(".//property[name='content']/value")


class TestHdfsJava(unittest.TestCase):
  def test_stack_declares_selector_pairs(self):
    xml = ElementTree.parse(STACK / "3.2.0/services/HDFS/configuration/hadoop-env.xml")
    properties = {p.findtext("name"): p for p in xml.findall("property")}
    prefixes = ("hdfs", "namenode", "datanode", "secondarynamenode")
    self.assertEqual(
      {scope + "_jdk_home" for scope in prefixes},
      {name for name, p in properties.items() if p.findtext("value-attributes/type") == "jdk-selector"},
    )
    for scope in prefixes:
      for suffix in ("_jdk_home", "_jdk_major"):
        prop = properties[scope + suffix]
        self.assertEqual("inherit", prop.findtext("value"))
        self.assertEqual("true", prop.findtext("value-attributes/overridable"))

  @patch("hdfs_java._trusted", return_value=True)
  def test_local_check_uses_inventory_rules_without_a_provider(self, trusted):
    # Temporary directories are under a writable parent. Exercise the real
    # inventory reader here and check ownership enforcement separately.
    with TemporaryDirectory() as home:
      props = dict(content=template("3.2.0"), hdfs_jdk_home=home, hdfs_jdk_major="11")
      tools = Path(home, "bin")
      tools.mkdir()
      (tools / "java").touch(mode=0o755)
      Path(home, "release").write_text('JAVA_VERSION="11.0.24"')
      with self.assertRaises(ValueError):
        daemon_java_env(props, "namenode")
      (tools / "javac").touch(mode=0o755)
      self.assertEqual({"AMBARI_HDFS_ROLE_JAVA_HOME": home, "AMBARI_HDFS_ROLE_JAVA_MAJOR": "11"}, daemon_java_env(props, "namenode"))
      Path(home, "release").write_text('JAVA_VERSION="17.0.11"')
      with self.assertRaises(ValueError):
        daemon_java_env(props, "namenode")

  def test_default_and_invalid(self):
    self.assertEqual({}, daemon_java_env({}, "namenode"))
    with self.assertRaises(ValueError):
      daemon_java_env({"hdfs_jdk_home": "/jdk"}, "datanode")
    with self.assertRaises(ValueError):
      daemon_java_env({"content": "custom", "hdfs_jdk_home": "/jdk", "hdfs_jdk_major": "8"}, "namenode")

  @patch("ambari_agent.JavaInventory.feature", return_value=11)
  @patch("hdfs_java._trusted", return_value=True)
  def test_role_and_default(self, trusted, feature):
    props = dict(content=template("3.2.0"), hdfs_jdk_home="/usr", hdfs_jdk_major="11",
                 namenode_jdk_home="/opt", namenode_jdk_major="11")
    with patch.object(Path, "resolve", lambda self, **kwargs: self):
      for role, home in (("namenode", "/opt"), ("datanode", "/usr"), ("secondarynamenode", "/usr")):
        self.assertEqual({"AMBARI_HDFS_ROLE_JAVA_HOME": home, "AMBARI_HDFS_ROLE_JAVA_MAJOR": "11"}, daemon_java_env(props, role))
      feature.return_value = 8
      with self.assertRaises(ValueError):
        daemon_java_env(props, "namenode")
      trusted.return_value = False
      with self.assertRaises(ValueError):
        daemon_java_env(props, "datanode")

  def test_rendered_role_is_process_local(self):
    for version in ("3.2.0", "3.6.0"):
      lines = template(version).splitlines()
      start = next(i for i, line in enumerate(lines) if line.startswith("export JAVA_HOME="))
      script = Template("\n".join(lines[start:start + 2])).render(java_home="/fallback")
      for override in ("/one", "/two", "", "/one"):
        env = {"AMBARI_HDFS_ROLE_JAVA_HOME": override} if override else {}
        subprocess.run(["/bin/bash", "-ec", script + '\ntest "$JAVA_HOME" = "$1" && test -z "$AMBARI_HDFS_ROLE_JAVA_HOME"',
                        "check", override or "/fallback"], env=env, check=True)

  def test_missing_role_home_does_not_fall_back_or_block_other_roles(self):
    props = dict(content=template("3.2.0"), namenode_jdk_home="/missing-hdfs-test/jdk",
                 namenode_jdk_major="11")
    with self.assertRaisesRegex(ValueError, "Cannot access JDK 11.*namenode"):
      daemon_java_env(props, "namenode")
    self.assertEqual({}, daemon_java_env(props, "datanode"))
    props.update(namenode_jdk_home="inherit", namenode_jdk_major="inherit")
    self.assertEqual({}, daemon_java_env(props, "namenode"))

  def test_gc_options_follow_selected_jvm(self):
    for stack in ("3.2.0", "3.6.0"):
      content = template(stack)
      self.assertEqual(content.count("$(ambari_gc_log "), 3)
      fragment = "ambari_java_major=" + content.split("ambari_java_major=", 1)[1].split("# Command specific options")[0]
      for major, expected in (("8", "-Xloggc:"), ("11", "-Xlog:gc*:file="), ("17", "-Xlog:gc*:file=")):
        script = fragment + '\nambari_gc_log "/tmp/gc.log"'
        flags = subprocess.check_output(["bash", "-ec", script], text=True,
                                        env={"AMBARI_HDFS_ROLE_JAVA_MAJOR": major})
        self.assertTrue(flags.startswith(expected + "/tmp/gc.log"))
      with TemporaryDirectory() as directory:
        binary = Path(directory, "bin/java")
        binary.parent.mkdir()
        for release, expected in (("1.8.0_412", "-Xloggc:"), ("11.0.25", "-Xlog:gc*:file=")):
          binary.write_text(f"#!/bin/sh\necho probe >> {directory}/calls\necho 'openjdk version \"{release}\"' >&2\n")
          binary.chmod(0o755)
          output = subprocess.check_output(["bash", "-ec", script], text=True, env={"JAVA_HOME": directory})
          self.assertTrue(output.startswith(expected))
        self.assertEqual(2, len(Path(directory, "calls").read_text().splitlines()))
      failed = subprocess.run(["bash", "-c", fragment], env={"JAVA_HOME": "/missing"},
                              text=True, capture_output=True)
      self.assertNotEqual(0, failed.returncode)
      self.assertIn("Cannot determine Java version", failed.stderr)

  def test_inherited_java_ignores_wrapper_diagnostics(self):
    for stack in ("3.2.0", "3.6.0"):
      fragment = "ambari_java_major=" + template(stack).split("ambari_java_major=", 1)[1].split("# Command specific options")[0]
      script = fragment + '\necho "$HADOOP_OPTS"\nambari_gc_log "/tmp/gc.log"'
      with TemporaryDirectory() as directory:
        binary = Path(directory, "bin/java")
        binary.parent.mkdir()
        binary.write_text("#!/bin/sh\necho 'wrapper version \"1.8.0\"' >&2\necho 'openjdk version \"17.0.12\"' >&2\n")
        binary.chmod(0o755)
        env = {"JAVA_HOME": directory}
        release = Path(directory, "release")
        for metadata in (None, 'JAVA_VERSION="17.0.12"\n', 'JAVA_VERSION="17.0.12"\r\n' * 2):
          if metadata:
            release.write_text(metadata)
            binary.write_text("#!/bin/sh\nexit 1\n")
          output = subprocess.check_output(["bash", "-ec", script], text=True, env=env)
          self.assertIn("--add-opens=", output)
          self.assertIn("-Xlog:gc*:file=", output)
          self.assertNotIn("-Xloggc:", output)
        release.write_text('JAVA_VERSION="1.8.0_412"\n')
        output = subprocess.check_output(["bash", "-ec", script], text=True, env=env)
        self.assertIn("-Xloggc:", output)
        self.assertNotIn("--add-opens=", output)
        binary.write_text("#!/bin/sh\necho 'openjdk version \"17.0.12\"' >&2\n")
        for metadata in ('JAVA_VERSION="unknown"\n', 'JAVA_VERSION="11"\nJAVA_VERSION="17"\n',
                         'JAVA_VERSION="17.0.12"\r\nJAVA_VERSION="17.0.13"\r\n',
                         'JAVA_VERSION="17"\nJAVA_VERSION=invalid\n',
                         'JAVA_VERSION="17"\n' + 'x' * 65536, None):
          if metadata:
            release.write_text(metadata)
          else:
            release.unlink()
            binary.write_text("#!/bin/sh\necho 'wrapper version \"1.8.0\"' >&2\n")
          failed = subprocess.run(["bash", "-c", script], env=env, text=True, capture_output=True)
          self.assertNotEqual(0, failed.returncode)
          self.assertIn("Cannot determine supported Java version", failed.stderr)

  def test_missing_inventory_only_blocks_explicit_selection(self):
    with patch.dict(sys.modules, {"ambari_agent.JavaInventory": None}):
      self.assertEqual({}, daemon_java_env({}, "datanode"))
      with self.assertRaisesRegex(ValueError, "JavaInventory"):
        daemon_java_env(dict(hdfs_jdk_home="/opt/java", hdfs_jdk_major="11"), "datanode")

  def test_effective_home_after_custom_exports(self):
    with TemporaryDirectory() as directory:
      script = Path(directory, "hadoop-env.sh")
      env = {"AMBARI_HDFS_ROLE_JAVA_HOME": "/jdk17"}
      script.write_text('  export JAVA_HOME="$AMBARI_HDFS_ROLE_JAVA_HOME"\n')
      subprocess.run(java_check_command(directory), env=env, check=True)
      script.write_text(script.read_text() + "export JAVA_HOME=/other\n")
      failed = subprocess.run(java_check_command(directory), env=env, capture_output=True)
      self.assertNotEqual(failed.returncode, 0)
      self.assertIn(b"JAVA_HOME", failed.stderr)

  def test_service_pin_precedes_legacy_task_home_when_role_inherits(self):
    for version in ("3.2.0", "3.6.0"):
      export = next(line for line in template(version).splitlines() if line.startswith("export JAVA_HOME="))
      script = Template(export).render(java_home="/legacy11") + '\necho "$JAVA_HOME"'
      actual = subprocess.check_output(["bash", "-c", script], text=True,
                                       env={"AMBARI_HDFS_ROLE_JAVA_HOME": "/service17"})
      self.assertEqual("/service17", actual.strip())
