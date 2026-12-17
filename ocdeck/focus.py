"""Focus an existing desktop window associated with a registered harness process."""

import ctypes
from ctypes import wintypes
import os
import subprocess
import sys
import time


class GUIThreadInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND),
        ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND),
        ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND),
        ("hwndCaret", wintypes.HWND),
        ("rcCaret", wintypes.RECT),
    ]


def _windll(name):
    """Resolve the Windows-only ctypes loader without exposing it to non-Windows type stubs."""
    return getattr(ctypes, "WinDLL")(name, use_last_error=True)


def _api():
    u = _windll("user32")
    u.GetForegroundWindow.restype = wintypes.HWND
    u.IsWindowVisible.argtypes = [wintypes.HWND]
    u.IsIconic.argtypes = [wintypes.HWND]
    u.SetForegroundWindow.argtypes = [wintypes.HWND]
    u.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    u.GetWindowThreadProcessId.restype = wintypes.DWORD
    u.IsChild.argtypes = [wintypes.HWND, wintypes.HWND]
    u.IsChild.restype = wintypes.BOOL
    u.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
    u.ShowWindowAsync.restype = wintypes.BOOL
    u.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(GUIThreadInfo)]
    u.GetGUIThreadInfo.restype = wintypes.BOOL
    u.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
    u.PeekMessageW.restype = wintypes.BOOL
    u.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    u.AttachThreadInput.restype = wintypes.BOOL
    u.BringWindowToTop.argtypes = [wintypes.HWND]
    u.BringWindowToTop.restype = wintypes.BOOL
    for name in ("IsWindow", "IsHungAppWindow"):
        getattr(u, name).argtypes = [wintypes.HWND]
        getattr(u, name).restype = wintypes.BOOL
    for name in ("SetFocus", "SetActiveWindow"):
        getattr(u, name).argtypes = [wintypes.HWND]
        getattr(u, name).restype = wintypes.HWND
    return u


def _pid_chain(pid):
    try:
        import psutil

        process = psutil.Process(int(pid))
        result = [process.pid]
        for parent in process.parents()[:12]:
            result.append(parent.pid)
        return result
    except Exception:
        return [int(pid)] if str(pid).isdigit() else []


def _owner_pid(u, hwnd):
    pid = wintypes.DWORD()
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


MACOS_PERMISSION_HINT = (
    "macOS blocked window control. Allow the app that runs the AgentStreamDeck broker under "
    "System Settings > Privacy & Security > Accessibility, and under Automation allow it to control "
    "System Events and, for Hermes, Terminal, then retry. See docs/features/FOCUS.md"
)

_MACOS_DENIALS = ("-25211", "-1743", "-1744", "assistive access", "not allowed", "not authorized")

_MACOS_TERMINAL_RAISE = """on run argv
	set targetTTY to item 1 of argv
	tell application "Terminal"
		set matches to {}
		repeat with w in windows
			repeat with t in tabs of w
				if tty of t is targetTTY then set end of matches to {w, t}
			end repeat
		end repeat
		if (count of matches) is not 1 then return "ambiguous," & ((count of matches) as text)
		set targetWindow to item 1 of item 1 of matches
		set targetTab to item 2 of item 1 of matches
		set selected tab of targetWindow to targetTab
		set index of targetWindow to 1
		activate
		delay 0.3
		if tty of selected tab of front window is not targetTTY then return "unconfirmed"
	end tell
	tell application "System Events"
		set frontApp to bundle identifier of (first process whose frontmost is true)
		if frontApp is not "com.apple.Terminal" then return "unconfirmed"
	end tell
	return "ok"
end run
"""

