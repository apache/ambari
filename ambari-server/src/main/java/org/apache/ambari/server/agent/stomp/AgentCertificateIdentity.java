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

import java.security.cert.CertificateParsingException;
import java.security.cert.X509Certificate;
import java.util.Collection;
import java.util.Collections;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;

import javax.naming.NamingException;
import javax.naming.directory.Attribute;
import javax.naming.directory.Attributes;
import javax.naming.ldap.LdapName;
import javax.naming.ldap.Rdn;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import com.google.common.net.InetAddresses;

/** Host identities from an agent certificate verified by the TLS connector. */
public class AgentCertificateIdentity {
  public static final String SESSION_ATTRIBUTE_KEY = "ambari.agent.certificate.identity";

  private static final Logger LOG = LoggerFactory.getLogger(AgentCertificateIdentity.class);
  private final Set<String> identities;
  private final Set<String> ipAddresses;

  private AgentCertificateIdentity(Set<String> identities, Set<String> ipAddresses) {
    this.identities = Collections.unmodifiableSet(new LinkedHashSet<>(identities));
    this.ipAddresses = Collections.unmodifiableSet(new LinkedHashSet<>(ipAddresses));
  }

  public static AgentCertificateIdentity fromCertificate(X509Certificate certificate) {
    Set<String> identities = new LinkedHashSet<>();
    Set<String> ipAddresses = new LinkedHashSet<>();
    try {
      Collection<List<?>> subjectAlternativeNames = certificate.getSubjectAlternativeNames();
      if (subjectAlternativeNames != null) {
        for (List<?> name : subjectAlternativeNames) {
          if (name == null || name.size() < 2 || !(name.get(1) instanceof String)) {
            continue;
          }
          String value = (String) name.get(1);
          if (Integer.valueOf(2).equals(name.get(0))) {
            addIdentity(value, identities, ipAddresses);
          } else if (Integer.valueOf(7).equals(name.get(0)) && InetAddresses.isInetAddress(value)) {
            String address = InetAddresses.toAddrString(InetAddresses.forString(value));
            identities.add(address);
            ipAddresses.add(address);
          }
        }
      }
    } catch (CertificateParsingException e) {
      LOG.debug("Unable to read agent certificate subject alternative names", e);
    }

    try {
      LdapName subject = new LdapName(certificate.getSubjectX500Principal().getName());
      for (Rdn rdn : subject.getRdns()) {
        Attributes attributes = rdn.toAttributes();
        // Ambari agents put their hostname in OU when generating a CSR.
        for (String type : new String[]{"CN", "OU"}) {
          Attribute attribute = attributes.get(type);
          if (attribute != null) {
            for (int i = 0; i < attribute.size(); i++) {
              Object value = attribute.get(i);
              if (value instanceof String) {
                addIdentity((String) value, identities, ipAddresses);
              }
            }
          }
        }
      }
    } catch (NamingException e) {
      LOG.debug("Unable to read agent certificate subject identities", e);
    }
    return new AgentCertificateIdentity(identities, ipAddresses);
  }

  public boolean matchesHostname(String hostname) {
    if (hostname == null || hostname.trim().isEmpty()) {
      return false;
    }
    String trimmed = hostname.trim();
    if (InetAddresses.isInetAddress(trimmed)) {
      return ipAddresses.contains(InetAddresses.toAddrString(InetAddresses.forString(trimmed)))
          || identities.contains(normalize(trimmed));
    }
    return identities.contains(normalize(trimmed));
  }

  public boolean isEmpty() {
    return identities.isEmpty();
  }

  public Set<String> getIdentities() {
    return identities;
  }

  private static void addIdentity(String value, Set<String> identities, Set<String> ipAddresses) {
    String normalized = normalize(value);
    if (!normalized.isEmpty()) {
      identities.add(normalized);
      if (InetAddresses.isInetAddress(normalized)) {
        ipAddresses.add(InetAddresses.toAddrString(InetAddresses.forString(normalized)));
      }
    }
  }

  private static String normalize(String value) {
    String normalized = value.trim().toLowerCase(Locale.ROOT);
    return normalized.endsWith(".") ? normalized.substring(0, normalized.length() - 1) : normalized;
  }
}
