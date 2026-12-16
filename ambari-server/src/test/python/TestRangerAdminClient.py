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
from contextlib import nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from resource_management.core.exceptions import Fail
from resource_management.libraries.functions.ranger_admin_client import (
  RangerAdminClient,
)


class RangerFixture(BaseHTTPRequestHandler):
  def log_message(self, *args):
    pass

  def reply(self, status, value):
    self.send_response(status)
    self.send_header("Content-Type", "application/json")
    self.end_headers()
    self.wfile.write(json.dumps(value).encode())

  def authenticated(self):
    expected = [self.server.state["password"]]
    if self.server.state.get("accept_previous"):
      expected.append("bootstrap")
    return any(
      self.headers.get("Authorization")
      == "Basic " + base64.b64encode(f"admin:{password}".encode()).decode()
      for password in expected
    )

  def do_GET(self):
    state = self.server.state
    state["paths"].append(self.path)
    if state.get("redirect"):
      self.send_response(302)
      self.send_header("Location", "/foreign-profile")
      self.end_headers()
    elif self.path != "/service/users/profile":
      self.reply(404, {})
    elif self.authenticated():
      self.reply(200, {"id": 7, "loginId": "admin"})
    else:
      self.reply(state.get("denied_status", 401), {})

  def do_POST(self):
    state = self.server.state
    payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
    if self.path != "/service/users/7/passwordchange" or not self.authenticated():
      self.reply(403, {})
      return
    if payload != {
      "id": 7,
      "loginId": "admin",
      "oldPassword": "bootstrap",
      "updPassword": "configured",
    }:
      self.reply(400, {})
      return
    state["mutations"] += 1
    if not state.get("noop"):
      state["password"] = payload["updPassword"]
    self.reply(200, {"statusCode": 0})


class TestRangerAdminClient(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    cls.server = ThreadingHTTPServer(("127.0.0.1", 0), RangerFixture)
    cls.server.daemon_threads = True
    cls.thread = Thread(target=lambda: cls.server.serve_forever(poll_interval=0.01))
    cls.thread.start()

  @classmethod
  def tearDownClass(cls):
    cls.server.shutdown()
    cls.server.server_close()
    cls.thread.join(timeout=2)

  def setUp(self):
    self.server.state = {"password": "bootstrap", "mutations": 0, "paths": []}
    self.client = RangerAdminClient(f"http://127.0.0.1:{self.server.server_port}")

  def test_real_password_change_and_retry_are_verified_and_idempotent(self):
    for denied_status in (401, 403):
      self.server.state.update(
        password="bootstrap", mutations=0, denied_status=denied_status
      )
      identity = self.client.change_bootstrap_password(
        "admin", "bootstrap", "configured"
      )
      self.assertEqual({"id": 7, "loginId": "admin"}, identity)
      self.assertEqual(
        identity,
        self.client.change_bootstrap_password("admin", "bootstrap", "configured"),
      )
      self.assertEqual(1, self.server.state["mutations"])
      self.assertIsNone(self.client.profile("admin", "bootstrap"))

  def test_success_response_without_changed_credentials_is_rejected(self):
    self.server.state["noop"] = True
    with self.assertRaisesRegex(Fail, "does not authenticate"):
      self.client.change_bootstrap_password("admin", "bootstrap", "configured")
    self.assertEqual(1, self.server.state["mutations"])

  def test_previous_credentials_must_stop_returning_a_profile(self):
    self.server.state["accept_previous"] = True
    with self.assertRaisesRegex(Fail, "bootstrap password still"):
      self.client.change_bootstrap_password("admin", "bootstrap", "configured")

  def test_profile_identity_must_be_typed_and_match_the_requested_user(self):
    for value in (
      {},
      {"id": True, "loginId": "admin"},
      {"id": 0, "loginId": "admin"},
      {"id": 7, "loginId": "foreign"},
      {"id": "7", "loginId": "admin"},
    ):
      with (
        self.subTest(value=value),
        patch.object(self.client, "request", return_value=value),
        self.assertRaises(Fail),
      ):
        self.client.profile("admin", "configured")

  def test_password_change_result_and_postchange_identity_are_verified(self):
    identity = {"id": 7, "loginId": "admin"}
    for result in (
      {},
      {"statusCode": True},
      {"statusCode": 1, "msgDesc": "success"},
      None,
    ):
      with (
        self.subTest(result=result),
        patch.object(self.client, "request", side_effect=[None, identity, result]),
        self.assertRaisesRegex(Fail, "did not confirm"),
      ):
        self.client.change_bootstrap_password("admin", "bootstrap", "configured")
    with (
      patch.object(
        self.client,
        "request",
        side_effect=[None, identity, {"statusCode": 0}, {"id": 8, "loginId": "admin"}],
      ),
      self.assertRaisesRegex(Fail, "same user"),
    ):
      self.client.change_bootstrap_password("admin", "bootstrap", "configured")

  def test_redirect_is_not_followed_with_credentials(self):
    self.server.state["redirect"] = True
    with self.assertRaisesRegex(Fail, "status 302"):
      self.client.profile("admin", "bootstrap")
    self.assertEqual(["/service/users/profile"], self.server.state["paths"])

  def test_malformed_http_results_are_not_user_profiles(self):
    for body in (
      b"diagnostic success",
      b"[]",
      b'{"msgDesc":"success"}',
      b"x" * 1048577,
    ):
      response = SimpleNamespace(status=200, read=lambda limit: body)
      with (
        self.subTest(body_size=len(body)),
        patch.object(self.client.opener, "open", return_value=nullcontext(response)),
        self.assertRaises(Fail),
      ):
        self.client.profile("admin", "configured")

  def test_neither_credential_is_valid_does_not_attempt_a_mutation(self):
    self.server.state["password"] = "unrelated"
    with self.assertRaisesRegex(Fail, "Neither configured nor bootstrap"):
      self.client.change_bootstrap_password("admin", "bootstrap", "configured")
    self.assertEqual(0, self.server.state["mutations"])

  def test_invalid_urls_and_credentials_fail_without_transport(self):
    for url in (
      "file:///etc/passwd",
      "http://user:password@host",
      "http://host?query=1",
      None,
    ):
      with self.subTest(url=url), self.assertRaises(Fail):
        RangerAdminClient(url)
    for username, password in (("", "x"), ("user:other", "x"), ("admin", "")):
      with self.subTest(username=username), self.assertRaises(Fail):
        self.client.profile(username, password)
    self.assertEqual([], self.server.state["paths"])
