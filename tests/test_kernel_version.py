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
            self.assertIn(f"/lib/modules/{release}/build/Makefile", plan.stdout)
            self.assertEqual(plan.stdout.count("dkms-source.sh install"), 1)
            self.assertNotIn("activate-driver.sh", plan.stdout)

    def test_other_kernel_stops_before_live_changes(self):
        plan = self.plan("KVER=other-release")
        self.assertNotEqual(plan.returncode, 0)
        self.assertIn("requires the running kernel", plan.stderr)
        self.assertEqual(plan.stdout, "")
