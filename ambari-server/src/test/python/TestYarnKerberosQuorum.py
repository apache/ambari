# Licensed to the Apache Software Foundation (ASF) under one or more
# contributor license agreements. See the NOTICE file distributed with this
# work for additional information regarding copyright ownership. The ASF
# licenses this file to You under the Apache License, Version 2.0.

import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch


SOURCE = Path(__file__).resolve().parents[2] / "main/resources/stacks/BIGTOP/3.2.0/services/YARN/service_advisor.py"
spec = importlib.util.spec_from_file_location("yarn_kerberos_quorum_advisor", SOURCE)
ADVISOR = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ADVISOR)


class TestYarnKerberosQuorum(unittest.TestCase):
  def recommend(self, service_list):
    recommender = ADVISOR.YARNRecommender()
    configurations = {"yarn-site": {"properties": {"hadoop.zk.address": "external.example.test:2181"}}}
    services = {"services": service_list, "configurations": {"zoo.cfg": {"properties": {"clientPort": "2222"}}}}

    def writer(config, kind, services):
      def put(name, value):
        config.setdefault(kind, {}).setdefault("properties", {})[name] = value
      return put

    with patch.object(recommender, "putProperty", side_effect=writer), patch.object(recommender, "update_timeline_reader_address"):
      recommender.recommendBigtopServiceIntegrations(configurations, {}, services, {})
    return configurations["yarn-site"]["properties"]["hadoop.zk.address"]

  def test_managed_quorum_uses_topology_fqdns_and_configured_client_port(self):
    zk = {"StackServices": {"service_name": "ZOOKEEPER"}, "components": [{"StackServiceComponents": {"component_name": "ZOOKEEPER_SERVER", "hostnames": ["zk1.example.test", "zk2.example.test"]}}]}
    self.assertEqual("zk1.example.test:2222,zk2.example.test:2222", self.recommend([zk]))

  def test_external_configuration_is_preserved_without_a_managed_service(self):
    self.assertEqual("external.example.test:2181", self.recommend([]))

  def test_unassigned_zookeeper_does_not_replace_an_existing_quorum(self):
    zk = {"StackServices": {"service_name": "ZOOKEEPER"}, "components": [{"StackServiceComponents": {"component_name": "ZOOKEEPER_SERVER", "hostnames": []}}]}
    self.assertEqual("external.example.test:2181", self.recommend([zk]))
