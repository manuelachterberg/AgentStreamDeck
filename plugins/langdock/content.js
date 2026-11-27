"use strict";

(() => {
  const chatPath = /^\/chat\/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\/?$/i;
  const visible = (element) => element && element.getClientRects().length > 0;
  let timer;

  function report() {
    const match = location.pathname.match(chatPath);
    if (!match) {
      chrome.runtime.sendMessage({ type: "status", chat: null, state: "unknown", probe: "no-chat" })
        .catch((error) => console.error("AgentStreamDeck Langdock status failed", error));
      return;
    }
    let state = "unknown";
    let probe = "hidden";
    if (document.visibilityState === "visible") {
      probe = "no-controls";
      const stop = [...document.querySelectorAll(
        'button[aria-label="Generierung stoppen"], button[aria-label="Antwort stoppen und Prompts in der Warteschlange pausieren"]'
      )].some(visible);
      const send = [...document.querySelectorAll('button[aria-label="Nachricht senden"]')].some(visible);
      if (stop) {
        state = "busy";
        probe = "stop";
      } else if (send) {
        state = "idle";
        probe = "send";
      }
    }
    chrome.runtime.sendMessage({ type: "status", chat: match[1].toLowerCase(), state, probe })
      .catch((error) => console.error("AgentStreamDeck Langdock status failed", error));
  }

  function schedule() {
    clearTimeout(timer);
    timer = setTimeout(report, 100);
  }
  new MutationObserver(schedule).observe(document.documentElement, { subtree: true, childList: true, attributes: true });
  document.addEventListener("visibilitychange", report);
  window.addEventListener("popstate", report);
  setInterval(report, 5000);
  report();
})();
