import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ocdeck import hermes_hook, hermes_tui
from ocdeck.direct_hooks import DirectHooks
from ocdeck.model import Registry


class Client:
    def __init__(self, pid, path, *, terminal="Apple_Terminal"):
        self.pid = pid
        self.path = path
        self.program = terminal

    def cmdline(self):
        return ["/usr/local/bin/node", "--expose-gc", "/opt/hermes/ui-tui/dist/entry.js"]

    def environ(self):
        return {
            "HERMES_TUI_ACTIVE_SESSION_FILE": str(self.path),
            "HERMES_TUI_CWD": "/project",
            "TERM_PROGRAM": self.program,
        }

    def terminal(self):
        return "/dev/ttys012"

    def create_time(self):
        return 123.0


class HermesTuiTests(unittest.TestCase):
    def test_exact_session_match_and_ambiguity(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "hermes-tui-active-session-test.json"
            path.write_text(json.dumps({"session_id": "actual-session"}))
            first = Client(10, path)
            with patch("psutil.process_iter", return_value=[first]):
                client = hermes_tui.find_tui(hermes_tui.session_token("actual-session"))
                self.assertEqual(client["pid"], 10)
                self.assertEqual(client["tty"], "/dev/ttys012")
                self.assertIsNone(hermes_tui.find_tui(hermes_tui.session_token("other-session")))
            with patch("psutil.process_iter", return_value=[first, Client(11, path)]):
                self.assertIsNone(hermes_tui.find_tui(hermes_tui.session_token("actual-session")))

    def test_invalid_or_non_hermes_session_file_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "hermes-tui-active-session-test.json"
            path.write_text("invalid json")
            with patch("psutil.process_iter", return_value=[Client(10, path)]):
                self.assertIsNone(hermes_tui.find_tui(hermes_tui.session_token("actual-session")))
            other = Path(td) / "other.json"
            other.write_text(json.dumps({"session_id": "actual-session"}))
            with patch("psutil.process_iter", return_value=[Client(10, other)]):
                self.assertIsNone(hermes_tui.find_tui(hermes_tui.session_token("actual-session")))

    def test_hook_uses_matched_client_and_never_uses_an_unmatched_client(self):
        payload = {
            "hook_event_name": "pre_llm_call",
            "session_id": "session",
            "cwd": "/gateway",
            "extra": {"platform": "cli"},
        }
        with patch.object(hermes_hook, "find_tui", return_value={"pid": 42, "cwd": "/project"}):
            result = hermes_hook.normalize(payload)
            self.assertEqual((result["parentPid"], result["cwd"]), (42, "/project"))
        with patch.object(hermes_hook, "find_tui", return_value=None):
            result = hermes_hook.normalize(payload)
            self.assertNotEqual(result["parentPid"], 42)
            self.assertEqual(result["cwd"], "/gateway")

    def test_tui_events_require_local_client_except_for_finalization(self):
        payload = {
            "hook_event_name": "pre_llm_call",
            "session_id": "session",
            "cwd": "/gateway",
            "extra": {"platform": "tui"},
        }
        with patch.object(hermes_hook, "find_tui", return_value={"pid": 42, "cwd": "/project"}):
            self.assertEqual(hermes_hook.normalize(payload)["parentPid"], 42)
        with patch.object(hermes_hook, "find_tui", return_value=None):
            self.assertIsNone(hermes_hook.normalize(payload))
            payload["hook_event_name"] = "on_session_finalize"
            self.assertEqual(hermes_hook.normalize(payload)["event"]["action"], "end")

    def test_changing_owner_invalidates_old_generation(self):
        registry = Registry(lambda _: True)
        hooks = DirectHooks(registry)
        body = {
            "profile": "hermes",
            "parentPid": 10,
            "cwd": "/gateway",
            "event": {"session": "session", "action": "busy"},
        }
        with patch("ocdeck.direct_hooks._identity", side_effect=lambda pid: {"pid": pid, "created": 1.0}):
            hooks.event(body)
            old = registry.view()[0]
            hooks.event({**body, "parentPid": 42, "cwd": "/project"})
        new = registry.view()[0]
        self.assertNotEqual(old["generation"], new["generation"])
        self.assertIsNone(registry.resolve(0, old["generation"], old["id"]))
        self.assertEqual(new["label"], "Hermes:project")


if __name__ == "__main__":
    unittest.main()
