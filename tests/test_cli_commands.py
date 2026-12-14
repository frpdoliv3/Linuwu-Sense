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
