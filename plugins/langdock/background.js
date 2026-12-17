"use strict";

const HOST = "com.agentstreamdeck.langdock";
const CHAT_PATH = /^\/chat\/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\/?$/i;
const tabStates = new Map();
const knownChats = new Set();
let port;
let retry;

function chatFromUrl(value) {
  try {
    const url = new URL(value);
    if (url.origin !== "https://app.langdock.com") return null;
    return url.pathname.match(CHAT_PATH)?.[1].toLowerCase() || null;
  } catch {
    return null;
  }
}

function publish(chat) {
  if (!port || !chat) return;
  const items = [...tabStates.values()].filter((item) => item.chat === chat);
  if (!items.length) {
    port.postMessage({ type: "closed", chat });
    knownChats.delete(chat);
    return;
  }
  const item = items.find((value) => value.state === "busy") || items.find((value) => value.state === "idle") || items[0];
  port.postMessage({ type: "status", chat, state: item.state, probe: item.probe });
}

function updateTab(tabId, value) {
  const old = tabStates.get(tabId)?.chat;
  if (value) {
    tabStates.set(tabId, value);
    knownChats.add(value.chat);
  } else {
    tabStates.delete(tabId);
  }
  if (old) publish(old);
  if (value && value.chat !== old) publish(value.chat);
}

async function focusChat(chat) {
  const tabs = (await chrome.tabs.query({ url: "https://app.langdock.com/*" }))
    .filter((tab) => chatFromUrl(tab.url) === chat && Number.isInteger(tab.id) && Number.isInteger(tab.windowId));
  if (tabs.length !== 1) return false;
  const tab = tabs[0];
  if (chatFromUrl((await chrome.tabs.get(tab.id)).url) !== chat) return false;
  await chrome.tabs.update(tab.id, { active: true });
  await chrome.windows.update(tab.windowId, { focused: true });
  const current = await chrome.tabs.get(tab.id);
  const window = await chrome.windows.get(tab.windowId);
  return current.active && window.focused && chatFromUrl(current.url) === chat;
}

function connect() {
  clearTimeout(retry);
  port = chrome.runtime.connectNative(HOST);
  port.onMessage.addListener(async (message) => {
    if (message?.type === "error") {
      console.error("AgentStreamDeck Langdock bridge:", message.message);
      return;
    }
    if (message?.type !== "focus" || typeof message.chat !== "string" || typeof message.request !== "string") return;
    let ok = false;
    try {
      ok = await focusChat(message.chat);
    } catch (error) {
      console.error("AgentStreamDeck Langdock focus failed", error);
    }
    port?.postMessage({ type: "focus-result", request: message.request, ok });
  });
  port.onDisconnect.addListener(() => {
    console.error("AgentStreamDeck Langdock bridge disconnected", chrome.runtime.lastError?.message || "");
    port = undefined;
    retry = setTimeout(connect, 5000);
  });
  for (const chat of knownChats) publish(chat);
}

chrome.runtime.onMessage.addListener((message, sender) => {
  if (message?.type !== "status" || sender.frameId !== 0 || !Number.isInteger(sender.tab?.id)) return;
  const chat = chatFromUrl(sender.url || "");
  if (!chat || message.chat !== chat || !["busy", "idle", "unknown"].includes(message.state)
      || !["hidden", "no-controls", "stop", "send"].includes(message.probe)) {
    updateTab(sender.tab.id, null);
    return;
  }
  updateTab(sender.tab.id, { chat, state: message.state, probe: message.probe });
  publish(chat);
});

chrome.tabs.onRemoved.addListener((tabId) => updateTab(tabId, null));
chrome.tabs.onUpdated.addListener((tabId, change) => {
  if (change.url && chatFromUrl(change.url) !== tabStates.get(tabId)?.chat) {
    updateTab(tabId, null);
  }
});
connect();
