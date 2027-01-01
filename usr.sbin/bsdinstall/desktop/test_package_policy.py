# SPDX-License-Identifier: BSD-2-Clause
"""Exercise repository isolation and the PackageKit policy without changing the host."""

from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import stat
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import beupdate
import packageguard as guard
import portsapps


HERE = Path(__file__).resolve().parent
PORTS = "usr/local/etc/adamantium/ports"
OVERRIDE = "usr/local/etc/pkg/repos/zz-Adamantium.conf"
RULE = "usr/local/etc/polkit-1/rules.d/10-adamantium-packages.rules"
OFFLINE = """Adamantium-apps: {
  url: "file:///var/db/adamantium/apps",
  signature_type: "pubkey",
  pubkey: "/usr/local/etc/adamantium/apps.pub",
  enabled: yes
}
"""

# Exact vendor input for the migration. Do not read git history at test
# time or regenerate this from the new rule being installed.
PREVIOUS_RULE = """// SPDX-License-Identifier: BSD-2-Clause
// Run before PackageKit's default wheel rule. Never grant privileges here.
polkit.addRule(function(action, subject) {
    var prefix = "org.freedesktop.packagekit.";
    if (action.id.indexOf(prefix) !== 0)
        return;

    var operation = action.id.substring(prefix.length);
    switch (operation) {
    // PackageKit's UpdatePackages writes to the running root. Use the
    // Workstation package updater so ZFS installations keep the trial boot.
    case "system-update":
    case "upgrade-system":
    case "repair-system":
    case "trigger-offline-upgrade":
    case "trigger-offline-update":
    case "schedule-offline-upgrade":
    case "schedule-offline-update":
    case "system-sources-configure":
    case "system-trust-signing-key":
    case "package-downgrade":
    case "package-install-untrusted":
    case "package-file-install-untrusted":
    case "package-file-install":
        return polkit.Result.NO;

    case "package-install":
    case "package-reinstall":
    case "package-remove":
        // PackageKit includes the requested IDs on real package operations.
        // Let stock policy answer capability queries without transaction data.
        var requested = action.lookup("package_ids");
        if (!requested)
            return;
        var ids = requested.split("&");
        for (var i = 0; i < ids.length; i++) {
            var fields = ids[i].split(";");
            if (fields.length !== 4 || !fields[0] || /^FreeBSD-/.test(fields[0]) ||
                /(^|-)kmod(-|$)/.test(fields[0]) ||
                (operation !== "package-remove" && fields[3] !== "FreeBSD-ports"))
                return polkit.Result.NO;
        }
    }
});
"""


