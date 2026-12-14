"""Exercise installer entry points with disposable modules, service and boot files."""
import os
from pathlib import Path

from test_dkms import InstallerFixture


class SetupTests(InstallerFixture):
    def setUp(self):
        super().setUp()
        self.live_installer()
        build = self.root / "modules" / os.uname().release / "build"
        build.mkdir(parents=True)
        (build / "Makefile").touch()
        self.active = self.root / "active"
        self.enabled = self.root / "enabled"
        for name in ("setup", "install", "uninstall"):
            script = Path(f"{name}.sh").read_text()
            script = script.split("# Start the installer" if name == "setup" else "# Run main function")[0]
            script = script.replace("/etc/", "etc/").replace("/usr/local/", "usr/local/")
            script += """
check_root() { :; }
check_dependencies() { :; }
backup_existing() { :; }
setup_permissions() { :; }
verify_installation() { :; }
remove_manual_installation() { :; }
cleanup_user_groups() { :; }
lsmod() { if [[ -d loaded/linuwu_sense ]]; then echo linuwu_sense; fi; }
"""
            if name == "setup":
                script += """
pause() { :; }
is_module_installed() { [[ -d loaded/linuwu_sense ]]; }
get_name_and_version
case $1 in
    install) perform_install false false || exit 1 ;;
    update) perform_install false true || exit 1 ;;
    remove) uninstall || exit 1 ;;
esac
"""
            else:
                script += "main\n"
            (self.root / f"{name}.sh").write_text(script)

    def simulate_update(self):
        self.register("linuwu_sense")
        self.bound.mkdir(parents=True)
        self.active.touch()
        self.enabled.touch()
        for path in (self.blacklist, self.autoload, self.unit, self.helper):
            path.write_text("original")

    def test_upgrade_recovers_the_actual_running_build_before_reload(self):
        self.simulate_update()
        running = os.uname().release
        active = self.installed_kernel("linuwu_sense", running)
        fallback = self.installed_kernel("linuwu_sense", "6.12-fallback")
        artifact = "module/linuwu_sense.ko.zst"
        disk = self.root / "modules" / running / "updates/dkms/linuwu_sense.ko.zst"
        (self.root / "modprobe").rename(self.root / "working-modprobe")
        self.stub("modprobe", """if [[ $1 == linuwu_sense ]]; then
    version=$(cat "modules/$(uname -r)/updates/dkms/linuwu_sense.ko.zst")
    echo "loading $version" >> calls
    if [[ -f reject-new && $version == replacement ]]; then
        mkdir -p loaded/linuwu_sense
        exit 0
    fi
fi
exec ./working-modprobe "$@"
""")
        for fault, command in (("fault-save", ("make", "install")),
                               ("busy", ("bash", "install.sh")),
                               ("reject-new", ("bash", "setup.sh", "update")),
                               ("autoload", ("make", "install"))):
            with self.subTest(fault=fault):
                marker = self.root / fault
                marker.touch()
                if fault == "autoload":
                    self.autoload.unlink()
                    self.autoload.parent.rmdir()
                result = self.execute(*command, success=False)
                self.assertEqual(disk.read_text(), "original")
                self.assertEqual((active / artifact).read_text(), "original")
                self.assertEqual((fallback / artifact).read_text(), "replacement\n")
                self.assertTrue(self.bound.is_dir())
                self.assertEqual(self.blacklist.read_text(), "original")
                self.assertNotIn("recovery incomplete", result.stderr)
                calls = self.log.read_text()
                self.assertIn(f"uninstall -m linuwu_sense -v 1.0 -k {running}", calls)
                if fault in ("reject-new", "autoload"):
                    self.assertLess(calls.index(f"depmod -a {running}"), calls.index("loading original"))
                if fault == "fault-save":
                    self.assertFalse(self.active.exists())
                    (self.root / "failed").unlink()
                    self.active.touch()
                else:
                    self.assertTrue(self.active.exists())
                if fault == "autoload":
                    self.autoload.parent.mkdir()
                marker.unlink()
                self.log.unlink()
        self.execute("make", "install")
        self.assertEqual(disk.read_text(), "replacement\n")
        self.assertFalse((self.db / ".linuwu_sense-pending").exists())

    def test_failed_module_index_recovery_keeps_backup_and_uses_stock(self):
        self.simulate_update()
        self.installed_kernel("linuwu_sense", os.uname().release)
        self.stub("depmod", "exit 1")
        (self.root / "fault-install-state").touch()
        result = self.execute("make", "install", success=False)
        self.assertIn("Recovery failed for", result.stderr)
        self.assertIn("Driver recovery incomplete", result.stderr)
        self.assertTrue(self.stock.is_dir())
        self.assertFalse(self.active.exists())
        self.assertEqual(self.log.read_text().count("modprobe linuwu_sense"), 1)
        self.assertTrue(list(self.sources.glob(".linuwu.*/saved/*/files/*")))

    def test_partial_upgrades_fail(self):
        for failure in ("install-state", "daemon-reload", "enable", "start",
                        "is-active", "blacklist", "autoload"):
            with self.subTest(failure=failure):
                fault = self.root / f"fault-{failure}"
                fault.touch()
                if failure in ("blacklist", "autoload"):
                    getattr(self, failure).parent.rmdir()
                result = self.execute("bash", "setup.sh", "update", success=False)
                self.assertNotIn("successfully", result.stdout)
                self.assertIn({"install-state": "service files", "is-active": "not active",
                               "autoload": "modules-load.d"}.get(failure, failure), result.stderr)
                for path in (self.blacklist, self.autoload, self.unit, self.helper,
                             self.driver, self.active, self.enabled):
                    self.assertFalse(path.exists(), path)
                if failure == "enable":
                    self.assertNotIn("start ", self.log.read_text())
                if failure in ("blacklist", "autoload"):
                    getattr(self, failure).parent.mkdir()
                self.log.unlink()
                fault.unlink()

    def test_install_update_and_repeat_removal(self):
        for install, update, remove in (
                (("make", "install"), ("make", "install"), ("make", "uninstall")),
                (("bash", "install.sh"), ("bash", "install.sh"), ("bash", "uninstall.sh")),
                (("bash", "setup.sh", "install"), ("bash", "setup.sh", "update"),
                 ("bash", "setup.sh", "remove"))):
            with self.subTest(entry=install):
                for command in (install, update):
                    self.execute(*command)
                    self.assertTrue(self.bound.is_dir())
                    self.assertTrue(self.active.exists())
                    self.assertTrue(self.enabled.exists())
                    self.assertEqual(self.blacklist.read_text(), "blacklist acer_wmi\n")
                    self.assertEqual(self.autoload.read_text(), "linuwu_sense\n")
                for _ in range(2):
                    self.execute(*remove)
                    for path in (self.driver, self.active, self.enabled, self.current,
                                 self.blacklist, self.autoload, self.unit, self.helper):
                        self.assertFalse(path.exists(), path)
                    self.assertTrue(self.stock.is_dir())

    def test_stop_and_save_failures_leave_driver_and_files_intact(self):
        self.simulate_update()
        for failure in ("stop", "save"):
            fault = self.root / f"fault-{failure}"
            fault.touch()
            for command in (("make", "install"), ("bash", "install.sh"), ("bash", "setup.sh", "update"),
                            ("make", "uninstall"), ("bash", "uninstall.sh"), ("bash", "setup.sh", "remove")):
                with self.subTest(failure=failure, entry=command):
                    self.active.touch()
                    (self.root / "failed").unlink(missing_ok=True)
                    self.execute(*command, success=False)
                    log = self.log.read_text()
                    self.assertIn("stop linuwu_sense.service", log)
                    for action in ("rmmod", "start ", "disable ", "install-state", "dkms-remove"):
                        self.assertNotIn(action, log)
                    self.assertTrue(self.bound.is_dir())
                    self.assertTrue(self.current.exists())
                    for path in (self.blacklist, self.autoload, self.unit, self.helper):
                        self.assertEqual(path.read_text(), "original")
                    self.log.unlink()
            fault.unlink()

    def test_busy_module_aborts_menu_update_and_all_removals(self):
        self.simulate_update()
        (self.root / "busy").touch()
        for command in (("bash", "setup.sh", "update"), ("bash", "setup.sh", "remove"),
                        ("bash", "uninstall.sh"), ("make", "uninstall")):
            with self.subTest(entry=command):
                result = self.execute(*command, success=False)
                self.assertIn("Could not unload", result.stderr)
                self.assertNotIn("completed successfully", result.stdout)
                self.assertTrue(self.active.exists())
                self.assertTrue(self.enabled.exists())
                self.assertTrue(self.current.exists())
                self.assertTrue(self.bound.is_dir())
                self.assertNotIn("dkms-remove", self.log.read_text())
                self.assertEqual(self.blacklist.read_text(), "original")

    def test_unbound_module_restores_stock_before_committing_boot_files(self):
        self.stock.mkdir(parents=True)
        (self.root / "unbound").touch()
        result = self.execute("bash", "setup.sh", "update", success=False)
        self.assertIn("bind", result.stderr)
        self.assertTrue(self.stock.is_dir())
        for path in (self.driver, self.blacklist, self.autoload, self.unit, self.helper):
            self.assertFalse(path.exists())

    def test_failed_stock_load_aborts_removal_and_restores_service(self):
        self.simulate_update()
        (self.root / "fault-load-acer_wmi").touch()
        self.execute("bash", "setup.sh", "remove", success=False)
        for path in (self.bound, self.active, self.enabled, self.current):
            self.assertTrue(path.exists(), path)
        for path in (self.blacklist, self.autoload, self.unit, self.helper):
            self.assertEqual(path.read_text(), "original")

    def test_failed_boot_write_restores_running_service_and_files(self):
        self.simulate_update()
        self.autoload.unlink()
        self.autoload.parent.rmdir()
        self.execute("make", "install", success=False)
        for path in (self.bound, self.active, self.enabled):
            self.assertTrue(path.exists(), path)
        for path in (self.blacklist, self.unit, self.helper):
            self.assertEqual(path.read_text(), "original")
        self.assertFalse(self.autoload.exists())

    def test_legacy_stop_unloads_module_and_rollback_restores_service(self):
        self.simulate_update()
        (self.root / "legacy").touch()
        (self.root / "fault-install-state").touch()
        self.execute("bash", "./activate-driver.sh", success=False)
        self.assertTrue(self.bound.is_dir())
        self.assertTrue(self.active.exists())
        self.assertTrue(self.enabled.exists())
        for path in (self.blacklist, self.autoload, self.unit, self.helper):
            self.assertEqual(path.read_text(), "original")

    def test_incomplete_rollback_reports_missing_driver_and_avoids_stale_restore(self):
        self.simulate_update()
        (self.root / "fault-load-linuwu_sense").touch()
        result = self.execute("bash", "./activate-driver.sh", success=False)
        self.assertIn("incomplete", result.stderr)
        self.assertFalse(self.active.exists())
        self.assertTrue(self.stock.exists())
        self.assertEqual(self.blacklist.read_text(), "original")
