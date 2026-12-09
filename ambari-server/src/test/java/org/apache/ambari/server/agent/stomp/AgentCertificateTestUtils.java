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
package org.apache.ambari.server.agent.stomp;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertTrue;

import java.io.File;
import java.io.FileInputStream;
import java.io.InputStream;
import java.security.KeyStore;
import java.security.cert.X509Certificate;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.TimeUnit;

import org.junit.rules.TemporaryFolder;

final class AgentCertificateTestUtils {
  private AgentCertificateTestUtils() {
  }

  static X509Certificate certificate(TemporaryFolder temporaryFolder, String distinguishedName,
      String... extensions) throws Exception {
    File directory = temporaryFolder.newFolder();
    File keyStoreFile = new File(directory, "agent.p12");
    String password = UUID.randomUUID().toString();
    List<String> command = new ArrayList<>(Arrays.asList(
        new File(System.getProperty("java.home"), "bin/keytool").getPath(),
        "-genkeypair", "-noprompt", "-alias", "agent", "-keyalg", "RSA", "-keysize", "2048",
        "-validity", "1", "-dname", distinguishedName, "-storetype", "PKCS12",
        "-keystore", keyStoreFile.getAbsolutePath(), "-storepass:env", "AMBARI_CERTIFICATE_TEST_PASSWORD"));
    for (String extension : extensions) {
      command.add("-ext");
      command.add(extension);
    }
    ProcessBuilder processBuilder = new ProcessBuilder(command);
    processBuilder.environment().put("AMBARI_CERTIFICATE_TEST_PASSWORD", password);
    processBuilder.redirectErrorStream(true);
    processBuilder.redirectOutput(new File(directory, "keytool.log"));
    Process process = processBuilder.start();
    try {
      assertTrue("keytool timed out", process.waitFor(30, TimeUnit.SECONDS));
      assertEquals("keytool failed to generate certificate", 0, process.exitValue());
    } finally {
      process.destroyForcibly();
    }
    KeyStore keyStore = KeyStore.getInstance("PKCS12");
    try (InputStream input = new FileInputStream(keyStoreFile)) {
      keyStore.load(input, password.toCharArray());
    }
    return (X509Certificate) keyStore.getCertificate("agent");
  }
}
