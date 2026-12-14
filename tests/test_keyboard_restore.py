"""Check the keyboard callbacks at the WMI boundary without a device."""
from pathlib import Path
import subprocess
import tempfile
import unittest


class KeyboardRestore(unittest.TestCase):
    def test_interactive_and_saved_effect_payloads(self):
        source = Path("src/linuwu_sense.c").read_text()

        def section(first, after):
            begin = source.index(first)
            return source[begin:source.index(after, begin)]

        callbacks = [
            section("#define WMID_GUID4", "#define WMID_GUID5"),
            section("#define ACER_WMID_SET_GAMING_KB_BACKLIGHT_METHODID",
                    "#define ACER_WMID_SET_GAMING_RGB_KB_METHODID"),
            section("static int acer_copy_record(", "static u64 fan_val_calc("),
            section("struct get_four_zoned_kb_output {", "static acpi_status set_kb_static_mode("),
            section("static bool per_zone_active;", "static struct per_zone_color cached_zones;"),
            section("static struct get_four_zoned_kb_output cached_effect;", "/* four zone mode */"),
            section("static ssize_t write_four_zone_effect(", "static DEVICE_ATTR_WO(restore_four_zone_mode)"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            program = Path(tmp) / "keyboard"
            (Path(tmp) / "keyboard_callbacks.h").write_text("\n".join(callbacks))
            subprocess.run(["cc", "-Wall", "-Werror", "-I", tmp,
                            "tests/keyboard_effect.c", "-o", program], check=True)
            subprocess.run([program], check=True)
