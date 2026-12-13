import os
import subprocess
import unittest


class KernelSelectionTests(unittest.TestCase):
    def plan(self, *args):
        return subprocess.run(["make", "--no-print-directory", "-n", "install", *args],
                              capture_output=True, text=True)

    def test_running_kernel(self):
        release = os.uname().release
        for args in ([], ["KVER=" + release]):
            plan = self.plan(*args)
            self.assertEqual(plan.returncode, 0, plan.stderr)
            for change in ("rmmod acer_wmi", "blacklist acer_wmi"):
                self.assertLess(plan.stdout.index("make dkms-add"), plan.stdout.index(change))
            for action in ("build", "install"):
                self.assertIn(f"dkms {action} -m linuwu_sense -v 1.0 -k {release}", plan.stdout)

    def test_other_kernel_stops_before_live_changes(self):
        plan = self.plan("KVER=other-release")
        self.assertNotEqual(plan.returncode, 0)
        self.assertIn("requires the running kernel", plan.stderr)
        self.assertEqual(plan.stdout, "")
