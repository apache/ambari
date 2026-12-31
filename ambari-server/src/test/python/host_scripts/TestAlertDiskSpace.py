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

import alert_disk_space
from unittest.mock import patch, MagicMock
from ambari_commons.os_check import OSCheck
from stacks.utils.RMFTestCase import *

from only_for_platform import (
  get_platform,
  not_for_platform,
  os_distro_value,
)

from pwd import getpwnam


class TestAlertDiskSpace(RMFTestCase):
  @patch.object(OSCheck, "get_os_family", new=MagicMock(return_value="redhat"))
  @patch("alert_disk_space._get_disk_usage")
  def test_unique_stack_root_without_a_stack_name(self, usage):
    usage.return_value = alert_disk_space.DiskInfo(
      total=100000000000, used=94000000000, free=6000000000, path="/data/bigtop"
    )
    for name in (None, ""):
      with self.subTest(name=name):
        conf = {alert_disk_space.STACK_ROOT: '{"BIGTOP":"/data/bigtop"}'}
        if name is not None:
          conf[alert_disk_space.STACK_NAME] = name
        state, labels = alert_disk_space.execute(configurations=conf)
        self.assertEqual("CRITICAL", state)
        self.assertIn("path=/data/bigtop", labels[0])
        usage.assert_called_with("/data/bigtop")

  @patch.object(OSCheck, "get_os_family", new=MagicMock(return_value="redhat"))
  @patch("alert_disk_space._get_disk_usage")
  def test_invalid_or_ambiguous_install_dir_is_not_guessed(self, usage):
    for raw in (None, "", "missing", "[]", "{}", '{"A":"/a","B":"/b"}',
                '{"A":null}', '{"A":"relative"}', '{"A":"/bad\\u0000name"}'):
      with self.subTest(raw=raw):
        conf = {alert_disk_space.STACK_ROOT: raw}
        self.assertEqual("UNKNOWN", alert_disk_space.execute(configurations=conf)[0])
    conf = {alert_disk_space.STACK_ROOT: '{"A":"/a"}', alert_disk_space.STACK_NAME: "B"}
    self.assertEqual("UNKNOWN", alert_disk_space.execute(configurations=conf)[0])
    usage.assert_not_called()

  @patch.object(OSCheck, "get_os_family", new=MagicMock(return_value="redhat"))
  @patch("alert_disk_space._get_disk_usage", side_effect=FileNotFoundError())
  def test_stack_root_not_mounted(self, usage):
    conf = {alert_disk_space.STACK_ROOT: '{"A":"/a","B":"/b"}',
            alert_disk_space.STACK_NAME: "B"}
    self.assertEqual("UNKNOWN", alert_disk_space.execute(configurations=conf)[0])
    usage.assert_called_once_with("/b")

  @patch.object(OSCheck, "os_distribution", new=MagicMock(return_value=os_distro_value))
  @patch("alert_disk_space._get_disk_usage")
  @patch("os.path.isdir")
  @patch.object(OSCheck, "get_os_family", new=MagicMock(return_value="redhat"))
  def test_linux_flow(self, isdir_mock, disk_usage_mock):
    isdir_mock.return_value = False

    # / OK
    disk_usage_mock.return_value = alert_disk_space.DiskInfo(
      total=21673930752, used=5695861760, free=15978068992, path="/"
    )

    configurations = {
      "{{cluster-env/stack_name}}": "HDP",
      "{{cluster-env/stack_root}}": '{"HDP":"/usr/hdp"}',
    }

    res = alert_disk_space.execute(configurations=configurations)

    self.assertEqual(
      res,
      ("OK", ["Capacity Used: [26.28%, 5.7 GB], Capacity Total: [21.7 GB], path=/"]),
    )

    # / WARNING
    disk_usage_mock.return_value = alert_disk_space.DiskInfo(
      total=21673930752, used=14521533603, free=7152397149, path="/"
    )

    res = alert_disk_space.execute(configurations=configurations)
    self.assertEqual(
      res,
      (
        "WARNING",
        ["Capacity Used: [67.00%, 14.5 GB], Capacity Total: [21.7 GB], path=/"],
      ),
    )

    # / CRITICAL
    disk_usage_mock.return_value = alert_disk_space.DiskInfo(
      total=21673930752, used=20590234214, free=1083696538, path="/"
    )

    res = alert_disk_space.execute(configurations=configurations)
    self.assertEqual(
      res,
      (
        "CRITICAL",
        ["Capacity Used: [95.00%, 20.6 GB], Capacity Total: [21.7 GB], path=/"],
      ),
    )

    # / OK but < 5GB
    disk_usage_mock.return_value = alert_disk_space.DiskInfo(
      total=5418482688, used=1625544806, free=3792937882, path="/"
    )

    res = alert_disk_space.execute(configurations=configurations)
    self.assertEqual(
      res,
      (
        "WARNING",
        [
          "Capacity Used: [30.00%, 1.6 GB], Capacity Total: [5.4 GB], path=/. Total free space is less than 5.0 GB"
        ],
      ),
    )

    # trigger isdir(<stack-root>) to True
    isdir_mock.return_value = True

    # / OK
    disk_usage_mock.return_value = alert_disk_space.DiskInfo(
      total=21673930752, used=5695861760, free=15978068992, path="/usr/hdp"
    )

    res = alert_disk_space.execute(configurations=configurations)
    self.assertEqual(
      res,
      (
        "OK",
        ["Capacity Used: [26.28%, 5.7 GB], Capacity Total: [21.7 GB], path=/usr/hdp"],
      ),
    )

    # <stack-root> < 5GB
    disk_usage_mock.return_value = alert_disk_space.DiskInfo(
      total=5418482688, used=1625544806, free=3792937882, path="/usr/hdp"
    )

    res = alert_disk_space.execute(configurations=configurations)
    self.assertEqual(
      res,
      (
        "WARNING",
        [
          "Capacity Used: [30.00%, 1.6 GB], Capacity Total: [5.4 GB], path=/usr/hdp. Total free space is less than 5.0 GB"
        ],
      ),
    )
