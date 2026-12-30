# SPDX-License-Identifier: BSD-2-Clause
"""Session selection, host inventory and privileged desktop operations."""

import importlib.util
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, ROOT / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


login = load("plasma_login", "plasma-login.py")
admin = load("desktop_admin", "desktop-admin.py")
state = load("hoststate", "hoststate.py")


class PlasmaLogin(unittest.TestCase):
    def test_falkon_defaults_only_for_an_unused_profile(self):
        source = (ROOT / "session.sh").read_text()
        block = source[source.index("browser_home="):source.index("# The first-login theme")]
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            share = home / "share/adamantium"
            share.mkdir(parents=True)
            (share / "start.html").touch()
            config = home / "user config"
            config.mkdir()
            script = 'config=$1\npgrep() { return 1; }\n' + block.replace("/usr/local", folder)

            def login():
                subprocess.run(["sh", "-ec", script, "login", config], check=True)

            profile = config / "falkon"
            login()
            self.assertFalse(profile.exists())
            (home / "bin").mkdir()
            binary = home / "bin/falkon"
            binary.touch(mode=0o755)
            (config / "qupzilla").mkdir()
            login()
            self.assertFalse(profile.exists())
            (config / "qupzilla").rmdir()
            login()
            settings = profile / "profiles/default/settings.ini"
            url = (share / "start.html").as_uri()
            self.assertIn("homepage=" + url, settings.read_text())
            self.assertIn("newTabUrl=" + url, settings.read_text())
            original = settings.read_text()
            self.assertNotIn("AllowedPlugins", original)
            extension = home / "share/falkon/plugins/adamantiumstart/main.qml"
            extension.parent.mkdir(parents=True)
            extension.touch()
            login()
            login()
            self.assertEqual(settings.read_text().count("qml:adamantiumstart"), 1)
            self.assertIn("AllowedPlugins=internal:adblock", settings.read_text())
            for custom in (original + "\n[Plugin-Settings]\nAllowedPlugins=internal:adblock\n",
                           original.replace("newTabUrl=" + url, "newTabUrl=about:blank")):
                settings.write_text(custom)
                login()
                self.assertEqual(settings.read_text(), custom)
            settings.write_text("[Web-URL-Settings]\nhomepage=about:blank\n")
            login()
            self.assertEqual(settings.read_text(), "[Web-URL-Settings]\nhomepage=about:blank\n")
            settings.unlink()
            login()
            self.assertFalse(settings.exists())

    def test_first_login_only_sets_original_on_unconfigured_accounts(self):
        source = (ROOT / "session.sh").read_text()
        start = source.index("# The first-login theme")
        block = source[start:source.index('[ -n "${XDG_RUNTIME_DIR:-}"', start)]
        script = """
            config=$1
            state=$2
            XDG_CURRENT_DESKTOP=KDE
            touch "$state/topbar-initialized-v2"
            plasma-apply-lookandfeel() { echo "$*" >> "$state/applied"; }
        """ + block
        for path, value in (("", ""), ("kdeglobals", "LookAndFeelPackage=org.adamantium.desktop"),
                            ("kdedefaults/kdeglobals", "ColorScheme=AdamantiumOnyx")):
            with self.subTest(path=path), tempfile.TemporaryDirectory() as home:
                state = Path(home)
                config = state / "config"
                if path:
                    (config / path).parent.mkdir(parents=True)
                    (config / path).write_text(value + "\n")
                for _ in range(2):
                    subprocess.run(["sh", "-ec", script, "sh", config, state], check=True)
                self.assertTrue((state / "theme-initialized").exists())
                if path:
                    self.assertFalse((state / "applied").exists())
                    self.assertEqual((config / path).read_text(), value + "\n")
                else:
                    self.assertEqual((state / "applied").read_text(), "-a org.adamantium.desktop.original\n")

    def test_reload_requires_two_matching_reports_from_the_original_shell(self):
        source = (ROOT / "session.sh").read_text()
        check = re.search(r"^check_panel_startup\(\)\n\{.*?^\}", source, re.M | re.S).group()
        check = check.replace("/usr/local/share/adamantium", "$assets").replace("dbus-send", "bus")
        fixture = """
            assets=$1
            first_reply=$2
            second_reply=$3
            jot() { echo 1 2; }
            sleep() { :; }
            bus() {
                case "$*" in
                *GetNameOwner*) echo '   :1.20' ;;
                *--dest=:1.20*evaluateScript*unassigned*)
                    if [ "$attempt" = 1 ]; then
                        echo "$first_reply"
                    elif [ "$second_reply" = disconnected ]; then
                        return 1
                    else
                        echo "$second_reply"
                    fi ;;
                *--dest=:1.20*refreshCurrentShell) echo "refresh $attempt" ;;
                *) return 1 ;;
                esac
            }
            check_panel_startup || :
        """
        stranded = "   unassigned 2 22"
        for a, b, expected in ((stranded, stranded, ["refresh 2"]), ("", stranded, []),
                               (stranded, "", []), (stranded, "disconnected", []),
                               (stranded, "   unassigned 2 33", [])):
            with self.subTest(first=a, second=b):
                run = subprocess.run(["sh", "-c", check + fixture, "sh", ROOT / "appearance", a, b],
                                     capture_output=True, text=True, check=True)
                self.assertEqual([line for line in run.stdout.splitlines() if line.startswith("refresh ")],
                                 expected)

    def test_panel_probe_only_recognizes_the_stranded_single_screen_layout(self):
        try:
            from PyQt6.QtQml import QJSEngine
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("Qt QML unavailable")
        app = QApplication.instance() or QApplication([])
        fixture = """
            var screenCount = 1, result = "", desktop = {screen: 0};
            var top = {id: 2, location: "top", screen: -1, widgets: name =>
                ["org.adamantium.controls", "org.kde.plasma.systemtray"].filter(n => n === name)};
            var dock = {id: 22, location: "bottom", screen: -1, widgets: name =>
                ["org.kde.plasma.icontasks"].filter(n => n === name)};
            var saved = [dock, top];
            function print(text) { result = text; }
            function currentActivity() { return "main"; }
            function desktopsForActivity(name) { return name === "main" ? [desktop] : []; }
            function panels() { return saved; }
        """
        script = (ROOT / "appearance/panel-state.js").read_text()
        for change in ("", "top.screen = 0", "dock.screen = 0", "screenCount = 2",
                       "desktop.screen = -1", "saved.pop()", "saved.push(top)",
                       "top.widgets = () => []", "dock.widgets = () => []", "dock.location = 'right'"):
            with self.subTest(change=change):
                engine = QJSEngine()
                result = engine.evaluate(f"{fixture}\n{change};\n{script}\nresult")
                self.assertFalse(result.isError(), result.toString())
                self.assertEqual(result.toString(), "" if change else "unassigned 2 22")
                del engine

    def test_topbar_waits_for_the_session_and_retries_after_failure(self):
        source = (ROOT / "session.sh").read_text()
        migrate = re.search(r"^migrate_topbar\(\)\n\{.*?^\}", source, re.M | re.S).group()
        migrate = migrate.replace("/usr/local/share/adamantium", "$assets").replace("dbus-send", "bus")
        fixture = """
            state=$1
            assets=$2
            jot() { echo 1 2 3 4; }
            sleep() { :; }
            bus() {
                case "$*" in
                *ListNames*)
                    case "$attempt" in
                    1) echo 'string "org.freedesktop.DBus"' ;;
                    2) echo 'string "org.kde.plasmashell" string "org.kde.PlasmaLoading"' ;;
                    3) echo 'string "org.kde.plasmashell" string "org.kde.KSplash"' ;;
                    4) echo 'string "org.kde.plasmashell"' ;;
                    esac ;;
                *evaluateScript*)
                    case "$*" in
                    *'string:var adamantiumTopbarMigrationOnly = true;'*)
                        echo migration-only >> "$state/mode" ;;
                    *) echo full >> "$state/mode" ;;
                    esac
                    echo "$attempt"
                    return "$result" ;;
                *) exit 2 ;;
                esac
            }
            result=1
            migrate_topbar
            test ! -e "$state/topbar-initialized-v2" || exit 1
            result=0
            migrate_topbar
            test -e "$state/topbar-initialized-v2" || exit 1
            rm "$state/topbar-initialized-v2"
            touch "$state/topbar-initialized"
            migrate_topbar
            test -e "$state/topbar-initialized-v2"
        """
        with tempfile.TemporaryDirectory() as state:
            run = subprocess.run(["sh", "-c", migrate + fixture, "sh", state, ROOT / "appearance"],
                                 capture_output=True, text=True, check=True)
            self.assertEqual(run.stdout.splitlines(), ["4", "4", "4"])
            with open(Path(state) / "mode") as modes:
                self.assertEqual(modes.read().splitlines(),
                                 ["full", "full", "migration-only"])

    def test_package_selection(self):
        script = '''
            fail() { printf '%s\n' "$*" >&2; exit 1; }
            in_target() {
                case "$*" in
                    '/usr/sbin/pkg info -e plasma6-plasma') [ "$CURRENT" = yes ];;
                    '/usr/sbin/pkg info -e plasma6lts-plasma') [ "$LTS" = yes ];;
                    '/usr/sbin/pkg search -q -S name -e plasma6lts-plasma') [ "$AVAILABLE" = yes ];;
                    *) return 1;;
                esac
            }
            . "$1"
            shift
            select_plasma "$@"
        '''
        cases = [
            (("auto", "auto", "yes", "amd64"), "no", "no", "yes", "plasma6 auto"),
            (("auto", "auto", "no", "amd64"), "no", "no", "yes", "plasma6lts x11"),
            (("auto", "auto", "no", "amd64"), "no", "no", "no", None),
            (("auto", "auto", "no", "amd64"), "yes", "no", "yes", None),
            (("auto", "x11", "yes", "amd64"), "yes", "no", "yes", "plasma6lts x11"),
            (("latest", "x11", "yes", "amd64"), "no", "no", "yes", None),
            (("auto", "auto", "no", "amd64"), "no", "yes", "yes", "plasma6lts x11"),
            (("auto", "auto", "yes", "aarch64"), "no", "no", "yes", "plasma6lts auto"),
            (("latest", "wayland", "no", "amd64"), "no", "no", "no", "plasma6 wayland"),
        ]
        for args, current, lts, available, expected in cases:
            with self.subTest(args=args, current=current, lts=lts):
                result = subprocess.run(["sh", "-c", script, "select-test", str(ROOT / "plasma-select.sh"), *args],
                                        env={**os.environ, "CURRENT": current, "LTS": lts, "AVAILABLE": available},
                                        capture_output=True, text=True, check=False)
                if expected is None:
                    self.assertNotEqual(result.returncode, 0)
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout.strip(), expected)

    def test_installed_sessions_and_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for session, executable in (("xsessions/plasmax11.desktop", "startplasma-x11"),
                                        ("wayland-sessions/plasma.desktop", "startplasma-wayland")):
                desktop = root / "usr/local/share" / session
                desktop.parent.mkdir(parents=True, exist_ok=True)
                desktop.touch()
                binary = root / "usr/local/bin" / executable
                binary.parent.mkdir(parents=True, exist_ok=True)
                binary.touch()
                binary.chmod(0o755)
            self.assertTrue(login.session_path(root).endswith("wayland-sessions/plasma.desktop"))
            selected = login.session_path(root, "x11")
            self.assertTrue(selected.endswith("xsessions/plasmax11.desktop"))
            home = root / "sddm"
            self.assertTrue(login.seed(home, os.getuid(), os.getgid(), selected))
            content = (home / "state.conf").read_text()
            self.assertEqual(content, f"[Last]\nSession={selected}\n")
            self.assertFalse(login.seed(home, os.getuid(), os.getgid(), login.session_path(root)))
            self.assertEqual((home / "state.conf").read_text(), content)
            state_file = home / "state.conf"
            state_file.write_text(f"[Last]\nUser=workstation\nSession={selected}\n[Other]\nFlag=true\n")
            wayland = login.session_path(root)
            self.assertTrue(login.seed(home, os.getuid(), os.getgid(), wayland, replace=True))
            self.assertIn(f"Session={wayland}", state_file.read_text())
            self.assertIn("User=workstation", state_file.read_text())
            self.assertIn("Flag=true", state_file.read_text())
            self.assertFalse(login.seed(home, os.getuid(), os.getgid(), wayland, replace=True))
            (home / "state.conf").unlink()
            outside = root / "outside"
            outside.write_text("unchanged")
            (home / "state.conf").symlink_to(outside)
            self.assertFalse(login.seed(home, os.getuid(), os.getgid(), selected))
            with self.assertRaises(OSError):
                login.seed(home, os.getuid(), os.getgid(), selected, replace=True)
            self.assertEqual(outside.read_text(), "unchanged")
            (root / "usr/local/bin/startplasma-wayland").unlink()
            self.assertEqual(login.session_path(root), selected)
            with self.assertRaises(ValueError):
                login.session_path(root, "wayland")


class HostInventory(unittest.TestCase):
    def test_batched_values(self):
        fixture = """
kern.osrelease: 16.0-CURRENT
hw.model: Test CPU
hw.ncpu: 16
hw.pagesize: 4096
hw.physmem: 32768
vm.stats.vm.v_free_count: 2
vm.stats.vm.v_inactive_count: 3
kern.power.supported_stype: awake suspend-to-ram poweroff
kern.power.suspend: suspend-to-ram
kern.power.hibernate: unknown
hw.hibernate.required_bytes: 65536
hw.hibernate.polled_writer: 0
"""
        with patch.object(state, "output", return_value=fixture):
            result = state.host_values()
        self.assertEqual(result["memory"]["free"], 8192)
        self.assertEqual(result["memory"]["inactive"], 12288)
        self.assertIsNone(result["memory"]["wired"])
        self.assertTrue(result["power"]["suspend"])
        self.assertFalse(result["power"]["hibernate"])
        self.assertEqual(result["power"]["polled_writer"], 0)

    def test_software_hibernate_requires_polled_storage(self):
        fixture = """kern.power.supported_stype: awake sw_hibernate
kern.power.hibernate: sw_hibernate
hw.hibernate.enable: 1
hw.hibernate.required_bytes: 65536
hw.hibernate.polled_writer: 0
"""
        with patch.object(state, "output", return_value=fixture):
            self.assertFalse(state.host_values()["power"]["hibernate"])
        ready = fixture.replace("polled_writer: 0", "polled_writer: 1")
        ready += "hw.hibernate.storage: vtbd1p1\n"
        with patch.object(state, "output", return_value=ready):
            result = state.host_values()["power"]
        self.assertTrue(result["hibernate"])
        self.assertTrue(result["software_enabled"])

    def test_collect_includes_zfs_inventory(self):
        host = {"release": "16.0-CURRENT", "cpu": "Test CPU", "cpus": 8,
                "memory": {}, "power": {}, "graphics": {}}
        zfs = {"available": True, "error": "", "root": "zroot/ROOT/default",
               "boot_environments": [], "protected": [], "pools": [],
               "datasets": [], "snapshots": []}
        with patch.object(state, "host_values", return_value=dict(host)), \
                patch.object(state, "wireless", return_value=[]), \
                patch.object(state, "bluetooth", return_value=[]), \
                patch.object(state, "audio", return_value={"server": "PipeWire"}), \
                patch.object(state.zfsmgr, "probe", return_value=zfs) as probe:
            result = state.collect()
        self.assertEqual(result["zfs"], zfs)
        self.assertEqual(result["audio"], {"server": "PipeWire"})
        self.assertEqual(result["version"], 1)
        probe.assert_called_once_with(timeout=3)

    def test_collect_workstation_includes_gnupg_inventory(self):
        host = {"release": "16.0-CURRENT", "cpu": "Test CPU", "cpus": 8,
                "memory": {}, "power": {}, "graphics": {}}
        gnupg = {"installed": True, "version": "2.4.9", "modern": True,
                 "homedir_exists": False, "permissions_ok": False,
                 "keys": [], "secret_keys": 0, "error": ""}
        devices = {"version": 1, "queues": []}
        connections = {"version": 1, "links": []}
        akita = {"version": 1, "apps": {}, "wais": {}, "t150": {}}
        gnupg_module = types.ModuleType("gnupgsettings_probe")
        gnupg_module.inventory = lambda read: gnupg
        networks_module = types.ModuleType("networksettings_probe")
        networks_module.inventory = lambda read: connections
        devices_module = types.ModuleType("devices_probe")
        devices_module.inventory = lambda: devices
        akitalabs_module = types.ModuleType("akitalabs_probe")
        akitalabs_module.inventory = lambda: akita
        with patch.object(state, "host_values", return_value=dict(host)), \
                patch.object(state, "wireless", return_value=[]), \
                patch.object(state, "bluetooth", return_value=[]), \
                patch.object(state, "audio", return_value={"server": "PipeWire"}), \
                patch.object(state.zfsmgr, "probe", return_value={"available": False}), \
                patch.dict(sys.modules, {"gnupgsettings": gnupg_module,
                                         "networksettings": networks_module,
                                         "devices": devices_module,
                                         "akitalabs": akitalabs_module}):
            result = state.collect(workstation=True)
        self.assertEqual(result["gnupg"], gnupg)
        self.assertEqual(result["connections"], connections)
        self.assertEqual(result["devices"], devices)
        self.assertEqual(result["akita"], akita)
        self.assertEqual(result["version"], 1)
        source = (ROOT / "hoststate.py").read_text()
        self.assertIn('("networksettings", "devices", "gnupgsettings", "akitalabs")', source)



