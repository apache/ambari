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
import static org.junit.Assert.assertThrows;

import org.apache.ambari.server.actionmanager.HostRoleStatus;
import org.junit.Before;
import org.junit.Test;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;

public class ManagedJavaRuntimeResultTest {
  private JsonObject expected;
  private JsonObject result;
  @Before public void setup() {
    expected = JsonParser.parseString("""
      {"schema_version":1,"cluster_id":"42","request_id":"61","task_id":"73",
       "service":null,"component":"PREPARE_CLUSTER_DEFAULT_JAVA","hostname":"n1",
       "runtime_id":"java11","catalog_revision":"catalog-1","policy_tag":"policy-1",
       "operation":"prepare_cluster_default","architecture":"x86_64",
       "artifact":{"artifact_id":"jdk11-x64"},
       "runtime":{"feature_version":11,"vendors":["fixture"],"releases":["11.fixture"]}}
      """).getAsJsonObject();
    result = expected.deepCopy();
    result.addProperty("status", "READY");
    result.addProperty("source", "MANAGED_INSTALL");
    result.addProperty("artifact_id", "jdk11-x64");
    result.addProperty("resolved_home", "/verified/jdk11");
    result.add("observed_runtime", JsonParser.parseString("""
      {"schema_version":1,"probe_id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
       "feature_version":11,"vendor":"fixture","release":"11.fixture","architecture":"amd64",
       "resolved_home":"/verified/jdk11","java_home":"/verified/jdk11"}
      """));
  }
  private String output() {
    JsonObject root = new JsonObject(); root.add("managed_java_runtime", result); return root.toString();
  }
  private void rejected(String value) {
    assertEquals("RESULT_IDENTITY_MISMATCH", assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class,
      () -> ManagedJavaRuntimeResult.verify(expected, HostRoleStatus.COMPLETED, value)).getCode());
  }
  @Test public void completedTaskAndMatchingObservationAreRequired() {
    assertEquals("/verified/jdk11", ManagedJavaRuntimeResult.verify(expected, HostRoleStatus.COMPLETED, output()).get("resolved_home").getAsString());
    assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class,
      () -> ManagedJavaRuntimeResult.verify(expected, HostRoleStatus.IN_PROGRESS, output()));
    assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class,
      () -> ManagedJavaRuntimeResult.verify(expected, HostRoleStatus.FAILED, output()));
  }
  @Test public void foreignOrMissingIdentityIsRejected() {
    for (String field : new String[]{"cluster_id","request_id","task_id","service","component","hostname","runtime_id","catalog_revision","policy_tag","operation"}) {
      JsonObject original = result.deepCopy();
      result.addProperty(field, "foreign"); rejected(output());
      result = original.deepCopy(); result.remove(field); rejected(output()); result = original;
    }
  }
  @Test public void stdoutAndMalformedResultsCannotBecomeReadiness() {
    for (String raw : new String[]{"READY", "{}", "{bad}", "diagnostic\n" + output(), "x".repeat(65537)}) rejected(raw);
    result.addProperty("status", "FAILED"); rejected(output());
  }
  @Test public void runtimeVersionArchitectureAndPathMustMatch() {
    JsonObject original = result.deepCopy();
    for (String field : new String[]{"feature_version","vendor","release","architecture","probe_id","java_home","resolved_home"}) {
      result.getAsJsonObject("observed_runtime").addProperty(field, "foreign"); rejected(output()); result = original.deepCopy();
    }
    result.addProperty("artifact_id", "foreign"); rejected(output());
    result = original.deepCopy(); result.addProperty("resolved_home", "relative"); rejected(output());
  }
  @Test public void externalReuseCanOmitArtifactButCannotClaimAnotherOne() {
    result.addProperty("source", "EXISTING"); result.add("artifact_id", com.google.gson.JsonNull.INSTANCE);
    ManagedJavaRuntimeResult.verify(expected, HostRoleStatus.COMPLETED, output());
    result.addProperty("artifact_id", "foreign"); rejected(output());
  }
  @Test public void failureCodeRequiresTheOriginalTaskAndArtifact() {
    result.addProperty("status", "FAILED"); result.addProperty("error_code", "CHECKSUM_MISMATCH");
    assertEquals("CHECKSUM_MISMATCH", ManagedJavaRuntimeResult.verifyFailure(expected, HostRoleStatus.FAILED, output()));
    JsonObject original = result.deepCopy();
    for (String field : new String[]{"cluster_id", "request_id", "task_id", "service", "component", "hostname",
        "runtime_id", "catalog_revision", "policy_tag", "operation", "artifact_id"}) {
      result.addProperty(field, "foreign");
      assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class,
          () -> ManagedJavaRuntimeResult.verifyFailure(expected, HostRoleStatus.FAILED, output()));
      result = original.deepCopy(); result.remove(field);
      assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class,
          () -> ManagedJavaRuntimeResult.verifyFailure(expected, HostRoleStatus.FAILED, output()));
      result = original.deepCopy();
    }
  }
  @Test public void diagnosticNoiseOrUnknownCodesCannotBecomeFailureEvidenceOrReadiness() {
    result.addProperty("status", "FAILED"); result.addProperty("error_code", "DOWNLOAD_FAILED");
    assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class,
        () -> ManagedJavaRuntimeResult.verifyFailure(expected, HostRoleStatus.COMPLETED, output()));
    for (String raw : new String[]{"DOWNLOAD_FAILED", "{}", "{bad}", "log\n" + output(), "x".repeat(65537)}) {
      assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class,
          () -> ManagedJavaRuntimeResult.verifyFailure(expected, HostRoleStatus.FAILED, raw));
    }
    result.addProperty("error_code", "untrusted diagnostic");
    assertThrows(ManagedJavaRuntimeCatalog.InvalidRuntime.class,
        () -> ManagedJavaRuntimeResult.verifyFailure(expected, HostRoleStatus.FAILED, output()));
    rejected(output());
  }
}
