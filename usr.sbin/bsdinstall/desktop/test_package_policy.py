# SPDX-License-Identifier: BSD-2-Clause
"""Exercise repository isolation and the PackageKit policy without changing the host."""

from contextlib import redirect_stdout
import io
from pathlib import Path
import subprocess
import tempfile
import unittest

from unittest.mock import patch

import beupdate
import packageguard as guard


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

        self.assertTrue(decision("system-sources-refresh").isUndefined())
        for action in ("package-install", "package-reinstall", "package-remove",
                       "system-update", "upgrade-system", "repair-system", "trigger-offline-update",
                       "trigger-offline-upgrade", "system-sources-configure", "system-trust-signing-key",
                       "package-downgrade", "package-install-untrusted", "package-file-install-untrusted",
                       "unknown-operation"):
            self.assertEqual(decision(action).toString(), "deny", action)
            self.assertEqual(decision(action, "").toString(), "deny", action)
        del engine

    def test_runtime_repository_verification(self):
        self.install()
        directory = self.root / PORTS
        config = directory / "FreeBSD.conf"
        stock = config.read_text()
        with patch.object(guard, "PORTS", directory), patch.object(guard, "STAMP", self.stamp):
            guard.verify_repository()
            for source in ("", stock.replace("latest", "quarterly"), stock.replace("fingerprints", "none")):
                config.write_text(source)
                with self.assertRaisesRegex(ValueError, "Workstation Ports configuration"):
                    guard.verify_repository()
            config.write_text(stock)
            (directory / "unexpected.conf").touch()
            with self.assertRaises(ValueError):
                guard.verify_repository()
            (directory / "unexpected.conf").unlink()
            config.rename(directory / "original")
            config.symlink_to("original")
            with self.assertRaises(ValueError):
                guard.verify_repository()

    def test_upgrade_dispatch(self):
        script = (HERE / "desktopctl.sh").read_text().replace('case "${1:-}" in\nstatus-json)', """
            root_required() { :; }
            mount() { echo "disk / $FILESYSTEM"; }
            case "${1:-}" in
            status-json)""").replace("exec /usr/local", "echo /usr/local")

        def start(mode, fs):
            return subprocess.run(["sh", "-c", script, "test", mode], text=True, capture_output=True,
                                  env={"FILESYSTEM": fs, "PATH": "/bin:/usr/bin"})

        self.assertIn("packageguard.py preview", start("updates", "ufs").stdout)
        self.assertIn("adamantiumctl update stage", start("upgrade", "zfs").stdout)
        self.assertNotEqual(start("upgrade", "ufs").returncode, 0)
        self.assertIn("packageguard.py stage", beupdate.UPGRADE)
        self.assertNotIn("upgrade -U -y", beupdate.UPGRADE)


LOCAL = """editor\t1\teditors/editor\t/usr/local\teditors
plasma6lts-kwin\t1\tx11/plasma6lts-kwin\t/usr/local\tkde kde-plasma6lts
firmware\t1\tgraphics/firmware\t/usr/local\tgraphics kld
orphan\t1\tmisc/orphan\t/usr/local\tmisc
browser\t1\twww/browser\t/usr/local\twww
"""
REMOTE = LOCAL.replace("\t1\t", "\t2\t").replace("www/browser", "www/replacement").replace(
    "orphan\t2", "other\t2")
PLAN = """The following 1 package(s) will be affected (of 0 checked):

Installed packages to be UPGRADED:
\teditor: 1 -> 2

Number of packages to be upgraded: 1
"""


