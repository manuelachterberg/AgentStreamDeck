"""macOS contracts: LaunchAgent registration, System Events focus and Terminal.app launches."""

import json
import os
from pathlib import Path
import plistlib
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from ocdeck import bootstrap, focus, harness, launcher, uninstall


class Result(SimpleNamespace):
    def __init__(self, returncode=0, stdout="", stderr=""):
        super().__init__(returncode=returncode, stdout=stdout, stderr=stderr)


class LaunchAgentTests(unittest.TestCase):
    def _install(self, td, runner, start=True):
        with (
            patch.object(Path, "home", classmethod(lambda cls: Path(td))),
            patch.object(bootstrap, "os", SimpleNamespace(name="posix", getuid=lambda: 501)),
            patch.object(bootstrap.sys, "platform", "darwin"),
        ):
            return bootstrap._macos(Path(td) / "data", start=start, runner=runner)

    def test_plist_and_bootstrap_registration(self):
        with tempfile.TemporaryDirectory() as td:
            commands = []
            result = self._install(td, lambda command, **_: commands.append(command) or Result())
            plist = Path(result["plist"])
            self.assertEqual(plist, Path(td) / "Library" / "LaunchAgents" / "com.agentstreamdeck.broker.plist")
            value = plistlib.loads(plist.read_bytes())
            self.assertEqual(value["Label"], "com.agentstreamdeck.broker")
            self.assertEqual(value["ProgramArguments"][1:], ["-m", "ocdeck", "broker"])
            self.assertEqual(value["ProgramArguments"][0], sys.executable)
            self.assertTrue(value["RunAtLoad"])
            self.assertTrue(value["KeepAlive"])
            self.assertEqual(value["EnvironmentVariables"]["OCDECK_HOME"], str(Path(td) / "data"))
            self.assertEqual(
                commands,
                [
                    ["launchctl", "bootout", "gui/501/com.agentstreamdeck.broker"],
                    ["launchctl", "bootstrap", "gui/501", str(plist)],
                ],
            )

    def test_no_start_registers_without_bootstrap(self):
        with tempfile.TemporaryDirectory() as td:
            commands = []
            self._install(td, lambda command, **_: commands.append(command) or Result(), start=False)
            self.assertEqual([command[1] for command in commands], ["bootout"])

    def test_failed_bootstrap_raises(self):
        with tempfile.TemporaryDirectory() as td:
            runner = lambda command, **_: Result(1, stderr="denied") if "bootstrap" in command else Result()
            with self.assertRaisesRegex(RuntimeError, "denied"):
                self._install(td, runner)


class RemoveStartupTests(unittest.TestCase):
    def test_macos_bootout_removes_only_owned_plist(self):
        with tempfile.TemporaryDirectory() as td:
            plist = Path(td) / "com.agentstreamdeck.broker.plist"
            plist.write_text("owned")
            commands = []
            with (
                patch.object(bootstrap, "macos_plist_path", return_value=plist),
                patch.object(uninstall, "os", SimpleNamespace(name="posix", getuid=lambda: 501)),
                patch.object(uninstall.sys, "platform", "darwin"),
                patch.object(uninstall.subprocess, "run", side_effect=lambda command, **_: commands.append(command)),
            ):
                uninstall._remove_startup(Path(td))
            self.assertEqual(commands, [["launchctl", "bootout", "gui/501/com.agentstreamdeck.broker"]])
            self.assertFalse(plist.exists())

    def test_macos_missing_plist_runs_no_launchctl(self):
        with tempfile.TemporaryDirectory() as td:
            with (
                patch.object(bootstrap, "macos_plist_path", return_value=Path(td) / "absent.plist"),
                patch.object(uninstall, "os", SimpleNamespace(name="posix", getuid=lambda: 501)),
                patch.object(uninstall.sys, "platform", "darwin"),
                patch.object(uninstall.subprocess, "run") as run,
            ):
                uninstall._remove_startup(Path(td))
            run.assert_not_called()


