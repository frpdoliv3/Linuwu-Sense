"""Inject firmware failures into the driver and save its sysfs output on stop."""
import ctypes
import errno
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import linuwu_state as state


PROFILES = [20, 30, 6, 70, 80, 5]


def build_driver(directory):
    # Compile the actual callbacks with simulated WMI, without loading a module.
    source = Path("src/linuwu_sense.c").read_text()

    def declarations(first, after):
        begin = source.index(first)
        end = source.index(after, begin)
        return source[source.rindex("static ", 0, begin):source.rindex("static ", 0, end)]

    enum = source.index("enum acer_predator_v4_thermal_profile {")
    misc = source.index("enum acer_wmi_gaming_misc_setting {")
    definitions = ("#define ACER_WMID_SET_GAMING_FAN_", "#define ACER_WMID_SET_GAMING_MISC_",
                   "#define ACER_GAMING_MISC_SETTING_")
    commands = [line for line in source.splitlines() if line.strip().startswith(definitions)]
    commands.append(source[misc:source.index("};", misc) + 2])
    (directory / "power_commands.h").write_text("\n".join(commands))
    callbacks = [
        declarations("WMID_gaming_set_misc_setting(", "WMID_gaming_get_misc_setting("),
        source[enum:source.index("};", enum) + 2],
        declarations("acer_profiles[]", "anv15_ec_profile_init("),
        declarations("acer_predator_v4_platform_profile_get(",
                     "acer_predator_v4_platform_profile_probe("),
        declarations("profile_supported(int id);", "acer_kbd_dock_state_to_sw_tablet_mode("),
        declarations("cpu_fan_speed =", "DEVICE_ATTR_ADMIN_RW(power_profiles)"),
    ]
    (directory / "power_callbacks.h").write_text("\n".join(callbacks))
    library = directory / "power.so"
    subprocess.run(["cc", "-shared", "-fPIC", "-Wall", "-I", directory,
                    "tests/power_firmware.c", "-o", library], check=True)
    return ctypes.CDLL(str(library))


