import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";
import vm from "node:vm";

const chat = "12345678-1234-1234-1234-123456789abc";
const page = `https://app.langdock.com/chat/${chat}`;

function event() {
  let handler;
  return { addListener(fn) { handler = fn; }, fire(...args) { return handler(...args); } };
}

test("Langdock sends only validated metadata and focuses one exact chat", async () => {
  const messages = [];
  const nativeMessage = event();
  const incoming = event();
  const removed = event();
  const updated = event();
  let tabs = [{ id: 5, windowId: 7, url: page, active: true }];
  const port = { onMessage: nativeMessage, onDisconnect: event(), postMessage: (msg) => messages.push(msg) };
  const chrome = {
    runtime: { connectNative: () => port, onMessage: incoming },
    tabs: {
      onRemoved: removed, onUpdated: updated,
      query: async () => tabs,
      update: async () => {},
      get: async () => tabs[0],
    },
    windows: { update: async () => {}, get: async () => ({ focused: true }) },
  };
  vm.runInNewContext(fs.readFileSync("plugins/langdock/background.js", "utf8"), {
    chrome, URL, console, Map, Set, clearTimeout, setTimeout,
  });
  incoming.fire({ type: "status", chat, state: "busy", probe: "stop", content: "private" }, { frameId: 0, url: page, tab: { id: 5 } });
  assert.deepEqual(JSON.parse(JSON.stringify(messages.at(-1))), { type: "status", chat, state: "busy", probe: "stop" });
  incoming.fire({ type: "status", chat, state: "idle", probe: "send" }, { frameId: 0, url: "https://evil.test/chat/" + chat, tab: { id: 5 } });
  assert.deepEqual(JSON.parse(JSON.stringify(messages.at(-1))), { type: "closed", chat });
  await nativeMessage.fire({ type: "focus", chat, request: "one" });
  assert.equal(messages.at(-1).ok, true);
  tabs = [tabs[0], { id: 6, windowId: 7, url: page }];
  await nativeMessage.fire({ type: "focus", chat, request: "two" });
  assert.equal(messages.at(-1).ok, false);
  tabs = [{ id: 5, windowId: 7, url: `https://app.langdock.com.evil.test/chat/${chat}` }];
  await nativeMessage.fire({ type: "focus", chat, request: "three" });
  assert.equal(messages.at(-1).ok, false);
});

test("Langdock releases only the last tab and does not restore closed chats on reconnect", () => {
  const messages = [];
  const incoming = event(), removed = event(), updated = event();
  const disconnects = [];
  const chrome = {
    runtime: {
      connectNative: () => {
        const onDisconnect = event();
        disconnects.push(onDisconnect);
        return { onMessage: event(), onDisconnect, postMessage: (msg) => messages.push(msg) };
      },
      onMessage: incoming,
    },
    tabs: { onRemoved: removed, onUpdated: updated },
  };
  let reconnect;
  vm.runInNewContext(fs.readFileSync("plugins/langdock/background.js", "utf8"), {
    chrome, URL, console, Map, Set, clearTimeout() {}, setTimeout(fn) { reconnect = fn; },
  });
  const send = (id) => incoming.fire(
    { type: "status", chat, state: "idle", probe: "send" }, { frameId: 0, url: page, tab: { id } }
  );
  send(5); send(6);
  updated.fire(5, { status: "loading" });
  assert.equal(messages.at(-1).type, "status");
  removed.fire(5);
  assert.equal(messages.at(-1).type, "status");
  updated.fire(6, { url: "https://app.langdock.com/" });
  assert.deepEqual(JSON.parse(JSON.stringify(messages.at(-1))), { type: "closed", chat });
  const count = messages.length;
  disconnects[0].fire();
  reconnect();
  assert.equal(messages.length, count);
});

test("Langdock visible controls determine status and hidden pages are unknown", () => {
  const messages = [];
  let visibility;
  let stop = false;
  let send = true;
  const element = { getClientRects: () => [1] };
  const document = {
    visibilityState: "visible",
    documentElement: {},
    querySelectorAll(selector) {
      if (selector.includes("Antwort stoppen und Prompts in der Warteschlange pausieren")) return stop ? [element] : [];
      return selector.includes("Nachricht senden") && send ? [element] : [];
    },
    addEventListener(name, handler) { if (name === "visibilitychange") visibility = handler; },
  };
  class MutationObserver { observe() {} }
  const chrome = { runtime: { sendMessage: (value) => { messages.push(value); return Promise.resolve(); } } };
  vm.runInNewContext(fs.readFileSync("plugins/langdock/content.js", "utf8"), {
    document, location: { pathname: `/chat/${chat}` }, chrome, MutationObserver,
    window: { addEventListener() {} }, setInterval() {}, setTimeout() {}, clearTimeout() {}, console,
  });
  assert.equal(messages.at(-1).state, "idle");
  stop = true;
  visibility();
  assert.equal(messages.at(-1).state, "busy");
  document.visibilityState = "hidden";
  visibility();
  assert.deepEqual(JSON.parse(JSON.stringify(messages.at(-1))), { type: "status", chat, state: "unknown", probe: "hidden" });
});
