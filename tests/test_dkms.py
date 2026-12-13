from pathlib import Path
import subprocess
import unittest


class InstallTests(unittest.TestCase):
    def test_dkms_inputs_are_explicit_and_root_owned(self):
        plan = subprocess.check_output(["make", "-n", "dkms-add"], text=True)
        self.assertNotIn("cp -a", plan)
        for line in plan.splitlines():
            if line.startswith("install "):
                self.assertIn("-o root -g root", line)
        self.assertIn("-m 0644 Makefile dkms.conf", plan)
        self.assertIn("-m 0644 src/linuwu_sense.c", plan)
        self.assertIn("-m 0755 dkms-sign.sh", plan)
        self.assertIn("dkms add -m linuwu_sense -v 1.0", plan)
        self.assertLess(plan.index("-m 0644 Makefile dkms.conf"), plan.index("dkms remove -m"))
        self.assertLess(plan.index("dkms remove -m"), plan.index("dkms add -m"))
        for script in ("setup.sh", "install.sh"):
            self.assertIn("make dkms-add", Path(script).read_text())


if __name__ == "__main__":
    unittest.main()
