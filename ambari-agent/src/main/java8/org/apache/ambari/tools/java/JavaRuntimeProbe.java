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
package org.apache.ambari.tools.java;

import java.io.File;
import java.io.IOException;

/** Dependency-free Java 8 bytecode for observing the candidate JVM itself. */
public final class JavaRuntimeProbe {
  private JavaRuntimeProbe() {
  }

  private static String quoted(String value) {
    StringBuilder result = new StringBuilder("\"");
    for (char character : value.toCharArray()) {
      if (character == '"' || character == '\\') {
        result.append('\\').append(character);
      } else if (character < 32 || character > 126) {
        result.append(String.format("\\u%04x", (int) character));
      } else {
        result.append(character);
      }
    }
    return result.append('"').toString();
  }

  public static void main(String[] arguments) throws IOException {
    if (arguments.length != 1 || !arguments[0].matches("[0-9a-f]{32}")) {
      throw new IllegalArgumentException("Exactly one probe identity is required");
    }
    String specification = System.getProperty("java.specification.version");
    int feature = Integer.parseInt(specification.startsWith("1.")
        ? specification.substring(2) : specification);
    String home = new File(System.getProperty("java.home")).getCanonicalPath();
    System.out.println("{\"schema_version\":1,\"probe_id\":" + quoted(arguments[0])
        + ",\"feature_version\":" + feature
        + ",\"release\":" + quoted(System.getProperty("java.version"))
        + ",\"vendor\":" + quoted(System.getProperty("java.vendor"))
        + ",\"architecture\":" + quoted(System.getProperty("os.arch"))
        + ",\"java_home\":" + quoted(home) + "}");
  }
}
