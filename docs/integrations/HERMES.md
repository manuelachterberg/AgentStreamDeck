# Hermes Agent terminal integration

Hermes Agent shell hooks can report terminal session activity to the local
AgentStreamDeck broker. They send only the session ID, working directory,
event name and status metadata; prompt and tool contents are not forwarded.
The key displays the working-directory name.

With Hermes Agent 0.23.1, configure `pre_llm_call`, `on_session_end` and
`on_session_finalize` as shell hooks that run
`<agentstreamdeck-python> -m ocdeck.hermes_hook`. Add each event to the existing
`hooks` mapping in the active Hermes profile without replacing other hooks:

```yaml
hooks:
  pre_llm_call:
    - command: /path/to/agentstreamdeck-python -m ocdeck.hermes_hook
  on_session_end:
    - command: /path/to/agentstreamdeck-python -m ocdeck.hermes_hook
  on_session_finalize:
    - command: /path/to/agentstreamdeck-python -m ocdeck.hermes_hook
```

Hermes asks for approval of each hook; approve only after reviewing the
command. Do not enable global automatic hook approval. Restart the broker and
start a fresh terminal session.

The first prompt registers the session and marks it running. A completed turn
marks it idle; session finalization removes it. Failed turns show unknown.
This integration ignores other surfaces and does not infer permission prompts.
For Hermes 0.23.1's local TUI, the hook identifies a live TUI using the active
session file Hermes writes itself; the project name comes from that client.
On macOS, one-touch focus supports Apple Terminal and selects the matching
terminal tab. Focus fails if the session cannot be matched uniquely, the TUI
has switched to another session, or another terminal application is used.
The broker must have Automation access to Terminal as well as System Events.
Other Hermes clients can report status, but do not have a verified focus target.
If the owning process exits without a finalization event, the broker removes
the slot when it detects process death. See the general
[focus requirements](../features/FOCUS.md).

[Integration index](README.md) · [Status semantics](../features/STATUS.md)
