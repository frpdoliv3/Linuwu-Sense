"""Exercise the CLI in a temporary home with disposable sysfs controls."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


EFFECT = "3,1,100,2,0,0,0"
ZONES = "112233,445566,778899,aabbcc,80"


class ProfileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.sense = self.root / "predator_sense"
        self.keyboard = self.root / "four_zoned_kb"
        self.sense.mkdir()
        self.keyboard.mkdir()
        spec = importlib.util.spec_from_file_location("cli", "Linuwu-Sense.py")
        self.cli = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, HOME=str(self.root)):
            spec.loader.exec_module(self.cli)
        self.cli.PREDATOR_SENSE_PATH = self.sense
        self.cli.NITRO_SENSE_PATH = self.root / "nitro_sense"
        self.cli.FOUR_ZONED_KB_PATH = self.keyboard
        self.controller = self.cli.LinuwuSenseController()
        self.profile = self.cli.CONFIG_DIR / "test.json"
        output = contextlib.redirect_stdout(io.StringIO())
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)

    def test_round_trip_only_active_mode(self):
        (self.keyboard / "four_zone_mode").write_text(EFFECT)
        (self.keyboard / "per_zone_mode").write_text(ZONES)
        for mode, value in (("four_zone_mode", EFFECT), ("per_zone_mode", ZONES)):
            (self.keyboard / "active_mode").write_text(mode)
            self.assertTrue(self.controller.save_profile("test"))
            self.assertEqual(json.loads(self.profile.read_text()), {mode: value})
            with patch.object(self.controller, "_write_four_zone_sysfs", return_value=True) as write:
                self.assertTrue(self.controller.load_profile("test"))
                write.assert_called_once_with(mode, value)

    def test_missing_or_changing_keyboard_read_preserves_profile(self):
        self.profile.write_text("original")
        for reads in ([None], ["four_zone_mode", None],
                      ["four_zone_mode", EFFECT, "per_zone_mode"]):
            with patch.object(self.controller, "_read_four_zone_sysfs", side_effect=reads):
                self.assertFalse(self.controller.save_profile("test"))
                self.assertEqual(self.profile.read_text(), "original")

    def test_legacy_modes_need_an_unambiguous_selection(self):
        profile = {"four_zone_mode": EFFECT, "per_zone_mode": ZONES, "fan_speed": "50,60"}
        self.profile.write_text(json.dumps(profile))
        self.assertFalse(self.controller.load_profile("test"))
        self.assertFalse((self.sense / "fan_speed").exists())
        self.assertEqual(list(self.keyboard.iterdir()), [])
        profile["active_mode"] = "four_zone_mode"
        self.profile.write_text(json.dumps(profile))
        self.assertTrue(self.controller.load_profile("test"))
        self.assertEqual((self.keyboard / "four_zone_mode").read_text(), EFFECT)
        self.assertFalse((self.keyboard / "per_zone_mode").exists())