class DesktopAuthorization(unittest.TestCase):
    def test_control_authorization(self):
        for request in (["control", "inventory"], ["control", "update", "status"],
                        ["control", "plan", "--guest", "gaming"],
                        ["control", "plan", "--cores", "2", "--memory-mib", "768"]):
            self.assertEqual(admin.operation(request), request)
        for request in (
                ["control", "zfs", "status"],
                ["control", "zfs", "snapshot-create", "zroot/home", "backup_1"],
                ["control", "zfs", "backup", "zroot/home@before", "vault/home"],
                ["control", "zfs", "restore", "vault/home@before", "zroot/recovered"],
                ["control", "zfs", "snapshot-destroy", "zroot/home@backup_1"],
                ["control", "zfs", "snapshot-rollback", "zroot/home@backup_1"],
                ["control", "zfs", "dataset-create", "zroot/home", "media"],
                ["control", "zfs", "dataset-destroy", "zroot/home/media"],
                ["control", "zfs", "scrub-start", "zroot"],
                ["control", "zfs", "scrub-stop", "zroot"],
                ["control", "zfs", "clear", "zroot"]):
            self.assertEqual(admin.operation(request), request)
        for invalid in (["control", "update", "stage"], ["control", "update", "rollback", "old"],
                        ["control", "plan", "--guest", "--help"], ["control", "vm", "stop", "gaming"],
                        ["control", "plan", "--cores", "2", "--memory-mib", "768", "--pci", "pci0:3:0:0"],
                        ["control", "zfs"], ["control", "zfs", "status", "zroot"],
                        ["control", "zfs", "snapshot-create", "zroot/home"],
                        ["control", "zfs", "snapshot-create", "zroot/home", "bad name"],
                        ["control", "zfs", "snapshot-create", "zroot/home", "../escape"],
                        ["control", "zfs", "backup", "zroot/home", "vault/home"],
                        ["control", "zfs", "backup", "zroot/home@saved", "vault"],
                        ["control", "zfs", "restore", "vault/home@saved", "zroot/../system"],
                        ["control", "zfs", "restore", "vault/home@saved", "zroot/data", "-F"],
                        ["control", "zfs", "snapshot-destroy", "zroot/home"],
                        ["control", "zfs", "snapshot-destroy", "zroot/home@a@b"],
                        ["control", "zfs", "snapshot-rollback", "zroot/.."],
                        ["control", "zfs", "dataset-create", "zroot/home", "a/b"],
                        ["control", "zfs", "dataset-destroy", "zroot/"],
                        ["control", "zfs", "dataset-destroy", "zroot/home/.."],
                        ["control", "zfs", "scrub-start", "zroot/child"],
                        ["control", "zfs", "scrub-start", "mirror"],
                        ["control", "zfs", "scrub-start", "zroot", "extra"],
                        ["control", "zfs", "clear", "zroot@snap"]):
            with self.subTest(args=invalid), self.assertRaises(ValueError):
                admin.operation(invalid)

    def test_action_validation(self):
        self.assertEqual(admin.operation(["sleep"]), ["sleep", "--guests"])
        self.assertEqual(admin.operation(["wifi", "scan6", "wlan0"]), ["wifi", "scan6", "wlan0"])
        for action in ("saved", "nearby", "join", "connect", "forget", "access-points", "roam"):
            request = ["wifi", action, "wlan10"]
            self.assertEqual(admin.operation(request), request)
            for invalid in (request + ["secret"], ["wifi", action, "wlan1/../file"],
                            ["wifi", action, "tap0"], ["wifi", action, "wlan1\n"]):
                with self.assertRaises(ValueError):
                    admin.operation(invalid)
        self.assertEqual(admin.operation(["ble-link", "ubt0hci", "3839"]), ["ble-link", "ubt0hci", "3839"])
        self.assertEqual(admin.operation(["hibernate-test", "image"]), ["hibernate-test", "image"])
        for invalid in (["upgrade"], ["sleep", "--force"], ["wifi", "scan", "-a"],
                        ["wifi", "recover", "wlan0;sh"], ["ble-scan", "ubt0hci", "anything"],
                        ["ble-link", "ubt0hci", "3840"], ["hibernate-storage", "../ada0"],
                        ["hibernate-storage", "ada0p2", "extra"], ["hibernate-test", "3"]):
            with self.subTest(args=invalid), self.assertRaises(ValueError):
                admin.operation(invalid)

    def test_vm_monitor_and_jail_authorization(self):
        for request in (
                ["vm", "web"], ["vm-start", "web"], ["vm-check", "web"],
                ["vm-log", "web"], ["vm-stop", "web"],
                ["vm-stop", "web", "graceful"], ["vm-stop", "web", "force"],
                ["vm-recover", "web"], ["vm-agent", "web", "ping"],
                ["vm-agent", "web", "info"], ["vm-agent", "web", "shutdown"],
                ["vm-agent", "web", "reboot"], ["vm-stop", "_dev", "force"],
                ["vm", "..hidden"], ["monitor", "identify", "iic0"],
                ["monitor", "identify", "iic12345"],
                ["monitor", "identify", "status"], ["monitor", "web", "host"],
                ["monitor", "web.2-dev", "guest"], ["jail", "start", "deb"],
                ["jail", "stop", "deb", "7"], ["jail", "stop", "_deb.2", "1234567890"]):
            self.assertEqual(admin.operation(request), request)
        for invalid in (
                ["vm"], ["vm", "."], ["vm", ".."], ["vm", "-bad"],
                ["vm", ". bad"], ["vm", "a/b"], ["vm", "a" * 256],
                ["vm", "web", "extra"], ["vm-start"], ["vm-start", "web", "extra"],
                ["vm-check", "web\n"], ["vm-log", "-bad"],
                ["vm-stop"], ["vm-stop", "web", "auto"],
                ["vm-stop", "web", "graceful", "extra"],
                ["vm-stop", "-bad", "force"], ["vm-stop", "web\n"],
                ["vm-recover"], ["vm-recover", "web", "force"],
                ["vm-agent", "web"], ["vm-agent", "web", "start"],
                ["vm-agent", "web", "info", "extra"],
                ["monitor", "identify"], ["monitor", "identify", "iic"],
                ["monitor", "identify", "iic123456"],
                ["monitor", "identify", "iic0\n"],
                ["monitor", "identify", "status", "extra"],
                ["monitor", "-bad", "status"], ["monitor", ".bad", "status"],
                ["monitor", "bad name", "status"], ["monitor", "", "status"],
                ["monitor", "a" * 129, "status"],
                ["monitor", "web", "other"], ["monitor", "web"],
                ["monitor", "web", "status", "extra"],
                ["jail"], ["jail", "start"], ["jail", "start", "-bad"],
                ["jail", "start", ".bad"], ["jail", "start", "123"],
                ["jail", "start", "bad name"], ["jail", "start", "a/b"],
                ["jail", "start", "a" * 256], ["jail", "start", "deb", "7"],
                ["jail", "stop", "deb"], ["jail", "stop", "deb", "0"],
                ["jail", "stop", "deb", "07"], ["jail", "stop", "deb", "abc"],
                ["jail", "stop", "deb", "12345678901"],
                ["jail", "stop", "deb", "7", "extra"],
                ["jail", "stop", "-deb", "7"], ["jail", "other", "deb"]):
            with self.subTest(args=invalid), self.assertRaises(ValueError):
                admin.operation(invalid)

    def test_settings_search_and_responsive_navigation(self):
        try:
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("PyQt6 unavailable")
        gui = load("hostsettings", "hostsettings.py")
        app = QApplication.instance() or QApplication([])
        window = gui.Workstation("network", initial_refresh=False)
        window.timer.stop()
        try:
            window.resize(1100, 700)
            window.show()
            app.processEvents()
            self.assertTrue(window.navigation.isVisible())
            self.assertFalse(window.sections.isVisible())
            self.assertEqual(window.navigation.currentRow(), gui.PAGES.index("network"))
            window.connection_details()
            app.processEvents()
            for key in ("link", "router", "dns"):
                field = window.fields[key]
                self.assertEqual(field.parentWidget().layout().fieldGrowthPolicy(),
                                 gui.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
                self.assertGreaterEqual(field.height(), field.heightForWidth(field.width()))
            with patch.object(window, "privileged") as auth, patch.object(window, "boot_action") as boot:
                for query, section in (("zfs", "control"), ("PipeWire", "sound"),
                                       ("stage app updates", "control"), ("bluetooth", "network"),
                                       ("release channel", "system"), ("version", "system")):
                    window.search.setText(query)
                    window.find_setting()
                    app.processEvents()
                    self.assertEqual(window.tabs.currentIndex(), gui.PAGES.index(section))
                    self.assertEqual(window.navigation.currentRow(), window.tabs.currentIndex())
                    self.assertEqual(window.search.text(), "")
                auth.assert_not_called()
                boot.assert_not_called()
            window.resize(640, 480)
            app.processEvents()
            self.assertFalse(window.navigation.isVisible())
            self.assertTrue(window.sections.isVisible())
            window.sections.setCurrentIndex(gui.PAGES.index("power"))
            window.search.setText("no such setting")
            window.find_setting()
            self.assertEqual(window.tabs.currentIndex(), gui.PAGES.index("power"))
            self.assertTrue(window.statusBar().currentMessage())
        finally:
            window.hide()
            window.deleteLater()
            app.processEvents()

    def test_workstation_navigation_history_and_desktop_links(self):
        gui = load("hostsettings", "hostsettings.py")
        # Keep Qt alive until unittest has run the window cleanup callbacks.
        self.app = gui.QApplication.instance() or gui.QApplication([])
        window = gui.Workstation("power", initial_refresh=False)
        window.timer.stop()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        window.show()
        self.app.processEvents()
        self.assertFalse(window.back.isEnabled())
        self.assertFalse(window.forward.isEnabled())
        with patch.object(window, "launch") as launch, patch.object(window, "privileged") as admin:
            for term in ("wifi", "Audio", "hotkeys"):
                window.search.setText(term)
                window.find_setting()
            self.assertEqual(window.heading.text(), "System")
            self.assertNotIn("VPN && DNS", window.destinations)
            self.assertEqual(window.destinations["VPN & DNS"][0], gui.PAGES.index("vpn"))
            window.back.click()
            self.assertEqual(window.heading.text(), "Sound")
            window.resize(640, 480)
            self.app.processEvents()
            window.back.click()
            self.assertEqual(window.sections.currentText(), "Network & Bluetooth")
            window.forward.click()
            self.assertEqual(window.sections.currentText(), "Sound")
            window.sections.setCurrentIndex(gui.PAGES.index("devices"))
            self.assertFalse(window.forward.isEnabled())
            window.back.click()
            self.assertEqual(window.sections.currentText(), "Sound")
            launch.assert_not_called()
            admin.assert_not_called()
            window.show_setting("Appearance")
            self.assertEqual(window.tabs.currentIndex(), gui.PAGES.index("appearance"))
            window.show_setting("Pulse")
            self.assertTrue(window.gallery.icons_tab.isChecked())
            self.assertFalse(window.gallery.busy)
            window.show_setting("Black theme")
            self.assertTrue(window.gallery.themes_tab.isChecked())
            self.assertEqual(window.gallery.process.state(), gui.QProcess.ProcessState.NotRunning)
            launch.assert_not_called()
            for term, module in (("Displays", "kcm_kscreen"),
                                 ("Keyboard shortcuts", "kcm_keys")):
                window.show_setting(term)
                launch.assert_not_called()
                window.destinations[term][1].click()
                launch.assert_called_once_with("systemsettings", module)
                launch.reset_mock()

    def test_installed_settings_and_vm_arguments(self):
        import configparser
        import shlex
        import hostsettings
        import vmcenter
        pages = set()
        modes = set()
        for path in [*ROOT.glob("*.desktop"), ROOT / "appearance/network.desktop"]:
            data = configparser.ConfigParser(interpolation=None)
            data.read(path)
            for group in data.sections():
                command, *args = shlex.split(data[group]["Exec"])
                if command == "/usr/local/bin/desktop-settings":
                    pages.add(hostsettings.parse_args(args).page)
                elif command == "/usr/local/bin/vmcenter":
                    options = vmcenter.parse_args(args)
                    modes.update(key for key, value in vars(options).items() if value)
        self.assertEqual(pages, set(hostsettings.PAGES))
        self.assertEqual(modes, {"quick", "restore", "manager", "clean", "tile", "add_appimage", "gaming"})

    def test_menu_bar_and_dock_layout(self):
        try:
            from PyQt6.QtQml import QJSEngine
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("Qt QML unavailable")
        app = QApplication.instance() or QApplication([])
        layout = (ROOT / "appearance/desktop-layout.js").read_text()
        fixture = """
            var list = [], gridUnit = 18, languageId = 'en';
            var knownWidgetTypes = ['org.freebsd.vmbhyve', 'org.adamantium.controls',
                'org.adamantium.quicklaunch', 'org.adamantium.workspace',
                'org.kde.plasma.appmenu', 'org.kde.plasma.folder'];
            function currentActivity(){return 0;}
            function desktopsForActivity(){return [];}
            function screenGeometry(){return {width: width, height: 1080};}
            function panels(){return list;}
            function applicationExists(name) {
                return {falkon: browser, dolphin: dolphin, "plasma-systemmonitor": monitor}[name];
            }
            function Panel() {
                list.push(this);
                this.entries = {};
                this.addWidget = function(name) {
                    this.entries[name] = {writeConfig(k, v){this[k] = v;}};
                    return this.entries[name];
                };
                this.widgets = function(name){return [this.entries[name]];};
            }
        """
        for width, dolphin, browser, monitor in ((1920, True, True, True), (2560, False, True, True),
                                                 (960, False, True, True), (1920, False, False, True),
                                                 (960, True, True, False)):
            engine = QJSEngine()
            engine.globalObject().setProperty("width", width)
            engine.globalObject().setProperty("dolphin", dolphin)
            engine.globalObject().setProperty("browser", browser)
            engine.globalObject().setProperty("monitor", monitor)
            self.assertFalse(engine.evaluate(fixture).isError())
            # Running the seed again must respect existing panels.
            for _ in range(2):
                result = engine.evaluate("(function(){" + layout + "})();")
                self.assertFalse(result.isError(), result.toString())
            self.assertEqual(engine.evaluate("list.length").toInt(), 2)
            self.assertEqual(engine.evaluate("list[0].location").toString(), "top")
            self.assertEqual(engine.evaluate("list[1].location").toString(), "bottom")
            self.assertTrue(engine.evaluate("list[1].floating").toBool())
            bar = engine.evaluate("Object.keys(list[0].entries)").toVariant()
            self.assertIn("org.adamantium.controls", bar)
            self.assertNotIn("org.freebsd.vmbhyve", bar)
            self.assertIn("org.adamantium.quicklaunch", bar)
            self.assertIn("org.kde.plasma.folder", bar)
            self.assertLess(bar.index("org.adamantium.quicklaunch"),
                            bar.index("org.kde.plasma.systemtray"))
            self.assertEqual("org.kde.plasma.appmenu" in bar, width >= 1120)
            self.assertEqual("org.adamantium.workspace" in bar, width >= 1120)
            start = engine.evaluate("list[0].entries['org.kde.plasma.kickoff']").toVariant()
            self.assertEqual(start["menuLabel"], "")
            self.assertEqual(start["icon"], "adamantium")
            self.assertEqual(start["primaryActions"], 1)
            self.assertIn("lock-screen", start["systemFavorites"])
            self.assertIn("freebsd-host-settings.desktop", start["favorites"])
            self.assertEqual(start["favorites"].split(",").count("org.kde.falkon.desktop"), int(browser))
            self.assertEqual(start["favorites"].split(",").count("org.kde.plasma-systemmonitor.desktop"),
                             int(monitor))
            task = engine.evaluate("list[1].entries['org.kde.plasma.icontasks']").toVariant()
            self.assertEqual(task["sortingStrategy"], 1)
            expected = ["org.kde.dolphin" if dolphin else "org.kde.krusader"]
            if browser:
                expected.append("org.kde.falkon")
            expected.extend(["org.kde.konsole", "freebsd-vmcenter"])
            if width >= 1120:
                expected.append("org.kde.discover")
            self.assertEqual(task["launchers"], [f"applications:{name}.desktop" for name in expected])
            trash = engine.evaluate("list[0].entries['org.kde.plasma.folder']").toVariant()
            self.assertEqual(trash["url"], "trash:/")
            self.assertEqual(trash["icon"], "user-trash")
            self.assertTrue(trash["useCustomIcon"])
            self.assertFalse(trash["previews"])
            self.assertIsNone(engine.evaluate("list[1].entries['org.kde.plasma.folder']").toVariant())
            del engine

    def test_dock_update_only_extends_the_previous_defaults(self):
        try:
            from PyQt6.QtQml import QJSEngine
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("Qt QML unavailable")
        app = QApplication.instance() or QApplication([])
        update = (ROOT / "appearance/dock-pins.js").read_text()
        fixture = """
            var writes = 0, pager = true, browser = true;
            var task = {
                readConfig(key) { return key === "launchers" ? pins : undefined; },
                writeConfig(key, value) {
                    if (key !== "launchers" || !Array.isArray(value))
                        throw new Error("Only the launchers list should change");
                    pins = value;
                    writes++;
                }
            };
            var dock = {location: "bottom", screen: 0, widgets(name) {
                if (name === "org.kde.plasma.icontasks") return [task];
                return name === "org.kde.plasma.pager" && pager ? [name] : [];
            }};
            var bar = {location: "top", widgets(name) {
                return name === "org.adamantium.controls" ? [name] : [];
            }};
            var saved = [bar, dock];
            var performed = "";
            function ConfigFile(name, group) {
                if (name !== "plasmashellrc" || group !== "Updates") throw new Error("Wrong config");
                this.readEntry = key => key === "performed" ? performed : "";
            }
            function panels() { return saved; }
            function applicationExists(name) { return name === "falkon" ? browser : false; }
            function screenGeometry() { return {width: 1920, height: compact ? 720 : 1080}; }
        """
        old = ["org.kde.dolphin", "org.kde.konsole", "freebsd-vmcenter", "org.kde.discover"]
        falkon = "org.kde.falkon"
        monitor = "org.kde.plasma-systemmonitor"
        settings = "freebsd-host-settings"
        v1 = [old[0], falkon, *old[1:3], monitor, old[3]]
        v2 = [*v1[:-1], settings, old[3]]
        new = [old[0], falkon, *old[1:]]
        v1_update = 'performed = "/updates/adamantium-dock-pins.js"'
        v2_update = 'performed = "/updates/adamantium-dock-pins-v2.js,/updates/another.js"'
        compact = ["org.kde.krusader", *old[1:3]]
        compact_new = [compact[0], falkon, *compact[1:]]
        compact_v2 = [compact[0], falkon, *compact[1:3], monitor, settings]
        cases = [
            (old, False, "", new),
            (old, False, v1_update, old),
            (old, False, v2_update, old),
            (v1, False, v1_update, new),
            (v2, False, v2_update, new),
            ([v2[0], *v2[2:]], False, v2_update, old),
            (v2, False, 'performed = "/updates/adamantium-dock-pins-v3.js"; browser = false', new),
            (old, False, "browser = false", old),
            (compact, True, "", compact_new),
            (compact_v2, True, v2_update, compact_new),
            (old, False, "pager = false", old),
            (old, False, "saved.push(dock)", old),
            (old, False, "saved = [dock]", old),
            (old, False, "dock.location = 'left'", old),
        ]
        for custom in ([], old[:-1], old[::-1], new, new[1:], old + ["firefox"],
                       [falkon, *old], [*old, monitor]):
            cases.append((custom, False, "", custom))
        for before, small, change, expected in cases:
            with self.subTest(before=before, change=change):
                engine = QJSEngine()
                pins = [f"applications:{item}.desktop" for item in before]
                setup = f"var pins = {json.dumps(pins if small else ','.join(pins))};"
                engine.globalObject().setProperty("compact", small)
                result = engine.evaluate(f"{setup}\n{fixture}\n{change};\n{update}\n{update}")
                self.assertFalse(result.isError(), result.toString())
                self.assertEqual(engine.evaluate("writes").toInt(), int(before != expected))
                self.assertEqual(engine.evaluate("String(pins)").toString(),
                                 ",".join(f"applications:{item}.desktop" for item in expected))
                del engine

    def test_topbar_update_moves_trash_and_preserves_dock_pins(self):
        try:
            from PyQt6.QtQml import QJSEngine
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("Qt QML unavailable")
        app = QApplication.instance() or QApplication([])
        engine = QJSEngine()
        fixture = """
            var knownWidgetTypes = ['org.adamantium.quicklaunch', 'org.kde.plasma.folder',
                'org.kde.plasma.icontasks', 'org.kde.plasma.systemtray',
                'org.kde.plasma.marginsseparator', 'org.kde.plasma.trash',
                'org.freebsd.vmbhyve'];
            function configWidget(owner, type, config) {
                const widget = {type, config: config || {}, _index: owner.children.length};
                widget.readConfig = function(k, fallback) {
                    return k in this.config ? this.config[k] : fallback;
                };
                widget.writeConfig = function(k, value) { this.config[k] = value; };
                Object.defineProperty(widget, 'index', {
                    get() { return widget._index; },
                    set(value) {
                        owner.children = owner.children.filter(other => other !== widget);
                        const position = Math.max(0, Math.min(value, owner.children.length));
                        owner.children.splice(position, 0, widget);
                        owner.children.forEach((other, i) => { other._index = i; });
                    }
                });
                widget.remove = function() {
                    owner.children = owner.children.filter(other => other !== widget);
                    owner.children.forEach((other, i) => { other._index = i; });
                };
                owner.children.push(widget);
                return widget;
            }
            function makePanel(screen, location, specs) {
                const result = {screen, location, children: []};
                for (const spec of specs)
                    configWidget(result, spec.type, spec.config);
                result.widgets = function(type) {
                    return type === undefined ? this.children.slice()
                        : this.children.filter(w => w.type === type);
                };
                result.addWidget = function(type) {
                    return configWidget(result, type, {});
                };
                return result;
            }
            var top = makePanel(0, 'top', [
                {type: 'org.kde.plasma.kickoff'},
                {type: 'org.kde.plasma.panelspacer'},
                {type: 'org.freebsd.vmbhyve'},
                {type: 'org.kde.plasma.systemtray'},
                {type: 'org.kde.plasma.digitalclock'}
            ]);
            var dock = makePanel(0, 'bottom', [
                {type: 'org.kde.plasma.pager'},
                {type: 'org.kde.plasma.icontasks', config: {
                    launchers: 'applications:org.kde.dolphin.desktop,'
                        + 'applications:org.adamantium.search.desktop,'
                        + 'applications:org.kde.konsole.desktop,'
                        + 'applications:freebsd-vmcenter.desktop,'
                        + 'applications:firefox.desktop,'
                        + 'applications:org.kde.plasma-systemmonitor.desktop'
                }},
                {type: 'org.kde.plasma.marginsseparator'},
                {type: 'org.kde.plasma.folder', config: {url: 'trash:/'}},
                {type: 'org.kde.plasma.folder', config: {url: 'file:///tmp'}}
            ]);
            var legacyDock = makePanel(1, 'bottom', [
                {type: 'org.kde.plasma.icontasks', config: {
                    launchers: ['applications:org.kde.dolphin.desktop']
                }},
                {type: 'org.kde.plasma.marginsseparator'},
                {type: 'org.kde.plasma.trash'}
            ]);
            function panels() { return [dock, top, legacyDock]; }
        """
        self.assertFalse(engine.evaluate(fixture).isError())
        script = (ROOT / "appearance/topbar-launchers.js").read_text()
        # A failed replacement must leave the old shortcuts available.
        engine.evaluate("var add = top.addWidget; top.addWidget = function() { return null; };")
        self.assertTrue(engine.evaluate(script).isError())
        self.assertIn("applications:org.adamantium.search.desktop",
                      engine.evaluate("dock.children[1].config.launchers").toString())
        self.assertEqual(engine.evaluate("top.widgets('org.freebsd.vmbhyve').length").toInt(), 1)
        engine.evaluate("top.addWidget = function(type) { "
                        "return type === 'org.kde.plasma.folder' ? null : add(type); };")
        self.assertTrue(engine.evaluate(script).isError())
        self.assertEqual(engine.evaluate("dock.children[3].config.url").toString(), "trash:/")
        self.assertEqual(engine.evaluate("top.widgets('org.freebsd.vmbhyve').length").toInt(), 1)
        self.assertFalse(engine.evaluate(fixture).isError())
        for _ in range(2):
            result = engine.evaluate(script)
            self.assertFalse(result.isError(), result.toString())
            self.assertEqual(engine.evaluate(
                "top.children.map(w => w.type).join(',')").toString(),
                "org.kde.plasma.kickoff,org.kde.plasma.panelspacer,"
                "org.adamantium.quicklaunch,org.kde.plasma.folder,"
                "org.kde.plasma.systemtray,org.kde.plasma.digitalclock")
            self.assertEqual(engine.evaluate(
                "dock.children.map(w => w.type).join(',')").toString(),
                "org.kde.plasma.pager,org.kde.plasma.icontasks,org.kde.plasma.folder")
            self.assertEqual(engine.evaluate(
                "legacyDock.children.map(w => w.type).join(',')").toString(),
                "org.kde.plasma.icontasks")
            self.assertEqual(engine.evaluate(
                "dock.widgets('org.kde.plasma.icontasks')[0].config.launchers").toString().split(","),
                ["applications:org.kde.dolphin.desktop",
                 "applications:org.adamantium.search.desktop",
                 "applications:org.kde.konsole.desktop",
                 "applications:freebsd-vmcenter.desktop",
                 "applications:firefox.desktop",
                 "applications:org.kde.plasma-systemmonitor.desktop"])
            self.assertEqual(engine.evaluate(
                "legacyDock.widgets('org.kde.plasma.icontasks')[0].config.launchers").toVariant(),
                ["applications:org.kde.dolphin.desktop"])
            trash = engine.evaluate(
                "top.widgets('org.kde.plasma.folder')[0].config").toVariant()
            self.assertEqual(trash["url"], "trash:/")
            self.assertEqual(trash["icon"], "user-trash")
            self.assertTrue(trash["useCustomIcon"])
            self.assertFalse(trash["previews"])
            self.assertEqual(engine.evaluate(
                "top.widgets('org.adamantium.quicklaunch').length").toInt(), 1)
            self.assertEqual(engine.evaluate(
                "top.widgets('org.freebsd.vmbhyve').length").toInt(), 0)
            self.assertEqual(engine.evaluate(
                "top.widgets('org.kde.plasma.folder').length").toInt(), 1)
            self.assertEqual(engine.evaluate(
                "dock.widgets('org.kde.plasma.folder')[0].config.url").toString(), "file:///tmp")
        self.assertFalse(engine.evaluate(fixture).isError())
        engine.evaluate("var adamantiumTopbarMigrationOnly = true;")
        result = engine.evaluate(script)
        self.assertFalse(result.isError(), result.toString())
        self.assertEqual(engine.evaluate(
            "top.children.map(w => w.type).join(',')").toString(),
            "org.kde.plasma.kickoff,org.kde.plasma.panelspacer,"
            "org.kde.plasma.systemtray,org.kde.plasma.digitalclock")
        self.assertEqual(engine.evaluate(
            "top.widgets('org.adamantium.quicklaunch').length").toInt(), 0)
        self.assertEqual(engine.evaluate(
            "top.widgets('org.freebsd.vmbhyve').length").toInt(), 0)
        self.assertEqual(engine.evaluate(
            "dock.widgets('org.kde.plasma.folder')[0].config.url").toString(), "trash:/")
        self.assertEqual(engine.evaluate(
            "legacyDock.widgets('org.kde.plasma.trash').length").toInt(), 1)
        del engine

    def test_start_update_respects_existing_launcher_customizations(self):
        try:
            from PyQt6.QtQml import QJSEngine
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("Qt QML unavailable")
        app = QApplication.instance() or QApplication([])
        engine = QJSEngine()
        fixture = """
            var launchers = [
                {icon: 'adamantium', favorites: 'personal.desktop'},
                {icon: 'adamantium', menuLabel: 'Apps', systemFavorites: 'shutdown',
                 systemApplications: 'custom-settings.desktop'},
                {icon: 'adamantium', menuLabel: '', primaryActions: 2},
                {icon: 'my-icon', menuLabel: 'Start'},
                {icon: 'adamantium', menuLabel: 'Start', favorites: 'saved.desktop',
                 systemFavorites: 'lock-screen', primaryActions: 2},
                {icon: 'adamantium', menuLabel: 'Start'}
            ].map(config => ({
                config,
                readConfig: (k, fallback) => k in config ? config[k] : fallback,
                writeConfig: (k, value) => { config[k] = value; }
            }));
            function panels() {
                return ['top', 'bottom'].map(location => ({
                    location,
                    widgets: plugin => plugin !== 'org.kde.plasma.kickoff' ? []
                        : location === 'top' ? launchers.slice(0, -1) : launchers.slice(-1)
                }));
            }
        """
        self.assertFalse(engine.evaluate(fixture).isError())
        script = (ROOT / "appearance/start-menu.js").read_text()
        for _ in range(2):
            result = engine.evaluate(script)
            self.assertFalse(result.isError(), result.toString())
        normal, custom, unlabeled, unrelated, previous, bottom = engine.evaluate(
            "launchers.map(w => w.config)").toVariant()
        self.assertEqual(normal["menuLabel"], "")
        self.assertEqual(normal["favorites"], "personal.desktop")
        self.assertEqual(normal["primaryActions"], 1)
        self.assertIn("logout", normal["systemFavorites"])
        self.assertIn("freebsd-host-settings.desktop", normal["systemApplications"])
        self.assertEqual(custom["menuLabel"], "Apps")
        self.assertEqual(custom["systemFavorites"], "shutdown")
        self.assertEqual(custom["systemApplications"], "custom-settings.desktop")
        self.assertEqual(unlabeled["menuLabel"], "")
        self.assertEqual(unlabeled["primaryActions"], 2)
        self.assertEqual(unrelated, {"icon": "my-icon", "menuLabel": "Start"})
        self.assertEqual(previous["menuLabel"], "")
        self.assertEqual(previous["favorites"], "saved.desktop")
        self.assertEqual(previous["systemFavorites"], "lock-screen")
        self.assertEqual(previous["primaryActions"], 2)
        self.assertEqual(bottom, {"icon": "adamantium", "menuLabel": "Start"})

    def test_trash_update_keeps_the_existing_dock(self):
        try:
            from PyQt6.QtQml import QJSEngine
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("Qt QML unavailable")
        app = QApplication.instance() or QApplication([])
        engine = QJSEngine()
        fixture = """
            var knownWidgetTypes = ['org.kde.plasma.folder'];
            function panel(location) {
                const result = {location};
                result.children = ['org.kde.plasma.icontasks', 'org.kde.plasma.trash']
                    .map((type, index) => ({
                        type, index,
                        remove() { result.children = result.children.filter(w => w !== this); }
                    }));
                result.widgets = type => result.children.filter(w => w.type === type);
                result.addWidget = type => {
                    const widget = {type, writeConfig(k, v) { this[k] = v; }};
                    result.children.push(widget);
                    return widget;
                };
                return result;
            }
            var dock = panel('bottom'), other = panel('top');
            function panels() { return [dock, other]; }
        """
        self.assertFalse(engine.evaluate(fixture).isError())
        script = (ROOT / "appearance/trash-panel.js").read_text()
        for _ in range(2):
            result = engine.evaluate(script)
            self.assertFalse(result.isError(), result.toString())
        widgets = engine.evaluate("dock.children").toVariant()
        self.assertEqual([widget["type"] for widget in widgets],
                         ["org.kde.plasma.icontasks", "org.kde.plasma.folder"])
        self.assertEqual(widgets[1]["index"], 1)
        self.assertEqual(widgets[1]["url"], "trash:/")
        self.assertTrue(widgets[1]["useCustomIcon"])
        self.assertEqual(engine.evaluate("other.children[1].type").toString(),
                         "org.kde.plasma.trash")

    def test_wifi_choices_and_credentials(self):
        try:
            from PyQt6.QtWidgets import QApplication, QInputDialog, QLineEdit
        except ImportError:
            self.skipTest("PyQt6 unavailable")
        gui = load("hostsettings", "hostsettings.py")
        app = QApplication.instance() or QApplication([])
        choices = gui.wifi_choices(
            "4142 psk 2412 -85\n4142 psk 5180 -40\n4142 sae 5955 -30\n"
            "00ff owe 2437 -91\n12 unknown 2412 -39\n0 open 2412 -52\n"
            "4142 open malformed -10\nextra line\n", False)
        self.assertEqual(list(choices.values()), [("4142", "sae"), ("4142", "psk"), ("00ff", "owe")])
        self.assertIn("5180 MHz", list(choices)[1])
        self.assertIn("0x00ff", list(choices)[2])
        self.assertEqual(list(gui.wifi_choices("00ff open\n", True).values()), [("00ff", "open")])
        setting = gui.Workstation(initial_refresh=False)
        setting.wifi.addItem("wlan1")
        with patch.object(gui.os, "access", return_value=True), patch.object(setting, "run") as run, \
                patch.object(QInputDialog, "getText", return_value=("a $tricky' secret", True)) as ask:
            setting.join_network("wlan1", "4142", "psk", hidden=True)
            self.assertEqual(ask.call_args.args[-1], QLineEdit.EchoMode.Password)
            run.assert_called_once_with("pkexec", "--disable-internal-agent", gui.ADMIN,
                                        "wifi", "join", "wlan1", input_data=b"4142 psk 1\na $tricky' secret\n")
            run.reset_mock()
            setting.join_network("wlan0", "4142", "sae")
            ask.return_value = ("", False)
            setting.join_network("wlan1", "4142", "sae")
            run.assert_not_called()
        setting.timer.stop()
        setting.deleteLater()
        app.processEvents()

    def test_enterprise_wifi(self):
        try:
            from PyQt6.QtWidgets import QApplication, QDialog, QFileDialog, QLineEdit
        except ImportError:
            self.skipTest("PyQt6 unavailable")
        gui = load("hostsettings", "hostsettings.py")
        app = QApplication.instance() or QApplication([])
        choices = gui.wifi_choices("4142 enterprise 5180 -65\n4142 enterprise6 5955 -51\n", False)
        self.assertEqual(list(choices.values()), [("4142", "enterprise6"), ("4142", "enterprise")])
        window = gui.Workstation(initial_refresh=False)
        window.wifi.addItem("wlan0")
        dialog = gui.EnterpriseNetwork(window, "enterprise6")
        self.assertEqual(dialog.password.echoMode(), QLineEdit.EchoMode.Password)
        dialog.identity.setText("user@example.org")
        dialog.password.setText("a $secret")
        dialog.method.setCurrentIndex(1)
        for domain in ("", "x..org", "*.org", "-radius.org", "x.org;other", "x." + "a" * 64):
            dialog.domain.setText(domain)
            with self.assertRaises(ValueError):
                dialog.credentials()
        dialog.domain.setText("radius.example.org")
        expected = "a $secret\nuser@example.org\nTTLS\nradius.example.org\n"
        self.assertEqual(dialog.credentials(), expected + "system\n")
        dialog.trust.setCurrentIndex(1)
        with tempfile.TemporaryDirectory() as temp:
            ca = Path(temp) / "private-ca.pem"
            ca.write_text("-----BEGIN CERTIFICATE-----\nYWJj\n-----END CERTIFICATE-----\n")
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(ca), "")):
                self.assertEqual(dialog.credentials(), expected + "YWJj\n")
                ca.write_text(ca.read_text() + "-----BEGIN PRIVATE KEY-----\n")
                with self.assertRaises(ValueError):
                    dialog.credentials()
        dialog.trust.setCurrentIndex(0)
        with patch.object(gui, "EnterpriseNetwork", return_value=dialog), \
                patch.object(dialog, "exec", return_value=QDialog.DialogCode.Accepted), \
                patch.object(window, "privileged") as run:
            window.join_network("wlan0", "4142", "enterprise6")
            run.assert_called_once_with("wifi", "join", "wlan0",
                                        input_data=("4142 enterprise6 0\n" + expected + "system\n").encode())
            self.assertEqual(dialog.password.text(), "")
        window.timer.stop()
        window.deleteLater()
        app.processEvents()

    def test_wifi_handoff_selection(self):
        try:
            from PyQt6.QtWidgets import QApplication, QInputDialog
        except ImportError:
            self.skipTest("PyQt6 unavailable")
        gui = load("hostsettings", "hostsettings.py")
        app = QApplication.instance() or QApplication([])
        setting = gui.Workstation(initial_refresh=False)
        setting.wifi.addItem("wlan1")
        current = "02:11:22:33:44:55"
        target = "02:11:22:33:44:77"
        results = (f"4142 {current} 02:11:22:33:44:66 2412 -72\n"
                   f"4142 {current} {target} 5180 -41\n"
                   f"4142 {current} {current} 2412 -80\n"
                   f"4142 {current} ff:ff:ff:ff:ff:ff 2412 -10\n"
                   f"broken {current} {target} 2412 -42\n")
        choices = gui.access_point_choices(results)
        self.assertEqual(len(choices), 2)
        selected = next(iter(choices))
        self.assertIn("5180 MHz", selected)
        with patch.object(QInputDialog, "getItem", return_value=(selected, True)), \
                patch.object(setting, "privileged") as run:
            setting.switch_access_point("wlan1", results)
            run.assert_called_once_with("wifi", "roam", "wlan1",
                                        input_data=f"4142 {current} {target}\n".encode())
            run.reset_mock()
            setting.switch_access_point("wlan0", results)
            setting.switch_access_point("wlan1", "")
            run.assert_not_called()
        setting.timer.stop()
        setting.deleteLater()
        app.processEvents()

    def test_wifi_handoff_security(self):
        script = ROOT.parent / "scripts" / "wlanconfig.subr"
        def compatible(key, flags, freq=5180):
            result = subprocess.run(["sh", "-c", '. "$1"; wlan_roam_compatible "$2" "$3" "$4"',
                                     "sh", str(script), key, flags, str(freq)])
            return result.returncode == 0
        self.assertTrue(compatible("WPA2-PSK", "[WPA2-PSK-CCMP][ESS]"))
        self.assertTrue(compatible("SAE", "[WPA2-PSK+SAE-CCMP][ESS]"))
        self.assertTrue(compatible("SAE", "[WPA2-SAE-CCMP][ESS]", 5955))
        self.assertTrue(compatible("OWE", "[WPA2-OWE-CCMP][ESS]", 5955))
        self.assertTrue(compatible("WPA2-EAP-SHA256", "[WPA2-EAP-SHA256-CCMP][ESS]", 5955))
        self.assertFalse(compatible("SAE", "[WPA2-PSK-CCMP][ESS]"))
        self.assertFalse(compatible("WPA2-PSK", "[WPA-PSK-TKIP][ESS]"))
        self.assertFalse(compatible("WPA2-PSK", "[WPA2-PSK-CCMP][ESS]", 5955))
        self.assertFalse(compatible("WPA2-EAP-SHA256", "[WPA2-EAP-CCMP][ESS]"))
        self.assertFalse(compatible("OWE", "[ESS]"))
        self.assertFalse(compatible("NONE", "[ESS]"))

    def test_wifi_negotiated_security(self):
        script = ROOT.parent / "scripts" / "wlanconfig.subr"
        def matches(mode, key, freq, extra=""):
            status = f"wpa_state=COMPLETED\nssid=AB\nkey_mgmt={key}\nfreq={freq}\n{extra}"
            result = subprocess.run(["sh", "-c", '. "$1"; wlan_connection_matches 4142 "$2" "$3"',
                                     "sh", str(script), mode, status])
            return result.returncode == 0
        self.assertTrue(matches("sae", "SAE", 5955, "pmf=2\nsae_h2e=1"))
        self.assertFalse(matches("sae", "SAE", 0, "pmf=2"))
        self.assertFalse(matches("sae", "SAE", 5955, "pmf=2\nsae_h2e=0"))
        self.assertFalse(matches("transition", "WPA2-PSK", 5955, "pmf=2"))
        self.assertTrue(matches("transition", "WPA2-PSK", 5180))
        self.assertFalse(matches("owe", "OWE", 5955))
        self.assertTrue(matches("owe", "OWE", 5955, "pmf=2"))
        self.assertTrue(matches("enterprise6", "WPA2-EAP-SHA256", 5955, "pmf=2"))
        self.assertFalse(matches("enterprise6", "WPA2-EAP-SHA256", 5955, "pmf=1"))
        self.assertFalse(matches("enterprise6", "WPA2/IEEE 802.1X/EAP", 5955, "pmf=2"))
        self.assertTrue(matches("enterprise", "WPA2/IEEE 802.1X/EAP", 2412))

    def test_station_check_uses_media_options(self):
        source = (ROOT / "wifi-profiles.sh").read_text()
        match = re.search(r"^nonstation_media\(\)\n\{.*?\n\}", source, re.M | re.S)
        self.assertIsNotNone(match)

        def rejected(text):
            result = subprocess.run(["sh", "-c", match.group(0) + "\nnonstation_media"],
                                    input=text, text=True)
            return result.returncode == 0

        self.assertTrue(rejected("\tmedia: IEEE 802.11 Wireless Ethernet autoselect mode 11ng <hostap>\n"))
        self.assertTrue(rejected("\tmedia: IEEE 802.11 Wireless Ethernet DS/2Mbps <ibss>\n"))
        self.assertTrue(rejected("\tmedia: IEEE 802.11 Wireless Ethernet autoselect <adhoc>\n"))
        self.assertTrue(rejected("\tmedia: IEEE 802.11 Wireless Ethernet autoselect <monitor>\n"))
        self.assertTrue(rejected("\tmedia: IEEE 802.11 Wireless Ethernet autoselect <mesh,turbo>\n"))
        station = ("\tssid mesh channel 6 (2437 MHz 11g)\n"
                   "\tmedia: IEEE 802.11 Wireless Ethernet autoselect mode 11ng\n"
                   "\tstatus: associated\n")
        self.assertFalse(rejected(station))
        self.assertFalse(rejected(station.replace("ssid mesh", "ssid hostap")))

    def test_roam_accepts_transition_akm_change(self):
        source = (ROOT / "wifi-profiles.sh").read_text()
        match = re.search(r"^on_ap\(\)\n\{.*?\n\}", source, re.M | re.S)
        self.assertIsNotNone(match)
        helper = ROOT.parent / "scripts" / "wlanconfig.subr"
        body = (f'. "{helper}"\n'
                "cli() { printf '%s\\n' \"$STATUS\"; }\n"
                + match.group(0) + "\n"
                "ssid=4142\nmode=$1\non_ap \"$2\"\n")

        def on(mode, bssid, status):
            result = subprocess.run(["sh", "-c", body, "sh", mode, bssid],
                                    input=None, text=True,
                                    env=dict(os.environ, STATUS=status))
            return result.returncode == 0

        origin = ("bssid=02:00:00:00:00:01\nfreq=5180\nssid=AB\n"
                  "id_str=desktop_4142\nwpa_state=COMPLETED\nkey_mgmt=WPA2-PSK\npmf=1\n")
        sae = origin.replace("02:00:00:00:00:01", "02:00:00:00:00:02").replace(
            "key_mgmt=WPA2-PSK\npmf=1", "key_mgmt=SAE\npmf=2")
        self.assertTrue(on("transition", "02:00:00:00:00:01", origin))
        self.assertTrue(on("transition", "02:00:00:00:00:02", sae))
        self.assertFalse(on("psk", "02:00:00:00:00:02", sae))
        self.assertFalse(on("transition", "02:00:00:00:00:01", sae))

    def test_about_uses_product_version_and_separates_app_actions(self):
        try:
            from PyQt6.QtWidgets import QApplication, QGroupBox, QLabel
        except ImportError:
            self.skipTest("PyQt6 unavailable")
        gui = load("hostsettings", "hostsettings.py")
        app = QApplication.instance() or QApplication([])
        info = dict(NAME="Adamantium", ID="freebsd", VERSION_ID="16.0", VARIANT_ID="workstation",
                    ADAMANTIUM_VERSION="0.1.0-dev.23", ADAMANTIUM_CHANNEL="preview", BUILD_ID="R23")
        with patch.object(gui.platform, "freedesktop_os_release", return_value=info), \
                patch.object(gui.shutil, "which", return_value="/usr/local/bin/adamantium-discover"), \
                patch.object(gui.os, "access", return_value=True):
            window = gui.Workstation(initial_refresh=False)
            window.timer.stop()
            try:
                window.resize(640, 480)
                window.show()
                app.processEvents()
                self.assertEqual(window.tabs.currentWidget().horizontalScrollBar().maximum(), 0)
                groups = {group.title(): group for group in window.findChildren(QGroupBox)}
                about = [item.text() for item in groups["About"].findChildren(QLabel)]
                self.assertIn("Adamantium Workstation", about)
                self.assertIn("Version 0.1.0-dev.23  ·  Preview channel  ·  Build R23", about)
                self.assertNotIn("16.0", " ".join(about))
                release = window.destinations["Adamantium Updates"][1]
                review = window.destinations["Review app updates"][1]
                stage = window.destinations["Update apps"][1]
                self.assertTrue(groups["About"].isAncestorOf(release))
                for button in (review, stage):
                    self.assertTrue(groups["Applications"].isAncestorOf(button))
                with patch.object(window, "launch") as launch, patch.object(window, "run") as run, \
                        patch.object(gui, "QStorageInfo") as storage, patch.object(window, "boot_action") as boot:
                    release.click()
                    launch.assert_called_once_with("adamantium-discover", "--updates")
                    run.assert_not_called()
                    boot.assert_not_called()
                    review.click()
                    run.assert_called_once_with("pkexec", "--disable-internal-agent", gui.PORTS, "preview")
                    storage.root.return_value.fileSystemType.return_value = b"zfs"
                    stage.click()
                    boot.assert_called_once_with("stage")
                    window.destinations["About This System"][1].click()
                    launch.assert_called_with("systemsettings", "kcm_about-distro")
            finally:
                window.hide()
                window.deleteLater()
                app.processEvents()

        with patch.object(gui.platform, "freedesktop_os_release", return_value={"VERSION_ID": "16.0"}):
            self.assertEqual(gui.system_identity(), ("Adamantium", "Release information unavailable"))
        with patch.object(gui.platform, "freedesktop_os_release", side_effect=OSError):
            self.assertEqual(gui.system_identity(), ("Adamantium", "Release information unavailable"))

    def test_sound_metadata_readback(self):
        state = load("hoststate", "hoststate.py")
        for text, expected in (("key:'clock.force-quantum' value:'128'", 128),
                               ("key:'clock.force-quantum' value:'0'", 0), (None, None)):
            with patch.object(state, "output", side_effect=["Server Name: PulseAudio (on PipeWire)", text]):
                self.assertEqual(state.audio()["forced_quantum"], expected)

    def test_offline_help_topics(self):
        try:
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("PyQt6 unavailable")
        gui = load("hostsettings", "hostsettings.py")
        self.app = QApplication.instance() or QApplication([])
        window = gui.Workstation("sound", initial_refresh=False)
        window.timer.stop()
        self.addCleanup(window.deleteLater)
        headings = [window.sections.itemText(i) for i in range(window.sections.count())]
        guide = (ROOT / "HELP.md").read_text()
        self.assertEqual(re.findall(r"^## (.+)$", guide, re.M), headings)
        pages = {}

        def read_topics(dialog):
            selector = dialog.findChild(gui.QComboBox)
            text = dialog.findChild(gui.QTextBrowser)
            self.assertEqual(selector.currentText(), window.sections.currentText())
            for i in range(selector.count()):
                selector.setCurrentIndex(i)
                pages[selector.currentText()] = text.toPlainText().strip()

        with patch.object(gui.QDialog, "exec", read_topics):
            window.show_help()
        self.assertEqual(list(pages), headings)
        self.assertTrue(all(pages.values()))
        self.assertEqual(len(set(pages.values())), len(headings))

    def test_gui_updates(self):
        try:
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("PyQt6 unavailable")
        gui = load("hostsettings", "hostsettings.py")
        app = QApplication.instance() or QApplication([])
        setting = gui.Workstation(initial_refresh=False)
        data = {"version": 1, "release": "16.0-CURRENT", "cpu": "Test CPU", "cpus": 8,
                "memory": {"total": 40960, "free": 4096, "inactive": 8192},
                "power": {"suspend": True, "hibernate": False, "storage_supported": True},
                "graphics": {}, "audio": {}, "wifi": [{"interface": "wlan0", "ssid": "Test"}],
                "bluetooth": [{"node": "ubt0hci", "available": True}]}
        with patch.object(gui.os, "access", return_value=True):
            setting.show_inventory(data)
            self.assertTrue(setting.sleep_button.isEnabled())
            self.assertFalse(setting.hibernate_button.isEnabled())
            self.assertTrue(setting.claim_button.isEnabled())
            self.assertTrue(setting.wifi_controls[0].isEnabled())
            self.assertEqual(setting.memory_bar.value(), 70)
            with patch.object(setting, "launch") as run:
                setting.pair()
                self.assertEqual(run.call_args.args[-3:], ("scan", "-n", "ubt0hci"))
                setting.destinations["Jails"][1].click()
                run.assert_called_with("vmcenter")
            data["audio"] = {"pipewire": True, "forced_quantum": 128}
            setting.show_inventory(data)
            self.assertEqual(setting.fields["quantum"].text(), "128 frames")
            self.assertTrue(setting.apply_quantum.isEnabled())
            with patch.object(setting, "status_process") as process:
                process.state.return_value = gui.QProcess.ProcessState.Running
                setting.refresh()
                setting.refresh()
                process.start.assert_not_called()
                process.state.return_value = gui.QProcess.ProcessState.NotRunning
                setting.status_ready(0, gui.QProcess.ExitStatus.NormalExit)
                process.start.assert_called_once_with(gui.CTL, ["workstation-json"])
                self.assertFalse(setting.refresh_pending)
            setting.clear_inventory("Disconnected")
            self.assertFalse(setting.sleep_button.isEnabled())
            self.assertFalse(setting.wifi_controls[0].isEnabled())
            self.assertFalse(setting.ble_controls[0].isEnabled())
        setting.timer.stop()
        setting.deleteLater()
        app.processEvents()

    def test_control_page(self):
        try:
            from PyQt6.QtWidgets import QApplication, QMessageBox
        except ImportError:
            self.skipTest("PyQt6 unavailable")
        gui = load("hostsettings", "hostsettings.py")
        app = QApplication.instance() or QApplication([])
        window = gui.Workstation("control", initial_refresh=False)
        self.assertEqual(window.tabs.tabText(window.tabs.currentIndex()), "Adamantium Control")
        with patch.object(window, "privileged") as auth:
            window.preview()
            auth.assert_called_with("control", "plan", "--cores", "2", "--memory-mib", "2048")
            window.plan_guest.setText("gaming")
            self.assertFalse(window.plan_cores.isEnabled())
            window.preview()
            auth.assert_called_with("control", "plan", "--guest", "gaming")
        window.boot_name.setText("stage1")
        with patch.object(window, "launch") as launch, patch.object(QMessageBox, "question") as question:
            question.return_value = QMessageBox.StandardButton.No
            window.boot_action("trial")
            with patch.object(gui, "QStorageInfo") as storage:
                window.tabs.setCurrentIndex(gui.PAGES.index("system"))
                storage.root.return_value.fileSystemType.return_value = b"zfs"
                window.upgrade()
                self.assertEqual(window.tabs.currentIndex(), gui.PAGES.index("control"))
                self.assertIn("Create stage1", question.call_args.args[2])
                storage.root.return_value.fileSystemType.return_value = b"ufs"
                window.upgrade()
                self.assertIn("running system", question.call_args.args[2])
            launch.assert_not_called()
            question.return_value = QMessageBox.StandardButton.Yes
            window.boot_action("confirm")
            launch.assert_called_with("konsole", "--hold", "-e", "/usr/local/bin/sudo",
                                      gui.CONTROL, "update", "confirm", "stage1")
            with patch.object(window, "settings") as settings:
                window.boot_name.clear()
                window.boot_action("stage")
                name = window.boot_name.text()
                self.assertRegex(name, r"^adamantium-\d{8}-\d{6}$")
                settings.setValue.assert_called_once_with("lastUpdateName", name)
                window.boot_action("trial")
                self.assertEqual(launch.call_args.args[-2:], ("trial", name))
        window.timer.stop()
        window.deleteLater()
        app.processEvents()


