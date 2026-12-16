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
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import java.security.cert.CertificateParsingException;
import java.security.cert.X509Certificate;
import java.util.Collections;

import javax.security.auth.x500.X500Principal;

import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;

public class AgentCertificateIdentityTest {
  @Rule
  public TemporaryFolder temporaryFolder = new TemporaryFolder();

  @Test
  public void matchesAmbariAgentOrganizationalUnit() throws Exception {
    AgentCertificateIdentity identity = identity("OU=agent1.example.com");

    assertTrue(identity.matchesHostname("agent1.example.com"));
    assertTrue(identity.matchesHostname("AGENT1.EXAMPLE.COM"));
    assertTrue(identity.matchesHostname("agent1.example.com."));
    assertTrue(identity.matchesHostname("  agent1.example.com  "));
    assertFalse(identity.matchesHostname("agent2.example.com"));
    assertFalse(identity.matchesHostname("agent1.example.com.."));
    assertFalse(identity.isEmpty());
    assertEquals(Collections.singleton("agent1.example.com"), identity.getIdentities());
  }

  @Test
  public void matchesCommonName() throws Exception {
    AgentCertificateIdentity identity = identity("CN=agent2.example.com");

    assertTrue(identity.matchesHostname("agent2.example.com"));
    assertFalse(identity.matchesHostname("agent1.example.com"));
  }

  @Test
  public void matchesDnsAndIpSubjectAlternativeNames() throws Exception {
    AgentCertificateIdentity identity = identity("O=ExampleOrg", "SAN=DNS:agent3.example.com,IP:127.0.0.1");

    assertTrue(identity.matchesHostname("agent3.example.com"));
    assertTrue(identity.matchesHostname("AGENT3.EXAMPLE.COM."));
    assertTrue(identity.matchesHostname("127.0.0.1"));
    assertFalse(identity.matchesHostname("127.0.0.2"));
    assertFalse(identity.matchesHostname("other.example.com"));
  }

  @Test
  public void matchesIpLiteralInOrganizationalUnit() throws Exception {
    AgentCertificateIdentity identity = identity("OU=10.20.30.40");

    assertTrue(identity.matchesHostname("10.20.30.40"));
    assertFalse(identity.matchesHostname("10.20.30.41"));
  }

  @Test
  public void canonicalizesIpv6SubjectAlternativeNames() throws Exception {
    AgentCertificateIdentity identity = identity("O=ExampleOrg", "SAN=IP:2001:db8:0:0:0:0:0:1");

    assertTrue(identity.matchesHostname("2001:db8::1"));
    assertTrue(identity.matchesHostname("  2001:DB8:0:0:0:0:0:1  "));
    assertFalse(identity.matchesHostname("2001:db8::2"));
    assertEquals(Collections.singleton("2001:db8::1"), identity.getIdentities());
  }

  @Test
  public void canonicalizesIpv6OrganizationalUnit() throws Exception {
    AgentCertificateIdentity identity = identity("OU=2001:db8:0:0:0:0:0:1");

    assertTrue(identity.matchesHostname("2001:db8::1"));
    assertFalse(identity.matchesHostname("2001:db8::2"));
  }

  @Test
  public void normalizesSubjectIdentitiesAndReadsMultivaluedRdns() throws Exception {
    AgentCertificateIdentity identity = identity("CN=AGENT2.EXAMPLE.COM.+OU=AGENT1.EXAMPLE.COM.");

    assertTrue(identity.matchesHostname("agent1.example.com"));
    assertTrue(identity.matchesHostname("agent2.example.com"));
    assertEquals(2, identity.getIdentities().size());
  }

  @Test
  public void certificateWithoutHostIdentityIsEmpty() throws Exception {
    AgentCertificateIdentity identity = identity("O=ExampleOrg");

    assertTrue(identity.isEmpty());
    assertTrue(identity.getIdentities().isEmpty());
    assertFalse(identity.matchesHostname("agent1.example.com"));
  }

  @Test
  public void rejectsNullAndBlankHostnames() throws Exception {
    AgentCertificateIdentity identity = identity("OU=agent1.example.com");

    assertFalse(identity.matchesHostname(null));
    assertFalse(identity.matchesHostname(""));
    assertFalse(identity.matchesHostname(" \t "));
  }

  @Test
  public void stillReadsSubjectWhenSubjectAlternativeNamesCannotBeParsed() throws Exception {
    X509Certificate certificate = mock(X509Certificate.class);
    when(certificate.getSubjectAlternativeNames()).thenThrow(new CertificateParsingException("Invalid SAN"));
    when(certificate.getSubjectX500Principal()).thenReturn(new X500Principal("OU=agent1.example.com"));

    assertTrue(AgentCertificateIdentity.fromCertificate(certificate).matchesHostname("agent1.example.com"));
  }

  @Test(expected = UnsupportedOperationException.class)
  public void identitiesAreUnmodifiable() throws Exception {
    identity("OU=agent1.example.com").getIdentities().add("other.example.com");
  }

  private AgentCertificateIdentity identity(String distinguishedName, String... extensions) throws Exception {
    return AgentCertificateIdentity.fromCertificate(
        AgentCertificateTestUtils.certificate(temporaryFolder, distinguishedName, extensions));
  }
}
