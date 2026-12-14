"""Run the CLI as a subprocess against a temporary sysfs and home."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class CommandTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.sense = self.root / "predator_sense"
        self.sense.mkdir()
        self.fans = self.sense / "fan_speed"
        self.fans.write_text("10,20")
        self.script = self.root / "linuwu-sense"
        source = Path("Linuwu-Sense.py").read_text()
        sysfs = "/sys/module/linuwu_sense/drivers/platform:acer-wmi/acer-wmi"
        self.assertEqual(source.count(sysfs), 3)
        self.script.write_text(source.replace(sysfs, str(self.root)))

    def run_cli(self, *args, expected=0):
        result = subprocess.run([sys.executable, self.script, *args],
                                env=dict(os.environ, HOME=str(self.root)),
                                capture_output=True, text=True)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def test_profile_exit_status(self):
        self.run_cli("--load-profile", "missing", expected=1)
        self.run_cli("--save-profile", "gaming")
        self.fans.write_text("70,80")
        self.run_cli("--load-profile", "gaming")
        self.assertEqual(self.fans.read_text(), "10,20")
        self.fans.unlink()
        self.fans.mkdir()
        self.run_cli("--load-profile", "gaming", expected=1)

    def test_partial_application(self):
        limiter = self.sense / "battery_limiter"
        limiter.write_text("0")
        self.run_cli("--save-profile", "work")
        limiter.unlink()
        limiter.mkdir()
        self.fans.write_text("70,80")
        self.run_cli("--load-profile", "work", expected=1)
        self.assertEqual(self.fans.read_text(), "10,20")

    def test_unwritable_profile_location(self):
        (self.root / ".config").touch()
        self.run_cli("--save-profile", "gaming", expected=1)

    def test_bad_zone_arguments_precede_any_device_action(self):
        for value in ("bright", "-1", "101", "1.5"):
            result = self.run_cli("--fan-speed", "40", "50", "--per-zone-mode",
                                  *(["112233"] * 4), value, expected=2)
            self.assertIn("brightness", result.stderr)
            self.assertEqual(self.fans.read_text(), "10,20")
        for option, count in (("--fan-speed", 2), ("--per-zone-mode", 5),
                              ("--four-zone-mode", 7)):
            self.run_cli(option, *(["0"] * (count - 1)), expected=2)

    def test_per_zone_boundaries(self):
        keyboard = self.root / "four_zoned_kb"
        keyboard.mkdir()
        colors = ["112233", "aabbcc", "123ABC", "000000"]
        for value in ("0", "100"):
            self.run_cli("--per-zone-mode", *colors, value)
            self.assertEqual((keyboard / "per_zone_mode").read_text(),
                             ",".join([*colors, value]))

    def test_bad_effect_leaves_controls_untouched(self):
        limiter = self.sense / "battery_limiter"
        limiter.write_text("0")
        controls = ("--fan-speed", "40", "50", "--battery-limiter")
        valid = [1, 1, 50, 0, 0, 0, 0]
        for i, limit in enumerate((7, 9, 100, 2, 255, 255, 255)):
            for value in (-1, limit + 1):
                with self.subTest(field=i, value=value):
                    fields = valid.copy()
                    fields[i] = value
                    effect = ("--four-zone-mode", *map(str, fields))
                    args = controls + effect if value < 0 else effect + controls
                    result = self.run_cli(*args, expected=2)
                    self.assertIn("--four-zone-mode", result.stderr)
                    self.assertEqual(self.fans.read_text(), "10,20")
                    self.assertEqual(limiter.read_text(), "0")
        for mode in ("3", "4"):
            self.run_cli(*controls, "--four-zone-mode", mode, "1", "50", "0",
                         "0", "0", "0", expected=2)
            self.assertEqual(self.fans.read_text(), "10,20")
            self.assertEqual(limiter.read_text(), "0")

    def test_effect_boundaries_and_device_failure(self):
        fields = ("7", "9", "100", "2", "255", "255", "255")
        self.run_cli("--four-zone-mode", *fields, expected=1)
        keyboard = self.root / "four_zoned_kb"
        keyboard.mkdir()
        for values in (fields, ("0",) * 7, ("3", "0", "100", "1", "0", "0", "0")):
            self.run_cli("--four-zone-mode", *values)
            self.assertEqual((keyboard / "four_zone_mode").read_text(), ",".join(values))

    def test_help_shows_each_argument_once(self):
        usage = self.run_cli("--help").stdout.split("\n\n")[0]
        usage = " ".join(usage.split())
        for fields in ("--fan-speed CPU GPU", "--per-zone-mode ZONE1 ZONE2 ZONE3 ZONE4 BRIGHTNESS",
                       "--four-zone-mode MODE SPEED BRIGHTNESS DIRECTION RED GREEN BLUE"):
            self.assertIn(f"[{fields}]", usage)