class DesktopControlScripts(unittest.TestCase):
    def test_monitor_and_vm_stop_dispatch(self):
        source = (ROOT / "desktopctl.sh").read_text()
        body = "\n".join(
            WiFiScripts.function(source, name)
            for name in ("monitor_dispatch", "vm_stop_dispatch"))
        script = '''
            set -efu
            fail() { printf 'fail:%s\\n' "$*" >&2; exit 11; }
            usage() { printf 'usage\\n' >&2; exit 12; }
        ''' + body + '\n"$@"\n'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log = root / "log"

            def stub(name, label):
                path = root / name
                path.write_text(
                    f'#!/bin/sh\nprintf "%s %s\\n" {label} "$*" >> "$LOG"\n')
                path.chmod(0o755)
                return path

            monitor = stub("monitor-log", "monitor")
            vm = stub("vm-log", "vm")
            vmprofile = stub("vmprofile-log", "vmprofile")

            def run(*args):
                if log.exists():
                    log.unlink()
                result = subprocess.run(
                    ["sh", "-c", script, "sh", *args],
                    env={**os.environ, "LOG": str(log)},
                    capture_output=True, text=True, check=False)
                output = log.read_text() if log.exists() else ""
                return result.returncode, output, result.stderr

            for name, action in (("identify", "iic0"), ("identify", "iic12345"),
                                 ("identify", "status"), ("web", "host"),
                                 ("web.2-dev", "guest")):
                rc, output, err = run("monitor_dispatch", name, action, str(monitor))
                self.assertEqual(rc, 0, err)
                self.assertEqual(output, f"monitor {name} {action}\n")
            for name, action, expected_rc in (
                    ("", "status", 11), ("-bad", "status", 11),
                    (".bad", "status", 11), ("bad name", "status", 11),
                    ("a" * 129, "status", 11), ("web", "other", 12),
                    ("web", "", 12), ("identify", "iic", 12),
                    ("identify", "iic123456", 12)):
                rc, output, _ = run("monitor_dispatch", name, action, str(monitor))
                self.assertEqual(rc, expected_rc, (name, action))
                self.assertEqual(output, "", (name, action))

            state = root / "state"
            state.mkdir()
            (state / "web").write_text("manager=vm-bhyve\nstate=ready\n")
            (state / "other").write_text("manager=other\n")
            self.assertEqual(
                run("vm_stop_dispatch", "web", "graceful", str(vm), str(vmprofile),
                    str(state))[:2],
                (0, "vm desktop stop web graceful\n"))
            self.assertEqual(
                run("vm_stop_dispatch", "web", "force", str(vm), str(vmprofile),
                    str(state))[:2],
                (0, "vm desktop stop web force\n"))
            for name, mode in (("other", "graceful"), ("missing", "force")):
                rc, output, err = run("vm_stop_dispatch", name, mode, str(vm),
                                      str(vmprofile), str(state))
                self.assertEqual(rc, 0, err)
                self.assertEqual(output, f"vmprofile stop {name} {mode}\n")
            rc, output, err = run("vm_stop_dispatch", "web", "graceful",
                                  str(root / "not-executable"), str(vmprofile),
                                  str(state))
            self.assertEqual((rc, output), (0, "vmprofile stop web graceful\n"))
            outside = root / "outside-state"
            outside.write_text("manager=vm-bhyve\nstate=ready\n")
            (state / "linked").symlink_to(outside)
            self.assertEqual(
                run("vm_stop_dispatch", "linked", "force", str(vm), str(vmprofile),
                    str(state))[:2],
                (0, "vmprofile stop linked force\n"))
            for name, mode, expected_rc in (
                    ("", "graceful", 11), (".", "graceful", 11),
                    ("..", "graceful", 11), ("-bad", "graceful", 11),
                    ("bad name", "graceful", 11), ("web", "auto", 11),
                    ("web", "", 11)):
                rc, output, _ = run("vm_stop_dispatch", name, mode, str(vm),
                                    str(vmprofile), str(state))
                self.assertEqual(rc, expected_rc, (name, mode))
                self.assertEqual(output, "", (name, mode))


