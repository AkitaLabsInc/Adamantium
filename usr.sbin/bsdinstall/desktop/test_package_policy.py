# SPDX-License-Identifier: BSD-2-Clause
"""Exercise repository isolation and the PackageKit policy without changing the host."""

from pathlib import Path
import subprocess
import tempfile
import unittest

import beupdate


HERE = Path(__file__).resolve().parent
PORTS = "usr/local/etc/adamantium/ports"
OVERRIDE = "usr/local/etc/pkg/repos/zz-Adamantium.conf"
RULE = "usr/local/etc/polkit-1/rules.d/10-adamantium-packages.rules"


class PackagePolicy(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.stamp = self.root / "usr/share/misc/adamantium-release"
        self.stamp.parent.mkdir(parents=True)
        self.stamp.write_text("0.1.0-dev.23 preview R23 16.0-CURRENT 1600033 amd64 main latest " + "1" * 40 + "\n")

    def install(self, success=True):
        proc = subprocess.run(["sh", HERE / "install-package-policy.sh", self.root],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode == 0, success, proc.stderr)

    def test_install_and_repeat(self):
        vendor = self.root / "etc/pkg/FreeBSD.conf"
        local = (self.root / OVERRIDE).with_name("FreeBSD.conf")
        for file in vendor, local:
            file.parent.mkdir(parents=True)
            file.write_text("local settings\n")
        self.install()
        self.install()
        for file in vendor, local:
            self.assertEqual(file.read_text(), "local settings\n")
        disabled = (self.root / OVERRIDE).read_text()
        self.assertIn("FreeBSD-base: { enabled: no }", disabled)
        self.assertIn("FreeBSD-ports-kmods: { enabled: no }", disabled)
        self.assertNotIn("FreeBSD-ports:", disabled)
        catalog = (self.root / PORTS / "FreeBSD.conf").read_text()
        self.assertIn("FreeBSD-ports:", catalog)
        self.assertIn("pkg+https://pkg.FreeBSD.org/${ABI}/latest", catalog)
        self.assertIn('signature_type: "fingerprints"', catalog)
        self.assertIn('fingerprints: "/usr/share/keys/pkg"', catalog)
        self.assertEqual((self.root / RULE).read_bytes(), (HERE / "adamantium-packages.rules").read_bytes())

    def test_branch_comes_from_stamp(self):
        stamp = self.stamp.read_text()
        self.stamp.unlink()
        self.install(False)
        self.stamp.write_text(stamp.replace("latest", "base_latest"))
        self.install(False)
        self.assertFalse((self.root / OVERRIDE).exists())
        self.stamp.write_text(stamp.replace("latest", "quarterly"))
        self.install()
        self.assertIn("${ABI}/quarterly", (self.root / PORTS / "FreeBSD.conf").read_text())

    def test_local_edits_and_symlinks_are_preserved(self):
        rule = self.root / RULE
        rule.parent.mkdir(parents=True)
        rule.write_text("local policy")
        self.install(False)
        self.assertEqual(rule.read_text(), "local policy")
        self.assertFalse((self.root / OVERRIDE).exists())
        rule.unlink()
        rule.symlink_to(self.root / "other")
        self.install(False)
        self.assertTrue(rule.is_symlink())
        self.assertFalse((self.root / "other").exists())

    def test_do_not_merge_additional_private_catalogs(self):
        extra = self.root / PORTS / "other.conf"
        extra.parent.mkdir(parents=True)
        extra.write_text("Other: { enabled: yes }")
        self.install(False)
        self.assertEqual(extra.read_text(), "Other: { enabled: yes }")
        self.assertFalse((self.root / OVERRIDE).exists())

    def test_packagekit_actions(self):
        try:
            from PyQt6.QtQml import QJSEngine
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("Qt QML unavailable")
        app = QApplication.instance() or QApplication([])
        engine = QJSEngine()
        fixture = """
            var rule, polkit = {Result: {NO: "deny"}, addRule: function(f) { rule = f; }};
            function test(id, ids) {
                return rule({id: id, lookup: function(k) { if (k === "package_ids") return ids; }}, {});
            }
        """
        check = engine.evaluate(fixture + (HERE / "adamantium-packages.rules").read_text())
        self.assertFalse(check.isError(), check.toString())
        prefix = "org.freedesktop.packagekit."
        allowed = "firefox;162.0.1;amd64;FreeBSD-ports"

        def decision(action, ids=allowed):
            return engine.globalObject().property("test").call(
                [engine.toScriptValue(prefix + action), engine.toScriptValue(ids)])

        for action in ("package-install", "package-reinstall", "package-remove", "system-sources-refresh"):
            self.assertTrue(decision(action).isUndefined(), action)
        self.assertTrue(decision("package-remove", "editor;2;amd64;FreeBSD-desktop").isUndefined())
        for action in ("system-update", "upgrade-system", "repair-system", "trigger-offline-update",
                       "trigger-offline-upgrade", "system-sources-configure", "system-trust-signing-key",
                       "package-downgrade", "package-install-untrusted", "package-file-install-untrusted"):
            self.assertEqual(decision(action).toString(), "deny", action)
        for blocked in ("editor;2;amd64;other", "FreeBSD-kernel;16;amd64;FreeBSD-ports",
                        "nvidia-kmod;1;amd64;FreeBSD-ports", "editor;2;amd64;FreeBSD-base"):
            self.assertEqual(decision("package-install", allowed + "&" + blocked).toString(), "deny")
        del engine

    def run_updates(self, mode, changed=""):
        # Exercise the same commands the control script and jailed clone use.
        pkg = self.root / "usr/local/sbin/pkg-static"
        pkg.parent.mkdir(parents=True, exist_ok=True)
        pkg.write_text("""#!/bin/sh
echo "$*" >> "$LOG"
case " $* " in
    *" query -a %n %v "*) echo 'nvidia-kmod 1 x11'; echo 'editor 1 editors'; echo 'oss 1 audio kld'
        if grep -q ' upgrade ' "$LOG"; then echo "$CHANGED"; fi ;;
    *" query -a %n "*) echo 'nvidia-kmod x11'; echo 'editor editors'; echo FreeBSD-kernel; echo 'oss kld audio' ;;
esac
""")
        pkg.chmod(0o755)
        for filename in ("usr/local/sbin/adamantiumctl", "usr/local/bin/python3", "var/db/pkg/local.sqlite"):
            file = self.root / filename
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("fixture")
            file.chmod(0o755)
        if mode == "stage":
            script = beupdate.UPGRADE
        else:
            script = (HERE / "desktopctl.sh").read_text()
            script = script.replace('case "${1:-}" in\nstatus-json)', """
                root_required() { :; }
                mount() { echo 'disk / ufs'; }
                case "${1:-}" in
                status-json)""")
        script = script.replace("/usr/", str(self.root / "usr") + "/").replace(
            "/var/db/pkg/", str(self.root / "var/db/pkg") + "/")
        log = self.root / "calls"
        log.write_text("")
        result = subprocess.run(["sh", "-c", script, "test", mode],
                                env={"LOG": str(log), "CHANGED": changed, "PATH": "/bin:/usr/bin"},
                                capture_output=True, text=True)
        return result, log.read_text().splitlines()

    def test_workstation_only_uses_isolated_ports(self):
        self.install()
        for mode in ("updates", "upgrade", "stage"):
            result, calls = self.run_updates(mode)
            self.assertEqual(result.returncode, 0, result.stderr)
            prefix = f"-R {self.root / PORTS} -o IGNORE_OSVERSION=no -o IGNORE_OSMAJOR=no "
            self.assertTrue(all(call.startswith(prefix) for call in calls))
            self.assertIn("-r FreeBSD-ports", calls[0])
            upgrade, = [call for call in calls if " upgrade " in call]
            self.assertTrue(upgrade.endswith("-r FreeBSD-ports -- editor"), upgrade)
            self.assertEqual(" -n " in upgrade, mode == "updates")
        for package in ("FreeBSD-kernel 1", "drm-kmod 1", "acpi_call 1 kld sysutils"):
            result, _ = self.run_updates("stage", package)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("dependency changed", result.stderr)

    def test_missing_workstation_policy_fails_closed_and_core_keeps_its_repo(self):
        result, calls = self.run_updates("stage")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, ["update -f", "upgrade -U -y", "check -da"])
        (self.root / "usr/local/bin/desktop-settings").touch()
        for mode in ("updates", "upgrade", "stage"):
            result, calls = self.run_updates(mode)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Workstation Ports configuration", result.stderr)
            self.assertEqual(calls, [])
