"""Identify a live Hermes TUI by the session file written by the TUI itself."""

import hashlib
import json
import os
from pathlib import Path
import stat


def session_token(session):
    return "hermes:" + hashlib.sha256(session.encode()).hexdigest()


def _session_file(path):
    if not isinstance(path, str) or not path:
        return None
    name = Path(path).name
    if not name.startswith("hermes-tui-active-session-") or not name.endswith(".json"):
        return None
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(info.st_mode)
                or (hasattr(os, "getuid") and info.st_uid != os.getuid())
                or info.st_size > 8192
            ):
                return None
            data = json.loads(stream.read(8193))
    except (OSError, ValueError):
        return None
    session = data.get("session_id") if isinstance(data, dict) else None
    return session if isinstance(session, str) and 1 <= len(session) <= 512 else None


def find_tui(token):
    """Return one uniquely matching local TUI, otherwise None."""
    import psutil

    matches = []
    for process in psutil.process_iter():
        try:
            command = process.cmdline()
            if not command or Path(command[0]).name not in ("node", "nodejs"):
                continue
            if not any(
                (arg.endswith("/ui-tui/dist/entry.js") or arg.endswith("/hermes_cli/tui_dist/entry.js"))
                for arg in command[1:]
            ):
                continue
            env = process.environ()
            session = _session_file(env.get("HERMES_TUI_ACTIVE_SESSION_FILE"))
            tty = process.terminal()
            if session and tty and session_token(session) == token:
                matches.append(
                    {
                        "pid": process.pid,
                        "created": process.create_time(),
                        "tty": tty,
                        "cwd": env.get("HERMES_TUI_CWD", ""),
                        "terminal": env.get("TERM_PROGRAM", ""),
                    }
                )
        except (psutil.Error, OSError):
            continue
    return matches[0] if len(matches) == 1 else None