class WiFiScripts(unittest.TestCase):
    @staticmethod
    def function(source, name):
        match = re.search(rf"^{re.escape(name)}\(\)\n\{{.*?\n\}}", source, re.M | re.S)
        if match is None:
            raise AssertionError(f"{name} missing from shell script")
        return match.group(0)

    def test_roam_checks_deadline_without_undoing_automatic_roaming(self):
        source = (ROOT / "wifi-profiles.sh").read_text()
        functions = "\n".join(self.function(source, name)
                              for name in ("fail", "on_ap", "roam"))
        helper = ROOT.parent / "scripts" / "wlanconfig.subr"
        script = r'''
            set -efu
            . "$1"
            saved=$2 live=$2 iface=wlan0 ssid=4142 mode=psk
            origin=02:00:00:00:00:01 target=02:00:00:00:00:02
            candidates="$ssid $origin $target 5180 -40"
            elapsed=0 handoff=$3 destination=$4
            jot() { awk -v n="$1" 'BEGIN { for (i = 1; i <= n; i++) print i }'; }
            sleep() { elapsed=$((elapsed + $1)); }
            cli() {
                case "$1" in
                status)
                    ap=$origin
                    if [ "$elapsed" -ge "$handoff" ]; then ap=$destination; fi
                    printf 'bssid=%s\nssid=AB\nid_str=desktop_4142\nfreq=5180\n' "$ap"
                    printf 'wpa_state=COMPLETED\nkey_mgmt=WPA2-PSK\n'
                    ;;
                roam) printf '%s\n' "$*" >&2; printf 'OK\n' ;;
                *) return 1 ;;
                esac
            }
        ''' + functions + "\nroam\n"
        target = "02:00:00:00:00:02"
        for handoff, destination, expected in (
                (1, target, 0), (20, target, 0), (21, target, 1),
                (2, "02:00:00:00:00:03", 1)):
            with self.subTest(handoff=handoff, destination=destination), \
                    tempfile.NamedTemporaryFile() as profile:
                result = subprocess.run(
                    ["sh", "-c", script, "sh", str(helper), profile.name, str(handoff), destination],
                    capture_output=True, text=True)
                requests = [line for line in result.stderr.splitlines() if line.startswith("roam ")]
                self.assertEqual(requests, [f"roam from=02:00:00:00:00:01 {target}"])
                self.assertEqual(result.returncode, expected, result.stderr)
                if expected == 0:
                    self.assertIn(f"Connected to {target} on wlan0.", result.stdout)
                else:
                    self.assertIn("Could not verify", result.stderr)

    def test_profile_reload_retries_and_forgets_last_network(self):
        source = (ROOT / "wifi-profiles.sh").read_text()
        reload = self.function(source, "reload")
        script = '''
            set -efu
            sleep() { :; }
            fail() { printf '%s\\n' "$*" >&2; exit 1; }
            live="$1"
            log="$2"
            counter="$3"
            threshold="$4"
            cli() {
                printf '%s\\n' "$*" >> "$log"
                case "$1" in
                reconfigure)
                    count=0
                    if [ -f "$counter" ]; then count=$(cat "$counter"); fi
                    count=$((count + 1))
                    printf '%s' "$count" > "$counter"
                    if [ "$count" -ge "$threshold" ]; then printf OK; else printf FAIL; fi
                    ;;
                reassociate) printf '%s' "${REASSOCIATE:-OK}" ;;
                *) return 1 ;;
                esac
            }
        ''' + reload + "\nreload\n"
        cases = [
            ("# no networks\n", 1, "OK", 0, ["reconfigure"]),
            ("network={\n\tssid=4142\n}\n", 2, "OK", 0,
             ["reconfigure", "reconfigure", "reassociate"]),
            ("network={\n\tssid=4142\n}\n", 1, "FAIL", 1,
             ["reconfigure", "reassociate", "reconfigure", "reassociate",
              "reconfigure", "reassociate"]),
        ]
        for live_text, threshold, reassociate, expected_rc, expected in cases:
            with self.subTest(live=live_text, reassociate=reassociate), \
                    tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                live = root / "live.conf"
                live.write_text(live_text)
                log = root / "log"
                counter = root / "counter"
                result = subprocess.run(
                    ["sh", "-c", script, "sh", str(live), str(log), str(counter),
                     str(threshold)],
                    env={**os.environ, "REASSOCIATE": reassociate},
                    capture_output=True, text=True, check=False)
                self.assertEqual(result.returncode, expected_rc, result.stderr)
                calls = log.read_text().splitlines() if log.exists() else []
                self.assertEqual(calls, expected)

    def test_profile_waits_for_supplicant_pong(self):
        source = (ROOT / "wifi-profiles.sh").read_text()
        body = "\n".join(self.function(source, name)
                         for name in ("ping_supplicant", "wait_supplicant"))
        script = '''
            set -efu
            sleep() { :; }
            iface=wlan0
            counter="$1"
            threshold="$2"
            timeout() { local cmd="$2"; shift 2; "$cmd" "$@"; }
            wpa_cli() {
                count=0
                if [ -f "$counter" ]; then count=$(cat "$counter"); fi
                count=$((count + 1))
                printf '%s' "$count" > "$counter"
                if [ "$count" -ge "$threshold" ]; then printf PONG; else printf FAIL; fi
            }
        ''' + body + "\nwait_supplicant\n"
        with tempfile.TemporaryDirectory() as tmp:
            counter = Path(tmp) / "counter"
            result = subprocess.run(["sh", "-c", script, "sh", str(counter), "3"],
                                    capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(counter.read_text(), "3")
            counter.unlink()
            result = subprocess.run(["sh", "-c", script, "sh", str(counter), "99"],
                                    capture_output=True, text=True, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(counter.read_text(), "6")

    def test_recover_preserves_active_connection_states(self):
        source = (ROOT / "desktopctl.sh").read_text()
        functions = "\n".join(self.function(source, name)
                              for name in ("wifi_wait_pong", "wifi_ensure_supplicant",
                                           "wifi_reconnect_request", "wifi_recover"))
        script = '''
            set -eu
            sleep() { :; }
            fail() { printf '%s\\n' "$*" >&2; exit 1; }
            log="$1"
            timeout() { local cmd="$2"; shift 2; "$cmd" "$@"; }
            wpa_cli() {
                printf '%s\\n' "$*" >> "$log"
                case " $* " in
                *" status "*) printf '%s\\n' "$STATUS" ;;
                *) return 1 ;;
                esac
            }
            service() { printf 'service %s\\n' "$*" >> "$log"; return 0; }
            ifconfig() { printf 'ifconfig %s\\n' "$*" >> "$log"; return 0; }
            known_wlan() { return 0; }
        ''' + functions + "\nwifi_recover wlan0\n"
        for status in ("wpa_state=COMPLETED", "wpa_state=ASSOCIATING",
                       "wpa_state=4WAY_HANDSHAKE"):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as tmp:
                log = Path(tmp) / "log"
                result = subprocess.run(
                    ["sh", "-c", script, "sh", str(log)],
                    env={**os.environ, "STATUS": status},
                    capture_output=True, text=True, check=False)
                self.assertEqual(result.returncode, 0, result.stderr)
                calls = log.read_text()
                self.assertNotIn("service", calls)
                self.assertNotIn("reconfigure", calls)
                self.assertNotIn("reassociate", calls)

    def test_recover_starts_supplicant_and_retries_reconfigure(self):
        source = (ROOT / "desktopctl.sh").read_text()
        functions = "\n".join(self.function(source, name)
                              for name in ("wifi_wait_pong", "wifi_ensure_supplicant",
                                           "wifi_reconnect_request", "wifi_recover"))
        script = '''
            set -eu
            sleep() { :; }
            fail() { printf '%s\\n' "$*" >&2; exit 1; }
            log="$1"
            up="$2"
            counter="$3"
            timeout() { local cmd="$2"; shift 2; "$cmd" "$@"; }
            wpa_cli() {
                printf '%s\\n' "$*" >> "$log"
                case " $* " in
                *" status "*) return 1 ;;
                *" ping "*)
                    if [ -f "$up" ]; then printf PONG; else printf FAIL; fi
                    ;;
                *" reconfigure "*)
                    count=0
                    if [ -f "$counter" ]; then count=$(cat "$counter"); fi
                    count=$((count + 1))
                    printf '%s' "$count" > "$counter"
                    if [ "$count" -ge 2 ]; then printf OK; else printf FAIL; fi
                    ;;
                *" reassociate "*) printf OK ;;
                *) return 1 ;;
                esac
            }
            service() {
                printf 'service %s\\n' "$*" >> "$log"
                case "$1 $2" in
                "netif start") return 0 ;;
                "wpa_supplicant onestatus")
                    if [ -f "$up" ]; then return 0; else return 1; fi ;;
                "wpa_supplicant start"|"wpa_supplicant restart") : > "$up"; return 0 ;;
                esac
                return 1
            }
            ifconfig() { return 0; }
            known_wlan() { return 0; }
        ''' + functions + "\nwifi_recover wlan0\n"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log = root / "log"
            result = subprocess.run(
                ["sh", "-c", script, "sh", str(log), str(root / "up"),
                 str(root / "counter")],
                capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "OK")
            calls = log.read_text().splitlines()
            self.assertIn("service netif start wlan0", calls)
            self.assertIn("service wpa_supplicant start wlan0", calls)
            self.assertEqual(sum(call.endswith(" reconfigure") for call in calls), 2)
            self.assertEqual(sum(call.endswith(" reassociate") for call in calls), 1)

    def test_ensure_supplicant_restarts_unresponsive_service(self):
        source = (ROOT / "desktopctl.sh").read_text()
        functions = "\n".join(self.function(source, name)
                              for name in ("wifi_wait_pong", "wifi_ensure_supplicant"))
        script = '''
            set -eu
            sleep() { :; }
            up="$1"
            restarted="$2"
            log="$3"
            timeout() { local cmd="$2"; shift 2; "$cmd" "$@"; }
            wpa_cli() {
                printf '%s\\n' "$*" >> "$log"
                case " $* " in
                *" ping "*)
                    if [ -f "$restarted" ]; then printf PONG; else printf FAIL; fi
                    ;;
                *) return 1 ;;
                esac
            }
            service() {
                printf 'service %s\\n' "$*" >> "$log"
                case "$1 $2" in
                "wpa_supplicant onestatus")
                    if [ -f "$up" ]; then return 0; else return 1; fi ;;
                "wpa_supplicant restart") : > "$restarted"; return 0 ;;
                "wpa_supplicant start") return 1 ;;
                esac
                return 1
            }
        ''' + functions + "\nwifi_ensure_supplicant wlan0\n"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            up = root / "up"
            up.touch()
            restarted = root / "restarted"
            log = root / "log"
            result = subprocess.run(
                ["sh", "-c", script, "sh", str(up), str(restarted), str(log)],
                capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            calls = log.read_text()
            self.assertIn("service wpa_supplicant restart wlan0", calls)
            self.assertNotIn("service wpa_supplicant start wlan0", calls)

    def test_reconnect_requires_current_interface_and_reconfigures(self):
        source = (ROOT / "desktopctl.sh").read_text()
        functions = "\n".join(self.function(source, name)
                              for name in ("wifi_wait_pong", "wifi_ensure_supplicant",
                                           "wifi_reconnect_request", "wifi_reconnect"))
        script = '''
            set -eu
            sleep() { :; }
            fail() { printf '%s\\n' "$*" >&2; exit 1; }
            log="$1"
            timeout() { local cmd="$2"; shift 2; "$cmd" "$@"; }
            ifconfig() {
                case "$*" in
                "-g wlan") printf 'wlan0\\n' ;;
                *) return 1 ;;
                esac
            }
            wpa_cli() {
                printf '%s\\n' "$*" >> "$log"
                case " $* " in
                *" ping "*) printf PONG ;;
                *" reconfigure "*) printf OK ;;
                *" reassociate "*) printf OK ;;
                *) return 1 ;;
                esac
            }
        ''' + functions + '\nwifi_reconnect "$2"\n'
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "log"
            result = subprocess.run(
                ["sh", "-c", script, "sh", str(log), "wlan0"],
                capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "OK")
            calls = log.read_text().splitlines()
            self.assertTrue(any(call.endswith(" reconfigure") for call in calls))
            self.assertTrue(any(call.endswith(" reassociate") for call in calls))
            log.unlink()
            result = subprocess.run(
                ["sh", "-c", script, "sh", str(log), "wlan1"],
                capture_output=True, text=True, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("select a current wireless interface", result.stderr)
            self.assertFalse(log.exists())


class ZfsDesktop(unittest.TestCase):
    @staticmethod
    def fixture():
        return {
            "version": 1, "release": "16.0-CURRENT", "cpu": "Test CPU", "cpus": 8,
            "memory": {"total": 40960, "free": 4096, "inactive": 8192},
            "power": {"suspend": True, "hibernate": False, "storage_supported": True},
            "graphics": {}, "audio": {}, "wifi": [], "bluetooth": [],
            "zfs": {
                "available": True, "error": "", "root": "zroot/ROOT/default",
                "boot_environments": [{"name": "default", "flags": "NR", "mount": "/"}],
                "protected": ["zroot", "zroot/ROOT", "zroot/ROOT/default"],
                "pools": [{"name": "zroot", "size": 1099511627776, "alloc": 1073741824,
                           "free": 1098437885952, "frag": 4, "cap": 1, "dedup": "1.00x",
                           "health": "ONLINE", "state": "ONLINE",
                           "scan": "scrub repaired 0B in 00:01:00",
                           "errors": "No known data errors", "scrub_active": False,
                           "scrub_paused": False, "resilver_active": False}],
                "datasets": [
                    {"name": "zroot", "type": "filesystem", "used": 1073741824,
                     "avail": 1098437885952, "mountpoint": "none", "compression": "lz4",
                     "readonly": False, "origin": "", "mounted": False},
                    {"name": "zroot/ROOT", "type": "filesystem", "used": 4096,
                     "avail": 1098437885952, "mountpoint": "none", "compression": "lz4",
                     "readonly": False, "origin": "", "mounted": False},
                    {"name": "zroot/ROOT/default", "type": "filesystem", "used": 1048576,
                     "avail": 1098437885952, "mountpoint": "/", "compression": "lz4",
                     "readonly": False, "origin": "", "mounted": True},
                    {"name": "zroot/home", "type": "filesystem", "used": 32768,
                     "avail": 1098437885952, "mountpoint": "/home", "compression": "zstd",
                     "readonly": False, "origin": "", "mounted": True},
                    {"name": "zroot/empty", "type": "filesystem", "used": 0,
                     "avail": 1098437885952, "mountpoint": "/empty", "compression": "lz4",
                     "readonly": False, "origin": "", "mounted": False},
                    {"name": "zroot/scratch", "type": "filesystem", "used": 0,
                     "avail": 1098437885952, "mountpoint": "/scratch", "compression": "lz4",
                     "readonly": False, "origin": "", "mounted": False},
                    {"name": "zroot/vol", "type": "volume", "used": 0,
                     "avail": 1098437885952, "mountpoint": "-", "compression": "lz4",
                     "readonly": False, "origin": "", "mounted": False},
                    {"name": "zroot/clone", "type": "filesystem", "used": 0,
                     "avail": 1098437885952, "mountpoint": "/clone", "compression": "lz4",
                     "readonly": False, "origin": "zroot/home@before", "mounted": False},
                ],
                "snapshots": [
                    {"name": "zroot/home@before", "dataset": "zroot/home",
                     "snapshot": "before", "pool": "zroot", "used": 0, "refer": 4096,
                     "creation": 1700000000, "creation_text": ""},
                    {"name": "zroot/empty@clean", "dataset": "zroot/empty",
                     "snapshot": "clean", "pool": "zroot", "used": 0, "refer": 4096,
                     "creation": 1700000000, "creation_text": ""},
                    {"name": "zroot/ROOT/default@boot", "dataset": "zroot/ROOT/default",
                     "snapshot": "boot", "pool": "zroot", "used": 0, "refer": 4096,
                     "creation": 1700000000, "creation_text": ""},
                ],
            },
        }

    def test_zfs_transfer_confirmations(self):
        try:
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("PyQt6 unavailable")
        gui = load("hostsettings", "hostsettings.py")
        app = QApplication.instance() or QApplication([])
        window = gui.Workstation("control", initial_refresh=False)
        window.timer.stop()
        data = self.fixture()
        report = data["zfs"]
        try:
            with (patch.object(gui.os, "access", return_value=True),
                  patch.object(window, "privileged") as auth,
                  patch.object(gui.QInputDialog, "getItem") as select,
                  patch.object(gui.QMessageBox, "question") as confirm,
                  patch.object(gui.QMessageBox, "warning") as warn):
                window.show_inventory(data)
                window.zfs_snapshot.setCurrentText("zroot/home@before")
                self.assertFalse(window.zfs_backup.isEnabled())
                self.assertTrue(window.zfs_restore.isEnabled())
                report["pools"].append(dict(report["pools"][0], name="vault"))
                report["datasets"].append(dict(report["datasets"][0], name="vault"))
                window.show_inventory(data)
                self.assertTrue(window.zfs_backup.isEnabled())
                confirm.return_value = gui.QMessageBox.StandardButton.No
                select.return_value = ("vault/home", True)
                window.zfs_backup.click()
                auth.assert_not_called()
                self.assertIn("vault/home", select.call_args.args[3])
                # A previous destination may have a completely different
                # name. Prefer a real matching copy over a guessed path.
                report["datasets"].append(dict(report["datasets"][0], name="vault/archives",
                                                pool="vault", readonly=True, mounted=False))
                before = next(row for row in report["snapshots"] if row["name"] == "zroot/home@before")
                before["other_pool_copies"] = ["vault/archives@renamed"]
                window.show_inventory(data)
                window.zfs_backup.click()
                self.assertEqual(select.call_args.args[3][0], "vault/archives")
                auth.assert_not_called()
                confirm.return_value = gui.QMessageBox.StandardButton.Yes
                window.zfs_backup.click()
                auth.assert_called_once_with("control", "zfs", "backup", "zroot/home@before", "vault/home")
                auth.reset_mock()
                for target in ("zroot/home", "zroot/ROOT/oops", "zroot/vol/child", "vault/../test"):
                    select.return_value = (target, True)
                    window.zfs_restore.click()
                self.assertEqual(warn.call_count, 4)
                auth.assert_not_called()
                select.return_value = ("zroot/recovered", True)
                window.zfs_restore.click()
                auth.assert_called_once_with("control", "zfs", "restore", "zroot/home@before",
                                             "zroot/recovered")
                report["root_error"] = "Root unknown"
                window.show_inventory(data)
                self.assertFalse(window.zfs_restore.isEnabled())
                self.assertFalse(window.zfs_backup.isEnabled())
        finally:
            window.close()
            app.processEvents()

    def test_zfs_inventory_controls_and_actions(self):
        try:
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("PyQt6 unavailable")
        gui = load("hostsettings", "hostsettings.py")
        app = QApplication.instance() or QApplication([])
        window = gui.Workstation("control", initial_refresh=False)
        window.timer.stop()
        data = self.fixture()
        try:
            with patch.object(gui.os, "access", return_value=True):
                window.show_inventory(data)
                self.assertIn("zroot", window.fields["zfs_pools"].text())
                self.assertIn("ONLINE", window.fields["zfs_pools"].text())
                self.assertIn("scrub repaired", window.fields["zfs_pools"].text())
                self.assertEqual(window.fields["zfs_root"].text(),
                                 "zroot/ROOT/default · 1 boot environment")
                self.assertEqual(window.zfs_pool.currentText(), "zroot")
                self.assertIn("1% used", window.fields["zfs_pool_detail"].text())
                self.assertIn("scan: scrub repaired", window.fields["zfs_pool_detail"].text())
                self.assertTrue(window.zfs_details_button.isEnabled())
                self.assertTrue(window.zfs_scrub_start.isEnabled())
                self.assertFalse(window.zfs_scrub_stop.isEnabled())
                self.assertTrue(window.zfs_clear.isEnabled())
                window.zfs_dataset.setCurrentText("zroot/home")
                self.assertIn("mounted", window.fields["zfs_dataset_detail"].text())
                self.assertIn("compression zstd", window.fields["zfs_dataset_detail"].text())
                self.assertTrue(window.zfs_snapshot_name.isEnabled())
                self.assertTrue(window.zfs_snapshot_create.isEnabled())
                self.assertTrue(window.zfs_new_dataset.isEnabled())
                self.assertTrue(window.zfs_dataset_create.isEnabled())
                self.assertFalse(window.zfs_dataset_destroy.isEnabled())
                window.zfs_snapshot.setCurrentText("zroot/home@before")
                self.assertIn("clone origin", window.fields["zfs_snapshot_detail"].text())
                self.assertFalse(window.zfs_snapshot_destroy.isEnabled())
                self.assertTrue(window.zfs_snapshot_rollback.isEnabled())
                window.zfs_snapshot.setCurrentText("zroot/empty@clean")
                self.assertTrue(window.zfs_snapshot_destroy.isEnabled())
                self.assertTrue(window.zfs_snapshot_rollback.isEnabled())
                window.zfs_dataset.setCurrentText("zroot/ROOT/default")
                self.assertIn("protected", window.fields["zfs_dataset_detail"].text())
                self.assertFalse(window.zfs_dataset_destroy.isEnabled())
                self.assertFalse(window.zfs_dataset_create.isEnabled())
                self.assertFalse(window.zfs_new_dataset.isEnabled())
                window.zfs_dataset.setCurrentText("zroot/ROOT")
                self.assertFalse(window.zfs_dataset_create.isEnabled())
                window.zfs_dataset.setCurrentText("zroot")
                self.assertTrue(window.zfs_dataset_create.isEnabled())
                window.zfs_snapshot.setCurrentText("zroot/ROOT/default@boot")
                self.assertFalse(window.zfs_snapshot_rollback.isEnabled())
                window.zfs_dataset.setCurrentText("zroot/scratch")
                self.assertTrue(window.zfs_dataset_destroy.isEnabled())
                window.zfs_dataset.setCurrentText("zroot/vol")
                self.assertFalse(window.zfs_dataset_create.isEnabled())
                self.assertFalse(window.zfs_new_dataset.isEnabled())
                self.assertTrue(window.zfs_dataset_destroy.isEnabled())

                window.zfs_dataset.setCurrentText("zroot/home")
                window.zfs_snapshot_name.setText("backup")
                with patch.object(window, "privileged") as auth, \
                        patch.object(gui.QMessageBox, "question",
                                     return_value=gui.QMessageBox.StandardButton.No) as question:
                    window.zfs_snapshot_create_action()
                    auth.assert_not_called()
                    question.return_value = gui.QMessageBox.StandardButton.Yes
                    window.zfs_snapshot_create_action()
                    auth.assert_called_once_with("control", "zfs", "snapshot-create",
                                                 "zroot/home", "backup")
                    self.assertIn("zroot/home@backup", question.call_args.args[2])
                window.zfs_snapshot_name.setText("bad name")
                with patch.object(window, "privileged") as auth, \
                        patch.object(gui.QMessageBox, "warning") as warning:
                    window.zfs_snapshot_create_action()
                    warning.assert_called_once()
                    auth.assert_not_called()
                window.zfs_snapshot_name.setText("before")
                with patch.object(window, "privileged") as auth, \
                        patch.object(gui.QMessageBox, "warning") as warning:
                    window.zfs_snapshot_create_action()
                    warning.assert_called_once()
                    auth.assert_not_called()

                window.zfs_dataset.setCurrentText("zroot/home")
                window.zfs_new_dataset.setText("media")
                with patch.object(window, "privileged") as auth, \
                        patch.object(gui.QMessageBox, "question",
                                     return_value=gui.QMessageBox.StandardButton.Yes) as question:
                    window.zfs_dataset_create_action()
                    auth.assert_called_once_with("control", "zfs", "dataset-create",
                                                 "zroot/home", "media")
                    self.assertIn("zroot/home/media", question.call_args.args[2])
                window.zfs_new_dataset.setText("bad/name")
                with patch.object(window, "privileged") as auth, \
                        patch.object(gui.QMessageBox, "warning") as warning:
                    window.zfs_dataset_create_action()
                    warning.assert_called_once()
                    auth.assert_not_called()
                window.zfs_dataset.setCurrentText("zroot")
                window.zfs_new_dataset.setText("home")
                with patch.object(window, "privileged") as auth, \
                        patch.object(gui.QMessageBox, "warning") as warning:
                    window.zfs_dataset_create_action()
                    warning.assert_called_once()
                    auth.assert_not_called()
                window.zfs_dataset.setCurrentText("zroot/scratch")
                with patch.object(window, "privileged") as auth, \
                        patch.object(gui.QMessageBox, "question",
                                     return_value=gui.QMessageBox.StandardButton.Yes) as question:
                    window.zfs_dataset_destroy_action()
                    auth.assert_called_once_with("control", "zfs", "dataset-destroy",
                                                 "zroot/scratch")
                    self.assertIn("Permanently destroy", question.call_args.args[2])

                window.zfs_snapshot.setCurrentText("zroot/empty@clean")
                with patch.object(window, "privileged") as auth, \
                        patch.object(gui.QMessageBox, "question",
                                     return_value=gui.QMessageBox.StandardButton.Yes):
                    window.zfs_snapshot_action("snapshot-destroy")
                    auth.assert_called_once_with("control", "zfs", "snapshot-destroy",
                                                 "zroot/empty@clean")
                with patch.object(window, "privileged") as auth, \
                        patch.object(gui.QMessageBox, "question",
                                     return_value=gui.QMessageBox.StandardButton.Yes):
                    window.zfs_snapshot_action("snapshot-rollback")
                    auth.assert_called_once_with("control", "zfs", "snapshot-rollback",
                                                 "zroot/empty@clean")

                window.zfs_pool.setCurrentText("zroot")
                for operation, args in (("scrub-start", ["zroot"]), ("scrub-stop", ["zroot"]),
                                        ("clear", ["zroot"])):
                    with patch.object(window, "privileged") as auth, \
                            patch.object(gui.QMessageBox, "question",
                                         return_value=gui.QMessageBox.StandardButton.Yes):
                        window.zfs_scrub(operation)
                        auth.assert_called_once_with("control", "zfs", operation, *args)
                with patch.object(window, "privileged") as auth:
                    window.zfs_details_button.click()
                    auth.assert_called_once_with("control", "zfs", "status")

                pool = data["zfs"]["pools"][0]
                active = dict(data, zfs=dict(data["zfs"], pools=[dict(pool, scrub_active=True)]))
                window.show_inventory(active)
                self.assertFalse(window.zfs_scrub_start.isEnabled())
                self.assertTrue(window.zfs_scrub_stop.isEnabled())
                paused = dict(data, zfs=dict(data["zfs"],
                                             pools=[dict(pool, scrub_active=True, scrub_paused=True)]))
                window.show_inventory(paused)
                self.assertTrue(window.zfs_scrub_start.isEnabled())
                self.assertTrue(window.zfs_scrub_stop.isEnabled())
                resilver = dict(data, zfs=dict(data["zfs"], pools=[dict(pool, resilver_active=True)]))
                window.show_inventory(resilver)
                self.assertFalse(window.zfs_scrub_start.isEnabled())
                self.assertFalse(window.zfs_scrub_stop.isEnabled())

                uncertain = dict(data["zfs"], root="", protected=[],
                                 root_error="Cannot verify the root filesystem.")
                window.show_inventory(dict(data, zfs=uncertain))
                window.zfs_dataset.setCurrentText("zroot/scratch")
                window.zfs_snapshot.setCurrentText("zroot/ROOT/default@boot")
                self.assertIn("Cannot verify", window.fields["zfs_root"].text())
                self.assertFalse(window.zfs_dataset_create.isEnabled())
                self.assertFalse(window.zfs_dataset_destroy.isEnabled())
                self.assertFalse(window.zfs_snapshot_rollback.isEnabled())
                self.assertTrue(window.zfs_snapshot_create.isEnabled())
                self.assertTrue(window.zfs_scrub_start.isEnabled())

                transient = dict(data["zfs"], snapshots=[
                    {"name": "zroot/ROOT/new@boot", "dataset": "zroot/ROOT/new", "snapshot": "boot"},
                    {"name": "zroot/home@a%b", "dataset": "zroot/home", "snapshot": "a%b"}])
                window.show_inventory(dict(data, zfs=transient))
                window.zfs_snapshot.setCurrentText("zroot/ROOT/new@boot")
                self.assertFalse(window.zfs_snapshot_rollback.isEnabled())
                window.zfs_snapshot.setCurrentText("zroot/home@a%b")
                self.assertFalse(window.zfs_snapshot_destroy.isEnabled())

                window.clear_inventory("Disconnected")
                self.assertEqual(window.zfs_pool.count(), 0)
                self.assertEqual(window.zfs_dataset.count(), 0)
                self.assertEqual(window.zfs_snapshot.count(), 0)
                self.assertEqual(window.fields["zfs_pools"].text(), "Unavailable")
                self.assertEqual(window.fields["zfs_dataset_detail"].text(), "Unavailable")
                self.assertFalse(window.zfs_details_button.isEnabled())
                self.assertFalse(window.zfs_new_dataset.isEnabled())
                unavailable = dict(data, zfs={"available": False,
                                             "error": "ZFS module not loaded"})
                window.show_inventory(unavailable)
                self.assertIn("ZFS module not loaded", window.fields["zfs_pools"].text())
                self.assertFalse(window.zfs_details_button.isEnabled())
                self.assertEqual(window.fields["zfs_pool_detail"].text(), "Unavailable")
        finally:
            window.timer.stop()
            window.deleteLater()
            app.processEvents()


class DesktopAppearance(unittest.TestCase):
    appearance = ROOT / "appearance"

    def test_kde_about_uses_os_release_product_and_build(self):
        config = (self.appearance / "kcm-about-distrorc").read_text().splitlines()
        self.assertIn("Name=Adamantium", config)
        self.assertIn("UseOSReleaseVersion=true", config)
        self.assertIn("ShowBuild=true", config)
        self.assertIn("LogoPath=/usr/local/share/icons/hicolor/scalable/apps/adamantium.svg", config)
        self.assertFalse(any(line.startswith(("Version=", "Variant=")) for line in config))

    def test_notification_defaults(self):
        values = {}
        group = None
        for raw in (self.appearance / "plasmanotifyrc").read_text().splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("[") and line.endswith("]"):
                group = line[1:-1]
                values.setdefault(group, {})
                continue
            key, value = line.split("=", 1)
            values[group][key.strip()] = value.strip()
        self.assertEqual(values, {
            "Notifications": {
                "CriticalInDndMode": "true", "LowPriorityPopups": "true",
                "LowPriorityHistory": "false", "PopupPosition": "3",
                "PopupTimeout": "6000", "ShowPopupTimeout": "true",
            },
            "DoNotDisturb": {
                "WhenScreensMirrored": "true", "WhenScreenSharing": "true",
                "WhenFullscreen": "true", "NotificationSoundsMuted": "false",
            },
            "Jobs": {"InNotifications": "true", "PermanentPopups": "true"},
            "Badges": {"InTaskManager": "true"},
            "Applications][org.kde.spectacle": {"ShowPopupsInDndMode": "true"},
            "Applications][org.kde.powerdevil": {"ShowPopupsInDndMode": "true"},
            "Applications][org.kde.klipper": {"ShowInHistory": "false"},
            "Applications][org.kde.drkonqi": {"ShowInHistory": "false"},
            "Services][libnotificationmanager": {"ShowInHistory": "false"},
        })

    def test_control_panel_compiles(self):
        script = """import sys
try:
    from PyQt6.QtCore import QUrl
    from PyQt6.QtGui import QGuiApplication
    from PyQt6.QtQml import QQmlComponent, QQmlEngine
except ImportError:
    raise SystemExit(77)
app = QGuiApplication([])
engine = QQmlEngine()
component = QQmlComponent(engine, QUrl.fromLocalFile(sys.argv[1]))
if component.status() != QQmlComponent.Status.Ready:
    print(component.errorString(), file=sys.stderr)
    raise SystemExit(1)
root = component.create()
if root is None:
    print(component.errorString(), file=sys.stderr)
    raise SystemExit(1)
"""
        result = subprocess.run(
            [sys.executable, "-c", script, str(self.appearance / "ControlPanel.qml")],
            env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
            capture_output=True, text=True)
        if result.returncode == 77:
            self.skipTest("PyQt6 QtQml unavailable")
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_notification_icon_and_panel(self):
        icon = (self.appearance / "notifications.svg").read_text()
        self.assertIn('viewBox="0 0 24 24"', icon)
        self.assertIn('fill="white"', icon)
        self.assertIn("<path", icon)
        qml = (self.appearance / "ControlPanel.qml").read_text()
        self.assertIn("popupOpen: applet.expanded", (self.appearance / "Controls.qml").read_text())
        self.assertIn("onPopupOpenChanged:", qml)
        positions = re.findall(r"Notifications\.Settings\.(CloseToWidget|TopLeft|TopCenter|"
                               r"TopRight|BottomLeft|BottomCenter|BottomRight)", qml)
        self.assertEqual(positions, ["CloseToWidget", "TopLeft", "TopCenter", "TopRight",
                                     "BottomLeft", "BottomCenter", "BottomRight"])
        for property_name in ("popupPosition", "popupTimeout", "showPopupTimeout",
                              "lowPriorityPopups", "lowPriorityHistory",
                              "criticalPopupsInDoNotDisturbMode",
                              "notificationSoundsInhibited", "jobsInNotifications",
                              "permanentJobPopups", "badgesInTaskManager",
                              "inhibitNotificationsWhenFullscreen",
                              "inhibitNotificationsWhenScreenSharing",
                              "inhibitNotificationsWhenScreensMirrored",
                              "notificationsInhibitedUntil"):
            with self.subTest(property=property_name):
                self.assertIn("notifications." + property_name, qml)
        self.assertIn("onValueChanged", qml)
        self.assertIn("timeoutSave.restart()", qml)
        self.assertIn("timeoutSave.stop()", qml)
        self.assertGreaterEqual(qml.count("notifications.save()"), 15)
        makefile = (ROOT.parent / "Makefile").read_text()
        for entry in ("desktop/appearance/notifications.svg",
                      "desktop/appearance/plasmanotifyrc",
                      "desktop/appearance/ControlPanel.qml", "desktop/zfsmgr.py"):
            with self.subTest(entry=entry):
                self.assertIn(entry, makefile)

    def test_install_preserves_notification_configuration(self):
        source = (self.appearance / "plasmanotifyrc").read_bytes()
        script = str(self.appearance / "install.sh")
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)
            result = subprocess.run(["sh", script, str(target)],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            xdg = target / "usr/local/etc/xdg"
            installed = xdg / "plasmanotifyrc"
            self.assertEqual(installed.read_bytes(), source)
            self.assertEqual((target / "usr/local/share/plasma/plasmoids/org.adamantium.controls/"
                              "contents/ui/notifications.svg").read_bytes(),
                             (self.appearance / "notifications.svg").read_bytes())
            custom = b"[Notifications]\nPopupPosition=0\n"
            installed.write_bytes(custom)
            result = subprocess.run(["sh", script, str(target)],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(installed.read_bytes(), custom)
            installed.unlink()
            target_file = target / "custom-notifyrc"
            target_file.write_bytes(custom)
            installed.symlink_to(target_file)
            result = subprocess.run(["sh", script, str(target)],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(installed.is_symlink())
            self.assertEqual(target_file.read_bytes(), custom)



class GnuPGSettings(unittest.TestCase):
    def setUp(self):
        self.gnupg = load("gnupgsettings_tests", "gnupgsettings.py")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "gnupg"
        environment = patch.dict(os.environ, {"GNUPGHOME": str(self.home)})
        environment.start()
        self.addCleanup(environment.stop)

    @staticmethod
    def colon(*values):
        return ":".join(values)

    def keyring_text(self):
        alice = "1111111111111111111111111111111111111111"
        alice_sub = "2222222222222222222222222222222222222222"
        bob = "3333333333333333333333333333333333333333"
        carol = "4444444444444444444444444444444444444444"
        public = "\n".join([
            self.colon("pub", "u", "255", "22", "ALICEID", "1700000000", "1800000000",
                       "", "", "", "", "scESC"),
            self.colon("fpr", "", "", "", "", "", "", "", "", alice),
            self.colon("uid", "-", "", "", "", "1700000000", "", "HASH", "",
                       r"Alice \x3calice@example.org\x3e"),
            self.colon("sub", "-", "255", "18", "ALICESUB", "1700000000", "1800000000",
                       "", "", "", "", "e"),
            self.colon("fpr", "", "", "", "", "", "", "", "", alice_sub),
            self.colon("pub", "-", "2048", "1", "BOBID", "1600000000", "", "", "", "", "", "sc"),
            self.colon("fpr", "", "", "", "", "", "", "", "", bob),
            self.colon("uid", "-", "", "", "", "1600000000", "", "HASH", "",
                       "Bob <bob@example.org>"),
        ]) + "\n"
        secret = "\n".join([
            self.colon("sec", "u", "255", "22", "ALICEID", "1700000000", "1800000000",
                       "", "", "", "", "scESC"),
            self.colon("fpr", "", "", "", "", "", "", "", "", alice),
            self.colon("uid", "-", "", "", "", "1700000000", "", "HASH", "",
                       "Alice <alice@example.org>"),
            self.colon("ssb", "u", "255", "18", "ALICESUB", "1700000000", "1800000000",
                       "", "", "", "", "e"),
            self.colon("fpr", "", "", "", "", "", "", "", "", alice_sub),
            self.colon("sec", "u", "255", "22", "CAROLID", "1500000000", "", "", "", "", "sc"),
            self.colon("fpr", "", "", "", "", "", "", "", "", carol),
            self.colon("uid", "-", "", "", "", "1500000000", "", "HASH", "",
                       "Carol <carol@example.org>"),
        ]) + "\n"
        return alice, alice_sub, bob, carol, public, secret

    def test_run_helpers_and_errors(self):
        completed = types.SimpleNamespace(returncode=0, stdout=b"out\n", stderr=b"warn\n")
        with patch.object(self.gnupg.subprocess, "run", return_value=completed) as execute:
            self.assertEqual(self.gnupg.run("gpg", "--version"), "out\n")
            args, kwargs = execute.call_args
            self.assertEqual(args[0], ["gpg", "--version"])
            self.assertIsNone(kwargs["input"])
            self.assertIs(kwargs["stdin"], self.gnupg.subprocess.DEVNULL)
            self.assertTrue(kwargs["capture_output"])
            self.assertFalse(kwargs["text"])
            self.assertEqual(kwargs["timeout"], 30)
            self.assertEqual(self.gnupg.run("gpg", include_stderr=True), "out\nwarn\n")
            self.assertEqual(self.gnupg.run("gpg", input_data="secret"), "out\n")
            self.assertEqual(execute.call_args.kwargs["input"], b"secret")
            self.assertEqual(self.gnupg.run("gpg", timeout=5, input_data=b"\x00"), "out\n")
            self.assertEqual(execute.call_args.kwargs["timeout"], 5)
            self.assertEqual(execute.call_args.kwargs["input"], b"\x00")
        failed = types.SimpleNamespace(returncode=2,
                                       stdout=b"ignored", stderr=b"  first\n\tsecond" + b" x" * 300)
        with patch.object(self.gnupg.subprocess, "run", return_value=failed):
            with self.assertRaises(ValueError) as caught:
                self.gnupg.run("gpg")
        self.assertEqual(len(str(caught.exception)), 240)
        self.assertNotIn("\n", str(caught.exception))
        self.assertTrue(str(caught.exception).startswith("first second"))
        with patch.object(self.gnupg.subprocess, "run",
                          return_value=types.SimpleNamespace(returncode=1, stdout=b"", stderr=b"  ")):
            with self.assertRaises(ValueError) as caught:
                self.gnupg.run("gpg")
        self.assertEqual(str(caught.exception), "GnuPG request failed.")
        for error in (OSError("missing"), subprocess.TimeoutExpired(["gpg"], 1)):
            with patch.object(self.gnupg.subprocess, "run", side_effect=error):
                with self.assertRaises(ValueError) as caught:
                    self.gnupg.run("gpg")
            self.assertEqual(str(caught.exception), "Could not run GnuPG.")
        self.assertEqual(self.gnupg.read_text(lambda *_: "ok"), "ok")
        self.assertEqual(self.gnupg.read_text(
            lambda *_: subprocess.CompletedProcess([], 0, stdout=b"bytes", stderr=b"")), "bytes")
        self.assertIsNone(self.gnupg.read_text(
            lambda *_: subprocess.CompletedProcess([], 1, stdout=b"bytes", stderr=b"")))
        self.assertIsNone(self.gnupg.read_text(lambda *_: 3))
        for error in (ValueError("bad"), OSError("bad"), subprocess.TimeoutExpired(["gpg"], 1)):
            with patch.object(self.gnupg, "run", side_effect=error):
                self.assertIsNone(self.gnupg.read_text(self.gnupg.run, "gpg"))
        self.assertEqual(self.gnupg.version_tuple("gpg (GnuPG) 2.4.9\n"), (2, 4, 9))
        self.assertEqual(self.gnupg.version_tuple("no version"), ())
        self.assertEqual(self.gnupg.version_tuple(None), ())

    def test_inventory_states_and_keyring(self):
        with patch.object(self.gnupg, "installed", return_value=False), \
                patch.object(self.gnupg, "run") as execute:
            info = self.gnupg.inventory()
        self.assertFalse(info["installed"])
        self.assertEqual(info["error"], "GnuPG is not installed.")
        execute.assert_not_called()
        self.assertEqual(self.gnupg.inventory(lambda *_: None)["error"],
                         "Could not read the GnuPG version.")
        self.assertEqual(self.gnupg.inventory(lambda *_: "gpg without a version")["error"],
                         "GnuPG is not available.")
        version = "gpg (GnuPG) 2.4.9\n"
        info = self.gnupg.inventory(lambda *_: version)
        self.assertTrue(info["installed"])
        self.assertTrue(info["modern"])
        self.assertEqual(info["version"], "2.4.9")
        self.assertFalse(info["homedir_exists"])
        self.assertEqual(info["keys"], [])
        self.home.mkdir()
        self.home.chmod(0o755)
        alice, alice_sub, bob, carol, public, secret = self.keyring_text()
        replies = {
            "--version": version,
            "--list-keys": public,
            "--list-secret-keys": secret,
        }

        def reader(*args):
            return replies.get(args[-1])

        info = self.gnupg.inventory(reader)
        self.assertTrue(info["homedir_exists"])
        self.assertFalse(info["permissions_ok"])
        self.assertEqual(info["error"], "")
        self.assertEqual(info["secret_keys"], 2)
        self.assertEqual([key["uid"] for key in info["keys"]],
                         ["Alice <alice@example.org>", "Carol <carol@example.org>",
                          "Bob <bob@example.org>"])
        alice_key = info["keys"][0]
        self.assertTrue(alice_key["secret"])
        self.assertEqual(alice_key["fingerprint"], alice)
        self.assertEqual(alice_key["id"], "ALICEID")
        self.assertEqual(alice_key["algorithm"], "EdDSA")
        self.assertEqual(alice_key["bits"], 255)
        self.assertEqual(alice_key["validity"], "u")
        self.assertEqual(alice_key["capabilities"], "scESC")
        self.assertEqual(alice_key["created"], "2023-11-14")
        self.assertEqual(alice_key["expires"], "2027-01-15")
        self.assertEqual(alice_key["subkeys"][0]["fingerprint"], alice_sub)
        self.assertEqual(alice_key["subkeys"][0]["algorithm"], "ECDH")
        self.assertTrue(alice_key["subkeys"][0]["secret"])
        self.assertEqual(info["keys"][1]["fingerprint"], carol)
        self.assertTrue(info["keys"][1]["secret"])
        self.assertFalse(info["keys"][2]["secret"])
        self.assertEqual(info["keys"][2]["fingerprint"], bob)
        self.assertEqual(info["keys"][2]["algorithm"], "RSA")
        self.assertEqual(info["keys"][2]["expires"], "")
        partial = self.gnupg.inventory(lambda *args: version if args[-1] == "--version" else None)
        self.assertEqual(partial["error"], "Could not read the GnuPG keyring.")
        with patch.object(self.gnupg, "installed", return_value=True), \
                patch.object(self.gnupg, "run", side_effect=[version, public, secret]):
            info = self.gnupg.inventory()
        self.assertEqual(info["secret_keys"], 2)

    def test_keyring_parsing_edge_cases(self):
        self.assertEqual(self.gnupg.parse_keyring(""), [])
        text = "\n".join([
            self.colon("pub", "-", "0", "", "SHORTID", "", "", "", "", "", "", ""),
            self.colon("fpr", "", "", "", "", "", "", "", "", "abcdef"),
            self.colon("uid", "-", "", "", "", "", "", "", "", r"Bad \xZZ name"),
            self.colon("fpr", "", "", "", "", "", "", "", "", "0123456789abcdef"),
            self.colon("sub", "-", "0", "99", "SUB", "", "", "", "", "", "", ""),
            self.colon("uid", "-", "", "", "", "", "", "", "", "ignored"),
        ])
        keys = self.gnupg.parse_keyring(text)
        self.assertEqual(len(keys), 1)
        self.assertEqual(keys[0]["fingerprint"], "ABCDEF")
        self.assertEqual(keys[0]["uid"], r"Bad \xZZ name")
        self.assertEqual(keys[0]["algorithm"], "Unknown")
        self.assertEqual(keys[0]["subkeys"][0]["algorithm"], "Algorithm 99")
        keys = self.gnupg.parse_keyring(
            self.colon("sec", "-", "255", "22", "ID", "", "", "", "", "", "", "")
            + "\n" + self.colon("fpr", "", "", "", "", "", "", "", "", "1234")
            + "\n" + self.colon("ssb", "-", "255", "18", "SID", "", "", "", "", "", "", ""),
            secret=False)
        self.assertTrue(keys[0]["secret"])
        self.assertTrue(keys[0]["subkeys"][0]["secret"])
        merged = self.gnupg.merge_keys(keys, keys)
        self.assertEqual(len(merged), 1)
        self.assertEqual(self.gnupg.algorithm_name("22"), "EdDSA")
        self.assertEqual(self.gnupg.algorithm_name(""), "Unknown")
        self.assertEqual(self.gnupg.date_value("not-a-date"), "")
        self.assertEqual(self.gnupg.date_value("0"), "")
        self.assertEqual(self.gnupg.date_value("999999999999999999"), "")
        self.assertEqual(self.gnupg.unescape(r"\x41\x42"), "AB")

    def test_validators(self):
        self.assertEqual(self.gnupg.validate_name("Alice"), "Alice")
        for invalid in ("", " Alice", "Alice ", "A\nB", "A" * 129, None, 3, "A\x7f"):
            with self.subTest(name=invalid), self.assertRaises(ValueError):
                self.gnupg.validate_name(invalid)
        for valid in ("a@example.org", "first.last+tag@sub.example.co.uk",
                      "a" * 64 + "@" + "b" * 63 + "." + "c" * 63 + ".org"):
            self.assertEqual(self.gnupg.validate_email(valid), valid)
        for invalid in ("", "a@example", "a@-example.org", "a@example-.org",
                        "a b@example.org", "a@example.org\n", "a@" * 200, None):
            with self.subTest(email=invalid), self.assertRaises(ValueError):
                self.gnupg.validate_email(invalid)
        for valid in ("0", "1y", "12m", "1200d", "2027-01-01", "1w"):
            self.assertEqual(self.gnupg.validate_expire(valid), valid)
        for invalid in ("", "1", "01y", "0d", "2027-1-1", "-1y", "1y ", " 1y", None):
            with self.subTest(expire=invalid), self.assertRaises(ValueError):
                self.gnupg.validate_expire(invalid)
        self.assertIsNone(self.gnupg.validate_passphrase(None))
        self.assertIsNone(self.gnupg.validate_passphrase(""))
        self.assertEqual(self.gnupg.validate_passphrase("secret phrase"), "secret phrase")
        self.assertEqual(self.gnupg.validate_passphrase("x" * 256), "x" * 256)
        for invalid in ("x" * 257, "bad\npass", "bad\tpass", "bad\x7fpass", 3):
            with self.subTest(passphrase=invalid), self.assertRaises(ValueError):
                self.gnupg.validate_passphrase(invalid)
        self.assertEqual(self.gnupg.validate_fingerprint("a" * 40), "A" * 40)
        self.assertEqual(self.gnupg.validate_fingerprint("b" * 64), "B" * 64)
        for invalid in ("a" * 39, "g" * 40, "", None, "A" * 41):
            with self.subTest(fingerprint=invalid), self.assertRaises(ValueError):
                self.gnupg.validate_fingerprint(invalid)

    def test_private_homedir_and_umask(self):
        home = self.gnupg.prepare_homedir()
        self.assertEqual(home, self.home)
        self.assertEqual(stat.S_IMODE(home.stat().st_mode), 0o700)
        self.home.chmod(0o755)
        self.assertEqual(self.gnupg.prepare_homedir(), self.home)
        self.assertEqual(stat.S_IMODE(self.home.stat().st_mode), 0o700)
        real = Path(self.tmp.name) / "real"
        real.mkdir(mode=0o700)
        target = Path(self.tmp.name) / "link"
        target.symlink_to(real, target_is_directory=True)
        environment = patch.dict(os.environ, {"GNUPGHOME": str(target)})
        with environment:
            with self.assertRaisesRegex(ValueError, "redirected"):
                self.gnupg.prepare_homedir()
        file_path = Path(self.tmp.name) / "file"
        file_path.write_text("x")
        environment = patch.dict(os.environ, {"GNUPGHOME": str(file_path)})
        with environment:
            with self.assertRaisesRegex(ValueError, "not a directory"):
                self.gnupg.prepare_homedir()
        with patch.object(self.gnupg.os, "geteuid", return_value=self.home.stat().st_uid + 1):
            with self.assertRaisesRegex(ValueError, "not owned"):
                self.gnupg.prepare_homedir()
        original = os.umask(0o022)
        try:
            with self.gnupg._PrivateUmask():
                inside = os.umask(0o022)
                os.umask(inside)
                self.assertEqual(inside, 0o077)
                with self.assertRaises(RuntimeError):
                    with self.gnupg._PrivateUmask():
                        raise RuntimeError("boom")
            self.assertEqual(os.umask(0o022), 0o022)
        finally:
            os.umask(original)

    def test_batch_and_generate_key(self):
        batch = self.gnupg.batch_parameters("Alice", "alice@example.org", "2y", None)
        self.assertIn("Key-Type: eddsa\n", batch)
        self.assertIn("Key-Curve: Ed25519\n", batch)
        self.assertIn("Key-Usage: sign,cert\n", batch)
        self.assertIn("Subkey-Type: ecdh\n", batch)
        self.assertIn("Subkey-Curve: Cv25519\n", batch)
        self.assertIn("Subkey-Usage: encrypt\n", batch)
        self.assertIn("Name-Real: Alice\n", batch)
        self.assertIn("Name-Email: alice@example.org\n", batch)
        self.assertIn("Expire-Date: 2y\n", batch)
        self.assertIn("%no-protection\n%commit\n", batch)
        protected = self.gnupg.batch_parameters("Alice", "alice@example.org", "0", "secret")
        self.assertNotIn("%no-protection", protected)
        self.assertIn("Passphrase: secret\n%commit\n", protected)
        for args in (("Bad\nName", "a@example.org", "0", None),
                     ("Alice", "a@example.org\n", "0", None),
                     ("Alice", "a@example.org", "0", "bad\npass")):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.gnupg.batch_parameters(*args)
        listed = "\n".join([
            self.colon("sec", "u", "255", "22", "KEYID", "", "", "", "", "", "", "sc"),
            self.colon("fpr", "", "", "", "", "", "", "", "", "A" * 40),
            self.colon("uid", "-", "", "", "", "", "", "", "", "Alice <alice@example.org>"),
            self.colon("sec", "u", "255", "22", "OTHER", "", "", "", "", "", "", "sc"),
            self.colon("fpr", "", "", "", "", "", "", "", "", "B" * 40),
            self.colon("uid", "-", "", "", "", "", "", "", "", "Bob <bob@example.org>"),
        ]) + "\n"
        calls = []

        def execute(*args, **kwargs):
            calls.append((args, kwargs))
            if "--generate-key" in args:
                current = os.umask(0o022)
                os.umask(current)
                self.assertEqual(current, 0o077)
            return "" if "--generate-key" in args else listed

        with patch.object(self.gnupg, "run", side_effect=execute):
            fingerprint = self.gnupg.generate_key("Alice", "alice@example.org", "1y", "secret")
        self.assertEqual(fingerprint, "A" * 40)
        self.assertIn("--generate-key", calls[0][0])
        self.assertNotIn("Alice", calls[0][0])
        self.assertNotIn("alice@example.org", calls[0][0])
        self.assertNotIn("secret", calls[0][0])
        self.assertEqual(calls[0][1]["input_data"],
                         self.gnupg.batch_parameters("Alice", "alice@example.org", "1y", "secret"))
        self.assertEqual(stat.S_IMODE(self.home.stat().st_mode), 0o700)
        no_match = (listed.replace("Alice", "Someone")
                    .replace("alice@example.org", "someone@example.org")
                    .replace("Bob", "Zzz").replace("bob@example.org", "zzz@example.org"))
        with patch.object(self.gnupg, "run", side_effect=lambda *args, **kwargs:
                          "" if "--generate-key" in args else no_match):
            self.assertEqual(self.gnupg.generate_key("Alice", "alice@example.org"), "A" * 40)
        with patch.object(self.gnupg, "run", return_value=""):
            self.assertEqual(self.gnupg.generate_key("Alice", "alice@example.org"), "")

    def test_import_export_and_delete(self):
        armor = "-----BEGIN PGP PUBLIC KEY BLOCK-----\nkeydata\n-----END PGP PUBLIC KEY BLOCK-----\n"
        for invalid in (b"\xff", "", [], "x" * (self.gnupg.MAX_IMPORT + 1),
                        armor.replace("PUBLIC", "PRIVATE"),
                        "-----BEGIN PGP PUBLIC KEY BLOCK-----".replace("-----", "") + "\nkey"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.gnupg.import_key(invalid)
        with patch.object(self.gnupg, "run", return_value="gpg: key imported\nsecond line\n") as execute:
            result = self.gnupg.import_key(armor.encode("utf-8"))
        self.assertEqual(result, "gpg: key imported")
        args, kwargs = execute.call_args
        self.assertIn("--import", args)
        self.assertEqual(kwargs["input_data"], armor)
        self.assertTrue(kwargs["include_stderr"])
        with patch.object(self.gnupg, "run", return_value=armor + "extra\n"):
            self.assertEqual(self.gnupg.export_key("a" * 40), armor + "extra\n")
            self.assertIn("A" * 40, self.gnupg.run.call_args.args)
            self.assertIn("--armor", self.gnupg.run.call_args.args)
            self.assertIn("--export", self.gnupg.run.call_args.args)
        with patch.object(self.gnupg, "run", return_value="no armor"):
            with self.assertRaisesRegex(ValueError, "No public key"):
                self.gnupg.export_key("a" * 40)
        with patch.object(self.gnupg, "run") as execute:
            for confirm in (False, None, 1, "yes"):
                with self.subTest(confirm=confirm), self.assertRaisesRegex(ValueError, "Confirm"):
                    self.gnupg.delete_key("a" * 40, confirm=confirm)
            execute.assert_not_called()
        with patch.object(self.gnupg, "run", return_value="gpg: deleted\nmore") as execute:
            self.assertEqual(self.gnupg.delete_key("b" * 40, secret=True, confirm=True),
                             "gpg: deleted")
            args, kwargs = execute.call_args
            self.assertIn("--delete-secret-and-public-key", args)
            self.assertIn("B" * 40, args)
            self.assertTrue(kwargs["include_stderr"])
        with patch.object(self.gnupg, "run", return_value="gpg: deleted\n") as execute:
            self.assertEqual(self.gnupg.delete_key("b" * 40, confirm=True), "gpg: deleted")
            self.assertIn("--delete-key", execute.call_args.args)
            self.assertNotIn("--delete-secret-and-public-key", execute.call_args.args)
        with patch.object(self.gnupg, "run", side_effect=ValueError("gpg failed")):
            with self.assertRaisesRegex(ValueError, "gpg failed"):
                self.gnupg.import_key(armor)
        self.assertFalse(hasattr(self.gnupg, "require_root"))

    def test_main_cli(self):
        with patch.object(self.gnupg, "inventory", return_value={"installed": True}), \
                redirect_stdout(io.StringIO()) as output:
            self.assertEqual(self.gnupg.main([]), 0)
        self.assertEqual(json.loads(output.getvalue()), {"installed": True})
        with patch.object(self.gnupg, "inventory", return_value={"installed": False}), \
                redirect_stdout(io.StringIO()) as output:
            self.assertEqual(self.gnupg.main(["status"]), 0)
        self.assertEqual(json.loads(output.getvalue()), {"installed": False})
        with patch.object(self.gnupg, "import_key", return_value="imported") as imported, \
                patch.object(sys, "stdin", io.StringIO("armor")), \
                redirect_stdout(io.StringIO()) as output:
            self.assertEqual(self.gnupg.main(["import"]), 0)
        imported.assert_called_once_with("armor")
        self.assertEqual(output.getvalue(), "imported\n")
        with patch.object(self.gnupg, "export_key", return_value="ARMOR\n") as exported, \
                redirect_stdout(io.StringIO()) as output:
            self.assertEqual(self.gnupg.main(["export", "a" * 40]), 0)
        exported.assert_called_once_with("a" * 40)
        self.assertEqual(output.getvalue(), "ARMOR\n")
        for invalid in (["import", "extra"], ["export"], ["export", "a", "b"],
                        ["delete", "a" * 40], ["status", "extra"]):
            with self.subTest(args=invalid), self.assertRaises(ValueError):
                self.gnupg.main(invalid)


class GnuPGDesktop(unittest.TestCase):
    def setUp(self):
        try:
            self.gui = load("hostsettings_gnupg", "hostsettings.py")
        except ModuleNotFoundError as exc:
            if exc.name == "PyQt6":
                self.skipTest("PyQt6 unavailable")
            raise
        self.app = self.gui.QApplication.instance() or self.gui.QApplication([])
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.window = self.gui.Workstation("control", initial_refresh=False)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.timer.stop)
        self.fingerprint = "A" * 40
        self.public_fingerprint = "B" * 40
        self.info = {
            "installed": True, "version": "2.4.9", "modern": True,
            "homedir_exists": True, "permissions_ok": True, "error": "",
            "secret_keys": 1,
            "keys": [
                {"fingerprint": self.fingerprint, "uid": "Alice <alice@example.org>",
                 "algorithm": "EdDSA", "bits": 255, "secret": True,
                 "created": "2026-01-01", "expires": "2027-01-01",
                 "subkeys": [{"fingerprint": "C" * 40, "algorithm": "ECDH", "bits": 255,
                              "secret": True}]},
                {"fingerprint": self.public_fingerprint, "uid": "Bob <bob@example.org>",
                 "algorithm": "RSA", "bits": 2048, "secret": False},
            ],
        }

    def report(self):
        data = ZfsDesktop.fixture()
        data["gnupg"] = self.info
        return data

    def show(self):
        with patch.object(self.window, "admin_ready", return_value=True):
            self.window.show_inventory(self.report())

    def test_key_list_selection_and_status(self):
        self.show()
        self.assertEqual(self.window.fields["gpg_status"].text(),
                         "GnuPG 2.4.9 · 2 keys · 1 with private key")
        self.assertEqual(self.window.fields["gpg_storage"].text(),
                         "Private keyring directory (0700)")
        self.assertTrue(self.window.gpg_generate.isEnabled())
        self.assertTrue(self.window.gpg_import.isEnabled())
        self.assertTrue(self.window.gpg_refresh.isEnabled())
        self.assertFalse(self.window.gpg_export.isEnabled())
        self.assertFalse(self.window.gpg_delete.isEnabled())
        self.assertEqual(self.window.gpg_keys.count(), 2)
        first = self.window.gpg_keys.item(0)
        self.assertIn("Alice <alice@example.org> — EdDSA 255 · private key · "
                      "AAAAAAAAAAAAAAAA…", first.text())
        self.assertIn("Fingerprint: " + self.fingerprint, first.toolTip())
        self.assertIn("Created: 2026-01-01", first.toolTip())
        self.assertIn("Expires: 2027-01-01", first.toolTip())
        self.assertIn("Subkeys: 1", first.toolTip())
        self.assertEqual(first.data(self.gui.Qt.ItemDataRole.UserRole)["fingerprint"],
                         self.fingerprint)
        self.window.gpg_keys.setCurrentRow(0)
        self.assertEqual(self.window.gpg_delete.text(), "Delete key pair…")
        self.assertTrue(self.window.gpg_export.isEnabled())
        self.assertTrue(self.window.gpg_delete.isEnabled())
        self.window.gpg_keys.setCurrentRow(1)
        self.assertEqual(self.window.gpg_delete.text(), "Delete public key…")
        self.assertIn("RSA 2048 · public key", self.window.gpg_keys.item(1).text())
        self.show()
        self.assertEqual(self.window.selected_gpg_key()["fingerprint"],
                         self.public_fingerprint)
        reordered = dict(self.info, keys=list(reversed(self.info["keys"])))
        self.window.update_gpg_controls(reordered)
        self.assertEqual(self.window.selected_gpg_key()["fingerprint"],
                         self.public_fingerprint)

    def test_unavailable_legacy_and_error_states(self):
        self.show()
        self.window.update_gpg_controls({"installed": False, "error": "GnuPG is not installed.",
                                         "keys": [{"fingerprint": self.fingerprint}]})
        self.assertEqual(self.window.fields["gpg_status"].text(), "GnuPG is not installed.")
        self.assertEqual(self.window.fields["gpg_storage"].text(), "Unavailable")
        self.assertFalse(self.window.gpg_generate.isEnabled())
        self.assertFalse(self.window.gpg_import.isEnabled())
        self.assertTrue(self.window.gpg_refresh.isEnabled())
        self.assertFalse(self.window.gpg_export.isEnabled())
        self.assertFalse(self.window.gpg_delete.isEnabled())
        self.assertEqual(self.window.gpg_keys.count(), 0)
        self.window.update_gpg_controls({"installed": True, "version": "2.0.0",
                                         "modern": False, "homedir_exists": False,
                                         "keys": []})
        self.assertEqual(self.window.fields["gpg_status"].text(), "GnuPG 2.0.0 · 0 keys")
        self.assertEqual(self.window.fields["gpg_storage"].text(),
                         "Not created yet (created when you add a key)")
        self.assertFalse(self.window.gpg_generate.isEnabled())
        self.assertIn("2.1", self.window.gpg_generate.toolTip())
        self.assertTrue(self.window.gpg_import.isEnabled())
        self.window.update_gpg_controls({"installed": True, "version": "2.4.0",
                                         "modern": True, "homedir_exists": True,
                                         "permissions_ok": False, "keys": ["bad", {},
                                                                          {"fingerprint": "D" * 40,
                                                                           "secret": False}]})
        self.assertEqual(self.window.fields["gpg_storage"].text(),
                         "Permissions need tightening (fixed when changing keys)")
        self.assertEqual(self.window.gpg_keys.count(), 2)
        self.assertIn("Unnamed key", self.window.gpg_keys.item(0).text())
        with patch.object(self.gui.gnupgsettings, "inventory", return_value=self.info) as inventory:
            self.window.refresh_gpg()
        inventory.assert_called_once_with()
        self.assertEqual(self.window.gpg_keys.count(), 2)
        with patch.object(self.gui.gnupgsettings, "inventory", side_effect=ValueError("keyring locked")):
            self.window.refresh_gpg()
        self.assertEqual(self.window.fields["gpg_status"].text(), "keyring locked")
        self.window.clear_inventory("Desktop tools are unavailable")
        self.assertEqual(self.window.gpg_keys.count(), 0)
        self.assertEqual(self.window.fields["gpg_status"].text(), "GnuPG is not installed")
        self.assertEqual(self.window.fields["gpg_storage"].text(), "Unavailable")
        self.assertFalse(self.window.gpg_generate.isEnabled())
        self.assertFalse(self.window.gpg_import.isEnabled())
        self.assertFalse(self.window.gpg_export.isEnabled())
        self.assertFalse(self.window.gpg_delete.isEnabled())
        self.assertTrue(self.window.gpg_refresh.isEnabled())

    def test_generate_dialog_and_action(self):
        dialog = self.gui.GenerateKeyDialog(self.window)
        dialog.name.setText(" Alice ")
        dialog.email.setText("alice@example.org")
        dialog.expire.setText("6m")
        dialog.passphrase.setText("secret")
        dialog.confirm.setText("different")
        with self.assertRaisesRegex(ValueError, "do not match"):
            dialog.values()
        with patch.object(self.gui.QMessageBox, "warning") as warning:
            dialog.accept()
        warning.assert_called_once()
        self.assertNotEqual(dialog.result(), self.gui.QDialog.DialogCode.Accepted)
        dialog.confirm.setText("secret")
        self.assertEqual(dialog.values()[0], "Alice")
        dialog.accept()
        self.assertEqual(dialog.result(), self.gui.QDialog.DialogCode.Accepted)
        self.assertEqual(dialog.values(), ("Alice", "alice@example.org", "6m", "secret"))
        dialog.email.setText("bad")
        with self.assertRaises(ValueError):
            dialog.values()
        dialog.deleteLater()
        fake = MagicMock()
        fake.exec.return_value = self.gui.QDialog.DialogCode.Accepted
        fake.values.return_value = ("Alice", "alice@example.org", "2y", "secret")
        with patch.object(self.gui, "GenerateKeyDialog", return_value=fake), \
                patch.object(self.gui.gnupgsettings, "generate_key",
                             return_value=self.fingerprint) as generate, \
                patch.object(self.window, "refresh_gpg") as refresh, \
                patch.object(self.window, "privileged") as privileged:
            self.window.generate_gpg_key()
        generate.assert_called_once_with("Alice", "alice@example.org", "2y", "secret")
        privileged.assert_not_called()
        fake.passphrase.clear.assert_called_once_with()
        fake.confirm.clear.assert_called_once_with()
        fake.deleteLater.assert_called_once_with()
        refresh.assert_called_once_with()
        self.assertIn(self.fingerprint[-16:], self.window.statusBar().currentMessage())
        fake = MagicMock()
        fake.exec.return_value = self.gui.QDialog.DialogCode.Rejected
        with patch.object(self.gui, "GenerateKeyDialog", return_value=fake), \
                patch.object(self.gui.gnupgsettings, "generate_key") as generate:
            self.window.generate_gpg_key()
        generate.assert_not_called()
        fake = MagicMock()
        fake.exec.return_value = self.gui.QDialog.DialogCode.Accepted
        fake.values.return_value = ("Alice", "alice@example.org", "2y", "secret")
        with patch.object(self.gui, "GenerateKeyDialog", return_value=fake), \
                patch.object(self.gui.gnupgsettings, "generate_key",
                             side_effect=ValueError("generation failed")), \
                patch.object(self.gui.QMessageBox, "warning") as warning, \
                patch.object(self.window, "refresh_gpg") as refresh:
            self.window.generate_gpg_key()
        warning.assert_called_once()
        refresh.assert_not_called()
        fake.passphrase.clear.assert_called_once_with()
        fake.deleteLater.assert_called_once_with()

    def test_import_action_and_limits(self):
        armor = b"-----BEGIN PGP PUBLIC KEY BLOCK-----\nkey\n-----END PGP PUBLIC KEY BLOCK-----\n"
        path = Path(self.tmp.name) / "key.asc"
        path.write_bytes(armor)
        self.show()
        with patch.object(self.gui.QFileDialog, "getOpenFileName",
                          return_value=(str(path), "")), \
                patch.object(self.gui.gnupgsettings, "import_key",
                             return_value="gpg: key imported") as imported, \
                patch.object(self.window, "refresh_gpg") as refresh, \
                patch.object(self.window, "privileged") as privileged, \
                patch.object(self.gui.QMessageBox, "warning") as warning:
            self.window.import_gpg_key()
        imported.assert_called_once_with(armor)
        privileged.assert_not_called()
        warning.assert_not_called()
        refresh.assert_called_once_with()
        self.assertEqual(self.window.statusBar().currentMessage(), "gpg: key imported")
        with patch.object(self.gui.QFileDialog, "getOpenFileName", return_value=("", "")), \
                patch.object(self.gui.gnupgsettings, "import_key") as imported:
            self.window.import_gpg_key()
        imported.assert_not_called()
        oversized = Path(self.tmp.name) / "large.asc"
        oversized.write_bytes(b"x" * (self.gui.gnupgsettings.MAX_IMPORT + 1))
        with patch.object(self.gui.QFileDialog, "getOpenFileName",
                          return_value=(str(oversized), "")), \
                patch.object(self.gui.gnupgsettings, "import_key") as imported, \
                patch.object(self.gui.QMessageBox, "warning") as warning:
            self.window.import_gpg_key()
        imported.assert_not_called()
        warning.assert_called_once()
        self.assertIn("too large", warning.call_args.args[2])
        with patch.object(self.gui.QFileDialog, "getOpenFileName",
                          return_value=(str(path), "")), \
                patch.object(self.gui.gnupgsettings, "import_key",
                             side_effect=ValueError("bad key")), \
                patch.object(self.gui.QMessageBox, "warning") as warning:
            self.window.import_gpg_key()
        warning.assert_called_once()
        self.assertIn("bad key", warning.call_args.args[2])

    def test_export_writes_private_file_and_refuses_symlink(self):
        self.show()
        self.window.gpg_keys.setCurrentRow(0)
        armor = "-----BEGIN PGP PUBLIC KEY BLOCK-----\nkey\n-----END PGP PUBLIC KEY BLOCK-----\n"
        target = Path(self.tmp.name) / "exported.asc"
        target.write_text("old content much longer than replacement")
        target.chmod(0o644)
        with patch.object(self.gui.gnupgsettings, "export_key", return_value=armor) as exported, \
                patch.object(self.gui.QFileDialog, "getSaveFileName",
                             return_value=(str(target), "")), \
                patch.object(self.window, "privileged") as privileged, \
                patch.object(self.gui.QMessageBox, "warning") as warning:
            self.window.export_gpg_key()
        exported.assert_called_once_with(self.fingerprint)
        privileged.assert_not_called()
        warning.assert_not_called()
        self.assertEqual(target.read_text(), armor)
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
        outside = Path(self.tmp.name) / "outside"
        outside.write_text("unchanged")
        link = Path(self.tmp.name) / "link.asc"
        link.symlink_to(outside)
        with patch.object(self.gui.gnupgsettings, "export_key", return_value=armor), \
                patch.object(self.gui.QFileDialog, "getSaveFileName",
                             return_value=(str(link), "")), \
                patch.object(self.gui.QMessageBox, "warning") as warning:
            self.window.export_gpg_key()
        warning.assert_called_once()
        self.assertEqual(outside.read_text(), "unchanged")
        with patch.object(self.gui.gnupgsettings, "export_key",
                          side_effect=ValueError("no key")), \
                patch.object(self.gui.QFileDialog, "getSaveFileName") as save, \
                patch.object(self.gui.QMessageBox, "warning") as warning:
            self.window.export_gpg_key()
        warning.assert_called_once()
        save.assert_not_called()
        with patch.object(self.gui.gnupgsettings, "export_key", return_value=armor), \
                patch.object(self.gui.QFileDialog, "getSaveFileName", return_value=("", "")):
            self.window.export_gpg_key()
        self.window.gpg_keys.clearSelection()
        with patch.object(self.gui.gnupgsettings, "export_key") as exported:
            self.window.export_gpg_key()
        exported.assert_not_called()

    def test_delete_confirmations(self):
        self.show()
        self.window.gpg_keys.setCurrentRow(0)
        with patch.object(self.gui.QMessageBox, "question",
                          return_value=self.gui.QMessageBox.StandardButton.No) as question, \
                patch.object(self.gui.gnupgsettings, "delete_key") as delete:
            self.window.delete_gpg_key()
        delete.assert_not_called()
        self.assertIn("key pair including its private key", question.call_args.args[2])
        self.assertIn(self.fingerprint, question.call_args.args[2])
        with patch.object(self.gui.QMessageBox, "question",
                          return_value=self.gui.QMessageBox.StandardButton.Yes), \
                patch.object(self.gui.gnupgsettings, "delete_key",
                             return_value="gpg: deleted") as delete, \
                patch.object(self.window, "refresh_gpg") as refresh, \
                patch.object(self.window, "privileged") as privileged:
            self.window.delete_gpg_key()
        delete.assert_called_once_with(self.fingerprint, secret=True, confirm=True)
        privileged.assert_not_called()
        refresh.assert_called_once_with()
        self.assertEqual(self.window.statusBar().currentMessage(), "gpg: deleted")
        self.window.gpg_keys.setCurrentRow(1)
        with patch.object(self.gui.QMessageBox, "question",
                          return_value=self.gui.QMessageBox.StandardButton.Yes) as question, \
                patch.object(self.gui.gnupgsettings, "delete_key",
                             return_value="gpg: deleted") as delete, \
                patch.object(self.window, "refresh_gpg"):
            self.window.delete_gpg_key()
        self.assertIn("delete this public key", question.call_args.args[2])
        self.assertNotIn("including its private key", question.call_args.args[2])
        delete.assert_called_once_with(self.public_fingerprint, secret=False, confirm=True)
        with patch.object(self.gui.QMessageBox, "question",
                          return_value=self.gui.QMessageBox.StandardButton.Yes), \
                patch.object(self.gui.gnupgsettings, "delete_key",
                             side_effect=ValueError("cannot delete")), \
                patch.object(self.gui.QMessageBox, "warning") as warning:
            self.window.delete_gpg_key()
        warning.assert_called_once()
        self.window.gpg_keys.clearSelection()
        with patch.object(self.gui.QMessageBox, "question") as question:
            self.window.delete_gpg_key()
        question.assert_not_called()


class DesktopPackaging(unittest.TestCase):
    def test_new_desktop_modules_and_tor_service_are_packaged(self):
        makefile = (ROOT.parent / "Makefile").read_text()
        setup = (ROOT / "setup.sh").read_text()
        verify = (ROOT.parents[2] / "release/tools/verify-desktop-iso.py").read_text()
        for entry in ("desktop/torsettings.py", "desktop/mullvadsettings.py",
                      "desktop/tailscalesettings.py", "desktop/gnupgsettings.py",
                      "desktop/adamantium-tor.sh"):
            with self.subTest(entry=entry):
                self.assertIn(entry, makefile)
        for module in ("torsettings", "mullvadsettings", "tailscalesettings", "gnupgsettings"):
            self.assertIn(module, setup)
            self.assertIn(module + ".py", verify)
        self.assertIn('install -m 0555 "$assets/adamantium-tor.sh" '
                      '"$localbase/etc/rc.d/adamantium_tor"', setup)
        self.assertIn("adamantium_tor_enable=YES", setup)
        self.assertIn('"adamantium-tor.sh"', verify)
        script = ROOT / "adamantium-tor.sh"
        for path in (ROOT / "setup.sh", script):
            result = subprocess.run(["sh", "-n", str(path)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
        source = script.read_text()
        self.assertIn("# PROVIDE: adamantium_tor", source)
        self.assertIn("# REQUIRE: NETWORKING", source)
        self.assertIn("# KEYWORD: shutdown", source)
        self.assertIn("rcvar=adamantium_tor_enable", source)
        self.assertIn("/usr/local/bin/python3 -I "
                      "/usr/local/libexec/freebsd-desktop/torsettings.py reapply", source)
        self.assertIn("/usr/local/bin/python3 -I "
                      "/usr/local/libexec/freebsd-desktop/torsettings.py shutdown", source)
        self.assertIn('run_rc_command "$1"', source)
        self.assertTrue(os.access(script, os.X_OK))


if __name__ == "__main__":
    unittest.main()