class FocusTests(unittest.TestCase):
    def _record(self):
        return {"process": {"pid": 100}, "windowPid": 0}

    def _activate(self, record, replies, chain=(100, 4242)):
        calls = []

        def reply(script, args=(), runner=None):
            calls.append(args)
            value = replies[min(len(calls) - 1, len(replies) - 1)]
            return Result(*value)

        with (
            patch.object(focus, "_pid_chain", return_value=list(chain)),
            patch.object(focus, "_osascript", side_effect=reply),
        ):
            result = focus._activate_macos(record)
        return result, calls

    def test_confirmed_foreground_reports_success(self):
        result, _ = self._activate(self._record(), [(0, "4242, 900"), (0, "4242,1")])
        self.assertTrue(result["ok"])
        self.assertEqual(result["windowPid"], 4242)
        self.assertTrue(result["keyboardFocus"])

    def test_access_denied_listing_gives_actionable_hint(self):
        result, _ = self._activate(self._record(), [(1, "", "osascript is not allowed assistive access. (-25211)")])
        self.assertFalse(result["ok"])
        self.assertTrue(result["permission"])
        self.assertIn("Privacy & Security", result["reason"])
        self.assertIn("Accessibility", result["reason"])

    def test_access_denied_raise_gives_actionable_hint(self):
        result, _ = self._activate(self._record(), [(0, "4242, 900"), (1, "", "Not authorized (-1743)")])
        self.assertFalse(result["ok"])
        self.assertTrue(result["permission"])
        self.assertIn("Automation", result["reason"])

    def test_multiple_terminal_windows_are_ambiguous(self):
        result, _ = self._activate(self._record(), [(0, "4242, 900"), (0, "ambiguous,3")])
        self.assertFalse(result["ok"])
        self.assertEqual(result["matches"], 3)
        self.assertIn("one harness per terminal window", result["reason"])

    def test_vscode_project_targets_named_window(self):
        record = {**self._record(), "harness": "copilot-vscode", "label": "Copilot VS Code:KI-Betriebsmodell"}
        result, calls = self._activate(record, [(0, "4242, 900"), (0, "project-ok,4242")])
        self.assertTrue(result["ok"])
        self.assertEqual(calls[-1], (4242, "KI-Betriebsmodell"))
        self.assertIn('ends with (" \u2014 " & projectName)', focus._MACOS_RAISE)

    def test_vscode_project_ambiguity_or_unconfirmed_window_fails(self):
        record = {**self._record(), "harness": "copilot-vscode", "label": "Copilot VS Code:project"}
        for reply, count in (("project-ambiguous,0", 0), ("project-ambiguous,2", 2)):
            with self.subTest(reply=reply):
                result, _ = self._activate(record, [(0, "4242"), (0, reply)])
                self.assertFalse(result["ok"])
                self.assertEqual(result["matches"], count)
        result, _ = self._activate(record, [(0, "4242"), (0, "project-unconfirmed,4242")])
        self.assertFalse(result["ok"])

    def test_vscode_agents_window_fallback_requires_unique_confirmed_window(self):
        record = {**self._record(), "harness": "copilot-vscode", "label": "Copilot VS Code:project"}
        result, calls = self._activate(record, [(0, "4242"), (0, "agents-ok,4242")])
        self.assertTrue(result["ok"])
        self.assertIn("Select the chat", result["detail"])
        self.assertEqual(calls[-1], (4242, "project"))
        self.assertIn('if name of candidate is "Agents"', focus._MACOS_RAISE)
        self.assertIn("if matchCount is 0 then", focus._MACOS_RAISE)
        result, _ = self._activate(record, [(0, "4242"), (0, "agents-ambiguous,2")])
        self.assertFalse(result["ok"])
        self.assertEqual(result["matches"], 2)
        result, _ = self._activate(record, [(0, "4242"), (0, "agents-ok,900")])
        self.assertFalse(result["ok"])

    def test_vscode_without_project_label_does_not_activate(self):
        record = {**self._record(), "harness": "copilot-vscode", "label": "Copilot VS Code"}
        result, calls = self._activate(record, [(0, "4242")])
        self.assertFalse(result["ok"])
        self.assertEqual(len(calls), 1)

    def test_multiple_gui_owners_in_chain_are_ambiguous(self):
        result, _ = self._activate(self._record(), [(0, "4242, 900")], chain=(100, 4242, 900))
        self.assertFalse(result["ok"])
        self.assertEqual(result["matches"], 2)

    def test_unconfirmed_frontmost_is_not_reported_as_success(self):
        result, _ = self._activate(self._record(), [(0, "4242, 900"), (0, "900,1")])
        self.assertFalse(result["ok"])
        self.assertEqual(result["foreground"], 900)

    def test_closed_window_reports_failure(self):
        result, _ = self._activate(self._record(), [(0, "4242, 900"), (0, "missing")])
        self.assertFalse(result["ok"])
        self.assertIn("closed", result["reason"])

    def test_capture_uses_nearest_gui_ancestor(self):
        with (
            patch.object(focus, "_pid_chain", return_value=[100, 4242, 900]),
            patch.object(focus, "_osascript", return_value=Result(0, "4242, 900")),
        ):
            self.assertEqual(focus._capture_macos(100), {"windowPid": 4242})

    def test_capture_without_permission_stays_empty(self):
        with (
            patch.object(focus, "_pid_chain", return_value=[100, 4242]),
            patch.object(focus, "_osascript", return_value=Result(1, "", "assistive access (-25211)")),
        ):
            self.assertEqual(focus._capture_macos(100), {})

    def test_hermes_focus_requires_the_same_live_session_and_process(self):
        record = {"harness": "hermes", "process": {"pid": 100, "created": 123.0}, "windowToken": "token"}
        client = {"pid": 100, "created": 123.0, "tty": "/dev/ttys012", "terminal": "Apple_Terminal"}
        with (
            patch("ocdeck.hermes_tui.find_tui", return_value=client) as find,
            patch.object(focus, "_osascript", return_value=Result(0, "ok")) as script,
        ):
            self.assertTrue(focus._activate_macos(record)["ok"])
            find.assert_called_once_with("token")
            self.assertEqual(script.call_args.args[1], ("/dev/ttys012",))
        with (
            patch("ocdeck.hermes_tui.find_tui", return_value={**client, "created": 124.0}),
            patch.object(focus, "_osascript") as script,
        ):
            self.assertFalse(focus._activate_macos(record)["ok"])
            script.assert_not_called()
        with (
            patch("ocdeck.hermes_tui.find_tui", return_value={**client, "terminal": "iTerm.app"}),
            patch.object(focus, "_osascript") as script,
        ):
            self.assertFalse(focus._activate_macos(record)["ok"])
            script.assert_not_called()


