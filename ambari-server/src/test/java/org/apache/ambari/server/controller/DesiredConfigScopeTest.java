/*
 * Licensed to the Apache Software Foundation (ASF) under one
 * or more contributor license agreements.  See the NOTICE file
 * distributed with this work for additional information
 * regarding copyright ownership.  The ASF licenses this file
 * to you under the Apache License, Version 2.0 (the
 * "License"); you may not use this file except in compliance
 * with the License.  You may obtain a copy of the License at
 *
 *     http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */
package org.apache.ambari.server.controller;

import static org.easymock.EasyMock.createMock;
import static org.easymock.EasyMock.expect;
import static org.easymock.EasyMock.replay;
import static org.easymock.EasyMock.verify;
import static org.junit.Assert.assertThrows;

import java.util.List;
import java.util.Map;
import java.util.Set;

import org.apache.ambari.server.state.Cluster;
import org.apache.ambari.server.state.Config;
import org.junit.Test;

public class DesiredConfigScopeTest {
  private static ConfigurationRequest request(String type, String tag) {
    ConfigurationRequest request = new ConfigurationRequest();
    request.setType(type);
    request.setVersionTag(tag);
    request.setProperties(Map.of("test.key", "value"));
    return request;
  }

  @Test
  public void rejectsMixedServiceBeforePublishing() {
    Cluster cluster = createMock(Cluster.class);
    expect(cluster.getDesiredConfigByType("hdfs-site")).andReturn(null);
    expect(cluster.getDesiredConfigByType("hive-site")).andReturn(null);
    expect(cluster.getServiceForConfigTypes(Set.of("hdfs-site", "hive-site")))
        .andThrow(new IllegalArgumentException("mixed services"));
    replay(cluster);

    assertThrows(IllegalArgumentException.class, () ->
        AmbariManagementControllerImpl.validateDesiredConfigScope(cluster,
            List.of(request("hdfs-site", "new"), request("hive-site", "new"))));
    verify(cluster);
  }

  @Test
  public void preservesSingleServiceBatch() {
    Cluster cluster = createMock(Cluster.class);
    expect(cluster.getDesiredConfigByType("hdfs-site")).andReturn(null);
    expect(cluster.getDesiredConfigByType("core-site")).andReturn(null);
    expect(cluster.getServiceForConfigTypes(Set.of("hdfs-site", "core-site"))).andReturn("HDFS");
    replay(cluster);

    AmbariManagementControllerImpl.validateDesiredConfigScope(cluster,
        List.of(request("hdfs-site", "v2"), request("core-site", "v2")));
    verify(cluster);
  }

  @Test
  public void ignoresCurrentVersionButIncludesHistoricalReferences() {
    Cluster cluster = createMock(Cluster.class);
    Config selected = createMock(Config.class);
    Config previous = createMock(Config.class);
    expect(cluster.getDesiredConfigByType("hdfs-site")).andReturn(selected);
    expect(selected.getTag()).andReturn("active");
    expect(cluster.getDesiredConfigByType("hive-site")).andReturn(null);
    expect(cluster.getConfig("hive-site", "prior")).andReturn(previous);
    expect(cluster.getDesiredConfigByType("hive-env")).andReturn(null);
    expect(cluster.getServiceForConfigTypes(Set.of("hive-site", "hive-env"))).andReturn("HIVE");
    replay(cluster, selected, previous);

    ConfigurationRequest current = request("hdfs-site", "active");
    current.setProperties(Map.of());
    ConfigurationRequest restore = request("hive-site", "prior");
    restore.setProperties(null);
    AmbariManagementControllerImpl.validateDesiredConfigScope(cluster,
        List.of(current, restore, request("hive-env", "new")));
    verify(cluster, selected, previous);
  }
}
