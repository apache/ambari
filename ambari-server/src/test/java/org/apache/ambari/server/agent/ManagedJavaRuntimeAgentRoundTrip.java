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

import java.nio.file.Files;
import java.nio.file.Path;

import org.apache.ambari.server.actionmanager.HostRoleStatus;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;

/** Explicit integration runner consuming fresh real Agent queue observations. */
public final class ManagedJavaRuntimeAgentRoundTrip {
  public static void main(String[] args) throws Exception {
    JsonObject evidence = JsonParser.parseString(Files.readString(Path.of(args[0]))).getAsJsonObject();
    assertEquals(1, evidence.get("schema_version").getAsInt());
    assertTrue(evidence.get("agent_queue_verified").getAsBoolean());
    assertFalse(evidence.get("service_script_executed").getAsBoolean());
    assertTrue(evidence.get("global_parameters_unchanged").getAsBoolean());
    JsonArray exchanges = evidence.getAsJsonArray("exchanges");
    assertEquals(3, exchanges.size());
    for (int index = 0; index < exchanges.size(); index++) {
      JsonObject exchange = exchanges.get(index).getAsJsonObject();
      JsonObject expected = exchange.getAsJsonObject("expected");
      JsonObject output = exchange.getAsJsonObject("structured_output");
      ManagedJavaRuntimeResult.verifyExecution(expected, output.toString());
      if (index == 0) {
        assertEquals(1, exchange.get("exit_code").getAsInt());
        assertEquals("CHECKSUM_MISMATCH", ManagedJavaRuntimeResult.verifyFailure(expected, HostRoleStatus.FAILED, output.toString()));
        assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class,
            () -> ManagedJavaRuntimeResult.verify(expected, HostRoleStatus.COMPLETED, output.toString()));
      } else {
        assertEquals(0, exchange.get("exit_code").getAsInt());
        JsonObject verified = ManagedJavaRuntimeResult.verify(expected, HostRoleStatus.COMPLETED, output.toString());
        assertEquals(index == 1 ? "MANAGED_INSTALL" : "EXISTING", verified.get("source").getAsString());
        JsonObject foreign = expected.deepCopy(); foreign.addProperty("task_id", "foreign-task");
        assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class,
            () -> ManagedJavaRuntimeResult.verify(foreign, HostRoleStatus.COMPLETED, output.toString()));
        assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class,
            () -> ManagedJavaRuntimeResult.verifyExecution(foreign, output.toString()));
      }
    }
    System.out.println("Verified three real Agent exchanges with Server identity, failure, readiness and completion validators");
  }
}