class TerminalLaunchTests(unittest.TestCase):
    def test_terminal_window_quotes_arguments(self):
        with (
            patch.object(launcher.shutil, "which", return_value="/usr/bin/osascript"),
            patch.object(launcher.subprocess, "Popen") as popen,
        ):
            launcher.terminal_window(["/bin/echo", "a b; rm -rf ~"], "/tmp/dir with space")
        command = popen.call_args.args[0]
        self.assertEqual(command[:2], ["osascript", "-e"])
        self.assertIn("quoted form of (item 2 of argv)", command[2])
        self.assertEqual(command[3], "/bin/echo 'a b; rm -rf ~'")
        self.assertEqual(command[4], "/tmp/dir with space")

    def test_launch_opens_dedicated_terminal_window(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "install.json").write_text(json.dumps({"opencode": "real-opencode", "source": td}))
            with (
                patch.object(launcher, "home", return_value=root),
                patch.object(launcher, "os", SimpleNamespace(name="posix", environ=os.environ)),
                patch.object(launcher, "sys", SimpleNamespace(platform="darwin", executable=sys.executable)),
                patch.object(launcher.shutil, "which", side_effect=lambda x: x),
                patch.object(launcher, "terminal_window") as window,
            ):
                launcher.launch(["--model", "local/test"], cwd=td)
            spec = next((root / "launches").glob("*.json"))
            value = json.loads(spec.read_text())
            self.assertEqual(value["args"], ["--model", "local/test"])
            self.assertEqual(
                window.call_args.args[0],
                [sys.executable, "-m", "ocdeck", "worker", str(spec)],
            )
            self.assertEqual(window.call_args.args[1], td)

    def test_failed_terminal_launch_removes_spec(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "install.json").write_text(json.dumps({"opencode": "real-opencode", "source": td}))
            with (
                patch.object(launcher, "home", return_value=root),
                patch.object(launcher, "os", SimpleNamespace(name="posix", environ=os.environ)),
                patch.object(launcher, "sys", SimpleNamespace(platform="darwin", executable=sys.executable)),
                patch.object(launcher.shutil, "which", side_effect=lambda x: x),
                patch.object(launcher, "terminal_window", side_effect=RuntimeError("no osascript")),
            ):
                with self.assertRaisesRegex(RuntimeError, "osascript"):
                    launcher.launch(["--model", "local/test"], cwd=td)
            self.assertEqual(list((root / "launches").glob("*.json")), [])

    def test_worker_runs_executable_directly_on_macos(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "install.json").write_text(json.dumps({"opencode": "/usr/bin/true", "source": td}))
            spec = root / "launches" / "spec.json"
            spec.parent.mkdir()
            spec.write_text(
                json.dumps(
                    {"id": "worker-macos", "args": [], "cwd": td, "windowToken": "", "executable": "/usr/bin/true"}
                )
            )
            with (
                patch.object(launcher, "home", return_value=root),
                patch.object(launcher, "sys", SimpleNamespace(platform="darwin")),
                patch.dict(os.environ, {}, clear=False),
            ):
                self.assertEqual(launcher.worker(str(spec)), 0)
            self.assertFalse(spec.exists())
            self.assertFalse(spec.with_suffix(".binding.json").exists())

    def test_harness_launch_opens_dedicated_terminal_window(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            resolved = str(Path(td).resolve())
            with (
                patch.object(harness, "home", return_value=root),
                patch.object(harness, "os", SimpleNamespace(name="posix", environ=os.environ, getcwd=lambda: td)),
                patch.object(harness, "sys", SimpleNamespace(platform="darwin", executable=sys.executable)),
                patch.object(harness.shutil, "which", side_effect=lambda x: x),
                patch("ocdeck.launcher.terminal_window") as window,
            ):
                self.assertEqual(harness.launch("claude", ["--resume"], cwd=td), 0)
            spec = next((root / "launches").glob("*.harness.json"))
            value = json.loads(spec.read_text())
            self.assertEqual(value["args"], ["--resume"])
            self.assertEqual(value["cwd"], resolved)
            self.assertEqual(
                window.call_args.args[0],
                [sys.executable, "-m", "ocdeck", "harness-worker", str(spec)],
            )


if __name__ == "__main__":
    unittest.main()
