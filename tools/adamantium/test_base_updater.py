# SPDX-License-Identifier: BSD-2-Clause
"""Keep upstream binary upgrades out of Adamantium images and source installs."""

from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
RETIRE = ROOT / "tools/build/retire-freebsd-update.sh"
ORIGINAL = ROOT / "usr.sbin/freebsd-update/freebsd-update.sh"


class BaseUpdater(unittest.TestCase):
    def test_base_build_excludes_updater_but_keeps_abi_tools(self):
        options = (ROOT / "share/mk/src.opts.mk").read_text()
        self.assertIn("BROKEN_OPTIONS+=FREEBSD_UPDATE", options)
        self.assertIn("MK_FREEBSD_UPDATE=yes", options)
        commands = (ROOT / "usr.sbin/Makefile").read_text()
        self.assertNotRegex(commands, r"(?m)^SUBDIR.*\bfreebsd-update\b")
        self.assertIn(RETIRE.name, commands)
        self.assertNotIn("usr.sbin/freebsd-update",
                         (ROOT / "targets/pseudo/userland/Makefile.depend").read_text())
        self.assertIn("freebsd-version", (ROOT / "bin/Makefile").read_text())
        self.assertRegex(commands, r"(?m)^SUBDIR.*\bpkg\b")
        self.assertNotIn("freebsd-update", (ROOT / "etc/mtree/BSD.var.dist").read_text())
        obsolete = (ROOT / "tools/build/mk/OptionalObsoleteFiles.inc").read_text()
        self.assertNotRegex(obsolete, r"(?m)^OLD_FILES\+=\s*(?:etc/freebsd-update.conf|usr/sbin/freebsd-update)$")

    def test_upgrade_retains_configuration_state_and_local_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            command = ["sh", RETIRE, root, ORIGINAL]
            updater = root / "usr/sbin/freebsd-update"
            updater.parent.mkdir(parents=True)
            config = root / "etc/freebsd-update.conf"
            state = root / "var/db/freebsd-update/history"
            for path in (config, state):
                path.parent.mkdir(parents=True)
                path.write_text("local\n")
            shutil.copyfile(ORIGINAL, updater)
            subprocess.run(command, check=True)
            self.assertFalse(updater.exists())
            subprocess.run(command, check=True)
            updater.write_text("custom\n")
            self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0)
            self.assertEqual(updater.read_text(), "custom\n")
            updater.unlink()
            updater.symlink_to(ORIGINAL)
            self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0)
            self.assertTrue(updater.is_symlink())
            for path in (config, state):
                self.assertEqual(path.read_text(), "local\n")

    def test_installed_defaults_are_separate_from_installer_repositories(self):
        for branch in ("latest", "quarterly", "quarterly-release"):
            with self.subTest(branch=branch):
                text = (ROOT / "usr.sbin/pkg" / ("FreeBSD.conf." + branch)).read_text()
                settings = dict(re.findall(r"^(FreeBSD-[\w-]+): \{\n(?:  .*\n)*?"
                                           r"  enabled: (yes|no)\n\}", text, re.M))
                self.assertEqual(settings, {"FreeBSD-ports": "yes", "FreeBSD-ports-kmods": "yes",
                                            "FreeBSD-base": "no"})
        self.assertIn("enabled: yes", (ROOT / "usr.sbin/bsdinstall/FreeBSD-base.conf.in").read_text())
        self.assertIn("--repo-conf-dir", (ROOT / "usr.sbin/bsdinstall/scripts/pkgbase.in").read_text())

    def test_cloud_and_source_installs_do_not_upgrade_the_base(self):
        for profile in (ROOT / "release/tools").glob("*.conf"):
            with self.subTest(profile=profile.name):
                self.assertNotRegex(profile.read_text(), r"freebsd[-_]update|firstboot[-_]pkg[-_]upgrade")
        self.assertNotIn("BE_PKG", (ROOT / "tools/build/beinstall.sh").read_text())
