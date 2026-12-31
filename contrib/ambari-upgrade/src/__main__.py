# Licensed to the Apache Software Foundation (ASF) under one or more
# contributor license agreements. See the NOTICE file distributed with
# this work for additional information regarding copyright ownership.
# The ASF licenses this file to You under the Apache License, Version 2.0
# (the "License"); you may not use this file except in compliance with
# the License. You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Command line and redacted node protocol."""
import argparse
import os
import sys

from contract import PROTOCOL, Refused, canonical, decode, digest, matches


def main():
    os.umask(0o077)
    worker = sys.argv[1:] == ["worker"]
    request = None
    try:
        if worker:
            from worker import respond
            request = decode(sys.stdin.buffer.read())
            result = respond(request)
        else:
            from pathlib import Path
            from control import discovery, handle
            parser = argparse.ArgumentParser(description="Ambari 3.0.0 to 3.1.0 rehearsal tool")
            parser.add_argument("action", choices=["identify", "plan", "status", "checkpoint",
                                                  "resume-freeze", "export", "migrate", "prepare", "start", "rollback"])
            parser.add_argument("target", help="absolute JSON plan path, or full container ID for identify")
            parser.add_argument("--confirm", help="operation-specific value from status")
            args = parser.parse_args()
            result = (discovery(args.target) if args.action == "identify" else
                      handle(Path(args.target).absolute(), args.action, args.confirm))
        print(canonical(result).decode())
        return 0
    except Exception as err:
        kind = str(err) if isinstance(err, Refused) else ("worker_error" if worker else "controller_error")
        if not matches("[a-z_]+", kind):
            kind = "redacted_failure"
        result = {"schema": PROTOCOL if worker else 1, "failure": kind}
        if worker and type(request) is dict and matches("[a-f0-9]{32}", request.get("nonce")):
            result.update(nonce=request["nonce"], request=digest(request))
        print(canonical(result).decode())
        return 0 if worker else 1


if __name__ == "__main__":
    sys.exit(main())
