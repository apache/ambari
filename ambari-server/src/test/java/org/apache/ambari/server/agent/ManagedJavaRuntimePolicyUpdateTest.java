/*
 * Licensed to the Apache Software Foundation (ASF) under one or more
 * contributor license agreements. See the NOTICE file distributed with
 * this work for additional information regarding copyright ownership.
 * The ASF licenses this file to You under the Apache License, Version 2.0
 * (the "License"); you may not use this file except in compliance with
 * the License. You may obtain a copy of the License at
 * http://www.apache.org/licenses/LICENSE-2.0
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */
package org.apache.ambari.server.agent;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertThrows;
import static org.junit.Assert.assertTrue;
import static org.mockito.Mockito.CALLS_REAL_METHODS;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.mockStatic;
import static org.mockito.Mockito.when;

import java.lang.reflect.Field;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.util.HashMap;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.locks.ReentrantReadWriteLock;

import org.apache.ambari.server.controller.AmbariManagementControllerImpl;
import org.apache.ambari.server.controller.ConfigurationRequest;
import org.apache.ambari.server.security.authorization.AuthorizationException;
import org.apache.ambari.server.security.authorization.AuthorizationHelper;
import org.apache.ambari.server.security.authorization.ResourceType;
import org.apache.ambari.server.security.authorization.RoleAuthorization;
import org.apache.ambari.server.state.Cluster;
import org.apache.ambari.server.state.Config;
import org.apache.ambari.server.state.cluster.ClusterImpl;
import org.junit.Before;
import org.junit.Test;
import org.mockito.MockedStatic;

public class ManagedJavaRuntimePolicyUpdateTest {
  private static final String POLICY = ManagedJavaRuntimeCatalog.POLICY_PROPERTY;
  private static final String BASE = ManagedJavaRuntimePolicyUpdate.BASE_TAG_PROPERTY;
  private final Config current = mock(Config.class);
  private final Cluster cluster = mock(Cluster.class);
  private Map<String, String> before;
  private Map<String, String> after;

  @Before
  public void setup() {
    before = Map.of(POLICY, policy("java11", "java8"));
    after = new HashMap<>(Map.of(POLICY, policy("java11", "java11"), BASE, "version-1"));
    when(current.getType()).thenReturn("cluster-env");
    when(current.getTag()).thenReturn("version-1");
    when(current.getProperties()).thenReturn(before);
    when(current.getPropertiesAttributes()).thenReturn(Map.of());
    when(cluster.getDesiredConfigByType("cluster-env")).thenReturn(current);
    when(cluster.getResourceId()).thenReturn(42L);
  }

  private String policy(String defaultId, String serviceId) {
    return """
        {"schema_version":1,"cluster_default":{"runtime_id":"%s"},
         "services":{"HDFS":{"mode":"runtime","runtime_id":"%s"}}}
        """.formatted(defaultId, serviceId);
  }

