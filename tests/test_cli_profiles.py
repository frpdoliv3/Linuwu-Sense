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
        self.cli.CONFIG_DIR.mkdir(parents=True)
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

    def test_validate_entire_profile_before_any_write(self):
        malformed = [
            ("battery_limiter", "-1"), ("lcd_override", "false"),
            ("backlight_timeout", False), ("boot_animation_sound", 1),
            ("usb_charging", "11"), ("fan_speed", "1,2,3"),
            ("fan_speed", "0,101"), ("four_zone_mode", "3,7"),
            ("four_zone_mode", "3,7,90,0,1,2,3"), ("four_zone_mode", "1,9,90,1,1,2,256"),
            ("per_zone_mode", "000000,000000,000000,0"),
            ("per_zone_mode", "gggggg,000000,000000,000000,0"),
            ("per_zone_mode", "000000,000000,000000,000000,101"),
            ("unknown", "0"),
        ]
        for key, value in malformed:
            with self.subTest(key=key, value=value):
                self.profile.write_text(json.dumps({"usb_charging": "10", "fan_speed": "50,60",
                                                    key: value}))
                self.assertFalse(self.controller.load_profile("test"))
                self.assertEqual(list(self.sense.iterdir()), [])
                self.assertEqual(list(self.keyboard.iterdir()), [])
        for raw in ("[]", "{}", '{"fan_speed":"1,2","fan_speed":"3,4"}'):
            self.profile.write_text(raw)
            self.assertFalse(self.controller.load_profile("test"))
            self.assertEqual(list(self.sense.iterdir()), [])

    def test_unknown_status_is_never_saved_as_off(self):
        self.controller.four_zone_path = None
        self.profile.write_text("original")
        for key in (*self.cli.SWITCHES, "usb_charging"):
            (self.sense / key).write_text("-1")
        output = io.StringIO()
        with patch.object(self.cli, "LinuwuSenseController", return_value=self.controller), \
                patch("sys.argv", ["linuwu-sense", "--status"]), contextlib.redirect_stdout(output):
            self.cli.main()
        self.assertEqual(output.getvalue().count("Unknown"), 5)
        self.assertFalse(self.controller.save_profile("test"))
        self.assertEqual(self.profile.read_text(), "original")

    def test_real_zeros_round_trip_without_starting_calibration(self):
        self.controller.four_zone_path = None
        settings = {key: "0" for key in (*self.cli.SWITCHES, "usb_charging")}
        settings["fan_speed"] = "0,0"
        for key, value in settings.items():
            (self.sense / key).write_text(value)
        (self.sense / "battery_calibration").write_text("1")
        self.assertTrue(self.controller.save_profile("test"))
        self.assertEqual(json.loads(self.profile.read_text()), settings)
        for key in settings:
            (self.sense / key).write_text("1")
        self.assertTrue(self.controller.load_profile("test"))
        for key, value in settings.items():
            self.assertEqual((self.sense / key).read_text(), value)

    def test_empty_and_failed_reads_keep_existing_profile(self):
        self.controller.four_zone_path = None
        self.profile.write_text("original")
        self.assertFalse(self.controller.save_profile("test"))
        (self.sense / "fan_speed").write_text("12,34")
        (self.sense / "lcd_override").write_text("1")
        for readings in ((None,), ("12,34", None)):
            with patch.object(self.controller, "_read_sysfs", side_effect=readings):
                self.assertFalse(self.controller.save_profile("test"))
                self.assertEqual(self.profile.read_text(), "original")
        for error in (OSError("I/O error"), PermissionError("unreadable")):
            with patch("builtins.open", side_effect=error):
                self.assertFalse(self.controller.save_profile("test"))
            self.assertEqual(self.profile.read_text(), "original")

    def test_atomic_save_on_model_with_only_fan_control(self):
        self.controller.four_zone_path = None
        (self.sense / "fan_speed").write_text("12,34")
        self.profile.write_text("original")
        for target in ("json.dump", "os.fsync", "os.replace"):
            with patch(target, side_effect=OSError("interrupted")):
                self.assertFalse(self.controller.save_profile("test"))
            self.assertEqual(self.profile.read_text(), "original")
            self.assertEqual(list(self.cli.CONFIG_DIR.iterdir()), [self.profile])
        self.assertTrue(self.controller.save_profile("test"))
        self.assertEqual(json.loads(self.profile.read_text()), {"fan_speed": "12,34"})