class PowerTransitions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.driver = build_driver(Path(tmp.name))

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        paths = patch.multiple(state, DEVICE=root / "sys", STATE=root / "state",
                               RUNTIME=root / "run", LEGACY=root / "etc")
        paths.start()
        self.addCleanup(paths.stop)
        self.control = state.DEVICE / "predator_sense" / state.POWER
        self.control.parent.mkdir(parents=True)
        self.control.touch()
        state.STATE.mkdir()
        state.RUNTIME.mkdir()
        self.path = state.STATE / "power.json"
        self.buf = ctypes.create_string_buffer(4096)

    def start(self, on_ac, profiles=PROFILES):
        state.atomic_save(self.path, state.POWER, profiles)
        self.assertEqual(state.run(state.restore), 0)
        record = self.control.read_bytes()
        self.assertEqual(self.driver.start(on_ac, record), len(record))

    def check_active(self, expected):
        profile = self.driver.active(self.buf)
        self.assertEqual(f"{self.buf.value.decode().strip()},{profile}", expected)

    def check_stop(self, expected=PROFILES):
        self.assertGreater(self.driver.show(self.buf), 0)
        self.control.write_bytes(self.buf.value)
        self.assertEqual(state.read_control(self.control.parent, state.POWER), expected)
        self.assertEqual(state.run(state.save), 0)
        self.assertEqual(json.loads(self.path.read_text())["values"], expected)

    def test_clean_start_uses_supported_defaults(self):
        def write_control(directory, attribute, values):
            payload = state.encode(attribute, values).encode("ascii")
            result = self.driver.store(payload)
            if result < 0:
                raise OSError(-result, "power_profiles")
            self.assertEqual(result, len(payload))

        eco, balanced = 1 << 6, 1 << 1
        for mask, battery, ac in ((eco | balanced, 6, 1), (balanced, 1, 1), (eco, 6, 6)):
            for on_ac in (False, True):
                with self.subTest(mask=mask, on_ac=on_ac):
                    self.start(on_ac)
                    self.path.unlink()
                    previous = self.driver.set_supported_profiles(mask)
                    try:
                        with patch.object(state, "write_control", write_control):
                            self.assertEqual(state.run(state.restore), 0)
                        self.check_active(f"0,0,{ac if on_ac else battery}")
                        self.check_stop([0, 0, battery, 0, 0, ac])
                    finally:
                        self.driver.set_supported_profiles(previous)

    def test_early_reads_and_duplicate_notifications_preserve_ownership(self):
        for on_ac in (False, True):
            with self.subTest(on_ac=on_ac):
                self.start(not on_ac)
                self.driver.set_supply(on_ac)
                self.check_stop()
                self.driver.transition(on_ac, 0, 0, 0)
                self.check_stop()
                self.assertGreater(self.driver.set_fans(b"45,55"), 0)
                self.assertEqual(self.driver.transition(on_ac, 0, 0, 0), 0)
                expected = PROFILES.copy()
                index = 3 if on_ac else 0
                expected[index:index + 2] = [45, 55]
                self.check_stop(expected)
                self.driver.transition(not on_ac, 0, 0, 0)
                self.check_active("20,30,6" if on_ac else "70,80,5")
                self.check_stop(expected)

    def test_writes_before_supply_event_change_only_the_new_slot(self):
        for on_ac in (False, True):
            for change in ("profile", "fans", "both"):
                with self.subTest(on_ac=on_ac, change=change):
                    self.start(not on_ac)
                    self.driver.set_supply(on_ac)
                    expected = PROFILES.copy()
                    index = 3 if on_ac else 0
                    if change != "fans":
                        self.assertEqual(self.driver.set_profile(1), 0)
                        expected[index + 2] = 1
                    if change != "profile":
                        self.assertGreater(self.driver.set_fans(b"45,55"), 0)
                        expected[index:index + 2] = [45, 55]
                    self.check_stop(expected)
                    self.driver.transition(on_ac, 0, 0, 0)
                    self.check_active(",".join(map(str, expected[index:index + 3])))
                    self.assertEqual(self.driver.transition(on_ac, 0, 0, 0), 0)
                    self.driver.transition(not on_ac, 0, 0, 0)
                    self.check_active("20,30,6" if on_ac else "70,80,5")
                    self.check_stop(expected)

    def test_manual_changes_survive_failed_capture(self):
        for on_ac, profile in ((True, 4), (False, 1)):
            self.start(on_ac)
            self.assertEqual(self.driver.set_profile(profile), 0)
            self.assertGreater(self.driver.set_fans(b"45,55"), 0)
            self.driver.transition(not on_ac, 1, 0, 0)
            self.driver.transition(on_ac, 0, 0, 0)
            self.check_active(f"45,55,{profile}")
            self.check_stop([20, 30, 6, 45, 55, 4] if on_ac else [45, 55, 1, 70, 80, 5])

    def test_pending_retry_and_another_early_write(self):
        self.start(True)
        self.driver.transition(False, 0, 1, 0)
        self.assertGreater(self.driver.set_fans(b"35,40"), 0)
        self.driver.set_supply(True)
        self.assertEqual(self.driver.set_profile(4), 0)
        self.driver.transition(True, 0, 0, 0)
        self.check_active("70,80,4")
        self.check_stop([35, 40, 6, 70, 80, 4])

    def test_notify_once_across_partial_apply_and_retry(self):
        self.start(True)
        self.driver.take_notifications()
        self.driver.transition(False, 0, 0, 1)
        self.check_active("0,0,6")
        self.driver.transition(False, 0, 0, 0)
        self.check_active("20,30,6")
        self.assertEqual(self.driver.take_notifications(), 1)
        self.driver.transition(True, 0, 0, 1)
        self.assertEqual(self.driver.take_notifications(), 0)  # full rollback
        self.driver.transition(True, 0, 2, 1)  # failed thermal rollback
        self.driver.transition(True, 0, 0, 0)
        self.assertEqual(self.driver.take_notifications(), 1)

    def test_one_snapshot_even_if_firmware_read_fails(self):
        for on_ac in (False, True):
            for failed_read in (1, 2):
                with self.subTest(on_ac=on_ac, failed_read=failed_read):
                    self.start(not on_ac)
                    reads = self.driver.transition(on_ac, failed_read, 0, 0)
                    self.check_active("70,80,5" if on_ac else "20,30,6")
                    self.check_stop()
                    self.assertEqual(reads, 1)

    def test_failed_switch_preserves_both_profiles_until_retry(self):
        for on_ac in (False, True):
            for failure in ("profile", "fan"):
                with self.subTest(on_ac=on_ac, failure=failure):
                    self.start(not on_ac)
                    self.driver.transition(on_ac, 0, failure == "profile", failure == "fan")
                    # Turbo is never a legal rollback on battery. Use automatic fans.
                    if on_ac:
                        self.check_active("20,30,6")
                    elif failure == "fan":
                        self.check_active("0,0,6")
                    self.check_stop()
                    self.check_stop()
                    self.driver.transition(on_ac, 0, 0, 0)
                    self.check_active("70,80,5" if on_ac else "20,30,6")
                    self.check_stop()
                    # The next successful apply must resume live capture.
                    self.driver.firmware_change(1)
                    expected = PROFILES.copy()
                    expected[5 if on_ac else 2] = 1
                    self.check_stop(expected)

    def test_rollback_uses_latest_unsaved_settings(self):
        self.start(False)
        self.assertGreater(self.driver.set_fans(b"35,40"), 0)
        self.driver.transition(True, 0, 0, 1)
        self.check_active("35,40,6")
        self.check_stop([35, 40, 6, 70, 80, 5])

    def test_no_snapshot_for_rollback(self):
        self.start(True)
        self.driver.transition(False, 1, 0, 1)
        self.check_active("0,0,6")
        self.check_stop()

    def test_rollback_failure_and_next_unplug(self):
        self.start(False)
        self.driver.transition(True, 0, 2, 1)
        self.check_active("0,0,5")
        self.check_stop()
        self.driver.transition(False, 0, 0, 0)
        self.check_active("20,30,6")
        self.check_stop()

    def test_legal_rollback_on_unplug(self):
        profiles = [20, 30, 6, 70, 80, 1]
        self.start(True, profiles)
        self.driver.transition(False, 0, 0, 1)
        self.check_active("70,80,1")
        self.check_stop(profiles)

    def test_explicit_changes_do_not_import_rolled_back_fields(self):
        self.start(False)
        self.driver.transition(True, 0, 0, 1)
        self.assertGreater(self.driver.set_fans(b"45,55"), 0)
        self.check_stop([20, 30, 6, 45, 55, 5])
        self.assertEqual(self.driver.set_profile(1), 0)
        self.check_stop([20, 30, 6, 45, 55, 1])

        self.start(False)
        self.driver.transition(True, 0, 0, 1)
        self.assertEqual(self.driver.set_profile(1), 0)
        self.check_stop([20, 30, 6, 70, 80, 1])
        self.assertEqual(self.driver.hotkey(), 0)
        self.check_stop([20, 30, 6, 70, 80, 4])

    def test_automatic_fans_and_profile_are_applied_together(self):
        for on_ac in (False, True):
            target = 0 if on_ac else 6
            initial = [20, 30, 1, 70, 80, 5]
            for key in (False, True):
                for bad_write, bad_fan in ((1, 0), (0, 1), (2, 1), (0, 0)):
                    with self.subTest(ac=on_ac, key=key, write=bad_write, fan=bad_fan):
                        self.start(on_ac, initial)
                        self.driver.inject_failures(bad_write, bad_fan)
                        result = self.driver.hotkey() if key else self.driver.set_profile(target)
                        self.driver.inject_failures(0, 0)
                        if bad_write or bad_fan:
                            self.assertEqual(result, -errno.EIO)
                            if bad_write != 2:
                                self.check_active("70,80,5" if on_ac else "20,30,1")
                            self.check_stop(initial)
                        else:
                            self.assertEqual(result, 0)
                            self.check_active(f"0,0,{target}")
                            self.check_stop([20, 30, 1, 0, 0, 0] if on_ac else
                                            [0, 0, 6, 70, 80, 5])

    def test_upstream_quiet_and_eco_command_order(self):
        auto = (14, 0x410009)
        for on_ac, profile, payload in ((True, 0, 0x000b), (False, 6, 0x060b)):
            for key in (False, True):
                with self.subTest(on_ac=on_ac, key=key):
                    self.start(on_ac, [20, 30, 1, 70, 80, 5])
                    self.driver.clear_commands()
                    if key:
                        self.assertEqual(self.driver.hotkey(), 0)
                        self.check_commands((22, payload), auto)
                    else:
                        self.assertEqual(self.driver.set_profile_without_readback(profile), 0)
                        self.check_commands(auto, (22, payload))

    def test_direct_quiet_failure_never_rewrites_the_thermal_profile(self):
        for bad_profile, bad_fan in ((0, 1), (1, 0), (1, 2)):
            with self.subTest(bad_profile=bad_profile, bad_fan=bad_fan):
                self.start(True)
                self.driver.clear_commands()
                self.driver.inject_failures(bad_profile, bad_fan)
                self.assertEqual(self.driver.set_profile(0), -errno.EIO)
                self.driver.inject_failures(0, 0)
                if bad_fan == 1:
                    self.check_commands((14, 0x410009))
                elif bad_fan == 2:
                    self.check_commands((14, 0x410009), (22, 0xb), (14, 0xc30009))
                else:
                    self.check_commands((14, 0x410009), (22, 0xb), (14, 0xc30009),
                                        (16, 0x4601), (16, 0x5004))
                self.check_active("0,0,5" if bad_fan == 2 else "70,80,5")
                self.check_stop()

    def test_unsupported_quiet_does_not_change_fans(self):
        self.start(True)
        previous = self.driver.set_supported_profiles((1 << 1) | (1 << 5) | (1 << 6))
        try:
            self.assertEqual(self.driver.set_profile(0), -errno.EOPNOTSUPP)
            self.check_active("70,80,5")
        finally:
            self.driver.set_supported_profiles(previous)

    def test_mode_key_skips_gaps_and_wraps(self):
        for on_ac, supported, cycle in (
            (True, (6, 1, 5), (1, 5, 1)),
            (True, (6, 0, 1, 4, 5), (1, 4, 5, 0, 1)),
            (False, (6, 0, 1, 4, 5), (1, 6, 1)),
            (True, (1,), (1, 1)),
            (False, (6,), (6, 6)),
        ):
            with self.subTest(on_ac=on_ac, supported=supported):
                self.start(on_ac, [20, 30, cycle[0], 70, 80, cycle[0]])
                previous = self.driver.set_supported_profiles(sum(1 << x for x in supported))
                try:
                    for expected in cycle[1:]:
                        self.assertEqual(self.driver.hotkey(), 0)
                        self.assertEqual(self.driver.active(self.buf), expected)
                    if len(supported) == 1:
                        self.assertEqual(self.buf.value.strip(), b"70,80" if on_ac else b"20,30")
                finally:
                    self.driver.set_supported_profiles(previous)

    def test_turbo_toggle_is_separate_from_cycle(self):
        self.start(True, [20, 30, 6, 70, 80, 1])
        self.driver.set_cycling(0)
        try:
            for expected in (5, 1):
                self.assertEqual(self.driver.hotkey(), 0)
                self.assertEqual(self.driver.active(self.buf), expected)
        finally:
            self.driver.set_cycling(1)

    def check_commands(self, *expected):
        size = self.driver.copy_commands(self.buf)
        self.assertEqual(self.buf.raw[:size], b"".join(
            bytes([method]) + value.to_bytes(8, "little") for method, value in expected))

    def test_turbo_toggle_remembers_ac_profile_after_battery_eco(self):
        self.driver.set_cycling(0)
        self.addCleanup(self.driver.set_cycling, 1)
        for profile in (1, 4):
            with self.subTest(profile=profile):
                settings = [20, 30, 6, 70, 80, profile]
                self.start(True, settings)
                self.assertEqual(self.driver.hotkey(), 0)
                self.check_active("70,80,5")
                self.driver.transition(False, 0, 0, 0)
                self.driver.transition(True, 0, 0, 0)
                self.driver.clear_commands()
                self.assertEqual(self.driver.hotkey(), 0)
                self.check_commands((22, 0x010b if profile == 1 else 0x040b))
                self.check_active(f"70,80,{profile}")
                self.check_stop(settings)

    def test_profile_notifications_after_unlock(self):
        self.start(True)
        self.driver.take_notifications()
        self.driver.transition(False, 0, 0, 0)
        self.assertEqual(self.driver.take_notifications(), 1)
        self.driver.transition(False, 0, 0, 0)
        self.driver.transition(True, 0, 0, 1)
        self.assertEqual(self.driver.take_notifications(), 0)
        self.driver.transition(True, 0, 0, 0)
        self.assertEqual(self.driver.take_notifications(), 1)
        self.assertGreater(self.driver.store(b"10,20,1,55,60,5"), 0)
        self.assertEqual(self.driver.take_notifications(), 0)
        self.driver.inject_failures(1, 0)
        self.assertEqual(self.driver.store(b"10,20,1,55,60,4"), -errno.EIO)
        self.assertEqual(self.driver.take_notifications(), 0)
        self.driver.inject_failures(0, 0)
        self.assertGreater(self.driver.store(b"10,20,1,55,60,4"), 0)
        self.assertEqual(self.driver.take_notifications(), 1)
        self.driver.transition(False, 0, 0, 0)
        self.assertEqual(self.driver.take_notifications(), 1)
        self.assertGreater(self.driver.store(b"10,20,1,55,60,1"), 0)
        self.driver.transition(True, 0, 0, 0)
        self.assertEqual(self.driver.take_notifications(), 0)

    def test_hotkey_notifies_only_for_lasting_changes(self):
        for bad_profile, bad_fan, expected, count in (
                (1, 0, "70,80,5", 0),  # thermal write failed
                (0, 1, "70,80,5", 0),  # rollback succeeded
                (2, 1, "0,0,0", 1),    # Quiet survived failed rollback
                (0, 0, "0,0,0", 1)):
            with self.subTest(bad_profile=bad_profile, bad_fan=bad_fan):
                self.start(True)
                self.driver.take_notifications()
                self.driver.inject_failures(bad_profile, bad_fan)
                self.assertEqual(self.driver.hotkey(), -errno.EIO if bad_profile or bad_fan else 0)
                self.driver.inject_failures(0, 0)
                self.check_active(expected)
                self.assertEqual(self.driver.take_notifications(), count)
                if bad_profile or bad_fan:
                    self.check_stop()
        self.start(True, [20, 30, 1, 70, 80, 1])
        self.driver.take_notifications()
        previous = self.driver.set_supported_profiles(1 << 1)
        self.addCleanup(self.driver.set_supported_profiles, previous)
        self.assertEqual(self.driver.hotkey(), 0)  # only one supported mode
        self.assertEqual(self.driver.take_notifications(), 0)
        self.driver.set_supported_profiles(previous)
        self.assertEqual(self.driver.hotkey(), 0)  # Balanced to Performance
        self.assertEqual(self.driver.take_notifications(), 1)

    def test_pair_write_rollback_and_recovery(self):
        target = b"12,14,1,25,30,4"
        for rollback_fails in (False, True):
            with self.subTest(rollback_fails=rollback_fails):
                self.start(True)
                self.assertGreater(self.driver.set_fans(b"60,65"), 0)
                self.driver.take_notifications()
                self.driver.inject_failures(2 if rollback_fails else 0, 1)
                self.assertEqual(self.driver.store(target), -errno.EIO)
                self.assertEqual(self.driver.take_notifications(), int(rollback_fails))
                self.driver.inject_failures(0, 0)
                self.check_active("0,0,4" if rollback_fails else "60,65,5")
                self.check_stop([20, 30, 6, 60, 65, 5])
                self.driver.firmware_change(1)
                self.check_stop([20, 30, 6, 60, 65, 5 if rollback_fails else 1])
                self.assertEqual(self.driver.store(target), len(target))
                self.check_stop([12, 14, 1, 25, 30, 4])
                self.driver.firmware_change(5)
                self.check_stop([12, 14, 1, 25, 30, 5])

    def test_explicit_pair_replaces_pending_target(self):
        self.start(True)
        self.driver.transition(False, 0, 1, 0)
        self.assertGreater(self.driver.store(b"10,15,1,55,60,4"), 0)
        self.check_active("10,15,1")
        self.check_stop([10, 15, 1, 55, 60, 4])
