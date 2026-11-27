import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from unittest.mock import patch
from PIL import Image, ImageChops
from ocdeck.art import background_logo, frame, harness_logo, render_text
from ocdeck.appearance import Appearance, PRESETS, appearance, animation_phase, harness_id


class CustomizationTests(unittest.TestCase):
    def test_assets_exist_match_sources_and_never_substitute_a_wrong_brand(self):
        root = Path(__file__).resolve().parents[1] / "ocdeck/assets/logos"
        sources = json.loads((root / "sources.json").read_text())
        for name, source in sources.items():
            self.assertEqual(hashlib.sha256((root / (name + ".png")).read_bytes()).hexdigest(), source["png_sha256"])
            self.assertIsNotNone(harness_logo(name, 56))
        self.assertIsNone(harness_logo("../claude", 56))
        self.assertIsNone(harness_logo("other-harness", 56))
        self.assertEqual(harness_logo("copilot-cli", 56).tobytes(), harness_logo("copilot", 56).tobytes())
        self.assertEqual(harness_id("copilot-cli:project"), "copilot-cli")

    def test_alias_replaces_project_but_never_status(self):
        a = Appearance(alias="Reviewer", show_slot=False)
        self.assertEqual(
            frame("input", "Original", 0, 24, 80, a).tobytes(),
            frame("input", "Reviewer", 0, 24, 80, replace(a, alias="")).tobytes(),
        )
        self.assertNotEqual(
            frame("input", "Original", 0, 24, 80, a).tobytes(), frame("idle", "Original", 0, 24, 80, a).tobytes()
        )

    def test_background_logos_are_subtle_and_leave_other_states_alone(self):
        plain = Appearance(primary="project", secondary="status", text_size="xlarge", show_slot=False)
        decorated = replace(plain, logo_background=True)
        for size in (72, 80, 96):
            for harness in ("copilot-vscode", "hermes", "langdock"):
                with self.subTest(size=size, harness=harness):
                    for state in ("running", "idle", "input", "unknown"):
                        before = frame(state, "Project", 0, 24, size, plain, harness)
                        after = frame(state, "Project", 0, 24, size, decorated, harness)
                        delta = ImageChops.difference(before, after)
                        self.assertIsNotNone(delta.getbbox())
                        change = max(high for _, high in delta.getextrema())
                        self.assertGreaterEqual(change, 45)
                        self.assertLessEqual(change, 120)
                    for state in ("ready", "off"):
                        self.assertEqual(
                            frame(state, "Project", 0, 24, size, plain, harness).tobytes(),
                            frame(state, "Project", 0, 24, size, decorated, harness).tobytes(),
                        )
            self.assertEqual(
                frame("idle", "Project", 0, 24, size, plain, "other-harness").tobytes(),
                frame("idle", "Project", 0, 24, size, decorated, "other-harness").tobytes(),
            )

        with self.assertRaises(ValueError):
            appearance({"appearance": {"logo_background": "true"}})

    def test_background_logo_does_not_mutate_foreground_or_read_files_in_frame(self):
        original = harness_logo("copilot", 120).tobytes()
        background_logo.cache_clear()
        frame.cache_clear()
        with patch("PIL.Image.open", side_effect=AssertionError("rendering must not read assets")):
            frame("idle", "Project", 0, 24, 80, Appearance(logo_background=True), "copilot")
        self.assertEqual(original, harness_logo("copilot", 120).tobytes())

    def test_text_effects_are_clipped_and_change_pixels(self):
        for effect in ("scroll", "ticker", "shimmer"):
            a = Appearance(
                layout="harness",
                intensity=0,
                primary="alias",
                alias="Long project alias for scrolling",
                text_effect=effect,
            )
            x = frame("running", "Project", 0, 0, 160, a, "claude")
            y = frame("running", "Project", 0, 40, 160, a, "claude")
            self.assertEqual(x.crop((0, 0, 160, 85)).tobytes(), y.crop((0, 0, 160, 85)).tobytes())
            self.assertNotEqual(x.crop((0, 87, 160, 115)).tobytes(), y.crop((0, 87, 160, 115)).tobytes())
            self.assertEqual(animation_phase(0, a, False), animation_phase(10, a, False))

    def test_ticker_loops_project_left_and_keeps_status_still(self):
        a = Appearance(
            layout="harness", intensity=0, primary="project", secondary="status", show_slot=False, text_effect="ticker"
        )
        for size in (72, 80, 96):
            with self.subTest(size=size):
                start = frame("idle", "Project", 0, 0, size, a, "copilot-vscode")
                moving = frame("idle", "Project", 0, 24, size, a, "copilot-vscode")
                wrapped = frame("idle", "Project", 0, 96, size, a, "copilot-vscode")
                self.assertNotEqual(start.tobytes(), moving.tobytes())
                self.assertEqual(start.tobytes(), wrapped.tobytes())
                status_top = size * 116 // 160
                self.assertEqual(
                    start.crop((0, status_top, size, size)).tobytes(),
                    moving.crop((0, status_top, size, size)).tobytes(),
                )

        x = frame("idle", "Project", 0, 0, 160, a, "copilot-vscode").crop((10, 87, 150, 115))
        y = frame("idle", "Project", 0, 8, 160, a, "copilot-vscode").crop((10, 87, 150, 115))
        self.assertNotEqual(x.tobytes(), y.tobytes())

    def test_xlarge_makes_primary_text_larger_without_changing_secondary(self):
        sizes = []
        for text_size in ("large", "xlarge"):
            style = Appearance(text_size=text_size)
            image = Image.new("RGB", (160, 160))
            render_text(image, "Agjp", 101, 17, "white", style, 0)
            bounds = image.getbbox()
            self.assertIsNotNone(bounds)
            sizes.append(bounds[3] - bounds[1])
        self.assertGreater(sizes[1], sizes[0])

        large = Appearance(primary="project", secondary="status", text_size="large")
        xlarge = replace(large, text_size="xlarge")
        a = frame("idle", "Project", 0, 24, 160, large)
        b = frame("idle", "Project", 0, 24, 160, xlarge)
        self.assertEqual(a.crop((0, 124, 160, 155)).tobytes(), b.crop((0, 124, 160, 155)).tobytes())

    def test_new_choices_and_presets_render(self):
        for field, values in {
            "text_size": ["small", "normal", "large", "xlarge"],
            "text_align": ["left", "center", "right"],
            "badge": ["dot", "ring", "pill"],
            "border": ["solid", "double", "corners", "none"],
            "background": ["solid", "gradient", "grid"],
            "logo_size": ["small", "normal", "large"],
        }.items():
            for value in values:
                a = appearance({"appearance": {"layout": "harness", field: value}})
                for state in ("running", "idle", "input", "unknown", "ready", "off"):
                    im = frame(state, "Project", 0, 24, 80, a, "gemini")
                    if state == "off":
                        self.assertIsNone(im.getbbox())
                    else:
                        self.assertIsNotNone(im.getbbox())
            with self.assertRaises(ValueError):
                appearance({"appearance": {field: "bogus"}})
        for options in PRESETS.values():
            appearance({"appearance": options})
        with self.assertRaises(ValueError):
            appearance({"appearance": {"alias": "x" * 101}})
        with self.assertRaises(ValueError):
            appearance({"appearance": {"theme": []}})

    def test_cli_presets_override_precedence_and_preserve_labels(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            env = dict(os.environ, OCDECK_HOME=td)

            def cli(*args):
                return subprocess.run([sys.executable, "-m", "ocdeck", *args], env=env, capture_output=True, text=True)

            p = root / "config.json"
            p.write_text(
                json.dumps(
                    {
                        "serial": "KEEP",
                        "appearance": {"alias": "Main"},
                        "buttons": {"2": {"alias": "Review", "custom_text": "Keep"}},
                    }
                )
            )
            self.assertEqual(cli("appearance", "--slot", "2", "--preset", "neon", "--theme", "mono").returncode, 0)
            data = json.loads(p.read_text())
            self.assertEqual(data["serial"], "KEEP")
            self.assertEqual(data["appearance"]["alias"], "Main")
            self.assertEqual(data["buttons"]["2"]["alias"], "Review")
            self.assertEqual(data["buttons"]["2"]["custom_text"], "Keep")
            self.assertEqual(data["buttons"]["2"]["theme"], "mono")
            self.assertEqual(cli("appearance", "--text-effect", "ticker").returncode, 0)
            self.assertEqual(json.loads(p.read_text())["appearance"]["text_effect"], "ticker")
            self.assertEqual(cli("appearance", "--logo-background").returncode, 0)
            self.assertTrue(json.loads(p.read_text())["appearance"]["logo_background"])
            self.assertEqual(cli("appearance", "--no-logo-background").returncode, 0)
            self.assertFalse(json.loads(p.read_text())["appearance"]["logo_background"])
            before = p.read_bytes()
            self.assertEqual(cli("appearance", "--alias", "x" * 101).returncode, 1)
            self.assertEqual(p.read_bytes(), before)
            output = root / "preview.gif"
            result = cli("preview", "--preset", "focus", "--alias", "Demo", "--output", str(output))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(p.read_bytes(), before)
            with Image.open(output) as im:
                self.assertGreater(im.width, 0)
