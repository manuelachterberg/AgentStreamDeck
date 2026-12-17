# One-touch terminal and editor window switching

[Project overview](../../README.md) · [Documentation index](../README.md)

Press an assigned Stream Deck button to return to its coding session. On Windows the broker maps the verified harness process to a top-level window, checks the displayed assignment, and requests both foreground activation and keyboard focus; minimized agent windows are maximized before activation. On macOS the broker maps the harness process to its owning terminal application and raises it through System Events, reporting success only after macOS confirms the application is frontmost.

## Set up reliable switching

1. Run the broker and agent as the same desktop user with compatible elevation.
2. Keep one monitored harness per OS window, except for the verified Hermes TUI tabs in macOS Terminal described below. Other shared terminal tabs are not individually selected.
3. Install the native integration, launch the harness normally, and send a task so the first event registers it.
4. Minimize that window, press its key and confirm both the visible window and keyboard input target change.

The broker prefers a captured HWND, then a legacy exact window token, then a unique visible window owned by the harness or its nearest process ancestor. Ancestor lookup matters because Windows Terminal can own the window while the coding CLI is a child process.

## Separate USB problems from focus problems

```powershell
python -m ocdeck status --json
python -m ocdeck focus 1
```

| Observation | Next check |
|---|---|
| Physical press does not increase device.input_events | USB ownership, reconnect, device input reader |
| Input counter rises but lastFocus reports failure | Window mapping, shared tabs, user/elevation and Windows foreground policy |
| CLI focus succeeds but physical press fails | Physical input path; CLI focus is synthetic |
| Wrong tab remains visible in the right terminal | Use distinct OS windows; exact tab selection is not implemented |
| A delayed press is rejected after a slot changes | Generation protection is working; press the current displayed assignment |

A failed focus operation does not launch a replacement process or send Enter. Windows can refuse foreground activation even when the mapping is correct. Linux has no desktop-focus implementation. Optional managed Windows and macOS launchers can provide a dedicated title-pinned window but are not required for the normal integration path.

## macOS permissions and limits

macOS focus uses System Events through `osascript`. The first use requires two grants for the terminal application that runs the broker (Terminal, iTerm2, VS Code, ...):

1. System Settings > Privacy & Security > Accessibility: enable the broker's terminal application.
2. System Settings > Privacy & Security > Automation: allow that terminal to control System Events.

Physical key presses are a separate grant: without Input Monitoring for the same terminal application the display works but no press ever reaches the broker. See the [hardware guide](HARDWARE.md#connect-your-deck).

If a grant is missing, focus fails with an explicit message naming these settings instead of a silent no-op; macOS shows its own permission prompt on first use as well. After granting, retry the key press — no broker restart is needed.

For Copilot in VS Code, macOS matches the session's project folder name against the window title and raises it only if exactly one window matches. The title must be the project name or end in ` — project-name`. If no project window matches, it raises a single window titled `Agents` instead; select the desired chat there manually. If multiple project or Agents windows match, focus fails instead of guessing. This is a name match, not a path or exact-chat identity: distinct folders with the same name can be confused if only one matching window is open, and multiple chats in the same window cannot be distinguished. For the [Hermes local TUI](../integrations/HERMES.md), macOS Terminal tabs are identified by the live session and TTY and selected individually; grant Automation access to Terminal too. Other harnesses still require a single window in their owning application. A focus result is only reported as success after macOS confirms the target application and, for VS Code or Hermes, the matching window or tab are frontmost. Physical key-to-focus behavior on macOS hardware has not been validated by the maintainers; the [diagnostic table above](#separate-usb-problems-from-focus-problems) applies unchanged.

Source: [focus resolution](../../ocdeck/focus.py), [generation validation](../../ocdeck/model.py), [physical callback](../../ocdeck/device.py).

## Related guides

[Hardware](HARDWARE.md) · [Status](STATUS.md) · [Diagnostics](DIAGNOSTICS.md) · [Launchers](../LAUNCHERS.md)
