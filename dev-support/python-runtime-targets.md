<!---
   Licensed to the Apache Software Foundation (ASF) under one or more
   contributor license agreements.  See the NOTICE file distributed with
   this work for additional information regarding copyright ownership.
   The ASF licenses this file to You under the Apache License, Version 2.0
   (the "License"); you may not use this file except in compliance with
   the License.  You may obtain a copy of the License at

       http://www.apache.org/licenses/LICENSE-2.0

   Unless required by applicable law or agreed to in writing, software
   distributed under the License is distributed on an "AS IS" BASIS,
   WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
   See the License for the specific language governing permissions and
   limitations under the License.
--->

# Python runtime targets

Choose one runtime target for both the Agent and Server. The build interpreter
selected by `dev-support/ambari-python-build` is independent of this choice.

| Maven selection | Target | Debian Python dependency |
| --- | --- | --- |
| Default | CPython 3.9.2, cp39 | >= 3.9.2, << 3.10 |
| `-Ppython-wheel-cp310` (Ubuntu 22.04) | CPython 3.10.0, cp310 | >= 3.10, << 3.11 |
| `-Ppython-wheel-cp312` (Ubuntu 24.04) | CPython 3.12.0, cp312 | >= 3.12, << 3.13 |

Before installing binary dependencies, each module evaluates its runtime
`requirements.lock` markers against the target, not the build interpreter.
For example, cryptography requires typing-extensions only before Python 3.11.
The install and artifact audit both use the resulting hash-pinned
`target/python-runtime-<abi>.lock`. Build tooling markers still apply to the
build interpreter. The Agent's separate docopt source lock is unchanged.

For offline use, set `-Dpython.wheelhouse=/absolute/path` to a directory with
the pinned build tools, Agent source exception and hash-matching wheels for the
target ABI and platform. For cp312, check cffi, MarkupSafe and PyYAML in
particular: cp310-cp310 native wheels cannot be reused. A cp39-abi3 wheel
can be compatible with cp312 if its platform and Python requirements match.

Run these metadata checks from the repository root without building packages:

```sh
python3 -B dev-support/check_python_dependency_metadata.py
python3 -B -m unittest dev-support/test_python_artifact_audit.py dev-support/test_python_dependency_metadata.py
```

These checks do not verify wheelhouse completeness or runtime behavior.

## Ubuntu 24.04 and BIGTOP 3.6.0

Use a managed mirror containing the BIGTOP 3.6.0 DEBs for the target
architecture. The Ubuntu 24.04 entry uses the `noble` suite and `main`
component. Replace the placeholder base URL with the root of that APT
repository. Keep `jammy` for Ubuntu 22.04. Select the matching Python
profile above for the Ambari packages; Ubuntu 22.04 binaries are not a
substitute for a native 24.04 build.

The two Ubuntu suites use the same versioned package names, such as
`hadoop-3-6-0-client`. This mapping does not supply or certify binaries,
enable Ubuntu 24.04 on older BIGTOP stacks, or imply support for subsequent
Ubuntu releases.