_MACOS_RAISE = """on run argv
	set targetPid to (item 1 of argv) as integer
	set projectName to item 2 of argv
	tell application "System Events"
		if not (exists (first process whose unix id is targetPid)) then return "missing"
		set proc to first process whose unix id is targetPid
		set windowCount to count of windows of proc
		if windowCount is 0 then return "missing"
		if projectName is not "" then
			set matches to {}
			repeat with candidate in windows of proc
				set windowName to name of candidate
				if windowName is projectName or windowName ends with (" \u2014 " & projectName) then
					set end of matches to candidate
				end if
			end repeat
			set matchCount to count of matches
			set matchKind to "project"
			if matchCount is 0 then
				repeat with candidate in windows of proc
					if name of candidate is "Agents" then set end of matches to candidate
				end repeat
				set agentCount to count of matches
				if agentCount > 1 then return "agents-ambiguous," & (agentCount as text)
				if agentCount is 1 then
					set matchCount to 1
					set matchKind to "agents"
				end if
			end if
			if matchCount is not 1 then return "project-ambiguous," & (matchCount as text)
			set targetWindow to item 1 of matches
			set expectedName to name of targetWindow
			set frontmost of proc to true
			perform action "AXRaise" of targetWindow
			delay 0.3
			set frontPid to unix id of first process whose frontmost is true
			if frontPid is targetPid and (name of first window of proc) is expectedName then return (matchKind & "-ok," & (frontPid as text))
			return "project-unconfirmed," & (frontPid as text)
		end if
		if windowCount > 1 then return "ambiguous," & (windowCount as text)
		set frontmost of proc to true
		delay 0.3
		set frontPid to unix id of first process whose frontmost is true
		return (frontPid as text) & "," & (windowCount as text)
	end tell
end run
"""


def _osascript(script, args=(), runner=None):
    execute = runner or subprocess.run
    return execute(
        ["osascript", "-", *[str(arg) for arg in args]],
        input=script,
        capture_output=True,
        text=True,
        timeout=10,
    )


def _macos_denied(result):
    text = (result.stderr or "") + (result.stdout or "")
    return any(marker in text for marker in _MACOS_DENIALS)


def _macos_gui_pids(runner=None):
    """Unix IDs of visible GUI apps, or None when System Events access is denied."""
    result = _osascript(
        'tell application "System Events" to get unix id of every process whose background only is false',
        runner=runner,
    )
    if result.returncode:
        return None
    return [int(part) for part in result.stdout.replace(",", " ").split() if part.strip().isdigit()]


def _capture_macos(pid, runner=None):
    """Capture the nearest GUI application owning the harness process chain."""
    chain = _pid_chain(pid)
    if not chain:
        return {}
    gui = _macos_gui_pids(runner)
    if gui is None:
        return {}
    owners = [owner for owner in chain if owner in set(gui)]
    if not owners:
        return {}
    return {"windowPid": owners[0]}