  private void conflict(Runnable action) {
    assertEquals("POLICY_CONFLICT",
        assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class, action::run).getCode());
  }

  @Test public void preparationReferencesRequireClusterPermissionAndFreshBase() throws Throwable {
    after = new HashMap<>(before);
    after.put(ManagedJavaRuntimeDeploymentGate.PROPERTY, "[{\"request_id\":123,\"operation_id\":\"975107e3-a549-4a5c-813d-a8386f598423\"}]");
    assertTrue(ManagedJavaRuntimePolicyUpdate.changes(before, after).clusterDefault());
    conflict(() -> ManagedJavaRuntimePolicyUpdate.validateBase(current, after));
    after.put(BASE, "version-1");
    ManagedJavaRuntimePolicyUpdate.validateBase(current, after);
    assertThrows(AuthorizationException.class, () -> authorize(false, true, Map.of()));
    assertEquals(Set.of(POLICY, BASE, ManagedJavaRuntimeDeploymentGate.PROPERTY), authorize(true, false, Map.of()));
  }

  @Test public void emptyReferenceDefaultsDoNotChangeLegacyBehavior() {
    for (String raw : new String[] {"", "[]", " [ ] "}) {
      Map<String, String> properties = Map.of(ManagedJavaRuntimeDeploymentGate.PROPERTY, raw);
      assertFalse(ManagedJavaRuntimePolicyUpdate.changes(Map.of(), properties).changed());
      ManagedJavaRuntimePolicyUpdate.validateBase(null, properties);
    }
  }

  @Test
  public void serviceEditsAreSeparatedFromClusterDefaultEdits() {
    ManagedJavaRuntimePolicyUpdate.Changes delta = ManagedJavaRuntimePolicyUpdate.changes(before, after);
    assertFalse(delta.clusterDefault());
    assertEquals(Set.of("HDFS"), delta.services());
    after.put(POLICY, policy("java8", "java11"));
    assertTrue(ManagedJavaRuntimePolicyUpdate.changes(before, after).clusterDefault());
  }

  @Test
  public void semanticNoopAndLegacyUpdatesNeedNoBaseTag() {
    after.put(POLICY, before.get(POLICY).replace("\n", " "));
    after.remove(BASE);
    ManagedJavaRuntimePolicyUpdate.validateBase(current, after);
    ManagedJavaRuntimePolicyUpdate.validateBase(null, Map.of("unrelated", "value"));
    assertFalse(ManagedJavaRuntimePolicyUpdate.changes(before, after).changed());
  }

  @Test
  public void changedPolicyRequiresExactCurrentTag() {
    ManagedJavaRuntimePolicyUpdate.validateBase(current, after);
    after.remove(BASE);
    conflict(() -> ManagedJavaRuntimePolicyUpdate.validateBase(current, after));
    after.put(BASE, "another-version");
    conflict(() -> ManagedJavaRuntimePolicyUpdate.validateBase(current, after));
  }

  @Test
  public void firstPolicyRequiresExplicitEmptyBaseAndClearingIsProtected() {
    after.put(BASE, "");
    ManagedJavaRuntimePolicyUpdate.validateBase(null, after);
    conflict(() -> ManagedJavaRuntimePolicyUpdate.validateBase(current, Map.of(POLICY, "")));
    ManagedJavaRuntimePolicyUpdate.validateBase(current, Map.of(POLICY, "", BASE, "version-1"));
  }

  @Test
  public void editBecomingStaleAfterCreationCannotActivate() throws Exception {
    ManagedJavaRuntimePolicyUpdate.validateBase(current, after);
    ClusterImpl actualCluster = mock(ClusterImpl.class, CALLS_REAL_METHODS);
    Field lockField = ClusterImpl.class.getDeclaredField("clusterGlobalLock");
    lockField.setAccessible(true);
    lockField.set(actualCluster, new ReentrantReadWriteLock());
    org.mockito.Mockito.doReturn(current).when(actualCluster).getDesiredConfigByType("cluster-env");
    when(current.getTag()).thenReturn("concurrent-version-2");
    Config target = mock(Config.class);
    when(target.getType()).thenReturn("cluster-env");
    when(target.getTag()).thenReturn("pending-version");
    when(target.getProperties()).thenReturn(after);
    ManagedJavaRuntimeCatalog.InvalidRuntime error = assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class,
        () -> actualCluster.addDesiredConfig("user", new java.util.HashSet<>(Set.of(target)), null));
    assertEquals("POLICY_CONFLICT", error.getCode());
  }

  @SuppressWarnings("unchecked")
  private Set<String> authorize(boolean canCluster, boolean canService,
                                Map<String, Map<String, String>> attributes) throws Throwable {
    ConfigurationRequest request = new ConfigurationRequest("cluster", "cluster-env", "new", after, attributes);
    AmbariManagementControllerImpl controller = mock(AmbariManagementControllerImpl.class, CALLS_REAL_METHODS);
    Method method = AmbariManagementControllerImpl.class.getDeclaredMethod(
        "validateAuthorizationToModifyJavaPolicy", Cluster.class, ConfigurationRequest.class, Map.class);
    method.setAccessible(true);
    try (MockedStatic<AuthorizationHelper> auth = mockStatic(AuthorizationHelper.class)) {
      auth.when(() -> AuthorizationHelper.isAuthorized(ResourceType.CLUSTER, 42L,
          RoleAuthorization.CLUSTER_MODIFY_CONFIGS)).thenReturn(canCluster);
      auth.when(() -> AuthorizationHelper.isAuthorized(ResourceType.CLUSTER, 42L,
          RoleAuthorization.SERVICE_MODIFY_CONFIGS)).thenReturn(canService);
      try {
        Map<String, String[]> propertyChanges = new HashMap<>();
        if (!java.util.Objects.equals(before.get(POLICY), after.get(POLICY))) {
          propertyChanges.put(POLICY, new String[] {before.get(POLICY), after.get(POLICY)});
        }
        if (after.containsKey(ManagedJavaRuntimeDeploymentGate.PROPERTY)) {
          propertyChanges.put(ManagedJavaRuntimeDeploymentGate.PROPERTY, new String[] {
              before.get(ManagedJavaRuntimeDeploymentGate.PROPERTY), after.get(ManagedJavaRuntimeDeploymentGate.PROPERTY)});
        }
        return (Set<String>) method.invoke(controller, cluster, request,
            propertyChanges);
      } catch (InvocationTargetException error) {
        throw error.getCause();
      }
    }
  }

  @Test
  public void servicePermissionAllowsOnlyPolicyAndBaseToBypassClusterPermission() throws Throwable {
    assertEquals(Set.of(POLICY, BASE), authorize(false, true, Map.of()));
    assertThrows(AuthorizationException.class, () -> authorize(false, false, Map.of()));
  }

  @Test
  public void clusterDefaultEnableAndClearRequireClusterPermission() throws Throwable {
    after.put(POLICY, policy("java8", "java11"));
    assertThrows(AuthorizationException.class, () -> authorize(false, true, Map.of()));
    assertEquals(Set.of(POLICY, BASE), authorize(true, true, Map.of()));
    after.remove(POLICY);
    assertThrows(AuthorizationException.class, () -> authorize(false, true, Map.of()));
    before = Map.of();
    when(current.getProperties()).thenReturn(before);
    after.put(POLICY, policy("java11", "java8"));
    assertThrows(AuthorizationException.class, () -> authorize(false, true, Map.of()));
  }

  @Test
  public void servicePermissionCannotChangeClusterAttributesOrUnknownPolicyFields() {
    assertThrows(AuthorizationException.class, () -> authorize(false, true,
        Map.of("final", Map.of("unrelated", "true"))));
    after.put(POLICY, after.get(POLICY).replace("\"schema_version\":1", "\"schema_version\":1,\"unknown\":true"));
    assertThrows(AuthorizationException.class, () -> authorize(false, true, Map.of()));
  }

  private void activateWithServicePermission() throws Throwable {
    Config target = mock(Config.class);
    when(target.getType()).thenReturn("cluster-env");
    when(target.getTag()).thenReturn("pending-policy");
    when(target.getProperties()).thenReturn(after);
    when(target.getPropertiesAttributes()).thenReturn(Map.of());
    AmbariManagementControllerImpl controller = mock(AmbariManagementControllerImpl.class, CALLS_REAL_METHODS);
    Method method = AmbariManagementControllerImpl.class.getDeclaredMethod(
        "validateJavaPolicyActivation", Cluster.class, Config.class);
    method.setAccessible(true);
    try (MockedStatic<AuthorizationHelper> auth = mockStatic(AuthorizationHelper.class)) {
      auth.when(() -> AuthorizationHelper.isAuthorized(ResourceType.CLUSTER, 42L,
          RoleAuthorization.SERVICE_MODIFY_CONFIGS)).thenReturn(true);
      try {
        method.invoke(controller, cluster, target);
      } catch (InvocationTargetException error) {
        throw error.getCause();
      }
    }
  }

  @Test
  public void activatingExistingVersionCannotBypassDefaultPermission() throws Throwable {
    activateWithServicePermission();
    after.put(POLICY, policy("java8", "java11"));
    assertThrows(AuthorizationException.class, this::activateWithServicePermission);
  }

  @Test
  public void serviceSelectionCannotSmuggleOtherClusterPropertiesAtActivation() {
    after.put("unrelated", "modified");
    assertThrows(AuthorizationException.class, this::activateWithServicePermission);
  }
}
