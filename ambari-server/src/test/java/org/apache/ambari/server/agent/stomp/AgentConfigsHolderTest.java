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

import static org.easymock.EasyMock.capture;
import static org.easymock.EasyMock.createMock;
import static org.easymock.EasyMock.createNiceMock;
import static org.easymock.EasyMock.expect;
import static org.easymock.EasyMock.expectLastCall;
import static org.easymock.EasyMock.newCapture;
import static org.easymock.EasyMock.replay;
import static org.easymock.EasyMock.verify;
import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNotEquals;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertSame;

import java.lang.reflect.Field;
import java.util.SortedMap;
import java.util.TreeMap;

import org.apache.ambari.server.agent.stomp.dto.ClusterConfigs;
import org.apache.ambari.server.events.AgentConfigsUpdateEvent;
import org.apache.ambari.server.events.STOMPEvent;
import org.apache.ambari.server.events.publishers.AmbariEventPublisher;
import org.apache.ambari.server.events.publishers.STOMPUpdatePublisher;
import org.apache.ambari.server.security.encryption.Encryptor;
import org.apache.ambari.server.state.ConfigHelper;
import org.easymock.Capture;
import org.junit.Before;
import org.junit.Test;

public class AgentConfigsHolderTest {
  private static final Long HOST_ID = 1L;

  private final AgentConfigsHolder holder =
      new AgentConfigsHolder(createNiceMock(AmbariEventPublisher.class), new PasswordEncryptor());
  private final ConfigHelper configHelper = createMock(ConfigHelper.class);
  private final STOMPUpdatePublisher stompUpdatePublisher = createMock(STOMPUpdatePublisher.class);

  @Before
  public void setUp() throws Exception {
    setField(AgentConfigsHolder.class, "configHelper", configHelper);
    setField(AgentHostDataHolder.class, "STOMPUpdatePublisher", stompUpdatePublisher);
  }

  @Test
  public void testHandleUpdateNoChanges() {
    AgentConfigsUpdateEvent current = event("secret");
    holder.regenerateDataIdentifiers(current);
    // The cached event is encrypted, so it no longer equals a freshly computed one.
    assertNotEquals(event("secret"), current);

    assertNull(holder.handleUpdate(current, event("secret")));
  }

  @Test
  public void testHandleUpdateOnChanges() {
    AgentConfigsUpdateEvent current = event("secret");
    holder.regenerateDataIdentifiers(current);
    AgentConfigsUpdateEvent update = event("changed");

    assertSame(update, holder.handleUpdate(current, update));
  }

  @Test
  public void testUpdateDataNoChanges() throws Exception {
    expect(configHelper.getHostActualConfigs(HOST_ID)).andReturn(event("secret"));
    // No publish is expected.
    replay(configHelper, stompUpdatePublisher);
    AgentConfigsUpdateEvent cached = holder.initializeDataIfNeeded(HOST_ID, true);
    String hashBefore = cached.getHash();
    Long timestampBefore = cached.getTimestamp();

    holder.updateData(event("secret"));

    verify(stompUpdatePublisher);
    // The cached event is neither replaced nor modified in place.
    assertSame(cached, holder.getData(HOST_ID));
    assertEquals(hashBefore, cached.getHash());
    assertEquals(timestampBefore, cached.getTimestamp());
  }

  @Test
  public void testUpdateDataOnChanges() throws Exception {
    expect(configHelper.getHostActualConfigs(HOST_ID)).andReturn(event("secret"));
    Capture<STOMPEvent> published = newCapture();
    stompUpdatePublisher.publish(capture(published));
    expectLastCall().once();
    replay(configHelper, stompUpdatePublisher);
    String hashBefore = holder.initializeDataIfNeeded(HOST_ID, true).getHash();
    AgentConfigsUpdateEvent update = event("changed");

    holder.updateData(update);

    verify(stompUpdatePublisher);
    assertSame(update, published.getValue());
    assertSame(update, holder.getData(HOST_ID));
    assertNotEquals(hashBefore, update.getHash());
  }

  private void setField(Class<?> clazz, String name, Object value) throws Exception {
    Field field = clazz.getDeclaredField(name);
    field.setAccessible(true);
    field.set(holder, value);
  }

  private static AgentConfigsUpdateEvent event(String password) {
    SortedMap<String, String> properties = new TreeMap<>();
    properties.put("password", password);
    SortedMap<String, SortedMap<String, String>> configurations = new TreeMap<>();
    configurations.put("test-site", properties);
    SortedMap<String, ClusterConfigs> clusters = new TreeMap<>();
    clusters.put("1", new ClusterConfigs(configurations, new TreeMap<>()));
    return new AgentConfigsUpdateEvent(HOST_ID, clusters);
  }

  private static class PasswordEncryptor implements Encryptor<AgentConfigsUpdateEvent> {
    @Override
    public void encryptSensitiveData(AgentConfigsUpdateEvent event) {
      event.getClustersConfigs().get("1").getConfigurations().get("test-site").put("password", "encrypted");
    }

    @Override
    public void decryptSensitiveData(AgentConfigsUpdateEvent event) {
      throw new UnsupportedOperationException();
    }

    @Override
    public String getEncryptionKey() {
      return "key";
    }
  }
}
