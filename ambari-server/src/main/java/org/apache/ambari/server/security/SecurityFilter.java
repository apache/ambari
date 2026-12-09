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

package org.apache.ambari.server.security;

import java.io.IOException;
import java.util.regex.Pattern;

import jakarta.servlet.Filter;
import jakarta.servlet.FilterChain;
import jakarta.servlet.FilterConfig;
import jakarta.servlet.ServletException;
import jakarta.servlet.ServletRequest;
import jakarta.servlet.ServletResponse;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;

import org.apache.ambari.server.configuration.Configuration;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

public class SecurityFilter implements Filter {

  private static final Pattern CA_PATH = Pattern.compile("^/(?:cert/)?ca/?$");
  private static final Pattern CONNECTION_INFO_PATH = Pattern.compile("^/connection_info$");
  private static final Pattern CERTIFICATE_PATH = Pattern.compile("^/certs/[^/0-9][^/]*$");
  private static final Pattern TRAVERSAL_SEGMENT = Pattern.compile("(^|/)\\.{1,2}(/|$)");
  private static final Pattern ENCODED_PATH_CHARACTERS = Pattern.compile("%2f|%2e|%5c", Pattern.CASE_INSENSITIVE);

  private static Configuration config;
  private final static Logger LOG = LoggerFactory.getLogger(SecurityFilter.class);

  @Override
  public void destroy() {
  }

  @Override
  public void doFilter(ServletRequest serReq, ServletResponse serResp,
      FilterChain filtCh) throws IOException, ServletException {

    HttpServletRequest req = (HttpServletRequest) serReq;
    LOG.debug("Filtering {} for security purposes", req.getRequestURI());
    if (!isRequestAllowed(req)) {
      LOG.warn("Request with scheme {} and URI {} is not allowed for certificate enrollment",
          req.getScheme(), req.getRequestURI());
      ((HttpServletResponse) serResp).sendError(HttpServletResponse.SC_FORBIDDEN);
      return;
    }
    filtCh.doFilter(serReq, serResp);
  }

  @Override
  public void init(FilterConfig arg0) throws ServletException {
  }

  private boolean isRequestAllowed(HttpServletRequest req) {
    if (!"https".equalsIgnoreCase(req.getScheme())) {
      return false;
    }

    String path = req.getRequestURI();
    if (path == null) {
      return false;
    }

    String contextPath = req.getContextPath();
    if (contextPath != null && !contextPath.isEmpty()) {
      if (!path.startsWith(contextPath)) {
        return false;
      }
      path = path.substring(contextPath.length());
    }

    if (path.isEmpty() || !path.startsWith("/") || path.contains("\\") || path.contains("//")
        || TRAVERSAL_SEGMENT.matcher(path).find() || ENCODED_PATH_CHARACTERS.matcher(path).find()) {
      return false;
    }

    return CA_PATH.matcher(path).matches() || CONNECTION_INFO_PATH.matcher(path).matches()
        || CERTIFICATE_PATH.matcher(path).matches();
  }

  public static void init(Configuration instance) {
    config = instance;
  }
}
