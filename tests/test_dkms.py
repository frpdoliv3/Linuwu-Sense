"""Exercise the actual installer in a disposable tree, without root or DKMS."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class InstallTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.sources = self.root / "sources"
        self.sources.mkdir()
        self.db = self.root / "db"
        self.current = self.sources / "linuwu_sense-1.0"
        self.log = self.root / "calls"
        script = Path("dkms-source.sh").read_text()
        self.assertIn("sources=/usr/src", script)
        self.assertIn("database=/var/lib/dkms", script)
        script = script.replace("sources=/usr/src", 'sources="$PWD/sources"')
        script = script.replace("database=/var/lib/dkms", 'database="$PWD/db"')
        self.assertIn("modules=/lib/modules", script)
        script = script.replace("modules=/lib/modules", 'modules="$PWD/modules"')
        (self.root / "dkms-source.sh").write_text(script)
        for file in ("Makefile", "dkms.conf", "dkms-sign.sh", "src/linuwu_sense.c"):
            (self.root / file).parent.mkdir(exist_ok=True)
            shutil.copyfile(file, self.root / file)
        self.stub("install", """[[ $1 == -d ]] && { directory=-d; shift; }
[[ $1 == -o && $2 == root && $3 == -g && $4 == root ]] || exit 1
shift 4
exec /usr/bin/install ${directory:-} "$@"
""")
        self.stub("dkms", """echo "$*" >> calls