def _activate_macos(record, runner=None):
    if record.get("harness") == "hermes":
        from .hermes_tui import find_tui

        client = find_tui(record.get("windowToken", ""))
        process = record.get("process", {})
        if not client or client["pid"] != process.get("pid") or client["created"] != process.get("created"):
            return {"ok": False, "reason": "Hermes TUI session is no longer uniquely associated with this process"}
        if client["terminal"] != "Apple_Terminal":
            return {"ok": False, "reason": "Hermes tab focus currently requires macOS Terminal"}
        result = _osascript(_MACOS_TERMINAL_RAISE, (client["tty"],), runner)
        if result.returncode:
            if _macos_denied(result):
                return {"ok": False, "reason": MACOS_PERMISSION_HINT, "permission": True}
            return {
                "ok": False,
                "reason": "macOS Terminal focus failed: " + (result.stderr or result.stdout).strip()[-400:],
            }
        if result.stdout.strip() == "ok":
            return {"ok": True, "method": "Terminal tab", "keyboardFocus": True}
        return {"ok": False, "reason": "Hermes terminal tab was not uniquely matched or focus was not confirmed"}
    stored = int(record.get("windowPid", 0) or 0)
    chain = _pid_chain(record.get("process", {}).get("pid", 0))
    if stored and stored not in chain:
        chain.insert(0, stored)
    gui = _macos_gui_pids(runner)
    if gui is None:
        return {"ok": False, "reason": MACOS_PERMISSION_HINT, "permission": True}
    candidates = [owner for owner in dict.fromkeys(chain) if owner in set(gui)]
    if len(candidates) != 1:
        return {
            "ok": False,
            "reason": "Window mapping ambiguous or absent; keep one harness per terminal window for one-touch focus",
            "matches": len(candidates),
        }
    target = candidates[0]
    project = ""
    if record.get("harness") == "copilot-vscode":
        prefix, separator, project = str(record.get("label", "")).partition(":")
        if prefix != "Copilot VS Code" or not separator or not project:
            return {"ok": False, "reason": "VS Code project name unavailable; cannot identify its window"}
    result = _osascript(_MACOS_RAISE, (target, project), runner)
    if result.returncode:
        if _macos_denied(result):
            return {"ok": False, "reason": MACOS_PERMISSION_HINT, "permission": True}
        return {
            "ok": False,
            "reason": "macOS window control failed: " + (result.stderr or result.stdout).strip()[-400:],
        }
    answer = result.stdout.strip()
    if answer == "missing":
        return {"ok": False, "reason": "Target window closed", "windowPid": target}
    front, _, count = answer.partition(",")
    if front == "project-ambiguous":
        return {
            "ok": False,
            "reason": "VS Code project window not uniquely matched by name",
            "matches": int(count or 0),
        }
    if front == "agents-ambiguous":
        return {
            "ok": False,
            "reason": "VS Code Agents window not uniquely matched",
            "matches": int(count or 0),
        }
    if front == "agents-ok":
        if int(count or 0) == target:
            return {
                "ok": True,
                "windowPid": target,
                "method": "System Events (Agents window)",
                "keyboardFocus": True,
                "detail": "Select the chat in the Agents window",
            }
        return {"ok": False, "reason": "macOS did not confirm the requested VS Code application"}
    if front == "project-ok":
        if int(count or 0) == target:
            return {"ok": True, "windowPid": target, "method": "System Events", "keyboardFocus": True}
        return {"ok": False, "reason": "macOS did not confirm the requested VS Code application"}
    if front == "project-unconfirmed":
        return {"ok": False, "reason": "macOS did not confirm the requested VS Code window"}
    if front == "ambiguous":
        return {
            "ok": False,
            "reason": "Terminal application owns multiple windows; keep one harness per terminal window "
            "for one-touch focus",
            "matches": int(count or 0),
        }
    if int(front or 0) == target:
        return {"ok": True, "windowPid": target, "method": "System Events", "keyboardFocus": True}
    return {
        "ok": False,
        "reason": "macOS did not confirm foreground focus; verify the Accessibility and Automation grants "
        "of the terminal running the broker",
        "windowPid": target,
        "foreground": int(front or 0),
    }


def capture_window(pid):
    """Capture the visible ancestor window for a native hook's harness process."""
    if sys.platform == "darwin":
        return _capture_macos(pid)
    if os.name != "nt":
        return {}
    u = _api()
    chain = _pid_chain(pid)
    if not chain:
        return {}
    distance = {value: index for index, value in enumerate(chain)}
    foreground = u.GetForegroundWindow()
    if foreground and u.IsWindowVisible(foreground):
        owner = _owner_pid(u, foreground)
        if owner in distance:
            return {"windowHwnd": int(foreground), "windowPid": owner}
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    candidates = []

    @callback_type
    def collect(hwnd, _):
        if u.IsWindowVisible(hwnd):
            owner = _owner_pid(u, hwnd)
            if owner in distance:
                candidates.append((distance[owner], int(hwnd), owner))
        return True

    u.EnumWindows(collect, 0)
    if not candidates:
        return {}
    best = min(item[0] for item in candidates)
    nearest = [item for item in candidates if item[0] == best]
    if len(nearest) != 1:
        return {}
    _, hwnd, owner = nearest[0]
    return {"windowHwnd": hwnd, "windowPid": owner}


