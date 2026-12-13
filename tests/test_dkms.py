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
    unlink "db/$3/$5/source"
elif [[ $1 == add ]]; then
    mkdir -p "db/$3/$5"
    ln -s "$PWD/sources/$3-$5" "db/$3/$5/source"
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