if [[ $1 == remove ]]; then
    for conf in sources/*/dkms.conf; do
        ! grep -q UNTRUSTED "$conf" || exit 1
    done
    grep -Fxq "PACKAGE_NAME=\\"$3\\"" "sources/$3-$5/dkms.conf"
    grep -Fxq "PACKAGE_VERSION=\\"$5\\"" "sources/$3-$5/dkms.conf"
    for link in "db/$3"/kernel-*; do
        if [[ -L $link && $(readlink "$link") == "$5/"* ]]; then
            unlink "$link"
        fi
    done
    unlink "db/$3/$5/source"
elif [[ $1 == add ]]; then
    mkdir -p "db/$3/$5"
    ln -s "$PWD/sources/$3-$5" "db/$3/$5/source"
elif [[ $1 == install ]]; then
    [[ -L db/$3/$5/source && $6 == -k && -f modules/$7/build/Makefile ]]
    mkdir -p "db/$3/$5/$7/x86_64/module"
    ln -sfn "$5/$7/x86_64" "db/$3/kernel-$7-x86_64"
fi
""")

    def stub(self, name, body):
        path = self.root / name
        path.write_text("#!/bin/bash\nset -e\n" + body)
        path.chmod(0o755)

    def register(self, name, version="1.0"):
        source = self.sources / f"{name}-{version}"
        source.mkdir()
        (source / "dkms.conf").write_text("UNTRUSTED")
        folder = self.db / name / version
        folder.mkdir(parents=True)
        (folder / "source").symlink_to(source)
        return source

    def execute(self, *args, success=True):
        env = dict(os.environ, PATH=f"{self.root}:/usr/bin:/bin")
        result = subprocess.run(args, cwd=self.root, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, success, result.stderr)
        return result

    def test_fresh_registration(self):
        self.execute("make", "dkms-add")
        self.assertEqual(self.log.read_text().strip(), "add -m linuwu_sense -v 1.0")
        expected = {"Makefile": 0o644, "dkms.conf": 0o644,
                    "dkms-sign.sh": 0o755, "src/linuwu_sense.c": 0o644}
        self.assertEqual({str(p.relative_to(self.current)): p.stat().st_mode & 0o777
                          for p in self.current.rglob("*") if p.is_file()}, expected)

    def test_migrate_both_names_before_first_dkms_call(self):
        previous = self.register("linuwu-sense")
        self.execute("bash", "./dkms-source.sh", "registered")
        self.register("linuwu_sense")
        self.execute("make", "dkms-add")
        self.assertFalse(previous.exists())
        self.assertEqual(self.log.read_text().splitlines(), [
            "remove -m linuwu_sense -v 1.0 --all",
            "remove -m linuwu-sense -v 1.0 --all",
            "add -m linuwu_sense -v 1.0"])

    def installed_kernel(self, name, release, headers=True):
        target = Path("1.0") / release / "x86_64"
        (self.db / name / target / "module").mkdir(parents=True)
        active = self.db / name / f"kernel-{release}-x86_64"
        active.symlink_to(target)
        if headers:
            build = self.root / "modules" / release / "build"
            build.mkdir(parents=True, exist_ok=True)
            (build / "Makefile").touch()
        return active

    def test_migrate_installed_kernels_once(self):
        running = os.uname().release
        self.register("linuwu-sense")
        self.register("linuwu_sense")
        self.installed_kernel("linuwu-sense", running)
        old = self.installed_kernel("linuwu-sense", "6.12-fallback")
        self.installed_kernel("linuwu_sense", "6.12-fallback")
        (self.db / "linuwu_sense/1.0/6.11-built-only/x86_64/module").mkdir(parents=True)
        self.execute("make", "dkms-add")
        self.assertFalse(old.is_symlink())
        calls = self.log.read_text().splitlines()
        for release in (running, "6.12-fallback"):
            active = self.db / "linuwu_sense" / f"kernel-{release}-x86_64"
            self.assertTrue(active.is_dir())
            self.assertEqual(calls.count(f"install -m linuwu_sense -v 1.0 -k {release}"), 1)
        self.assertNotIn("6.11-built-only", self.log.read_text())

    def test_missing_fallback_headers_stop_before_removal(self):
        old = self.register("linuwu-sense")
        self.installed_kernel("linuwu-sense", os.uname().release)
        active = self.installed_kernel("linuwu-sense", "6.12-fallback", headers=False)
        for command in (("bash", "./dkms-source.sh", "check"), ("make", "dkms-add")):
            result = self.execute(*command, success=False)
            self.assertIn("6.12-fallback", result.stderr)
            self.assertIn("sudo make install", result.stderr)
            self.assertFalse(self.log.exists())
            self.assertTrue(active.is_dir())
            self.assertEqual((old / "dkms.conf").read_text(), "UNTRUSTED")
        self.execute("make", "dkms-remove")
        self.assertFalse(active.is_symlink())

    def test_full_install_reloads_only_the_running_driver(self):
        self.register("linuwu-sense")
        self.installed_kernel("linuwu-sense", os.uname().release)
        self.installed_kernel("linuwu-sense", "6.12-fallback")
        self.stub("sudo", """case "$1 $2" in
    "make dkms-add"|"dkms build"|"dkms install") exec "$@" ;;
    "modprobe "*) echo "$*" >> reloads ;;
esac
""")
        self.stub("systemctl", "exit 1")
        self.stub("sleep", "exit 0")
        self.execute("make", "install")
        self.assertEqual((self.root / "reloads").read_text().splitlines(),
                         ["modprobe linuwu_sense"])
        for release in (os.uname().release, "6.12-fallback"):
            self.assertTrue((self.db / "linuwu_sense" / f"kernel-{release}-x86_64").is_dir())

    def test_failed_fallback_build_reports_recovery_and_continues(self):
        self.register("linuwu-sense")
        self.installed_kernel("linuwu-sense", "6.11-failed")
        self.installed_kernel("linuwu-sense", "6.12-fallback")
        (self.root / "dkms").rename(self.root / "working-dkms")
        self.stub("dkms", """[[ $1 != build || $7 != 6.11-failed ]] || exit 1
exec ./working-dkms "$@"
""")
        result = self.execute("make", "dkms-add", success=False)
        self.assertIn("sudo dkms install -m linuwu_sense -v 1.0 -k 6.11-failed", result.stderr)
        self.assertTrue((self.db / "linuwu_sense/kernel-6.12-fallback-x86_64").is_dir())

    def uninstall_stubs(self, state="not-found", fail_stop=False, failed_save=False):
        self.stub("sudo", f"""if [[ $1 == bash ]]; then exec "$@"; fi
echo "$*" >> privileged
case "$1 $2" in
    "systemctl show") echo {state} ;;
    "systemctl stop") exit {int(fail_stop)} ;;
    "systemctl is-failed") exit {int(not failed_save)} ;;
    "make dkms-remove") exec "$@" ;;
esac
""")
        return self.root / "privileged"

    def test_removal_preflight_precedes_all_changes(self):
        log = self.uninstall_stubs()
        script = Path("uninstall.sh").read_text().split("# Run main function")[0]
        script += """
check_root() { :; }
stop_service() { echo stop >> privileged; exit 1; }
main
"""
        menu = Path("setup.sh").read_text().split("# Start the installer")[0]
        menu += """
systemctl() { echo stop >> privileged; exit 1; }
CURRENT_VERSION=1.0
uninstall
"""
        old = self.register("linuwu-sense", "42.0")
        for version in ("42.0", "1.0"):
            if version == "1.0":
                (self.db / "linuwu-sense/42.0").rename(self.db / "linuwu-sense/1.0")
            for command in (("make", "uninstall"), ("bash", "-c", script), ("bash", "-c", menu)):
                result = self.execute(*command, success=False)
                self.assertIn("DKMS", result.stderr)
                self.assertFalse(log.exists())
                self.assertFalse(self.log.exists())
                self.assertEqual((old / "dkms.conf").read_text(), "UNTRUSTED")

    def test_removal_needs_no_headers(self):
        self.register("linuwu-sense")
        self.installed_kernel("linuwu-sense", "6.12-fallback", headers=False)
        self.uninstall_stubs()
        self.execute("make", "uninstall")
        self.assertIn("remove -m linuwu-sense", self.log.read_text())

    def test_uninstall_without_unit_is_repeatable(self):
        old = self.register("linuwu-sense")
        log = self.uninstall_stubs()
        for _ in range(2):
            self.execute("make", "uninstall")
            self.assertFalse(old.exists())
            self.assertNotIn("systemctl stop", log.read_text())
            self.assertNotIn("systemctl disable", log.read_text())

    def test_uninstall_inactive_unit_and_failed_stop(self):
        old = self.register("linuwu-sense")
        log = self.uninstall_stubs("loaded", fail_stop=True)
        self.execute("make", "uninstall", success=False)
        self.assertTrue(old.exists())
        self.assertNotIn("systemctl disable", log.read_text())
        self.assertNotIn("rm -f", log.read_text())
        self.uninstall_stubs("loaded", failed_save=True)
        self.execute("make", "uninstall", success=False)
        self.assertTrue(old.exists())
        self.assertNotIn("systemctl disable", log.read_text())
        self.uninstall_stubs("loaded")
        self.execute("make", "uninstall")
        self.assertIn("systemctl disable", log.read_text())
        self.assertFalse(old.exists())

    def test_remove_old_name(self):
        old = self.register("linuwu-sense", "1.0.0")
        self.execute("make", "dkms-remove")
        self.assertFalse(old.exists())
        self.assertFalse(self.current.exists())
        self.execute("bash", "./dkms-source.sh", "registered", success=False)

    def test_remove_historical_registrations(self):
        for name, version in (("linuwu-sense", "0.1.0"), ("linuwu_sense", "6.13"),
                              ("linuwu-sense", "25.701")):
            with self.subTest(name=name, version=version):
                old = self.register(name, version)
                self.execute("bash", "./dkms-source.sh", "registered")
                self.assertFalse(self.log.exists())
                self.execute("make", "dkms-remove")
                self.assertEqual(self.log.read_text().strip(),
                                 f"remove -m {name} -v {version} --all")
                self.log.unlink()
                self.assertFalse(old.exists())
                self.assertFalse((self.db / name / version / "source").is_symlink())

    def test_empty_database_and_malformed_metadata_are_distinct(self):
        def status():
            return self.execute("bash", "./dkms-source.sh", "registered", success=False)

        self.assertEqual(status().returncode, 1)
        self.execute("make", "dkms-remove")
        source = self.db / "linuwu_sense/1.0/source"
        source.mkdir(parents=True)
        self.assertEqual(status().returncode, 2)
        self.execute("make", "dkms-remove", success=False)
        self.assertTrue(source.is_dir())
        self.assertFalse(self.log.exists())

    def test_unknown_registration_blocks_removal(self):
        old = self.register("linuwu-sense", "42.0")
        result = self.execute("bash", "./dkms-source.sh", "registered", success=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn("42.0", result.stderr)
        self.execute("make", "dkms-remove", success=False)
        self.assertEqual((old / "dkms.conf").read_text(), "UNTRUSTED")
        self.assertFalse(self.log.exists())

    def test_uninstaller_checks_registration_errors(self):
        script, _ = Path("uninstall.sh").read_text().split("# Run main function")
        self.stub("lsmod", "exit 0")
        self.stub("systemctl", "exit 1")
        for action in ("remove_dkms", "verify_uninstallation"):
            self.execute("bash", "-c", script + "\n" + action)
        (self.db / "linuwu_sense/1.0/source").mkdir(parents=True)
        for action in ("remove_dkms", "verify_uninstallation"):
            self.execute("bash", "-c", script + "\n" + action, success=False)
        self.assertFalse(self.log.exists())

    def test_unknown_directory_survives_add_and_remove(self):
        self.current.mkdir()
        marker = self.current / "keep"
        marker.touch()
        self.execute("make", "dkms-add", success=False)
        self.execute("make", "dkms-remove")
        self.assertTrue(marker.exists())
        self.assertFalse(self.log.exists())

    def test_failed_add_can_be_retried_and_removed(self):
        (self.root / "dkms").rename(self.root / "working-dkms")
        self.stub("dkms", """[[ $1 == add && -d sources/$3-$5 ]] || exit 2
echo "$*" >> calls
exit 1
""")
        self.execute("make", "dkms-add", success=False)
        self.assertEqual(self.log.read_text().strip(), "add -m linuwu_sense -v 1.0")
        self.assertFalse(self.current.exists())
        (self.root / "working-dkms").replace(self.root / "dkms")
        self.execute("make", "dkms-add")
        self.assertTrue((self.db / "linuwu_sense/1.0/source").samefile(self.current))
        self.execute("make", "dkms-remove")
        self.assertFalse(self.current.exists())

    def test_failed_add_keeps_partial_registration(self):
        (self.root / "dkms").rename(self.root / "working-dkms")
        self.stub("dkms", './working-dkms "$@"\nexit 1')
        self.execute("make", "dkms-add", success=False)
        self.assertTrue((self.db / "linuwu_sense/1.0/source").samefile(self.current))

    def test_failed_add_leaves_replacement_directory_alone(self):
        self.stub("dkms", """mv "sources/$3-$5" saved
mkdir "sources/$3-$5"
touch "sources/$3-$5/keep"
exit 1
""")
        self.execute("make", "dkms-add", success=False)
        self.assertTrue((self.current / "keep").exists())

    def test_bad_link_aborts_before_modification(self):
        existing = self.register("linuwu_sense")
        link = self.db / "linuwu-sense/1.0/source"
        link.parent.mkdir(parents=True)
        link.symlink_to(existing)
        self.execute("make", "dkms-add", success=False)
        self.assertEqual((existing / "dkms.conf").read_text(), "UNTRUSTED")
        self.assertFalse(self.log.exists())

    def test_failed_install_keeps_old_tree(self):
        existing = self.register("linuwu_sense")
        self.stub("install", "exit 1")
        self.execute("make", "dkms-add", success=False)
        self.assertEqual((existing / "dkms.conf").read_text(), "UNTRUSTED")
        self.assertFalse(self.log.exists())

    def test_interrupted_replacement_restores_registered_source(self):
        existing = self.register("linuwu-sense")
        self.stub("mv", """/usr/bin/mv "$@"
if [[ ${!#} == */old ]]; then
    kill -TERM "$PPID"
fi
""")
        self.execute("make", "dkms-add", success=False)
        self.assertFalse(self.log.exists())
        link = self.db / "linuwu-sense/1.0/source"
        self.assertEqual(os.readlink(link), str(existing))
        self.assertEqual((link / "dkms.conf").read_text(), "UNTRUSTED")
        self.assertEqual(list(self.sources.iterdir()), [existing])

    def test_failed_restore_reports_retained_backup(self):
        self.register("linuwu_sense")
        self.stub("mv", """[[ ${!#} == */old ]] || exit 1
exec /usr/bin/mv "$@"
""")
        result = self.execute("make", "dkms-add", success=False)
        self.assertFalse(self.log.exists())
        backup, = self.sources.glob(".linuwu.*/old")
        self.assertEqual((backup / "dkms.conf").read_text(), "UNTRUSTED")
        self.assertIn(str(backup), result.stderr)