class UpgradePolicy(unittest.TestCase):
    def test_protected_platform(self):
        for name in ("FreeBSD-clibs", "kmod-a", "iwmbt-firmware", "rtlbt-firmware", "wifi-firmware-iwlwifi-kmod", "drm-66-kmod",
                     "plasma6lts-kwin", "plasma6-discover", "kf6-kio", "qt6-base", "sddm",
                     "kde6", "vm-bhyve-devel", "bhyve-firmware", "edk2-bhyve", "openzfs",
                     "openzfs-kmod", "wpa_supplicant-devel", "hostapd", "nvidia-driver-580",
                     "linux-nvidia-libs", "pkg", "PackageKit", "xdg-desktop-portal", "adamantium-cli"):
            with self.subTest(name=name):
                self.assertFalse(guard.allowed(name))
        for name, origin, prefix, categories in (
                ("other", "sysutils/vm-bhyve", "/usr/local", ["sysutils"]),
                ("other", "base/kernel", "/usr/local", ["other"]),
                ("other", "misc/zoneinfo", "/usr", ["misc"]),
                ("other", "misc/a", "/usr/local/../bin", ["misc"]),
                ("other", "misc/a", "/usr/local", ["misc", "kde-frameworks"]),
                ("oss", "audio/oss", "/usr/local", ["audio", "kld"])):
            with self.subTest(origin=origin):
                self.assertFalse(guard.eligible(name, origin, prefix, categories))
        self.assertTrue(guard.eligible("kate", "editors/kate", "/usr/local", ["kde", "editors"]))

    def test_solver_must_match_both_inventories(self):
        installed, _ = guard.inventory(LOCAL)
        candidates = {"editor": ("2", "editors/editor")}
        self.assertEqual(guard.check_upgrade(PLAN, installed, candidates), {"editor"})
        for plan in (PLAN.replace("1 -> 2", "1 -> 3"), PLAN.replace("1 -> 2", "1 -> 2 [Other]"),
                     PLAN.replace("editor:", "firmware:"), PLAN.replace("editor:", "plasma6lts-kwin:"),
                     PLAN.replace("UPGRADED", "REINSTALLED"), PLAN.replace("UPGRADED", "REMOVED"),
                     PLAN.replace("1 package", "2 package"), PLAN.replace("upgraded: 1", "upgraded: 2"),
                     PLAN + PLAN, "", "unexpected plan"):
            with self.subTest(plan=plan), self.assertRaises(ValueError):
                guard.check_upgrade(plan, installed, candidates)

    def simulate(self, stage, workstation=True, plan=PLAN, drift=False):
        calls = []
        after = LOCAL.replace("editor\t1", "editor\t2")
        if drift:
            after = after.replace("firmware\t1", "firmware\t2")

        def query(command, *args, **kwargs):
            if command == ("/sbin/sysctl",):
                return "1"
            calls.append((command, args))
            return {"update": "Catalog ready", "query": LOCAL if len(calls) == 2 else after,
                    "rquery": REMOTE, "upgrade": plan, "check": "Dependencies ok"}[args[0]]

        def transact(cmd, validate, **kwargs):
            self.assertNotIn("-y", cmd)
            self.assertIn("--no-remove", cmd)
            self.assertEqual(cmd[cmd.index("--") + 1:], ["editor"])
            validate(plan)

        with patch.object(guard, "PORTS") as ports, patch.object(guard, "query", query), \
                patch.object(guard, "verify_repository") as verify, \
                patch.object(guard, "transact", transact), redirect_stdout(io.StringIO()) as output:
            ports.exists.return_value = workstation
            ports.is_symlink.return_value = False
            guard.updates(stage)
            self.assertEqual(verify.called, workstation)
        self.assertIn("Held for Adamantium review", output.getvalue())
        return calls

    def test_proposals_and_clone_only_include_eligible_ports(self):
        for workstation in (True, False):
            for stage in (False, True):
                calls = self.simulate(stage, workstation)
                for command, args in calls:
                    self.assertEqual("-R" in command, workstation)
                    self.assertIn("ASSUME_ALWAYS_YES=no", command)
                    if args[0] in ("update", "upgrade", "rquery"):
                        self.assertEqual("FreeBSD-ports" in args, workstation)
                if stage:
                    self.assertEqual(calls[-1][1], ("check", "-dna"))
                else:
                    self.assertIn("-n", calls[-1][1])
                    self.assertEqual(calls[-1][1][-2:], ("--", "editor"))

    def test_refuse_protected_dependency_or_unexpected_result(self):
        for stage in (False, True):
            with self.assertRaisesRegex(ValueError, "firmware"):
                self.simulate(stage, plan=PLAN.replace("editor:", "firmware:"))
        with self.assertRaisesRegex(ValueError, "outside the approved"):
            self.simulate(True, drift=True)
        with patch.object(guard, "query", return_value="0") as query, self.assertRaisesRegex(ValueError, "jail"):
            guard.updates(True)
        query.assert_called_once()
