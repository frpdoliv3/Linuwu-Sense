"""Run the menu upgrade path without changing the host service or boot files."""
from pathlib import Path
import subprocess
import tempfile
import unittest


class SetupTests(unittest.TestCase):
    def run_upgrade(self, failure):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "linuwu_sense.service").touch()
        (root / "dkms-source.sh").write_text('[[ $1 == check || $1 == install ]]\n')
        script = Path("setup.sh").read_text().split("# Start the installer")[0]
        script += """
failure=$1
MODULE_NAME=linuwu_sense
MODULE_VERSION=1.0
CURRENT_VERSION=1.0
MODULE_BLACKLIST_FILE=$PWD/blacklist
MODULE_LOAD_FILE=$PWD/autoload
if [[ $failure == blacklist ]]; then MODULE_BLACKLIST_FILE=$PWD/missing/blacklist; fi
if [[ $failure == autoload ]]; then MODULE_LOAD_FILE=$PWD/missing/autoload; fi
pause() { :; }
make() { [[ $1 != "$failure" ]]; }
dkms() { :; }
lsmod() { echo linuwu_sense; }
modprobe() { :; }
systemctl() {
    echo "$*" >> calls
    [[ $1 != "$failure" ]]
}
perform_install false true
"""
        result = subprocess.run(["bash", "-c", script, "setup.sh", failure],
                                cwd=root, capture_output=True, text=True)
        return root, result

    def test_partial_upgrades_fail(self):
        for failure in ("install-state", "daemon-reload", "enable", "start",
                        "is-active", "blacklist", "autoload"):
            with self.subTest(failure=failure):
                root, result = self.run_upgrade(failure)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("successfully", result.stdout)
                self.assertIn({"install-state": "service files", "is-active": "not active"}
                              .get(failure, failure), result.stderr)
                self.assertFalse((root / "autoload").exists())
                self.assertEqual((root / "blacklist").exists(), failure == "autoload")
                if failure == "enable":
                    self.assertNotIn("start ", (root / "calls").read_text())
                if failure == "autoload":
                    self.assertIn("blacklist was updated", result.stderr)

    def test_complete_upgrade(self):
        root, result = self.run_upgrade("none")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("DKMS installation completed successfully", result.stdout)
        self.assertEqual((root / "blacklist").read_text(), "blacklist acer_wmi\n")
        self.assertEqual((root / "autoload").read_text(), "linuwu_sense\n")
