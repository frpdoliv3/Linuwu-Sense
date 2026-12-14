"""Run with python3 -B -m unittest discover -s tests, without hardware or root."""

from contextlib import redirect_stderr
import errno
import io
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

import linuwu_state as state


class StateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        paths = patch.multiple(state, DEVICE=root / "sys", STATE=root / "state",
                               RUNTIME=root / "run", LEGACY=root / "etc")
        paths.start()
        self.addCleanup(paths.stop)
        self.sense = state.DEVICE / "nitro_sense"
        self.keyboard = state.DEVICE / "four_zoned_kb"
        for directory in (self.sense, self.keyboard, state.STATE, state.RUNTIME, state.LEGACY):
            directory.mkdir(parents=True)
        self.profiles = self.sense / state.POWER
        self.profiles.write_text("0,0,6,40,70,4\n")
        self.saved = state.STATE / "power.json"

    def test_reset_applies_defaults_before_saving(self):
        self.assertEqual(state.run(state.restore), 0)
        self.assertEqual(self.profiles.read_text(), "0,0,6,0,0,1")
        self.assertEqual(state.run(state.save), 0)
        self.assertEqual(json.loads(self.saved.read_text())["values"], [0, 0, 6, 0, 0, 1])

    def test_failed_reset_does_not_enable_saving(self):
        with patch.object(Path, "open", side_effect=OSError(errno.EIO, "write")) as opener, \
                redirect_stderr(io.StringIO()):
            self.assertEqual(state.run(state.restore), 1)
            opener.assert_called_once()
        self.assertFalse((state.RUNTIME / self.sense.name).exists())
        self.assertEqual(state.run(state.save), 0)
        self.assertFalse(self.saved.exists())

    def test_rejected_saved_profile_never_falls_back_to_defaults(self):
        state.atomic_save(self.saved, state.POWER, [20, 20, 6, 70, 80, 5])
        before = self.saved.read_bytes()
        with patch.object(state, "write_control", side_effect=OSError(errno.EINVAL, "profile")) as write, \
                redirect_stderr(io.StringIO()):
            self.assertEqual(state.run(state.restore), 1)
            write.assert_called_once()
        self.assertEqual(state.run(state.save), 0)
        self.assertEqual(self.saved.read_bytes(), before)

    def test_round_trip(self):
        self.assertEqual(state.run(state.restore), 0)
        self.profiles.write_text("0,0,6,40,70,4\n")
        self.assertEqual(state.run(state.save), 0)
        self.assertEqual(self.saved.stat().st_mode & 0o777, 0o600)
        self.profiles.write_text("0,0,1,0,0,1")
        self.assertEqual(state.run(state.restore), 0)
        self.assertEqual(self.profiles.read_text(), "0,0,6,40,70,4")

    def test_keyboard_round_trip(self):
        for mode, value in [(state.EFFECT, "3,9,100,2,0,0,0"),
                            (state.ZONES, "abcdef,004400,000000,ffffff,75")]:
            with self.subTest(mode=mode):
                (self.keyboard / "active_mode").write_text(mode)
                control = self.keyboard / mode
                control.write_text(value)
                self.assertEqual(state.run(state.restore), 0)
                self.assertEqual(state.run(state.save), 0)
                control.write_text("")
                self.assertEqual(state.run(state.restore), 0)
                self.assertEqual(control.read_text(), value)
                (state.STATE / "keyboard.json").unlink()

    def test_legacy(self):
        legacy = state.LEGACY / "predator_state"
        legacy.write_bytes(struct.pack("<6i", 1, 2, 1, 3, 4, 5))
        kb = state.LEGACY / "four_zone_kb_state"
        kb.write_bytes(struct.pack("<8B4Qi", 1, *([0] * 7), 1, 2, 3, 4, 99))
        (self.keyboard / "active_mode").write_text(state.EFFECT)
        (self.keyboard / state.ZONES).touch()
        self.assertEqual(state.run(state.restore), 0)
        self.assertEqual(self.profiles.read_text(), "1,2,1,3,4,5")
        self.assertEqual((self.keyboard / state.ZONES).read_text(),
                         "000001,000002,000003,000004,99")
        kb.write_bytes(struct.pack("<8B4Qi", 0, 3, 2, 90, 1, 0, 0, 0, 0, 0, 0, 0, 0))
        (self.keyboard / state.EFFECT).touch()
        self.assertEqual(state.run(state.restore), 0)
        self.assertEqual((self.keyboard / state.EFFECT).read_text(), "3,2,90,1,0,0,0")
        self.assertEqual(state.run(state.save), 0)
        legacy.write_bytes(b"bad")
        self.assertEqual(state.run(state.restore), 0)  # JSON takes precedence

    def test_legacy_effect_and_json_use_the_validated_restore_control(self):
        effect = [0, 7, 50, 1, 130, 0, 255]
        legacy = state.LEGACY / "four_zone_kb_state"
        legacy.write_bytes(struct.pack("<8B4Qi", 0, *effect, 0, 0, 0, 0, 0))
        (self.keyboard / "active_mode").write_text(state.EFFECT)
        interactive = self.keyboard / state.EFFECT
        interactive.write_text("unchanged")
        restored = self.keyboard / "restore_four_zone_mode"
        restored.touch()
        self.assertEqual(state.run(state.restore), 0)
        self.assertEqual(restored.read_text(), "0,7,50,1,130,0,255")
        self.assertEqual(interactive.read_text(), "unchanged")
        # Simulate the firmware returning the original effect on service stop.
        interactive.write_text(restored.read_text())
        self.assertEqual(state.run(state.save), 0)
        self.assertEqual(json.loads((state.STATE / "keyboard.json").read_text())["values"], effect)
        legacy.unlink()
        restored.write_text("")
        self.assertEqual(state.run(state.restore), 0)
        self.assertEqual(restored.read_text(), "0,7,50,1,130,0,255")

    def test_invalid_legacy_and_json_never_reach_device(self):
        before = self.profiles.read_bytes()
        for data in (b"", bytes(23), bytes(25), struct.pack("<6i", 0, 0, 1, -1, 0, 1)):
            (state.LEGACY / "predator_state").write_bytes(data)
            with redirect_stderr(io.StringIO()):
                self.assertEqual(state.run(state.restore), 1)
            self.assertEqual(self.profiles.read_bytes(), before)
        for data in ("{", "x" * 4097, "[]",
                     json.dumps(dict(version=2, control=state.POWER, values=[0, 0, 1, 0, 0, 1])),
                     json.dumps(dict(version=1, control="../target", values=[]))):
            self.saved.write_text(data)
            with self.assertRaises(ValueError):
                state.restore(self.sense, self.saved, True)
            self.assertEqual(self.profiles.read_bytes(), before)

    def test_invalid_values(self):
        for mode, values in [
            (state.POWER, [0, 0, 5, 0, 0, 1]), (state.POWER, [0, 0, 6, 0, 0, 2]),
            (state.POWER, [101, 0, 1, 0, 0, 1]), (state.POWER, [False, 0, 1, 0, 0, 1]),
            (state.ZONES, [0, 0, 0, 0x1000000, 50]), (state.ZONES, [0, 0, 0, 0, -1]),
            (state.EFFECT, [3, 0, 30, 0, 0, 0, 0]), (state.EFFECT, [8, 1, 5, 1, 2, 3, 4]),
            (state.EFFECT, [1, 2, 3]), (state.EFFECT, [1, 2, 3, 0, 0, 0, 256]),
        ]:
            with self.subTest(values=values), self.assertRaises(ValueError):
                state.encode(mode, values)

    def test_failed_save_preserves_previous_file(self):
        self.saved.write_text("previous")
        for operation in ("fsync", "replace"):
            with patch.object(os, operation, side_effect=OSError("disk error")):
                with self.assertRaises(OSError):
                    state.save(self.sense, self.saved, True)
            self.assertEqual(list(state.STATE.iterdir()), [self.saved])
            self.assertEqual(self.saved.read_text(), "previous")
        self.profiles.write_text("0,0,1,0")
        with self.assertRaises(ValueError):
            state.save(self.sense, self.saved, True)
        self.assertEqual(self.saved.read_text(), "previous")

    def test_bad_keyboard_does_not_prevent_power_save(self):
        (self.keyboard / "active_mode").write_text("../power_profiles")
        self.assertEqual(state.run(state.restore), 0)
        with redirect_stderr(io.StringIO()):
            self.assertEqual(state.run(state.save), 1)
        self.assertTrue(self.saved.exists())
        self.assertFalse((state.STATE / "keyboard.json").exists())

    def test_short_write_is_reported(self):
        state.save(self.sense, self.saved, True)
        with patch.object(Path, "open") as opener:
            stream = opener.return_value.__enter__.return_value
            stream.write.return_value = 1
            with self.assertRaises(OSError):
                state.restore(self.sense, self.saved, True)
            stream.write.assert_called_once()

    def test_late_device_does_not_replace_profiles(self):
        state.atomic_save(self.saved, state.POWER, [20, 20, 6, 70, 80, 5])
        before = self.saved.read_bytes()
        self.profiles.unlink()
        self.assertEqual(state.run(state.restore), 0)
        self.profiles.write_text("0,0,6,0,0,1")
        self.assertEqual(state.run(state.save), 0)
        self.assertEqual(self.saved.read_bytes(), before)
        self.assertEqual(state.run(state.restore), 0)
        self.assertEqual(self.profiles.read_text(), "20,20,6,70,80,5")

    def test_rebound_device_requires_a_new_restore(self):
        state.atomic_save(self.saved, state.POWER, [20, 30, 6, 70, 80, 5])
        before = self.saved.read_bytes()
        self.assertEqual(state.run(state.restore), 0)
        self.sense.rename(state.DEVICE / "detached")
        self.assertEqual(state.run(state.save), 0)
        self.assertEqual(self.saved.read_bytes(), before)

        self.sense.mkdir()
        self.profiles.write_text("0,0,6,0,0,1")
        with redirect_stderr(io.StringIO()) as log:
            self.assertEqual(state.run(state.save), 0)
        self.assertIn(self.sense.name, log.getvalue())
        self.assertEqual(self.saved.read_bytes(), before)

        self.assertEqual(state.run(state.restore), 0)
        self.assertEqual(self.profiles.read_text(), "20,30,6,70,80,5")
        self.profiles.write_text("30,30,6,70,80,4")
        self.assertEqual(state.run(state.save), 0)
        self.assertEqual(json.loads(self.saved.read_text())["values"], [30, 30, 6, 70, 80, 4])

    def test_replaced_keyboard_does_not_disable_power_save(self):
        path = state.STATE / "keyboard.json"
        state.atomic_save(path, state.EFFECT, [1, 2, 70, 0, 0, 1, 2])
        before = path.read_bytes()
        (self.keyboard / "active_mode").write_text(state.EFFECT)
        (self.keyboard / state.EFFECT).touch()
        self.assertEqual(state.run(state.restore), 0)
        self.keyboard.rename(state.DEVICE / "detached")
        self.keyboard.mkdir()
        (self.keyboard / "active_mode").write_text(state.EFFECT)
        (self.keyboard / state.EFFECT).write_text("0,0,0,0,0,0,0")
        with redirect_stderr(io.StringIO()) as log:
            self.assertEqual(state.run(state.save), 0)
        self.assertIn(self.keyboard.name, log.getvalue())
        self.assertEqual(path.read_bytes(), before)
        self.assertTrue(self.saved.exists())

    def test_control_replaced_during_read_is_not_saved(self):
        state.atomic_save(self.saved, state.POWER, [20, 30, 6, 70, 80, 5])
        self.assertEqual(state.run(state.restore), 0)
        before = self.saved.read_bytes()
        read_control = state.read_control

        def rebind(directory, attribute):
            self.profiles.rename(self.sense / "detached")
            self.profiles.write_text("0,0,6,0,0,1")
            return read_control(directory, attribute)

        with patch.object(state, "read_control", rebind), redirect_stderr(io.StringIO()):
            self.assertEqual(state.run(state.save), 1)
        self.assertEqual(self.saved.read_bytes(), before)

    def test_device_replaced_during_restore_never_becomes_ready(self):
        state.atomic_save(self.saved, state.POWER, [20, 30, 6, 70, 80, 5])
        before = self.saved.read_bytes()
        restore = state.restore

        def rebind(directory, path, power):
            restore(directory, path, power)
            self.sense.rename(state.DEVICE / "detached")
            self.sense.mkdir()
            self.profiles.write_text("0,0,6,0,0,1")

        with patch.object(state, "restore", rebind), redirect_stderr(io.StringIO()):
            self.assertEqual(state.run(state.restore), 1)
        self.assertFalse((state.RUNTIME / self.sense.name).exists())
        self.assertEqual(state.run(state.save), 0)
        self.assertEqual(self.saved.read_bytes(), before)

    def test_failed_restore_does_not_disable_other_controls(self):
        (self.keyboard / "active_mode").write_text(state.EFFECT)
        (self.keyboard / state.EFFECT).write_text("1,2,70,0,0,1,2")
        self.assertEqual(state.run(state.restore), 0)
        state.atomic_save(self.saved, state.POWER, [20, 20, 6, 70, 80, 5])
        before = self.saved.read_bytes()
        with patch.object(Path, "open", side_effect=OSError(errno.EIO, "write")), \
                redirect_stderr(io.StringIO()):
            self.assertEqual(state.run(state.restore), 1)
        self.assertEqual(state.run(state.save), 0)
        self.assertEqual(self.saved.read_bytes(), before)
        self.assertTrue((state.STATE / "keyboard.json").exists())

    def test_unknown_version_survives_stop(self):
        self.saved.write_text('{"version":2}')
        with redirect_stderr(io.StringIO()):
            self.assertEqual(state.run(state.restore), 1)
        self.assertEqual(state.run(state.save), 0)
        self.assertEqual(self.saved.read_text(), '{"version":2}')

    def test_empty_hid_cache_is_skipped(self):
        (self.keyboard / "active_mode").write_text(state.EFFECT)
        self.assertEqual(state.run(state.restore), 0)
        self.profiles.unlink()
        with patch.object(state, "read_control", side_effect=OSError(errno.ENODATA, "empty")):
            self.assertEqual(state.run(state.save), 0)
        self.assertFalse((state.STATE / "keyboard.json").exists())
        with patch.object(state, "read_control", side_effect=OSError(errno.EIO, "read")), \
                redirect_stderr(io.StringIO()):
            self.assertEqual(state.run(state.save), 1)

    def test_reject_links_and_insecure_modes(self):
        self.saved.symlink_to(self.profiles)
        with self.assertRaises(OSError):
            state.read_file(self.saved)
        self.saved.unlink()
        self.saved.touch()
        self.saved.chmod(0o666)
        with self.assertRaises(ValueError):
            state.read_file(self.saved)


if __name__ == "__main__":
    unittest.main()
