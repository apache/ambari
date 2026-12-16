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

import java.security.cert.X509Certificate;
import java.util.Map;

import org.apache.ambari.server.configuration.Configuration;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpStatus;
import org.springframework.http.server.ServerHttpRequest;
import org.springframework.http.server.ServerHttpResponse;
import org.springframework.http.server.ServletServerHttpRequest;
import org.springframework.web.socket.WebSocketHandler;
import org.springframework.web.socket.server.HandshakeInterceptor;

/** Carries the TLS peer identity into the agent WebSocket session. */
public class AgentCertificateHandshakeInterceptor implements HandshakeInterceptor {
  private static final Logger LOG = LoggerFactory.getLogger(AgentCertificateHandshakeInterceptor.class);
  private final Configuration configuration;

  public AgentCertificateHandshakeInterceptor(Configuration configuration) {
    this.configuration = configuration;
  }

  @Override
  public boolean beforeHandshake(ServerHttpRequest request, ServerHttpResponse response,
      WebSocketHandler wsHandler, Map<String, Object> attributes) {
    Object certificates = request instanceof ServletServerHttpRequest
        ? ((ServletServerHttpRequest) request).getServletRequest()
            .getAttribute("jakarta.servlet.request.X509Certificate") : null;
    if (certificates instanceof X509Certificate[]) {
      X509Certificate[] certs = (X509Certificate[]) certificates;
      if (certs.length > 0 && certs[0] != null) {
        AgentCertificateIdentity identity = AgentCertificateIdentity.fromCertificate(certs[0]);
        if (configuration.isTwoWaySsl() && identity.isEmpty()) {
          LOG.warn("Rejecting agent WebSocket handshake: peer certificate has no host identity");
          response.setStatusCode(HttpStatus.FORBIDDEN);
          return false;
        }
        attributes.put(AgentCertificateIdentity.SESSION_ATTRIBUTE_KEY, identity);
        return true;
      }
    }
    if (configuration.isTwoWaySsl()) {
      LOG.warn("Rejecting agent WebSocket handshake: missing peer certificate");
      response.setStatusCode(HttpStatus.FORBIDDEN);
      return false;
    }
    return true;
  }

  @Override
  public void afterHandshake(ServerHttpRequest request, ServerHttpResponse response,
      WebSocketHandler wsHandler, Exception exception) {
  }
}
