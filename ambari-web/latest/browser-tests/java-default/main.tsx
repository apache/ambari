/**
 * Licensed to the Apache Software Foundation (ASF) under one or more
 * contributor license agreements. See the NOTICE file distributed with
 * this work for additional information regarding copyright ownership.
 * The ASF licenses this file to You under the Apache License, Version 2.0
 * (the "License"); you may not use this file except in compliance with
 * the License. You may obtain a copy of the License at
 * http://www.apache.org/licenses/LICENSE-2.0
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */
import React, { useState } from "react";
import { createRoot } from "react-dom/client";
import "bootstrap/dist/css/bootstrap.min.css";
import "../../src/i18n";
import JavaDefaultPreparation from "../../src/screens/ClusterWizard/JavaDefaultPreparation";
function Fixture() {
  const [ready, setReady] = useState(false);
  const initial = JSON.parse(localStorage.getItem("java-browser-fixture") || "null") || { draft: null, job: null };
  return <main className="container py-4"><h1>JDK 准备联调测试页</h1>
    <p>模拟主机接口，不安装软件，不连接实际集群。</p>
    <JavaDefaultPreparation query={{ stackName: "BIGTOP", stackVersion: "3.3.0", hosts: ["fixture-host"] }}
      scopeKey="browser-fixture" initial={initial} canEdit onReady={setReady}
      onSave={async value => { localStorage.setItem("java-browser-fixture", JSON.stringify(value)); }} />
    <button disabled={!ready}>继续部署（测试）</button>
    <button className="ms-3" onClick={() => void fetch("/fixture/complete", { method: "POST" })}>模拟主机完成</button>
    <button className="ms-3" onClick={() => void fetch("/fixture/fail", { method: "POST" })}>模拟校验失败</button>
    <button className="ms-3" onClick={async () => {
      await fetch("/fixture/reset", { method: "POST" });
      localStorage.removeItem("java-browser-fixture"); location.reload();
    }}>重置隔离测试</button>
  </main>;
}
createRoot(document.getElementById("root")!).render(<Fixture />);