def activate(record):
    if sys.platform == "darwin":
        return _activate_macos(record)
    if os.name != "nt":
        return {"ok": False, "reason": "Windows host required"}
    u = _api()
    stored = int(record.get("windowHwnd", 0) or 0)
    if stored and u.IsWindow(stored) and u.IsWindowVisible(stored):
        candidates = [stored]
    else:
        token = record.get("windowToken", "")
        chain = _pid_chain(record.get("process", {}).get("pid", 0))
        if record.get("windowPid") and int(record["windowPid"]) not in chain:
            chain.insert(0, int(record["windowPid"]))
        distance = {value: index for index, value in enumerate(chain)}
        token_candidates = []
        process_candidates = []
        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        @callback_type
        def collect(hwnd, _):
            if not u.IsWindowVisible(hwnd):
                return True
            length = u.GetWindowTextLengthW(hwnd)
            title = ctypes.create_unicode_buffer(length + 1)
            u.GetWindowTextW(hwnd, title, len(title))
            owner = _owner_pid(u, hwnd)
            if token and title.value == token:
                token_candidates.append(int(hwnd))
            elif not token and owner in distance:
                process_candidates.append((distance[owner], int(hwnd)))
            return True

        u.EnumWindows(collect, 0)
        if token:
            candidates = token_candidates
        elif process_candidates:
            best = min(item[0] for item in process_candidates)
            candidates = [hwnd for dist, hwnd in process_candidates if dist == best]
        else:
            candidates = []
    if len(candidates) != 1:
        return {
            "ok": False,
            "reason": "Window mapping ambiguous or absent; keep one harness per OS window for one-touch focus",
            "matches": len(candidates),
        }
    kernel = _windll("kernel32")
    kernel.GetCurrentThreadId.restype = wintypes.DWORD
    return focus_window(u, kernel.GetCurrentThreadId(), candidates[0])


def focus_window(u, current, hwnd, sleep=time.sleep):
    """Activate a resolved window; input attachment is temporary and always undone."""
    target = u.GetWindowThreadProcessId(hwnd, None)
    if not target or not u.IsWindow(hwnd):
        return {"ok": False, "reason": "Target window closed", "hwnd": int(hwnd)}
    if u.IsHungAppWindow(hwnd):
        return {"ok": False, "reason": "Target window is not responding", "hwnd": int(hwnd)}

    def focused_child():
        info = GUIThreadInfo()
        info.cbSize = ctypes.sizeof(info)
        if u.GetGUIThreadInfo(target, ctypes.byref(info)):
            child = info.hwndFocus
            if child and (child == hwnd or u.IsChild(hwnd, child)):
                return child
        return None

    def confirmed():
        return u.GetForegroundWindow() == hwnd and not u.IsIconic(hwnd) and bool(focused_child())

    child = focused_child()
    if u.IsIconic(hwnd):
        # ShowWindowAsync only queues the request. Wait for the target to leave
        # its minimized state before attempting foreground/keyboard activation.
        u.ShowWindowAsync(hwnd, 3)  # SW_MAXIMIZE, explicitly requested on key press.
        for _ in range(20):
            if not u.IsIconic(hwnd):
                break
            sleep(0.025)
        if u.IsIconic(hwnd):
            return {"ok": False, "reason": "Window did not leave minimized state", "hwnd": int(hwnd)}
    accepted = bool(u.SetForegroundWindow(hwnd))
    for _ in range(5):
        if confirmed():
            return {"ok": True, "hwnd": int(hwnd), "method": "SetForegroundWindow", "keyboardFocus": True}
        sleep(0.04)

    message = wintypes.MSG()
    u.PeekMessageW(ctypes.byref(message), None, 0, 0, 0)
    foreground = u.GetForegroundWindow()
    other = u.GetWindowThreadProcessId(foreground, None) if foreground else 0
    attached, failed = [], []
    try:
        for thread in dict.fromkeys((other, target)):
            if not thread or thread == current:
                continue
            if u.AttachThreadInput(current, thread, True):
                attached.append(thread)
            else:
                failed.append(thread)
        if u.IsWindow(hwnd):
            u.BringWindowToTop(hwnd)
            u.SetForegroundWindow(hwnd)
            if target == current or target in attached:
                u.SetActiveWindow(hwnd)
                focus = focused_child()
                if not focus and child and u.IsWindow(child) and u.IsChild(hwnd, child):
                    focus = child
                u.SetFocus(focus or hwnd)
    finally:
        for thread in reversed(attached):
            u.AttachThreadInput(current, thread, False)
    for _ in range(5):
        if confirmed():
            return {"ok": True, "hwnd": int(hwnd), "method": "AttachThreadInput", "keyboardFocus": True}
        sleep(0.04)
    return {
        "ok": False,
        "reason": "Windows denied foreground or keyboard focus",
        "hwnd": int(hwnd),
        "apiAccepted": accepted,
        "foreground": int(u.GetForegroundWindow() or 0),
        "keyboardFocus": bool(focused_child()),
        "attachmentFailures": failed,
    }
