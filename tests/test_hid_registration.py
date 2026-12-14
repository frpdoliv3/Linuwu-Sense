"""Check the optional HID registration and exit paths without binding hardware."""
from pathlib import Path
import subprocess
import tempfile
import unittest


class HidRegistration(unittest.TestCase):
    def test_backend_lifetime(self):
        source = Path("src/linuwu_sense.c").read_text()
        start = source.index("acer_commandline_init();")
        finish = source.index("error_device_add:", start)
        teardown = source.index("static void __exit acer_wmi_exit(")
        end = source.index("module_init(", teardown)
        flag = source.index("static bool acer_hid_rgb_registered;")
        program = """
#include <assert.h>
#include <stdbool.h>
#include <stdlib.h>
#define __exit
#define pr_warn(...) ((void)0)
#define pr_info(...) ((void)0)
#define acer_commandline_init() ((void)0)
#define platform_device_unregister(dev) ((void)0)
#define wmi_has_guid(guid) false
#define acer_wmi_input_destroy() ((void)0)
#define acer_wmi_accel_dev NULL
#define input_unregister_device(dev) ((void)0)
#define remove_debugfs() ((void)0)
#define platform_driver_unregister(driver) ((void)0)
#define anv15_ec_profile_exit() ((void)0)
static struct { bool nitro_hid_kb; } model, *quirks = &model;
static int attempts, removals, failure, acer_hid_rgb_driver;
static int hid_register_driver(int *driver) { attempts++; return failure; }
static void hid_unregister_driver(int *driver) { removals++; }
""" + source[flag:source.index(";", flag) + 1] + """
static int finish_init(void) {
    int err;
""" + source[start:finish] + "}\n" + source[teardown:end] + """
int main(int argc, char **argv) {
    model.nitro_hid_kb = atoi(argv[1]);
    failure = atoi(argv[2]);
    assert(finish_init() == 0);
    assert(attempts == model.nitro_hid_kb);
    acer_wmi_exit();
    assert(removals == (model.nitro_hid_kb && !failure));
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            check = Path(tmp) / "check"
            subprocess.run(["cc", "-Wall", "-Werror", "-x", "c", "-", "-o", check],
                           text=True, input=program, check=True)
            for hid, failure in ((0, 0), (1, 0), (1, -1)):
                subprocess.run([check, str(hid), str(failure)], check=True)
