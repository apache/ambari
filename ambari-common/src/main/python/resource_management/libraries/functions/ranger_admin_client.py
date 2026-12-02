#!/usr/bin/env python3
"""
Licensed to the Apache Software Foundation (ASF) under one
or more contributor license agreements. See the NOTICE file
distributed with this work for additional information
regarding copyright ownership. The ASF licenses this file
to you under the Apache License, Version 2.0 (the
"License"); you may not use this file except in compliance
with the License. You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
"""

import base64
import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from resource_management.core.exceptions import Fail


class _NoRedirect(HTTPRedirectHandler):
  def redirect_request(self, request, fp, code, message, headers, new_url):
    return None


class RangerAdminUnavailable(Fail):
  pass


class RangerAdminClient:
  """Use authenticated Ranger JSON results without subprocess credentials."""

  def __init__(self, url):
    if not isinstance(url, str) or any(character.isspace() for character in url):
      raise Fail("Ranger Admin URL is invalid")
    try:
      parsed = urlsplit(url)
      valid = (
        parsed.scheme in ("http", "https")
        and parsed.hostname
        and parsed.username is None
        and parsed.password is None
        and not parsed.query
        and not parsed.fragment
        and (parsed.port is None or 1 <= parsed.port <= 65535)
      )
    except (TypeError, ValueError):
      valid = False
    if not valid:
      raise Fail("Ranger Admin URL is invalid")
    self.url = url.rstrip("/")
    self.opener = build_opener(ProxyHandler({}), _NoRedirect())

  def request(self, method, path, username, password, payload=None):
    if not isinstance(username, str) or not username.strip() or ":" in username:
      raise Fail("Ranger Admin username is invalid")
    if not isinstance(password, str) or not password:
      raise Fail("Ranger Admin password must be explicitly configured")
    encoded = base64.b64encode(f"{username}:{password}".encode()).decode()
    headers = {"Accept": "application/json", "Authorization": f"Basic {encoded}"}
    data = None
    if payload is not None:
      data = json.dumps(payload).encode()
      headers["Content-Type"] = "application/json"
    request = Request(self.url + path, data=data, headers=headers, method=method)
    try:
      with self.opener.open(request, timeout=10) as response:
        status = response.status
        body = response.read(1048577)
    except HTTPError as error:
      status = error.code
      error.close()
      if status in (401, 403):
        return None
      if status in (404, 502, 503, 504):
        raise RangerAdminUnavailable(
          f"Ranger Admin is unavailable: HTTP {status}"
        ) from None
      raise Fail(f"Ranger Admin HTTP request failed with status {status}") from None
    except (URLError, OSError):
      raise RangerAdminUnavailable(
        "Ranger Admin HTTP request could not complete"
      ) from None
    if status != 200 or len(body) > 1048576:
      raise Fail("Ranger Admin returned an invalid HTTP response")
    try:
      value = json.loads(body)
    except (ValueError, UnicodeError):
      raise Fail("Ranger Admin returned invalid JSON") from None
    if not isinstance(value, dict):
      raise Fail("Ranger Admin returned an invalid JSON object")
    return value

  def profile(self, username, password):
    value = self.request("GET", "/service/users/profile", username, password)
    if value is None:
      return None
    if (
      value.get("loginId") != username
      or type(value.get("id")) is not int
      or value["id"] <= 0
    ):
      raise Fail("Ranger Admin returned a missing or foreign user identity")
    return {"id": value["id"], "loginId": value["loginId"]}

  def change_bootstrap_password(self, username, previous_password, password):
    identity = self.profile(username, password)
    if identity is None:
      identity = self.profile(username, previous_password)
      if identity is None:
        raise Fail("Neither configured nor bootstrap Ranger credentials authenticate")
      result = self.request(
        "POST",
        f"/service/users/{identity['id']}/passwordchange",
        username,
        previous_password,
        {
          "id": identity["id"],
          "loginId": username,
          "oldPassword": previous_password,
          "updPassword": password,
        },
      )
      if (
        result is None
        or type(result.get("statusCode")) is not int
        or result["statusCode"] != 0
      ):
        raise Fail("Ranger Admin did not confirm the password change")
      if self.profile(username, password) != identity:
        raise Fail("Configured Ranger password does not authenticate the same user")
    if (
      password != previous_password
      and self.profile(username, previous_password) is not None
    ):
      raise Fail("Ranger bootstrap password still authenticates after rotation")
    return identity
