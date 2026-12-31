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
package org.apache.ambari.server.upgrade;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertThrows;

import java.io.IOException;
import java.nio.file.FileAlreadyExistsException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Map;

import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;

public class SchemaResultTest {
  private static final String ID = "ab0123456789cdefab0123456789cdef";

  @Rule
  public TemporaryFolder folder = new TemporaryFolder();

  @Test
  public void resultsAreScopedToOneCompletedUpgrade() throws Exception {
    Path file = folder.getRoot().toPath().resolve("status.json");
    SchemaUpgradeHelper.writeResult(file, ID, "3.1.0.0", "3.1.0", Map.of("lzo_enabled", "false"));
    JsonObject out = JsonParser.parseString(Files.readString(file)).getAsJsonObject();
    assertEquals(1, out.get("schemaVersion").getAsInt());
    assertEquals(ID, out.get("operationId").getAsString());
    assertEquals("3.1.0.0", out.get("targetVersion").getAsString());
    assertEquals("3.1.0", out.get("databaseVersion").getAsString());
    assertEquals("false", out.getAsJsonObject("output").get("lzo_enabled").getAsString());
    assertThrows(FileAlreadyExistsException.class, () ->
        SchemaUpgradeHelper.writeResult(file, ID, "3.1.0", "3.1.0", Map.of()));
  }

  @Test
  public void rejectsWrongDatabaseAndMissingOperation() {
    Path file = folder.getRoot().toPath().resolve("status.json");
    assertThrows(IOException.class, () ->
        SchemaUpgradeHelper.writeResult(file, ID, "3.1.0.0", "3.0.0", Map.of()));
    assertThrows(IOException.class, () ->
        SchemaUpgradeHelper.writeResult(file, null, "3.1.0.0", "3.1.0", Map.of()));
    assertFalse(Files.exists(file));
  }
}
