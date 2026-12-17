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

import java.util.List;
import java.util.Map;
import java.util.Set;

import org.apache.ambari.server.AmbariException;
import org.apache.ambari.server.controller.internal.RequestResourceFilter;
import org.junit.Assert;
import org.junit.Test;

public class JdkActionTest {
  private void validate(List<String> hosts, Map<String, String> params) throws AmbariException {
    RequestResourceFilter filter = new RequestResourceFilter(null, null, hosts);
    ExecuteActionRequest request = new ExecuteActionRequest("cluster", null, "jdk_yum_install",
        List.of(filter), null, params, false);
    AmbariActionExecutionHelper.validateJdkTargets(request, filter, Set.of("one", "two"));
  }

  @Test
  public void requiresExplicitMembersAndBoundedInputs() throws AmbariException {
    Map<String, String> valid = Map.of("jdk_major", "11", "jdk_plan", "a".repeat(64));
    validate(List.of("one", "two"), valid);
    Assert.assertThrows(AmbariException.class, () -> validate(List.of(), valid));
    Assert.assertThrows(AmbariException.class, () -> validate(List.of("one", "foreign"), valid));
    Assert.assertThrows(AmbariException.class, () -> validate(List.of("one", "one"), valid));
    Assert.assertThrows(AmbariException.class, () -> validate(List.of("one"), Map.of("jdk_major", "11")));
    Assert.assertThrows(AmbariException.class, () -> validate(List.of("one"),
        Map.of("jdk_major", "11", "jdk_plan", "a".repeat(64), "repo", "untrusted")));
  }
}
