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
const { chromium } = require('playwright');
const fs = require('node:fs');
const path = require('node:path');
const output = process.env.AMBARI_JAVA_BROWSER_OUTPUT;
if (!output) throw new Error('Set AMBARI_JAVA_BROWSER_OUTPUT to a writable evidence directory');
fs.mkdirSync(output, { recursive: true });
const assert = require('node:assert/strict');
const origin = process.env.AMBARI_JAVA_BROWSER_ORIGIN || 'http://127.0.0.1:4199';
async function main() {
  const browser = await chromium.launch({ channel: 'msedge', headless: true,
    args: ['--host-resolver-rules=MAP ambari-fixture.test 127.0.0.1', '--no-proxy-server'] });
  const viewport = process.env.AMBARI_JAVA_BROWSER_COMPACT === '1'
    ? { width: 1280, height: 720 } : { width: 1920, height: 1080 };
  const context = await browser.newContext({ locale: 'en-US', viewport });
  const page = await context.newPage();
  const unknown = [];
  const errors = [];
  let preparation = null;
  let preparationReady = false;
  let publicationCount = 0;
  const hostChecks = new Map();
  let state = { revision: 0, owner: null, workflow: 'IDLE', phase: 'IDLE', values: {} };
  page.on('pageerror', error => errors.push(error.stack || error.message));
  await page.route('**/*', async route => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.origin !== origin) return route.abort();
    if (!url.pathname.startsWith('/api/')) {
      const dist = process.env.AMBARI_JAVA_BROWSER_DIST;
      if (!dist) return route.continue();
      const root = path.resolve(dist);
      const file = path.resolve(root, '.' + decodeURIComponent(url.pathname === '/' ? '/index.html' : url.pathname));
      assert.ok(file.startsWith(root + path.sep));
      const mime = { '.html': 'text/html', '.js': 'application/javascript', '.css': 'text/css',
        '.json': 'application/json', '.svg': 'image/svg+xml', '.woff2': 'font/woff2', '.png': 'image/png' };
      return route.fulfill({ path: file, contentType: mime[path.extname(file)] || 'application/octet-stream' });
    }
    const reply = data => route.fulfill({ status: 200, contentType: 'application/json', headers: { user: 'fixture-admin' }, body: JSON.stringify(data) });
    const endpoint = url.pathname.replace(/^\/api\/v1/, '');
    if (endpoint === '/requests' && request.method() === 'POST') {
      const body = request.postDataJSON();
      assert.equal(body.RequestInfo.action, 'check_host');
      const id = 700 + hostChecks.size;
      hostChecks.set(id, body.RequestInfo.parameters.check_execute_list);
      return reply({ Requests: { id } });
    }
    if (/^\/requests\/7\d\d$/.test(endpoint)) {
      const id = Number(endpoint.split('/').pop());
      assert.ok(hostChecks.has(id));
      return reply({ Requests: { id, request_status: 'COMPLETED', end_time: 1, inputs: hostChecks.get(id) },
        tasks: [{ Tasks: { id: id + 1000, host_name: 'fixture-host.example', status: 'COMPLETED',
          structured_out: { installed_packages: [], last_agent_env_check: {}, transparentHugePage: { message: 'never' },
            java_home_check: { exit_code: 0 } },
        } }],
      });
    }
    if (endpoint === '/java_runtimes/preparations' && request.method() === 'POST') {
      publicationCount++;
      const proposed = request.postDataJSON();
      assert.ok(state.values.state.clusterCreationSteps.HOST_STATUS.data.javaDefaultPreparation.job);
      assert.equal(state.values.state.clusterCreationSteps.HOST_STATUS.data.javaDefaultPreparation.job.plan.operationId, proposed.operation_id);
      if (preparation) assert.equal(proposed.operation_id, preparation.operation_id);
      preparation = proposed;
      return route.fulfill({ status: 202, json: { schema_version: 1, request_id: 123, operation_id: proposed.operation_id } });
    }
    if (endpoint === '/java_runtimes/preparations/123') {
      assert.equal(url.searchParams.get('operation_id'), preparation.operation_id);
      return reply({ schema_version: 1, request_id: 123, operation_id: preparation.operation_id,
        cluster_name: preparation.cluster_name, runtime_id: preparation.runtime_id, policy_tag: preparation.policy_tag,
        catalog_revision: 'fixture-1', target_hosts: preparation.hosts, ready: preparationReady,
        hosts: preparation.hosts.map(hostname => ({ hostname, task_id: 523,
          task_status: preparationReady ? 'COMPLETED' : 'IN_PROGRESS', preparation_finished: preparationReady,
          ...(preparationReady ? { result: { status: 'READY', source: 'EXISTING', artifact_id: null,
            runtime_id: preparation.runtime_id, resolved_home: '/fixture/java11' } } : {}),
        })),
      });
    }
    if (endpoint === '/clusters') return reply({ items: [] });
    if (endpoint === '/java_runtimes/options') return reply({
      schema_version: 1, catalog_revision: 'fixture-1', base_config_tag: '', policy_enabled: false,
      managed_supported: true, stack_name: 'BIGTOP', stack_version: '3.3.0', service_name: url.searchParams.get('service_name'),
      service_version: url.searchParams.has('service_name') ? '3.3.4-1' : null,
      cluster_default: null, current_selection: { mode: 'legacy' }, manual_overrides: [],
      target_hosts: url.searchParams.getAll('host').map(hostname => ({ hostname, os_family: 'redhat7', architecture: 'x86_64' })),
      items: [11, 17].map(version => ({ runtime_id: `java${version}`, feature_version: version,
        vendors: ['fixture'], releases: [`${version}.fixture`], eligible: true, issues: [] })),
    });
    if (endpoint === '/hosts') return reply({ items: [{ Hosts: {
      host_name: 'fixture-host.example', host_status: 'HEALTHY', os_family: 'redhat7', os_arch: 'x86_64',
      os_type: 'centos7', total_mem: 16777216, cpu_count: 4, disk_info: [],
      last_agent_env: { alternatives: [], installed_packages: [], existing_repos: [], transparentHugePage: 'never' },
    } }] });
    if (endpoint === '/persist') return reply({});
    if (endpoint === '/stacks') return reply({ items: [{ Stacks: { stack_name: 'BIGTOP' } }] });
    if (endpoint === '/stacks/BIGTOP/versions/3.3.0/services' && (url.searchParams.get('fields') || '').includes('configurations')) {
      return reply({ items: [{ StackServices: { service_name: 'HDFS' }, configurations: [{ StackConfigurations: {
        property_name: 'dfs.replication', property_value: '1', property_value_attributes: { type: 'int', minimum: '1' },
        property_type: [], service_name: 'HDFS', type: 'hdfs-site.xml',
      }, dependencies: [] }] }] });
    }
    if (endpoint === '/stacks/BIGTOP/versions/3.3.0/services' && (url.searchParams.get('fields') || '').includes('themes')) {
      return reply({ items: [{ StackServices: { service_name: 'HDFS' }, themes: [] }] });
    }
    if (endpoint === '/stacks/BIGTOP/versions/3.3.0/recommendations' && request.method() === 'POST') {
      return reply({ resources: [{ recommendations: {
        blueprint: { configurations: { 'hdfs-site': { properties: { 'dfs.replication': '1' } } }, host_groups: [{ name: 'fixture-group', components: [
          'NAMENODE', 'SECONDARY_NAMENODE', 'DATANODE', 'HDFS_CLIENT',
        ].map(name => ({ name })) }] },
        blueprint_cluster_binding: { host_groups: [{ name: 'fixture-group', hosts: [{ fqdn: 'fixture-host.example' }] }] },
      } }] });
    }
    if (endpoint === '/stacks/BIGTOP/versions/3.3.0/validations' && request.method() === 'POST') {
      return reply({ resources: [{ items: [] }] });
    }
    if (endpoint === '/stacks/BIGTOP/versions/3.3.0/services') return reply({ items: [{
      StackServices: { service_name: 'HDFS', display_name: 'HDFS', service_type: 'HDFS', service_version: '3.3.4-1',
        comments: 'Fixture HDFS', required_services: [], config_types: { 'hdfs-site': {} } },
      components: ['NAMENODE', 'SECONDARY_NAMENODE', 'DATANODE', 'HDFS_CLIENT'].map(name => ({
        StackServiceComponents: { component_name: name, display_name: name, service_name: 'HDFS',
          is_master: ['NAMENODE', 'SECONDARY_NAMENODE'].includes(name), is_client: name === 'HDFS_CLIENT',
          is_slave: name === 'DATANODE', component_category: name === 'HDFS_CLIENT' ? 'CLIENT' : name === 'DATANODE' ? 'SLAVE' : 'MASTER',
          cardinality: name === 'HDFS_CLIENT' ? 'ALL' : '1',
        }, dependencies: [],
      })), artifacts: [],
    }] });
    if (endpoint === '/stacks/BIGTOP/versions/3.3.0') return reply({ configurations: [], operating_systems: [{
      OperatingSystems: { os_type: 'redhat7' }, repositories: [{ Repositories: {
        repo_id: 'BIGTOP-3.3.0', repo_name: 'BIGTOP', base_url: 'http://fixture.invalid/repository/',
      } }],
    }] });
    if (endpoint === '/version_definitions') return reply({ items: [{ VersionDefinition: {
      id: 'fixture-bigtop', stack_name: 'BIGTOP', stack_version: '3.3.0', repository_version: '3.3.0',
      stack_default: true, stack_repo_update_link_exists: false, min_jdk: '1.8', max_jdk: '17', stack_services: [],
    }, operating_systems: [] }] });
    if (endpoint === '/services/AMBARI/components/AMBARI_SERVER') return reply({ RootServiceComponents: {
      properties: { jdk_location: '/fixture/repository/', 'ambari.java.home': '/fixture/ambari17', 'ambari.java.version': '17' },
      component_version: '3.1.0', server_clock: Date.now(),
    } });
    if (endpoint === '/users/fixture-admin') return reply({ Users: { user_name: 'fixture-admin', admin: true }, privileges: [{ PrivilegeInfo: { type: 'AMBARI', permission_name: 'AMBARI.ADMINISTRATOR' } }] });
    if (endpoint === '/users/fixture-admin/authorizations') return reply({ items: [{ AuthorizationInfo: { authorization_id: 'AMBARI.ADD_DELETE_CLUSTERS', resource_type: 'AMBARI' } }] });
    if (endpoint === '/settings/motd') return reply({ Settings: { content: '{}' } });
    if (/^\/persist\/scopes\/drafts\/[0-9a-f-]+$/.test(endpoint)) {
      if (request.method() === 'PUT') {
        const update = request.postDataJSON();
        if (update.expected_revision !== state.revision) return route.fulfill({ status: 409, json: { error_code: 'REVISION_CONFLICT' } });
        // Match the scoped persistence Gson contract: null object members are omitted.
        const values = JSON.parse(JSON.stringify(update.values, (_name, value) => value === null ? undefined : value));
        state = { revision: state.revision + 1, owner: 'fixture-admin', workflow: update.workflow, phase: update.phase, values };
      }
      return reply(state);
    }
    unknown.push({ method: request.method(), pathname: url.pathname, query: url.search });
    return route.fulfill({ status: 501, json: { error_code: 'UNIMPLEMENTED_FIXTURE' } });
  });
  try {
    await page.goto(`${origin}/#/installer/step0?draft=975107e3-a549-4a5c-813d-a8386f598423`);
    const cryptoContext = await page.evaluate(() => ({ secure: window.isSecureContext,
      randomUUID: typeof window.crypto.randomUUID, getRandomValues: typeof window.crypto.getRandomValues }));
    if (new URL(origin).hostname === 'ambari-fixture.test') {
      assert.deepEqual(cryptoContext, { secure: false, randomUUID: 'undefined', getRandomValues: 'function' });
    }
    await page.getByRole('textbox').first().waitFor({ timeout: 12000 });
    assert.equal(errors.length, 0);
    await page.getByRole('textbox').first().fill('jdkbrowserfixture');
    await page.getByRole('button', { name: 'NEXT', exact: true }).click();
    await page.waitForURL(/installer\/step1/);
    assert.equal(state.values.state.clusterCreationSteps.NAME.data.clusterName, 'jdkbrowserfixture');
    const savedRevision = state.revision;
    await page.reload();
    await page.getByText('Select Version', { exact: true }).first().waitFor();
    await page.waitForURL(/installer\/step1/, { timeout: 10000 });
    assert.equal(state.values.state.clusterCreationSteps.NAME.data.clusterName, 'jdkbrowserfixture');
    assert.ok(state.revision >= savedRevision);
    assert.equal(errors.length, 0);
    await page.getByRole('checkbox', { name: /Skip Repository Base URL validation/ }).check();
    await page.getByRole('button', { name: 'NEXT', exact: true }).click();
    await page.waitForURL(/installer\/step2/);
    assert.equal(state.values.state.clusterCreationSteps.VERSION.data.selectedStack.stack_name, 'BIGTOP');
    await page.locator('textarea').first().fill('fixture-host.example');
    await page.locator('#manual-registration-radio').check();
    await page.getByTestId('confirm-ok-btn').click();
    await page.locator('.step-wizard-footer').getByRole('button', { name: 'REGISTER AND CONFIRM', exact: true }).click();
    await page.getByTestId('confirm-ok-btn').click();
    await page.waitForURL(/installer\/step3/);
    await page.getByRole('heading', { name: 'Prepare the cluster default JDK', exact: true }).waitFor({ timeout: 20000 });
    await page.getByLabel('Cluster default', { exact: true }).selectOption('java11');
    await page.waitForFunction(() => [...document.querySelectorAll('button')]
      .some(button => button.textContent === 'Prepare JDK' && !button.disabled));
    assert.equal(state.values.state.clusterCreationSteps.HOST_STATUS.data.javaDefaultPreparation.draft.policy.cluster_default.runtime_id, 'java11');
    assert.equal(await page.locator('.step-wizard-footer').getByRole('button', { name: 'NEXT', exact: true }).isDisabled(), true);
    await page.getByRole('button', { name: 'Prepare JDK', exact: true }).click();
    await page.getByRole('button', { name: 'Cancel preparation', exact: true }).waitFor();
    const original = structuredClone(state.values.state.clusterCreationSteps.HOST_STATUS.data.javaDefaultPreparation.job);
    assert.equal(original.receipt.request_id, 123);
    await page.reload();
    await page.getByRole('button', { name: 'Cancel preparation', exact: true }).waitFor();
    assert.equal(publicationCount, 1);
    assert.deepEqual(state.values.state.clusterCreationSteps.HOST_STATUS.data.javaDefaultPreparation.job, original);
    assert.equal(await page.locator('.step-wizard-footer').getByRole('button', { name: 'NEXT', exact: true }).isDisabled(), true);
    preparationReady = true;
    await page.getByText('The default JDK is verified on every target host.', { exact: true }).waitFor({ timeout: 10000 });
    assert.equal(publicationCount, 1);
    await page.reload();
    await page.getByText('The default JDK is verified on every target host.', { exact: true }).waitFor({ timeout: 10000 });
    assert.deepEqual(state.values.state.clusterCreationSteps.HOST_STATUS.data.javaDefaultPreparation.job, original);
    assert.equal(publicationCount, 1);
    await page.waitForFunction(() => {
      const button = document.querySelector('.step-wizard-footer button.btn-success');
      return button instanceof HTMLButtonElement && !button.disabled;
    });
    assert.equal(await page.locator('.step-wizard-footer').getByRole('button', { name: 'NEXT', exact: true }).isEnabled(), true);
    await page.locator('.step-wizard-footer').getByRole('button', { name: 'NEXT', exact: true }).click();
    await page.waitForURL(/installer\/step4/);
    await page.getByText('Fixture HDFS', { exact: true }).waitFor();
    await page.locator('#filesystem-step4-checkbox-HDFS').check();
    await page.locator('.step-wizard-footer').getByRole('button', { name: 'NEXT', exact: true }).click();
    await page.waitForURL(/installer\/step5/);
    await page.waitForFunction(() => {
      const button = document.querySelector('.step-wizard-footer button.btn-success');
      return button instanceof HTMLButtonElement && !button.disabled;
    });
    assert.equal(state.values.state.clusterCreationSteps.SERVICES.data.services.HDFS.selected, true);
    await page.locator('.step-wizard-footer').getByRole('button', { name: 'NEXT', exact: true }).click();
    await page.waitForURL(/installer\/step6/);
    for (const checkbox of await page.locator('input[type=checkbox]:not(:disabled)').all()) await checkbox.check();
    await page.locator('.step-wizard-footer').getByRole('button', { name: 'NEXT', exact: true }).click();
    await page.waitForURL(/installer\/step7/);
    await page.locator('#java-runtime-HDFS').waitFor({ timeout: 20000 });
    assert.equal(await page.locator('#java-runtime-default').inputValue(), 'java11');
    assert.equal(await page.locator('#java-runtime-default').isDisabled(), true);
    assert.equal(await page.locator('#java-runtime-HDFS').inputValue(), 'cluster_default');
    await page.locator('#java-runtime-HDFS').selectOption('runtime:java17');
    await page.locator('.step-wizard-footer').getByRole('button', { name: 'NEXT', exact: true }).click();
    await page.waitForURL(/installer\/step8/);
    const selectedPolicy = state.values.state.clusterCreationSteps.CONFIGURATION.data.javaRuntimeDraft.policy;
    assert.equal(selectedPolicy.cluster_default.runtime_id, 'java11');
    assert.deepEqual(selectedPolicy.services.HDFS, { mode: 'runtime', runtime_id: 'java17' });
    assert.equal(state.values.state.clusterCreationSteps.HOST_STATUS.data.javaDefaultPreparation.job.plan.runtimeId, 'java11');
    await page.reload();
    await page.locator('.step-title').filter({ hasText: /^Review$/ }).waitFor({ timeout: 20000 });
    await page.waitForURL(/installer\/step8/, { timeout: 10000 });
    assert.deepEqual(state.values.state.clusterCreationSteps.CONFIGURATION.data.javaRuntimeDraft.policy, selectedPolicy);
    const reentryMarkers = [];
    const collectReentry = (value, location = '') => {
      if (!value || typeof value !== 'object') return;
      if (value.requires_reentry === true) reentryMarkers.push(location);
      for (const [name, item] of Object.entries(value)) collectReentry(item, `${location}/${name}`);
    };
    collectReentry(state.values);
    assert.deepEqual(reentryMarkers, []);
    assert.deepEqual(unknown, []);
    assert.deepEqual(errors, []);
    await page.screenshot({ path: path.join(output, 'app-entry.png'), fullPage: true });
    assert.match(page.url(), /installer\/step8/);
    fs.writeFileSync(path.join(output, 'app-entry-result.json'), JSON.stringify({ schema_version: 1,
      cryptoContext, reentryMarkers, checks: ['actual_app_entry', 'name_checkpoint', 'version_route_after_reload', 'version_selection_checkpoint',
        'manual_registration', 'jdk_selection_checkpoint', 'deployment_blocked_before_preparation',
        'preparation_unblocks_next', 'service_selection_reached'], viewport,
      service_checks: ['hdfs_selection_checkpoint', 'master_assignment', 'slave_client_assignment',
        'inherits_prepared_default', 'default_locked', 'explicit_service_runtime_checkpoint', 'review_reload_preserves_policy'],
      preparation_checks: ['intent_saved_before_publication', 'receipt_checkpoint', 'reload_same_operation', 'reload_completed_without_null_cluster_member',
        'no_duplicate_publication', 'blocked_while_running', 'ready_after_authoritative_result'], publicationCount,
      url: page.url(), unknown, errors, text: await page.locator('body').innerText(), state }, null, 2));
  } catch (error) {
    fs.writeFileSync(path.join(output, 'app-entry-result.json'), JSON.stringify({ schema_version: 1, error: error.message, url: page.url(), unknown, errors, state, text: await page.locator('body').innerText() }, null, 2));
    throw error;
  } finally { await browser.close(); }
}
main().catch(error => { process.stderr.write(error.message + '\n'); process.exitCode = 1; });
