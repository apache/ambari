/**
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


import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import HiveJavaHome, { commonJava8, hiveJavaSelection, setHiveHome } from "./HiveJavaHome";

const request = vi.hoisted(() => vi.fn());
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("../../../api/config/axiosConfig", () => ({ ambariApi: { request } }));
afterEach(() => {
  cleanup();
  request.mockReset();
});

function inventory(name: string, major = 8, unsafePath = false) {
  return {
    Hosts: {
      host_name: name, host_state: "HEALTHY",
      last_agent_env: { jdkInventory: [{ home: "/opt/site/jdk", major, unsafePath }] },
    },
  };
}

it("suggests only shared, safe Java 8 installations on the selected hosts", () => {
  const one = inventory("one");
  const hosts = ["one", "two"];
  expect(commonJava8([one, inventory("two")], hosts)).toEqual(["/opt/site/jdk"]);
  expect(commonJava8([one, inventory("two", 17)], hosts)).toEqual([]);
  expect(commonJava8([one, inventory("two", 8, true)], hosts)).toEqual([]);
  expect(commonJava8([one, one, inventory("two")], hosts)).toEqual([]);
  expect(commonJava8([one], hosts)).toEqual([]);
});

it("retains unrelated overrides on change, reload and removal", async () => {
  const other = { SOLR: { home: "/vendor/17", version: 17 } };
  const onChange = vi.fn();
  request.mockResolvedValue({ data: { items: [inventory("one")] } });
  render(<HiveJavaHome raw={JSON.stringify(other)} hosts={["one"]} onChange={onChange} />);
  await waitFor(() => expect(document.querySelector("option")?.value).toBe("/opt/site/jdk"));
  fireEvent.change(screen.getByLabelText("hiveJava.title"), { target: { value: "/custom/hive8" } });
  const text = onChange.mock.calls[0][0];
  expect(JSON.parse(text)).toEqual({ ...other, HIVE: { home: "/custom/hive8", version: 8 } });
  const current = hiveJavaSelection(text)!;
  expect(current.valid).toBe(true);
  expect(JSON.parse(setHiveHome(current.all, ""))).toEqual(other);
});

it("refuses malformed JSON, relative, unnormalized and non-Java-8 overrides", () => {
  for (const input of ["[", "[]", "null", '{"HIVE":"invalid"}']) {
    expect(hiveJavaSelection(input)).toBeUndefined();
  }
  for (const home of ["jdk", "/tmp/../jdk", "/a b", "/tmp/a,b", "/"]) {
    expect(hiveJavaSelection(setHiveHome({}, home))?.valid).toBe(false);
  }
  expect(hiveJavaSelection({ HIVE: { home: "/java", version: 17 } })?.valid).toBe(false);
});

it("keeps the user's path and warns when inventory is unavailable", async () => {
  request.mockRejectedValue(new Error("offline"));
  render(<HiveJavaHome raw={setHiveHome({}, "/site/jdk8")} hosts={["one"]} onChange={vi.fn()} />);
  expect((screen.getByLabelText("hiveJava.title") as HTMLInputElement).value).toBe("/site/jdk8");
  expect(await screen.findByRole("status")).toBeTruthy();
});
