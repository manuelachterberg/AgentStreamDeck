# Langdock in Vivaldi

The local Vivaldi extension reports a separate key for each visited Langdock
chat and returns to an open, uniquely matched chat tab when its key is
pressed. It is currently available on macOS only.

## Setup

1. Start the AgentStreamDeck broker and run `python -m ocdeck langdock-install`.
   The command creates a native messaging host in your Vivaldi profile and
   prints the extension directory. It will not overwrite a different existing
   native-host registration.
2. In Vivaldi, open `vivaldi://extensions`, enable developer mode, select
   **Load unpacked**, and choose the printed directory.
3. Reload any already-open `https://app.langdock.com/` tabs and open a chat.
   Send a message to observe running and idle; press its key to focus the tab.

## Status and limits

The extension reads only the current chat URL and the visibility of the
German stop and **Nachricht senden** buttons. The observed stop labels are
**Generierung stoppen** and **Antwort stoppen und Prompts in der Warteschlange
pausieren**. A visible stop button means running; a visible send button means idle. A hidden page,
unrecognized control or missing update means unknown, not idle. Closing or
navigating away from the last tab for a chat releases its key; another open
tab for the same chat keeps it. Closing the browser removes the bridge's keys.
After updating, reload the unpacked extension in `vivaldi://extensions` and
fully reload each existing Langdock tab (`Cmd+Shift+R` on macOS) so it receives
the new content script. An `Extension context invalidated` error refers to an
old script; reload that tab before testing. Key labels use the first eight
characters of the chat ID, not chat titles.

Focus selects an existing `https://app.langdock.com/chat/<uuid>` tab only. It
does not navigate to arbitrary URLs or create a tab. If no tab or multiple
tabs show the same chat, focus fails. Status selectors depend on Langdock's
current German UI and may need updating if the site changes.

No chat messages, prompts, titles, page contents or credentials are sent to
the native host. The extension sends only chat IDs and status plus a fixed
visibility/control diagnostic; focus requests carry only the chat ID. The
browser extension never receives the broker token: the broker and native host
use it to authenticate their local focus channel. The native-host manifest allows only the bundled
extension ID, and the extension requests site access only to Langdock.

To remove the integration, remove the extension in Vivaldi, then delete the
`com.agentstreamdeck.langdock.json` native-host manifest from
`~/Library/Application Support/Vivaldi/NativeMessagingHosts/` and the
`langdock` directory inside AgentStreamDeck's data directory. Removing these
files does not remove other extensions.

[Integration index](README.md) · [Focus](../features/FOCUS.md) · [CLI](../CLI.md#langdock-install)
