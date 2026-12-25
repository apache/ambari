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

import java.io.File;
import java.util.List;
import java.util.Map;
import java.util.Set;

import org.apache.ambari.server.AmbariException;
import org.apache.ambari.server.actionmanager.TargetHostType;
import org.apache.ambari.server.controller.internal.RequestResourceFilter;
import org.apache.ambari.server.customactions.ActionDefinition;
import org.apache.ambari.server.customactions.ActionDefinitionManager;
import org.apache.ambari.server.security.TestAuthenticationFactory;
import org.apache.ambari.server.security.authorization.AuthorizationHelper;
import org.apache.ambari.server.security.authorization.ResourceType;
import org.apache.ambari.server.security.authorization.RoleAuthorization;
import org.junit.Assert;
import org.junit.Test;

public class JdkActionTest {
  @Test
  public void bothActionsRequireHostManagementInTheTargetCluster() throws Exception {
    ActionDefinitionManager manager = new ActionDefinitionManager();
    manager.readCustomActionDefinitions(new File("src/main/resources/custom_action_definitions"));
    for (String name : List.of("jdk_query", "jdk_install")) {
      ActionDefinition action = manager.getActionDefinition(name);
      Assert.assertEquals(TargetHostType.SPECIFIC, action.getTargetType());
      Set<RoleAuthorization> permissions = action.getPermissions();
      Assert.assertEquals(Set.of(RoleAuthorization.HOST_ADD_DELETE_COMPONENTS), permissions);
      Assert.assertTrue(AuthorizationHelper.isAuthorized(TestAuthenticationFactory.createClusterAdministrator(),
          ResourceType.CLUSTER, 4L, permissions));
      Assert.assertFalse(AuthorizationHelper.isAuthorized(TestAuthenticationFactory.createClusterAdministrator(),
          ResourceType.CLUSTER, 5L, permissions));
      Assert.assertFalse(AuthorizationHelper.isAuthorized(TestAuthenticationFactory.createClusterUser(),
          ResourceType.CLUSTER, 4L, permissions));
    }
  }

  private void validate(String action, List<String> hosts, Map<String, String> params) throws AmbariException {
    RequestResourceFilter filter = new RequestResourceFilter(null, null, hosts);
    ExecuteActionRequest request = new ExecuteActionRequest("cluster", null, action,
        List.of(filter), null, params, false);
    AmbariActionExecutionHelper.validateJdkTargets(request, filter, Set.of("one", "two"));
  }

  @Test
  public void requiresExplicitMembersAndBoundedInputs() throws AmbariException {
    String action = "jdk_install";
    String token = "a".repeat(64);
    Map<String, String> valid = Map.of("jdk_provider", "yum", "jdk_major", "11", "jdk_plan", token);
    validate(action, List.of("one", "two"), valid);
    validate(action, List.of("one"), Map.of("jdk_provider", "fixture", "jdk_major", "23", "jdk_plan", token));
    Assert.assertThrows(AmbariException.class, () -> validate(action, List.of(), valid));
    Assert.assertThrows(AmbariException.class, () -> validate(action, List.of("one", "foreign"), valid));
    Assert.assertThrows(AmbariException.class, () -> validate(action, List.of("one", "one"), valid));
    RequestResourceFilter filter = new RequestResourceFilter("service", "component", List.of("one"));
    ExecuteActionRequest request = new ExecuteActionRequest("cluster", null, action,
        List.of(filter), null, valid, false);
    Assert.assertThrows(AmbariException.class,
        () -> AmbariActionExecutionHelper.validateJdkTargets(request, filter, Set.of("one")));
    for (Map<String, String> bad : List.of(
        Map.of("jdk_provider", "yum", "jdk_major", "discover", "jdk_plan", token),
        Map.of("jdk_provider", "yum", "jdk_major", "11"),
        Map.of("jdk_major", "11", "jdk_plan", token),
        Map.of("jdk_provider", "yum", "jdk_major", "11", "jdk_plan", "invalid"),
        Map.of("jdk_provider", "../tool", "jdk_major", "11", "jdk_plan", token),
        Map.of("jdk_provider", "yum", "jdk_major", "11", "jdk_plan", token, "repo", "untrusted"))) {
      Assert.assertThrows(AmbariException.class, () -> validate(action, List.of("one"), bad));
    }
  }

  @Test
  public void onlyListingToolsOmitsTheProvider() throws AmbariException {
    String action = "jdk_query";
    List<String> hosts = List.of("one");
    validate(action, hosts, Map.of("jdk_major", "providers"));
    validate(action, hosts, Map.of("jdk_major", "providers", "HAS_RESOURCE_FILTERS", "true"));
    Assert.assertThrows(AmbariException.class, () -> validate(action, hosts,
        Map.of("jdk_major", "providers", "HAS_RESOURCE_FILTERS", "false")));
    validate(action, hosts, Map.of("jdk_major", "discover", "jdk_provider", "fixture"));
    validate(action, hosts, Map.of("jdk_major", "23", "jdk_provider", "fixture"));
    Assert.assertThrows(AmbariException.class, () -> validate(action, hosts, Map.of("jdk_major", "discover")));
    Assert.assertThrows(AmbariException.class, () -> validate(action, hosts,
        Map.of("jdk_major", "providers", "jdk_provider", "fixture")));
    Assert.assertThrows(AmbariException.class, () -> validate(action, hosts,
        Map.of("jdk_provider", "fixture", "jdk_major", "23", "jdk_plan", "a".repeat(64))));
  }
}
