"""Exercise the actual installer in a disposable tree, without root or DKMS."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class InstallerFixture(unittest.TestCase):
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
        for file in ("Makefile", "dkms.conf", "src/linuwu_sense.c"):
            (self.root / file).parent.mkdir(exist_ok=True)
            shutil.copyfile(file, self.root / file)
        self.stub("install", """[[ $1 == -d ]] && { directory=-d; shift; }
[[ $1 == -o && $2 == root && $3 == -g && $4 == root ]] || exit 1
shift 4
exec /usr/bin/install ${directory:-} "$@"
""")
        self.stub("depmod", 'echo "depmod $*" >> calls')
        self.stub("dkms", """echo "$*" >> calls
if [[ $1 == remove ]]; then
    for conf in sources/*/dkms.conf; do
        ! grep -q UNTRUSTED "$conf" || exit 1
    done
    grep -Fxq "PACKAGE_NAME=\\"$3\\"" "sources/$3-$5/dkms.conf"
    grep -Fxq "PACKAGE_VERSION=\\"$5\\"" "sources/$3-$5/dkms.conf"
    for link in "db/$3"/kernel-*; do
        if [[ -L $link && $(readlink "$link") == "$5/"* ]]; then
            release=$(readlink "$link")
            release=${release#*/}
            release=${release%/*}
            file="modules/$release/updates/dkms/linuwu_sense.ko.zst"
            if [[ -f $file ]]; then unlink "$file"; fi
            unlink "$link"
        fi
    done
    unlink "db/$3/$5/source"
    python3 -c 'import shutil, sys; shutil.rmtree(sys.argv[1])' "db/$3/$5"
elif [[ $1 == add ]]; then
    mkdir -p "db/$3/$5"
    ln -s "$PWD/sources/$3-$5" "db/$3/$5/source"
elif [[ $1 == uninstall ]]; then
    [[ $6 == -k && -L db/$3/kernel-$7-x86_64 ]]
    unlink "modules/$7/updates/dkms/linuwu_sense.ko.zst"
    unlink "db/$3/kernel-$7-x86_64"
elif [[ $1 == install ]]; then
    [[ -L db/$3/$5/source && $6 == -k && -f modules/$7/build/Makefile ]]
    mkdir -p "db/$3/$5/$7/x86_64/module"
    mkdir -p "modules/$7/updates/dkms"
    echo replacement > "db/$3/$5/$7/x86_64/module/linuwu_sense.ko.zst"
    cp "db/$3/$5/$7/x86_64/module/linuwu_sense.ko.zst" "modules/$7/updates/dkms/"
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
        env = dict(os.environ, PATH=f"{self.root}:/usr/bin:/bin", TMPDIR=str(self.root))
        result = subprocess.run(args, cwd=self.root, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, success, result.stderr)
        return result

    def stage_activation(self):
        script = Path("activate-driver.sh").read_text()
        (self.root / "activate-driver.sh").write_text(
            script.replace("/sys/module/", "loaded/").replace("/etc/", "etc/")
            .replace("/usr/local/", "usr/local/"))
        self.blacklist = self.root / "etc/modprobe.d/blacklist-acer_wmi.conf"
        self.autoload = self.root / "etc/modules-load.d/linuwu_sense.conf"
        self.unit = self.root / "etc/systemd/system/linuwu_sense.service"
        self.helper = self.root / "usr/local/lib/linuwu-sense/state.py"
        self.driver = self.root / "loaded/linuwu_sense"
        self.bound = self.driver / "drivers/platform:acer-wmi/acer-wmi"
        self.stock = self.root / "loaded/acer_wmi"
        for path in (self.blacklist, self.autoload, self.unit, self.helper):
            path.parent.mkdir(parents=True, exist_ok=True)
        self.stub("make", """if [[ $1 == install-state ]]; then
    echo install-state >> calls
    echo new > usr/local/lib/linuwu-sense/state.py
    [[ ! -e fault-install-state ]] || exit 1
    echo new > etc/systemd/system/linuwu_sense.service
    exit 0
fi
exec /usr/bin/make "$@"
""")
        self.stub("sleep", "exit 0")
        self.stub("modprobe", """echo "modprobe $*" >> calls
echo "modprobe $*" >> reloads
[[ ! -e fault-load-$1 ]] || exit 1
mkdir -p "loaded/$1"
if [[ $1 == linuwu_sense && ! -e unbound ]]; then
    mkdir -p "loaded/$1/drivers/platform:acer-wmi/acer-wmi"
fi
""")
        self.stub("rmmod", """echo "rmmod $*" >> calls
[[ ! -e busy ]] || exit 1
python3 -c 'import shutil,sys; shutil.rmtree(sys.argv[1])' "loaded/$1"
""")
        self.stub("systemctl", """echo "$*" >> calls
[[ ! -e fault-$1 ]] || exit 1
case $1 in
    show) if [[ -f active || -f etc/systemd/system/linuwu_sense.service ]]; then
              echo loaded
          else echo not-found; fi ;;
    is-active) [[ -f active ]] ;;
    is-failed) [[ -f failed ]] ;;
    is-enabled) [[ -f enabled ]] ;;
    enable) touch enabled ;;
    disable) if [[ -f enabled ]]; then unlink enabled; fi ;;
    stop) if [[ -f active ]]; then
              unlink active
              if [[ -f fault-save ]]; then touch failed; fi
              if [[ -f legacy ]]; then rmmod linuwu_sense; fi
          fi ;;
    start) touch active ;;
esac
""")

    def live_installer(self):
        self.stage_activation()
        makefile = self.root / "Makefile"
        makefile.write_text(makefile.read_text().replace("KDIR  := /lib/modules", "KDIR  := modules"))
        self.stub("sudo", """echo "$*" >> calls
case "$1 $2" in
    "bash ./dkms-source.sh"|"bash ./activate-driver.sh"|"make dkms-remove") exec "$@" ;;
    "rm -f")
        for path in "${@:3}"; do
            case "$path" in
                /etc/*|/usr/local/*) if [[ -f .$path ]]; then unlink ".$path"; fi ;;
            esac
        done ;;
esac
""")

    def installed_kernel(self, name, release, headers=True):
        target = Path("1.0") / release / "x86_64"
        (self.db / name / target / "module").mkdir(parents=True)
        active = self.db / name / f"kernel-{release}-x86_64"
        active.symlink_to(target)
        artifact = active / "module/linuwu_sense.ko.zst"
        artifact.write_text("original")
        dest = self.root / "modules" / release / "updates/dkms"
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(artifact, dest / artifact.name)
        if headers:
            build = self.root / "modules" / release / "build"
            build.mkdir(parents=True, exist_ok=True)
            (build / "Makefile").touch()
        return active


class InstallTests(InstallerFixture):
    def test_fresh_registration(self):
        self.execute("make", "dkms-add")
        self.assertEqual(self.log.read_text().strip(), "add -m linuwu_sense -v 1.0")
        expected = {"Makefile": 0o644, "dkms.conf": 0o644,
                    "src/linuwu_sense.c": 0o644}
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

    def test_failed_upgrade_restores_installed_artifacts_before_retry(self):
        self.live_installer()
        self.register("linuwu_sense")
        running = os.uname().release
        fallback = "6.12-fallback"
        links = [self.installed_kernel("linuwu_sense", k) for k in (running, fallback)]
        (self.root / "loaded/linuwu_sense").mkdir(parents=True)
        self.blacklist.write_text("blacklist acer_wmi\n")
        self.autoload.write_text("linuwu_sense\n")
        (self.root / "dkms").rename(self.root / "working-dkms")
        for failure in ("add", "build", "install", "after-install"):
            with self.subTest(failure=failure):
                self.stub("dkms", f"""[[ $1 != {failure} ]] || exit 10
./working-dkms "$@"
[[ $1 != install || {failure} != after-install ]]
""")
                result = self.execute("make", "install", success=False)
                self.assertIn("Restored", result.stderr)
                for release, link in zip((running, fallback), links):
                    self.assertTrue(link.is_dir())
                    self.assertEqual((link / "module/linuwu_sense.ko.zst").read_text(), "original")
                    disk = self.root / "modules" / release / "updates/dkms/linuwu_sense.ko.zst"
                    self.assertEqual(disk.read_text(), "original")
                    self.assertIn(f"depmod -a {release}", self.log.read_text())
                self.assertEqual(self.blacklist.read_text(), "blacklist acer_wmi\n")
                self.assertEqual(self.autoload.read_text(), "linuwu_sense\n")
                self.assertFalse((self.root / "reloads").exists())
        self.stub("dkms", 'exec ./working-dkms "$@"')
        self.execute("make", "dkms-add")
        for link in links:
            self.assertEqual((link / "module/linuwu_sense.ko.zst").read_text(), "replacement\n")

    def test_shell_upgrade_leaves_registered_module_for_snapshot(self):
        self.register("linuwu_sense")
        self.installed_kernel("linuwu_sense", os.uname().release)
        module = (self.root / "modules" / os.uname().release /
                  "kernel/drivers/platform/x86/linuwu_sense.ko")
        module.parent.mkdir(parents=True)
        module.write_text("original")
        script = Path("install.sh").read_text().split("# Run main function")[0]
        script = script.replace("/lib/modules/", "modules/")
        self.execute("bash", "-c", script + "\nread() { REPLY=y; }\nbackup_existing")
        self.assertEqual(module.read_text(), "original")

    def test_uninstall_cancels_pending_only_migration(self):
        self.db.mkdir()
        pending = self.db / ".linuwu_sense-pending"
        shell, _ = Path("uninstall.sh").read_text().split("# Run main function")
        menu, _ = Path("setup.sh").read_text().split("# Start the installer")
        self.uninstall_stubs()
        for command in (("make", "uninstall"), ("bash", "-c", shell + "\nremove_dkms"),
                        ("bash", "-c", menu + "\nuninstall")):
            with self.subTest(command=command[:2]):
                pending.write_text("obsolete-release\n")
                for _ in range(2):
                    self.execute(*command)
                    self.assertFalse(pending.exists())
                self.execute("bash", "./dkms-source.sh", "check")

    def test_failed_depmod_retains_recovery_files(self):
        self.register("linuwu-sense")
        self.installed_kernel("linuwu-sense", "6.12-fallback")
        (self.root / "dkms").rename(self.root / "working-dkms")
        self.stub("dkms", '[[ $1 != add ]] || exit 1\nexec ./working-dkms "$@"')
        self.stub("depmod", "exit 1")
        result = self.execute("make", "dkms-add", success=False)
        backup, = self.sources.glob(".linuwu.*/saved/6.12-fallback")
        self.assertIn(f"Backup retained at {backup}", result.stderr)
        self.assertEqual((backup / "files/updates/dkms/linuwu_sense.ko.zst").read_text(),
                         "original")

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

    def test_busy_module_aborts_both_installers_and_restores_service(self):
        self.live_installer()
        driver = self.root / "loaded/linuwu_sense"
        driver.mkdir(parents=True)
        (self.root / "active").touch()
        build = self.root / "modules" / os.uname().release / "build"
        build.mkdir(parents=True)
        (build / "Makefile").touch()
        self.stub("rmmod", "exit 1")
        script = Path("install.sh").read_text().split("# Run main function")[0]
        (self.root / "install.sh").write_text(script + """
check_root() { :; }
check_dependencies() { :; }
backup_existing() { :; }
setup_permissions() { :; }
verify_installation() { :; }
main
""")
        for command in (("make", "install"), ("bash", "./install.sh")):
            result = self.execute(*command, success=False)
            self.assertIn("Could not unload linuwu_sense", result.stderr)
            calls = self.log.read_text()
            self.assertIn("stop linuwu_sense.service", calls)
            self.assertIn("start linuwu_sense.service", calls)
            self.assertNotIn("install-state", calls)
            self.assertFalse((self.root / "reloads").exists())
            self.assertFalse(self.blacklist.exists())
            self.log.unlink()
        driver.rmdir()
        self.execute("bash", "./install.sh")
        self.assertIn("install-state", self.log.read_text())
        self.assertTrue(driver.is_dir())

    def test_failed_first_install_keeps_stock_driver(self):
        self.live_installer()
        stock = self.root / "loaded/acer_wmi"
        stock.mkdir(parents=True)
        result = self.execute("make", "install", success=False)
        self.assertIn("Missing kernel headers", result.stderr)
        self.assertFalse(self.log.exists())

        build = self.root / "modules" / os.uname().release / "build"
        build.mkdir(parents=True)
        (build / "Makefile").touch()
        (self.root / "dkms").rename(self.root / "working-dkms")
        for command in ("build", "install"):
            self.stub("dkms", f'[[ $1 != {command} ]] || exit 10\nexec ./working-dkms "$@"')
            self.execute("make", "install", success=False)
            self.assertNotIn("is-active", self.log.read_text())
            self.assertTrue(stock.exists())
            self.assertFalse(self.blacklist.exists())
            self.assertFalse(self.autoload.exists())

        (self.root / "working-dkms").replace(self.root / "dkms")
        (self.root / "modprobe").rename(self.root / "working-modprobe")
        self.stub("modprobe", '[[ $1 != linuwu_sense ]] || exit 1\nexec ./working-modprobe "$@"')
        self.blacklist.write_text("original")
        (self.root / "active").touch()
        self.execute("make", "install", success=False)
        self.assertTrue(stock.exists())
        self.assertEqual(self.blacklist.read_text(), "original")
        self.assertFalse(self.autoload.exists())
        self.assertIn("start linuwu_sense.service", self.log.read_text())
        self.assertNotIn("install-state", self.log.read_text())

    def test_failed_boot_write_restores_stock_driver_and_policy(self):
        self.live_installer()
        stock = self.root / "loaded/acer_wmi"
        stock.mkdir(parents=True)
        self.blacklist.write_text("original")
        self.autoload.parent.rmdir()
        self.execute("bash", "./activate-driver.sh", success=False)
        self.assertEqual(self.blacklist.read_text(), "original")
        self.assertTrue(stock.exists())
        self.assertFalse((self.root / "loaded/linuwu_sense").exists())

    def test_full_install_reloads_only_the_running_driver(self):
        self.register("linuwu-sense")
        self.installed_kernel("linuwu-sense", os.uname().release)
        self.installed_kernel("linuwu-sense", "6.12-fallback")
        self.live_installer()
        self.execute("make", "install")
        self.assertEqual((self.root / "reloads").read_text().splitlines(),
                         ["modprobe linuwu_sense"])
        for release in (os.uname().release, "6.12-fallback"):
            self.assertTrue((self.db / "linuwu_sense" / f"kernel-{release}-x86_64").is_dir())
            for action in ("build", "install"):
                call = f"{action} -m linuwu_sense -v 1.0 -k {release}"
                self.assertEqual(self.log.read_text().splitlines().count(call), 1)

    def test_failed_fallback_build_reports_recovery_and_continues(self):
        self.register("linuwu-sense")
        self.installed_kernel("linuwu-sense", "6.11-failed")
        self.installed_kernel("linuwu-sense", "6.12-fallback")
        (self.root / "dkms").rename(self.root / "working-dkms")
        self.stub("dkms", """[[ $1 != build || $7 != 6.11-failed ]] || exit 1
exec ./working-dkms "$@"
""")
        result = self.execute("make", "dkms-add", success=False)
        self.assertIn("Restored previous installation for 6.11-failed", result.stderr)
        self.assertIn("sudo make install", result.stderr)
        self.assertTrue((self.db / "linuwu-sense/kernel-6.11-failed-x86_64").is_dir())
        self.assertTrue((self.db / "linuwu_sense/kernel-6.12-fallback-x86_64").is_dir())

    def uninstall_stubs(self, state="not-found", fail_stop=False, failed_save=False):
        self.stage_activation()
        self.stub("sudo", """if [[ $1 == bash ]]; then exec "$@"; fi
echo "$*" >> privileged
if [[ $1 == make && $2 == dkms-remove ]]; then exec "$@"; fi
""")
        self.stub("systemctl", f"""echo "systemctl $*" >> privileged
case $1 in
    show) echo {state} ;;
    is-active|is-enabled) exit 1 ;;
    stop) exit {int(fail_stop)} ;;
    is-failed) exit {int(not failed_save)} ;;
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

    def test_make_uninstall_preserves_shared_permission_policy(self):
        self.stub("getent", """if [[ $1 == group ]]; then
    echo linuwu_sense:x:1234:alice,bob
else
    exec /usr/bin/getent "$@"
fi
""")
        self.stub("sudo", """echo "$*" >> privileged
if [[ $1 == systemctl && $2 == show ]]; then echo not-found; fi
""")
        self.execute("make", "uninstall")
        calls = (self.root / "privileged").read_text()
        self.assertIn("make dkms-remove", calls)
        for action in ("groupdel", "gpasswd", "/etc/tmpfiles.d/linuwu_sense.conf"):
            self.assertNotIn(action, calls)

    def test_unknown_directory_survives_add_and_remove(self):
        self.current.mkdir()
        marker = self.current / "keep"
        marker.touch()
        self.execute("make", "dkms-add", success=False)
        self.execute("make", "dkms-remove")
        self.assertTrue(marker.exists())
        self.assertFalse(self.log.exists())

    def test_retry_migration_after_add_failure(self):
        running = os.uname().release
        fallback = "6.12-fallback"
        self.register("linuwu-sense")
        for release in (running, fallback):
            self.installed_kernel("linuwu-sense", release)
        self.live_installer()
        (self.root / "dkms").rename(self.root / "working-dkms")
        for failure in ("before", "after", "rebuild"):
            self.stub("dkms", f"""failure={failure}
[[ $failure != before || $1 != add ]] || exit 1
[[ $failure != rebuild || $1 != build || $7 != {fallback} ]] || exit 1
./working-dkms "$@"
[[ $failure != after || $1 != add ]]
""")
            self.execute("make", "install", f"KDIR=modules/{running}/build", success=False)
            pending = self.db / ".linuwu_sense-pending"
            self.assertEqual(set(pending.read_text().splitlines()), {running, fallback})
            self.stub("dkms", 'exec ./working-dkms "$@"')
            self.execute("make", "install", f"KDIR=modules/{running}/build")
            self.assertFalse(pending.exists())
            for release in (running, fallback):
                self.assertTrue((self.db / "linuwu_sense" / f"kernel-{release}-x86_64").is_dir())

    def test_invalid_pending_release_blocks_add_but_allows_removal(self):
        self.register("linuwu-sense")
        pending = self.db / ".linuwu_sense-pending"
        pending.write_text("../invalid\n")
        self.execute("make", "dkms-add", success=False)
        self.assertFalse(self.log.exists())
        self.execute("make", "dkms-remove")
        self.assertFalse(pending.exists())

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
