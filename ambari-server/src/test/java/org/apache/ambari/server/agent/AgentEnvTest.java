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
package org.apache.ambari.server.agent;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNull;

import org.junit.Test;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.google.gson.Gson;

public class AgentEnvTest {
  private final ObjectMapper mapper = new ObjectMapper();

  @Test
  public void absentAndEmptyInventoriesAreDistinct() throws Exception {
    assertNull(mapper.readValue("{}", AgentEnv.class).getJdkInventory());
    AgentEnv empty = mapper.readValue("{\"jdkInventory\":[]}", AgentEnv.class);
    assertEquals(0, empty.getJdkInventory().length);
  }

  @Test
  public void legacyMapDoesNotBreakRegistrationOrReportAnEmptyInventory() throws Exception {
    String old = "{\"installedJdks\":{\"/opt/java/11\":11},\"resourceProtocols\":[\"MPACK_RESOURCES_V1\"]}";
    AgentEnv report = mapper.readValue(old, AgentEnv.class);
    assertNull(report.getJdkInventory());
    assertEquals("MPACK_RESOURCES_V1", report.getResourceProtocols()[0]);
    assertNull(new Gson().fromJson(old, AgentEnv.class).getJdkInventory());
  }

  @Test
  public void jdkInventoryPreservesPathsAndOptionalReleaseFields() throws Exception {
    String inventory = "[{\"home\":\"/opt/java/11\",\"major\":11,\"version\":\"11.0.23\",\"vendor\":\"Eclipse Adoptium\"},"
        + "{\"home\":\"/opt/java/8\",\"major\":8}]";
    AgentEnv report = mapper.readValue("{\"jdkInventory\":" + inventory + "}", AgentEnv.class);
    assertEquals(mapper.readTree(inventory), mapper.readTree(new Gson().toJson(report)).get("jdkInventory"));
  }
}