class PackagePolicy(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.stamp = self.root / "usr/share/misc/adamantium-release"
        self.stamp.parent.mkdir(parents=True)
        self.stamp.write_text("0.1.0-dev.23 preview R23 16.0-CURRENT 1600033 amd64 main latest " + "1" * 40 + "\n")
        self.ports = self.root / PORTS
        self.edition = self.ports.parent / "edition"
        self.enterContext(patch.object(guard, "STAMP", self.stamp))
        self.enterContext(patch.object(guard, "PORTS", self.ports))
        self.enterContext(patch.object(guard, "PKG", (guard.PKG[0], "-R", str(self.ports), *guard.OPTIONS)))

    def install(self, success=True, profile=None):
        command = ["sh", HERE / "install-package-policy.sh", self.root]
        if profile:
            command.append(profile)
        proc = subprocess.run(command, capture_output=True, text=True)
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
        self.assertIn("FreeBSD-ports: { enabled: no }", disabled)
        self.assertEqual(self.edition.read_text(), "workstation\n")
        catalog = (self.root / PORTS / "FreeBSD.conf").read_text()
        self.assertIn("FreeBSD-ports:", catalog)
        self.assertIn("pkg+https://pkg.FreeBSD.org/${ABI}/latest", catalog)
        self.assertIn('signature_type: "fingerprints"', catalog)
        self.assertIn('fingerprints: "/usr/share/keys/pkg"', catalog)
        self.assertIn("enabled: yes", catalog)
        self.assertEqual(guard.app_source(), (guard.PKG, guard.REPO))
        self.assertEqual((self.root / RULE).read_bytes(), (HERE / "adamantium-packages.rules").read_bytes())

    def test_migrate_only_unmodified_vendor_files(self):
        override, rule = self.root / OVERRIDE, self.root / RULE
        old = ("# Adamantium supplies the base system and matching kernel modules.\n"
               "FreeBSD-base: { enabled: no }\nFreeBSD-ports-kmods: { enabled: no }\n")
        override.parent.mkdir(parents=True)
        rule.parent.mkdir(parents=True)
        for settings, policy in ((old + "# local edits\n", PREVIOUS_RULE),
                                 (old, PREVIOUS_RULE + "// local edits\n")):
            override.write_text(settings)
            rule.write_text(policy)
            self.install(False)
            self.assertEqual(override.read_text(), settings)
            self.assertEqual(rule.read_text(), policy)
            self.assertFalse(self.edition.exists())
        rule.write_text(PREVIOUS_RULE)
        self.install()
        self.assertIn("FreeBSD-ports: { enabled: no }", override.read_text())
        self.assertEqual(rule.read_bytes(), (HERE / "adamantium-packages.rules").read_bytes())

    def test_core_source_requires_an_isolated_signed_repository(self):
        self.install(profile="core")
        self.assertEqual(self.edition.read_text(), "core\n")
        self.assertEqual(guard.app_source(), (guard.PKG, "FreeBSD-ports"))
        self.install(False, "workstation")
        self.assertEqual(self.edition.read_text(), "core\n")
        offline = self.ports.parent / "offline"
        offline.mkdir()
        config = offline / "Adamantium-apps.conf"
        config.write_text(OFFLINE)
        (offline.parent / "apps.pub").write_text("test public key\n")
        self.assertEqual(guard.app_source(),
                         ((guard.PKG[0], "-R", str(offline), *guard.OPTIONS), "Adamantium-apps"))
        for changed in (OFFLINE.replace("pubkey", "none"), OFFLINE.replace("apps.pub", "other.pub"),
                        OFFLINE.replace("file:///var/db/adamantium/apps", "https://example.org")):
            config.write_text(changed)
            with self.assertRaises(ValueError):
                guard.app_source()
        config.write_text(OFFLINE)
        extra = offline / "extra.conf"
        extra.touch()
        with self.assertRaises(ValueError):
            guard.app_source()
        extra.unlink()
        self.edition.write_text("workstation\n")
        with self.assertRaises(ValueError):
            guard.app_source()
        self.edition.write_text("core\n")
        config.rename(offline / "copy")
        config.symlink_to("copy")
        with self.assertRaises(ValueError):
            guard.app_source()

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
        config = self.ports / "FreeBSD.conf"
        stock = config.read_text()
        guard.verify_repository()
        for source in ("", stock.replace("latest", "quarterly"), stock.replace("fingerprints", "none")):
            config.write_text(source)
            with self.assertRaisesRegex(ValueError, "Ports configuration"):
                guard.verify_repository()
        config.write_text(stock)
        (self.ports / "unexpected.conf").touch()
        with self.assertRaises(ValueError):
            guard.verify_repository()
        (self.ports / "unexpected.conf").unlink()
        config.rename(self.ports / "original")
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


class AppRegistry(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.registry = Path(temp.name).resolve() / "applications.json"
        self.enterContext(patch.object(guard, "REGISTRY", self.registry))

    def test_only_the_explicit_successful_install_is_registered(self):
        catalog = {"jq": {"origin": "textproc/jq"}, "oniguruma": {"origin": "devel/oniguruma"}}
        with (patch.object(os, "geteuid", return_value=0),
              patch.object(os, "uname", return_value=SimpleNamespace(sysname="FreeBSD")),
              patch.object(guard, "verify_repository"), patch.object(beupdate, "live_install"),
              patch.object(portsapps, "catalog", return_value=catalog),
              patch.object(portsapps, "install") as install):
            install.side_effect = ValueError("failed transaction")
            with self.assertRaisesRegex(ValueError, "failed transaction"):
                portsapps.main(["install", "jq"])
            self.assertFalse(self.registry.exists())
            install.side_effect = None
            portsapps.main(["install", "jq"])
        self.assertEqual(guard.registered(), {"jq": "textproc/jq"})

    def test_registration_is_atomic_and_preserves_other_apps(self):
        self.assertEqual(guard.registered(), {})
        guard.register("jq", "textproc/jq")
        guard.register("qemu-tools", "emulators/qemu")
        guard.register("jq", "textproc/jq")
        expected = {"jq": "textproc/jq", "qemu-tools": "emulators/qemu"}
        self.assertEqual(guard.registered(), expected)
        self.assertEqual(stat.S_IMODE(self.registry.stat().st_mode), 0o644)
        with patch.object(os, "replace", side_effect=OSError("write failed")), self.assertRaises(OSError):
            guard.register("kate", "editors/kate")
        self.assertEqual(guard.registered(), expected)
        self.assertEqual(list(self.registry.parent.iterdir()), [self.registry])

    def test_invalid_and_redirected_registry_never_gets_replaced(self):
        for invalid in ("", "[]", '{"bad name":"www/browser"}', '{"browser":1}',
                        '{"browser":"www/browser/other"}', '{"browser":"www/invalid name"}'):
            self.registry.write_text(invalid)
            with self.subTest(data=invalid), self.assertRaises(ValueError):
                guard.register("jq", "textproc/jq")
            self.assertEqual(self.registry.read_text(), invalid)
        target = self.registry.with_name("other")
        self.registry.rename(target)
        target.write_text("{}")
        self.registry.symlink_to(target)
        with self.assertRaisesRegex(ValueError, "Redirected"):
            guard.register("jq", "textproc/jq")
        self.assertEqual(target.read_text(), "{}")
        target.unlink()
        with self.assertRaisesRegex(ValueError, "Redirected"):
            guard.registered()

    def test_writable_or_foreign_registry_is_rejected(self):
        self.registry.write_text("{}")
        for mode in (0o664, 0o646):
            self.registry.chmod(mode)
            with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, "Unsafe"):
                guard.registered()
        self.registry.chmod(0o644)
        metadata = list(self.registry.stat())
        metadata[stat.ST_UID] = os.geteuid() + 1
        with patch.object(Path, "stat", return_value=os.stat_result(metadata)), \
                self.assertRaisesRegex(ValueError, "Unsafe"):
            guard.registered()


LOCAL = """editor\t1\teditors/editor\t/usr/local\teditors
plasma6lts-kwin\t1\tx11/plasma6lts-kwin\t/usr/local\tkde kde-plasma6lts
firmware\t1\tgraphics/firmware\t/usr/local\tgraphics kld
orphan\t1\tmisc/orphan\t/usr/local\tmisc
browser\t1\twww/browser\t/usr/local\twww
libevent\t1\tdevel/libevent\t/usr/local\tdevel
unmanaged\t1\twww/unmanaged\t/usr/local\twww
"""
REMOTE = LOCAL.replace("\t1\t", "\t2\t").replace("www/browser", "www/replacement").replace(
    "orphan\t2", "other\t2")
RECORDS = {"editor": "editors/editor", "orphan": "misc/orphan", "browser": "www/browser"}
FLAGS = """editor\teditors/editor\t0\t0\t0
orphan\tmisc/orphan\t0\t0\t0
browser\twww/browser\t0\t0\t0
libevent\tdevel/libevent\t1\t0\t2
unmanaged\twww/unmanaged\t0\t0\t0
"""
CURRENT = "Your packages are up to date.\n"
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
                     "linux-nvidia-libs", "pkg", "PackageKit", "xdg-desktop-portal", "adamantium-cli",
                     "linux_base-rl9", "linux-rl9-xorg-libs", "linux-rl9-python39", "linux-rl9-python3",
                     "py312-pyside6", "py312-qt6-pyqt",
                     "wifimgr", "wireguard-tools", "openvpn", "blocky", "bash", "sudo",
                     "krusader", "falkon", "qt6-webengine", "cups", "cups-filters", "gutenprint",
                     "avahi-app", "bsdisks", "webcamd", "v4l-utils", "kamera", "kamoso",
                     "fusefs-exfat", "fusefs-ntfs", "fusefs-libs",
                     "firstboot-pkg-upgrade", "firstboot-freebsd-update"):
            with self.subTest(name=name):
                self.assertFalse(guard.allowed(name))
        for name, origin, prefix, categories in (
                ("other", "sysutils/vm-bhyve", "/usr/local", ["sysutils"]),
                ("other", "base/kernel", "/usr/local", ["other"]),
                ("other", "misc/zoneinfo", "/usr", ["misc"]),
                ("other", "misc/a", "/usr/local/../bin", ["misc"]),
                ("other", "misc/a", "/usr/local", ["misc", "kde-frameworks"]),
                ("linux-c7-curl", "ftp/linux-c7-curl", "/compat/linux", ["linux"]),
                ("linux-rl9-curl", "ftp/curl", "/compat/linux", ["linux"]),
                ("curl", "ftp/linux-rl9-curl", "/compat/linux", ["linux"]),
                ("linux-rl9-curl", "ftp/linux-rl9-curl", "/compat", ["linux"]),
                ("linux-rl9-other", "lang/linux-rl9-python3", "/compat/linux", ["linux"]),
                ("oss", "audio/oss", "/usr/local", ["audio", "kld"])):
            with self.subTest(origin=origin):
                self.assertFalse(guard.eligible(name, origin, prefix, categories))
        self.assertTrue(guard.eligible("kate", "editors/kate", "/usr/local", ["kde", "editors"]))
        self.assertTrue(guard.eligible("qemu-tools", "emulators/qemu", "/usr/local", ["emulators"]))
        self.assertTrue(guard.eligible("linux-rl9-curl", "ftp/linux-rl9-curl", "/compat/linux", ["linux"]))

    def test_eva_python_is_an_installable_application(self):
        # Eva needs its own Python 3.14 runtime and sqlite3 module from the
        # signed Ports catalog. The default python3 and python312 stay protected.
        for name in ("python314", "py314-sqlite3", "uv"):
            with self.subTest(name=name):
                self.assertTrue(guard.allowed(name))
        for name, origin, categories in (
                ("python314", "lang/python314", ["lang", "python"]),
                ("py314-sqlite3", "databases/py-sqlite3", ["databases", "python"]),
                ("uv", "devel/uv", ["devel"])):
            with self.subTest(origin=origin):
                self.assertTrue(guard.eligible(name, origin, "/usr/local", categories))
        for name in ("python3", "python312"):
            with self.subTest(name=name):
                self.assertFalse(guard.allowed(name))
        self.assertFalse(guard.eligible("python312", "lang/python312", "/usr/local", ["lang", "python"]))

    def test_only_registered_manual_unlocked_apps_without_consumers(self):
        self.assertEqual(guard.independent_apps(FLAGS, RECORDS), RECORDS)
        self.assertEqual(guard.independent_apps(FLAGS, {}), {})
        for flags in ("1\t0\t0", "0\t1\t0", "0\t0\t2", "0\t0\t?", "0\t\t0"):
            with self.subTest(flags=flags):
                self.assertFalse(guard.independent_apps("editor\teditors/editor\t" + flags, RECORDS))
        self.assertFalse(guard.independent_apps("editor\tother/editor\t0\t0\t0", RECORDS))
        self.assertFalse(guard.independent_apps("pkg\tports-mgmt/pkg\t0\t0\t0", {"pkg": "ports-mgmt/pkg"}))
        with self.assertRaises(ValueError):
            guard.independent_apps("editor\teditors/editor\t0", RECORDS)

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

    def simulate(self, stage, repository=guard.REPO, plan=PLAN, drift=False,
                 records=RECORDS, flags=FLAGS, local=LOCAL, remote=REMOTE):
        calls = []
        source = guard.PKG if repository == guard.REPO else (
            guard.PKG[0], "-R", "/usr/local/etc/adamantium/offline", *guard.OPTIONS)
        after = local if plan == CURRENT else local.replace("editor\t1", "editor\t2")
        if drift:
            after = after.replace("firmware\t1", "firmware\t2")
        inventories = iter((local, after))

        def query(command, *args, **kwargs):
            if command == ("/sbin/sysctl",):
                self.assertTrue(stage)
                self.assertEqual(args, ("-n", "security.jail.jailed"))
                return "1"
            self.assertEqual(command, source)
            calls.append(args)
            if args == ("query", "-a", "%n\t%o\t%a\t%k\t%#r"):
                return flags
            if args == ("query", "-a", guard.FIELDS):
                return next(inventories)
            if args[0] in ("update", "rquery", "upgrade"):
                self.assertEqual(args[args.index("-r") + 1], repository)
            if args[0] == "upgrade":
                self.assertFalse(stage)
                self.assertIn("-n", args)
            return {"update": "Catalog ready", "rquery": remote, "upgrade": plan,
                    "check": "Dependencies ok"}[args[0]]

        def transact(cmd, validate, **kwargs):
            self.assertTrue(stage)
            self.assertEqual(tuple(cmd[:len(source)]), source)
            calls.append(tuple(cmd[len(source):]))
            self.assertNotIn("-y", cmd)
            self.assertNotIn("-n", cmd)
            if plan == CURRENT:
                self.assertTrue(kwargs["allow_current"])
            else:
                validate(plan)

        with patch.object(guard, "registered", return_value=records), patch.object(guard, "query", query), \
                patch.object(guard, "app_source", return_value=(source, repository)), \
                patch.object(guard, "transact", transact), redirect_stdout(io.StringIO()):
            return guard.updates(stage), calls

    def test_proposals_and_clone_only_include_registered_independent_apps(self):
        for repository in ("FreeBSD-ports", "Adamantium-apps"):
            for stage in (False, True):
                with self.subTest(stage=stage, repository=repository):
                    plan = PLAN.replace("1 -> 2", f"1 -> 2 [{repository}]")
                    changed, calls = self.simulate(stage, repository, plan)
                    self.assertIs(changed, True)
                    upgrades = [args for args in calls if args[0] == "upgrade"]
                    self.assertEqual(len(upgrades), 1)
                    self.assertIn("--no-remove", upgrades[0])
                    self.assertEqual(upgrades[0][-4:], ("-r", repository, "--", "editor"))
                    if stage:
                        self.assertEqual(calls[-1], ("check", "-dna"))
                    else:
                        self.assertEqual(calls[-1], upgrades[0])

    def test_no_eligible_updates_do_not_start_an_upgrade(self):
        for stage in (False, True):
            self.assertEqual(self.simulate(stage, records={}), (False, []))
            for options in ({"flags": ""}, {"records": {"editor": "other/editor"}},
                            {"local": LOCAL.replace("editors/editor", "editors/other")},
                            {"remote": REMOTE.replace("editors/editor", "editors/other")},
                            {"remote": REMOTE.replace("editors/editor", "sysutils/vm-bhyve")},
                            {"remote": REMOTE.replace("\teditors\n", "\teditors kld\n")},
                            {"remote": LOCAL}):
                with self.subTest(stage=stage, options=options):
                    changed, calls = self.simulate(stage, **options)
                    self.assertIs(changed, False)
                    self.assertNotIn("upgrade", [args[0] for args in calls])
            self.assertIs(self.simulate(stage, plan=CURRENT)[0], False)

    def test_refuse_dependency_changes_and_unregistered_or_replaced_apps(self):
        extra = PLAN.replace("1 package", "2 package").replace("Installed packages", (
            "New packages to be INSTALLED:\n\tother: 2\n\nInstalled packages")).replace(
                "Number of packages", "Number of packages to be installed: 1\nNumber of packages")
        for stage in (False, True):
            with self.assertRaisesRegex(ValueError, "other"):
                self.simulate(stage, plan=extra)
            for name in ("firmware", "browser", "libevent", "unmanaged"):
                plan = PLAN.replace("1 package", "2 package").replace("upgraded: 1", "upgraded: 2")
                plan = plan.replace("\teditor:", f"\t{name}: 1 -> 2\n\teditor:")
                with self.subTest(stage=stage, name=name), self.assertRaisesRegex(ValueError, name):
                    self.simulate(stage, plan=plan)
            with self.assertRaisesRegex(ValueError, "origin"):
                self.simulate(stage, "Adamantium-apps", PLAN.replace("1 -> 2", "1 -> 2 [FreeBSD-ports]"))

    def test_refuse_unexpected_result_or_unjailed_stage(self):
        with self.assertRaisesRegex(ValueError, "outside the approved"):
            self.simulate(True, drift=True)
        with patch.object(guard, "query", return_value="0") as query, self.assertRaisesRegex(ValueError, "jail"):
            guard.updates(True)
        query.assert_called_once()
