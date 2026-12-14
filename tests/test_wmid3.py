"""Exercise WMID3 mode initialization and radio writes with simulated WMI."""
import ctypes
import errno
from pathlib import Path
import subprocess
import tempfile
import unittest


def build_driver(directory):
    source = Path("src/linuwu_sense.c").read_text()

    def section(first, after):
        begin = source.index(first)
        return source[begin:source.index(after, begin)]

    # Keep the actual RF button and mode selection sequence from acer_wmi_init.
    callbacks = [
        section("struct func_input_params {", "struct hotkey_function_type_aa {"),
        section("static acpi_status acer_wmi_buffer(", "static acpi_status __init AMW0_find_mailled("),
        section("static acpi_status acer_decode_wmi_result(", "static acpi_status WMID_get_u32("),
        section("static acpi_status wmid3_read_devices(", "static acpi_status wmid3_get_device_status("),
        section("static acpi_status wmid3_write(", "static acpi_status wmid_v2_set_u32("),
        section("static acpi_status __init wmid3_set_function_mode(", "static int __init acer_wmi_accel_setup("),
        "int init_modes(int ec_raw_mode) {",
        section("if (wmi_has_guid(WMID_GUID3) &&", "if (wmi_has_guid(ACERWMID_EVENT_GUID))"),
        "return 0; }",
    ]
    (directory / "wmid3_callbacks.h").write_text("\n".join(callbacks))
    library = directory / "wmid3.so"
    subprocess.run(["cc", "-shared", "-fPIC", "-Wall", "-I", directory,
                    "tests/wmid3_firmware.c", "-o", library], check=True)
    return ctypes.CDLL(str(library))


TRANSPORT_ERROR, MISSING, INTEGER, BUFFER = -1, 0, 1, 3
OK = bytes(4)
REFUSALS = (b"\x01\x00\x00\x00", b"\x00\x01\x00\x00")
INVALID_REPLIES = (
    (BUFFER, b""), (BUFFER, OK[:3]), (BUFFER, OK + b"\x00"),
    (BUFFER, None), (INTEGER, OK), (MISSING, None), (TRANSPORT_ERROR, None),
)


class WMID3Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.driver = build_driver(Path(tmp.name))
        cls.driver.reply.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_size_t]
        cls.driver.reply.restype = None

    def reply(self, data, kind=BUFFER, call=2):
        self.driver.reply(call, kind, data, len(data) if data is not None else 4)

    def test_legacy_scalars(self):
        execute = self.driver.legacy_reply
        execute.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_size_t,
                            ctypes.POINTER(ctypes.c_uint32)]
        value = ctypes.c_uint32()
        for kind, data, expected in ((BUFFER, OK, 0), (INTEGER, OK, 42),
                                     (BUFFER, b"abcd", 0x64636261),
                                     (BUFFER, b"abcdefgh", 0x64636261)):
            value.value = 123
            self.assertEqual(execute(kind, data, len(data), ctypes.byref(value)), 0)
            self.assertEqual(value.value, expected)
        for kind, data in (*INVALID_REPLIES, (2, OK)):
            if kind == INTEGER:
                continue
            value.value = 123
            size = len(data) if data is not None else 4
            self.assertNotEqual(execute(kind, data, size, ctypes.byref(value)), 0)
            self.assertEqual(value.value, 123)
        self.assertEqual(execute(MISSING, None, 0, None), 0)
        self.assertNotEqual(execute(TRANSPORT_ERROR, None, 0, None), 0)

    def test_optional_modes(self):
        for raw in (False, True):
            for data in (OK, *REFUSALS):
                with self.subTest(raw=raw, data=data):
                    self.reply(data)
                    self.assertEqual(self.driver.init_modes(raw), 0)
                    self.assertEqual(self.driver.warnings(), int(data != OK))

    def test_radio_writes(self):
        for data in (OK, *REFUSALS):
            with self.subTest(data=data):
                self.reply(data)
                self.assertEqual(self.driver.write_radio() == 0, data == OK)
                self.assertEqual(self.driver.warnings(), int(data != OK))

    def test_invalid_replies_and_transport_failures(self):
        for kind, data in INVALID_REPLIES:
            for raw in (False, True):
                with self.subTest(raw=raw, kind=kind, data=data):
                    self.reply(data, kind)
                    self.assertEqual(self.driver.init_modes(raw), -errno.ENODEV)
            with self.subTest(radio=True, kind=kind, data=data):
                self.reply(data, kind)
                self.assertNotEqual(self.driver.write_radio(), 0)

    def test_rf_button_is_best_effort(self):
        refused = [(BUFFER, data) for data in REFUSALS]
        for kind, data in (*refused, *INVALID_REPLIES):
            with self.subTest(kind=kind, data=data):
                self.reply(data, kind, call=1)
                self.assertEqual(self.driver.init_modes(False), 0)
                self.assertEqual(self.driver.warnings(), 1)
