"""Forward Hermes terminal lifecycle metadata to the local broker."""

import json
import os
import sys

from .common import request
from .hermes_tui import find_tui, session_token


def normalize(payload):
    if not isinstance(payload, dict):
        raise ValueError("Hermes hook payload must be an object")
    extra = payload.get("extra")
    if not isinstance(extra, dict) or extra.get("platform") not in ("cli", "tui"):
        return None
    session = payload.get("session_id")
    if not isinstance(session, str) or not 1 <= len(session) <= 512:
        raise ValueError("Hermes hook payload is missing a session ID")
    event = payload.get("hook_event_name")
    actions = {"pre_llm_call": "busy", "on_session_end": "idle", "on_session_finalize": "end"}
    if event not in actions:
        raise ValueError("Unknown Hermes hook event")
    cwd = payload.get("cwd")
    if not isinstance(cwd, str) or not cwd:
        raise ValueError("Hermes hook payload is missing its working directory")
    action = "error" if event == "on_session_end" and extra.get("failed") is True else actions[event]
    client = find_tui(session_token(session))
    if extra["platform"] == "tui" and not client and action != "end":
        return None
    return {
        "profile": "hermes",
        "parentPid": client["pid"] if client else os.getppid(),
        "cwd": client["cwd"] if client and client["cwd"] else cwd,
        "event": {
            "event": event,
            "action": action,
            "session": session,
            "failed": event == "on_session_end" and extra.get("failed") is True,
        },
    }


def main():
    try:
        raw = sys.stdin.buffer.read(4 * 1024 * 1024 + 1)
        if len(raw) > 4 * 1024 * 1024:
            raise ValueError("Hermes hook payload exceeds size limit")
        event = normalize(json.loads(raw))
        if event is not None:
            response = request("POST", "/v1/hook", event, timeout=3)
            if not response.get("ok"):
                raise RuntimeError("Broker rejected Hermes hook")
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"AgentStreamDeck Hermes hook: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
