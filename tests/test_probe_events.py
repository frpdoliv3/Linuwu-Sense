"""Simulate WMI notifications across probe, unbind and rebind."""
from pathlib import Path
import subprocess
import tempfile
import unittest


class ProbeEvents(unittest.TestCase):
    def test_probe_and_removal(self):
        source = Path("src/linuwu_sense.c").read_text()

        def section(first, after):
            begin = source.index(first)
            return source[begin:source.index(after, begin)]

        # Compile the real gate, radio and dock cases, and teardown path.
        callbacks = [
            section("enum acer_wmi_event_ids {", "enum battery_mode {"),
            section("struct event_return_value {", "/* Hotkey Customized"),
            section("#define ACER_CAP_MAILLED", "#define ACER_CAP_TURBO_OC"),
            section("static int acer_kbd_dock_state_to_sw_tablet_mode(",
                    "static void acer_rfkill_update("),
            section("static DEFINE_MUTEX(acer_event_lock);", "case WMID_GAMING_TURBO_KEY_EVENT:"),
            "} }",
            section("static void acer_platform_remove(", "#ifdef CONFIG_PM_SLEEP"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            program = Path(tmp) / "events"
            (Path(tmp) / "callbacks.h").write_text("\n".join(callbacks))
            subprocess.run(["cc", "-Wall", "-Werror", "-pthread", "-I", tmp,
                            "tests/probe_events.c", "-o", program], check=True)
            subprocess.run([program], timeout=5, check=True)
