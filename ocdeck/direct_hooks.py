"""Event-driven native harness hooks that register directly with the local broker."""

import hashlib
import time
from pathlib import Path

from .focus import capture_window
from .hermes_tui import session_token

PROFILES = {
    "codex": "Codex",
    "claude": "Claude",
    "copilot-cli": "Copilot CLI",
    "copilot-vscode": "Copilot VS Code",
    "hermes": "Hermes",
    "gemini": "Gemini",
    "cursor": "Cursor CLI",
}
ACTIONS = {
    "start",
    "end",
    "idle",
    "busy",
    "tool",
    "result",
    "error",
    "permission",
    "codex-permission",
    "notification",
}


def _identity(pid):
    import psutil

    process = psutil.Process(int(pid))
    return {"pid": process.pid, "created": process.create_time()}


class DirectHooks:
    def __init__(self, registry):
        self.registry = registry
        self.states = {}

    @staticmethod
    def key(profile, session):
        digest = hashlib.sha256(f"{profile}\0{session}".encode()).hexdigest()[:32]
        return f"hook-{profile}-{digest}"

    def _register(self, profile, session, parent_pid, cwd):
        key = self.key(profile, session)
        state = self.states.get(key)
        if state and (
            key not in self.registry.records
            or self.registry.probe(state["process"]) is not True
            or (profile == "hermes" and state["process"]["pid"] != parent_pid)
        ):
            self.registry.remove(key)
            self.states.pop(key, None)
            state = None
        if state:
            self.registry.upsert(state["registration"])
            return key, state
        process = _identity(parent_pid)
        window = {} if profile == "hermes" else capture_window(process["pid"])
        project = Path(str(cwd or ".")).name or PROFILES[profile]
        registration = {
            "id": key,
            "process": process,
            "windowToken": session_token(session) if profile == "hermes" else "",
            "harness": profile,
            "label": f"{PROFILES[profile]}:{project}",
            "eventDriven": True,
            **window,
        }
        self.registry.upsert(registration)
        state = {
            "process": process,
            "registration": registration,
            "producer": f"native-{profile}",
            "seq": 0,
            "status": "unknown",
            "pending": set(),
            "input": False,
            "permission_input": False,
            "permission_time": None,
            "last_progress_time": None,
            "detail": "Waiting for first native hook",
        }
        self.states[key] = state
        return key, state

    def event(self, body):
        profile = body.get("profile")
        event = body.get("event")
        parent_pid = body.get("parentPid")
        if profile not in PROFILES or not isinstance(event, dict):
            raise ValueError("Invalid native hook profile/event")
        action = event.get("action")
        session = event.get("session")
        if action not in ACTIONS or not isinstance(session, str) or not 1 <= len(session) <= 512:
            raise ValueError("Invalid native hook action/session")
        if type(parent_pid) is not int or parent_pid <= 0:
            raise ValueError("Invalid native hook parent process")
        if profile == "copilot-vscode" and event.get("subagent") is True:
            return {"ok": True, "ignored": "subagent"}
        key = self.key(profile, session)
        if action == "end":
            self.registry.remove(key)
            self.states.pop(key, None)
            return {"ok": True, "removed": True}
        if profile == "copilot-vscode" and action == "notification":
            owner = self.states.get(key)
            if not owner or key not in self.registry.records or self.registry.probe(owner["process"]) is not True:
                return {"ok": False, "reason": "notification has no active session"}
        key, state = self._register(profile, session, parent_pid, body.get("cwd", "."))
        request = event.get("request") if isinstance(event.get("request"), str) else ""
        question = bool(event.get("question"))
        failed = bool(event.get("failed"))
        event_time = event.get("eventTime")
        if (
            not isinstance(event_time, (int, float))
            or isinstance(event_time, bool)
            or not 0 <= event_time <= 8640000000000000
        ):
            event_time = None
        if action in ("start", "idle", "busy", "result", "error"):
            permission_time = state["permission_time"]
            if not (event_time is not None and permission_time is not None and event_time < permission_time):
                state["permission_input"] = False
                state["permission_time"] = None
            if event_time is not None:
                previous = state["last_progress_time"]
                state["last_progress_time"] = max(previous, event_time) if previous is not None else event_time
        if action in ("start", "idle"):
            state["status"] = "idle"
            state["pending"].clear()
            state["input"] = False
            state["detail"] = ""
        elif action == "busy":
            state["status"] = "busy"
            state["pending"].clear()
            state["input"] = False
            state["detail"] = ""
        elif action == "tool":
            state["status"] = "busy"
            state["input"] = False
            if question:
                if request:
                    state["pending"].add(request)
                else:
                    state["input"] = True
            state["detail"] = ""
        elif action == "result":
            state["status"] = "busy"
            if request:
                state["pending"].discard(request)
            state["input"] = False
            state["detail"] = ""
        elif action == "codex-permission":
            state["status"] = "busy"
            state["input"] = True
            state["detail"] = "Approval requested; count unknown"
        elif action == "permission":
            state["status"] = "unknown"
            state["input"] = False
            state["detail"] = "Permission decision; no paired request ID"
        elif action == "notification":
            if profile == "copilot-vscode":
                previous = state["last_progress_time"]
                if event.get("notification") in ("permission_prompt", "elicitation_dialog") and not (
                    event_time is not None and previous is not None and event_time < previous
                ):
                    state["status"] = "busy"
                    state["permission_input"] = True
                    state["permission_time"] = event_time
                    state["detail"] = "Approval requested; count unknown"
            else:
                state["status"] = "unknown"
                state["detail"] = "Permission notification; inspect harness"
        elif action == "error" or failed:
            state["status"] = "unknown"
            state["pending"].clear()
            state["input"] = False
            state["detail"] = "Harness error; inspect terminal"
        request_ids = [hashlib.sha256(f"{session}\0{value}".encode()).hexdigest() for value in sorted(state["pending"])]
        snapshot = {
            "status": state["status"],
            "pending": len(state["pending"]),
            "pendingKnown": False,
            "inputNeeded": state["input"] or state["permission_input"],
            "requestIds": request_ids,
            "detail": state["detail"],
            "producer": state["producer"],
            "seq": state["seq"] + 1,
        }
        outcome = event.get("outcome")
        if outcome in ("success", "failure"):
            snapshot["outcome"] = outcome
            snapshot["outcomeId"] = hashlib.sha256(
                f"{session}\0{event.get('event', '')}\0{request}\0{time.time_ns()}".encode()
            ).hexdigest()
        if not self.registry.snapshot(key, snapshot):
            return {"ok": False, "reason": "stale native hook"}
        state["seq"] = snapshot["seq"]
        return {"ok": True, "id": key, "slot": self.registry.records[key]["slot"]}
