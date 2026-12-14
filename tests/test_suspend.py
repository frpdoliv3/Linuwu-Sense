"""Compile the actual backlight and sleep callbacks with a fallible backend."""
from pathlib import Path
import subprocess
import tempfile
import unittest


class SuspendTests(unittest.TestCase):
    def test_callbacks(self):
        source = Path("src/linuwu_sense.c").read_text()

        def section(first, after):
            begin = source.index(first)
            return source[begin:source.index(after, begin)]

        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / "callbacks.h").write_text(
                section("struct acer_data {", "struct acer_debug {") +
                "static struct { struct acer_data data; } mock, *interface = &mock;\n" +
                section("static int mail_led_set(", "static int acer_led_init(") +
                section("static struct backlight_device *acer_backlight_device;",
                        "static void acer_backlight_exit(") +
                section("static int acer_suspend(", "#else"))
            subprocess.run(["cc", "-Wall", "-Werror", "-I", tmp, "tests/suspend.c",
                            "-o", directory / "check"], check=True)
            subprocess.run([directory / "check"], check=True)
