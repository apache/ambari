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
package org.apache.ambari.server.state;

import static org.easymock.EasyMock.createNiceMock;
import static org.easymock.EasyMock.expect;
import static org.easymock.EasyMock.replay;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import java.util.Map;
import java.util.Set;
import java.util.SortedMap;
import java.util.TreeMap;

import org.apache.ambari.server.agent.stomp.dto.ClusterConfigs;
import org.apache.ambari.server.configuration.Configuration;
import org.junit.Test;

public class AgentConfigSecretComparisonTest {
  private ConfigHelper helper(boolean enabled) {
    Configuration config = createNiceMock(Configuration.class);
    expect(config.shouldEncryptSensitiveData()).andReturn(enabled);
    expect(config.staleConfigCacheExpiration()).andReturn(60);
    replay(config);
    return new ConfigHelper(null, null, config, null);
  }

  private ClusterConfigs payload(ConfigHelper helper, String value) {
    Cluster cluster = createNiceMock(Cluster.class);
    StackId stack = new StackId("BIGTOP", "3.6.0");
    expect(cluster.getDesiredStackVersion()).andReturn(stack).anyTimes();
    expect(cluster.getConfigPropertiesTypes("db", stack))
        .andReturn(Map.of(PropertyInfo.PropertyType.PASSWORD, Set.of("credential"))).anyTimes();
    replay(cluster);
    SortedMap<String, SortedMap<String, String>> properties = new TreeMap<>();
    properties.put("db", new TreeMap<>(Map.of("credential", value, "ordinary", "same")));
    ClusterConfigs event = new ClusterConfigs(properties, new TreeMap<>());
    helper.rememberAgentSecrets(cluster, event);
    return event;
  }

  @Test
  public void unchangedCredentialSurvivesInPlaceEncryption() {
    ConfigHelper helper = helper(true);
    ClusterConfigs cached = payload(helper, "synthetic");
    cached.getConfigurations().get("db").put("credential", "wire-value");
    ClusterConfigs fresh = payload(helper, "synthetic");
    assertTrue(helper.sameAgentSecret(cached, fresh, "db", "credential"));
    assertFalse(helper.sameAgentSecret(cached, fresh, "db", "ordinary"));
    assertFalse(helper.sameAgentSecret(cached, fresh, "other", "credential"));
  }

  @Test
  public void changedCredentialAndUntrackedPayloadAreNotSuppressed() {
    ConfigHelper helper = helper(true);
    ClusterConfigs cached = payload(helper, "previous");
    cached.getConfigurations().get("db").put("credential", "wire-value");
    assertFalse(helper.sameAgentSecret(cached, payload(helper, "next"), "db", "credential"));
    ClusterConfigs untracked = new ClusterConfigs(cached.getConfigurations(), new TreeMap<>());
    assertFalse(helper.sameAgentSecret(untracked, payload(helper, "previous"), "db", "credential"));
  }

  @Test
  public void disabledEncryptionDoesNotSaveComparisons() {
    ConfigHelper helper = helper(false);
    assertFalse(helper.sameAgentSecret(payload(helper, "same"), payload(helper, "same"),
        "db", "credential"));
  }
}
