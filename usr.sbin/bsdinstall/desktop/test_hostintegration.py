# SPDX-License-Identifier: BSD-2-Clause
"""Session selection, host inventory and privileged desktop operations."""

import importlib.util
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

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
                'org.adamantium.workspace', 'org.kde.plasma.appmenu', 'org.kde.plasma.folder'];
            function currentActivity(){return 0;}
            function desktopsForActivity(){return [];}
            function screenGeometry(){return {width: width, height: 1080};}
            function panels(){return list;}
            function applicationExists(name){return dolphin && name === 'dolphin';}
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
        for width, dolphin in ((1920, True), (2560, False), (960, False)):
            engine = QJSEngine()
            engine.globalObject().setProperty("width", width)
            engine.globalObject().setProperty("dolphin", dolphin)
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
            self.assertIn("org.freebsd.vmbhyve", bar)
            self.assertEqual("org.kde.plasma.appmenu" in bar, width >= 1120)
            self.assertEqual("org.adamantium.workspace" in bar, width >= 1120)
            start = engine.evaluate("list[0].entries['org.kde.plasma.kickoff']").toVariant()
            self.assertEqual(start["menuLabel"], "")
            self.assertEqual(start["icon"], "adamantium")
            self.assertEqual(start["primaryActions"], 1)
            self.assertIn("lock-screen", start["systemFavorites"])
            self.assertIn("freebsd-host-settings.desktop", start["favorites"])
            launchers = engine.evaluate("list[1].entries['org.kde.plasma.icontasks'].launchers").toString()
            self.assertIn("org.adamantium.search.desktop", launchers)
            self.assertIn("org.kde.dolphin" if dolphin else "org.kde.krusader", launchers)
            self.assertEqual("org.kde.discover" in launchers, width >= 1120)
            popup = engine.evaluate("list[1].entries['org.kde.plasma.folder']").toVariant()
            if width >= 1120:
                self.assertEqual(popup["url"], "trash:/")
                self.assertEqual(popup["icon"], "user-trash")
                self.assertTrue(popup["useCustomIcon"])
                self.assertFalse(popup["previews"])
            else:
                self.assertIsNone(popup)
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

    def test_plasma_panel_seed(self):
        try:
            from PyQt6.QtQml import QJSEngine
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("Qt QML unavailable")
        app = QApplication.instance() or QApplication([])
        engine = QJSEngine()
        fixture = """
            var knownWidgetTypes = ['org.freebsd.vmbhyve'];
            var added = 0;
            function panel(screen) {
                return {screen: screen, list: [{type: 'org.kde.plasma.systemtray', index: 3}],
                        widgets(type) { return this.list.filter(item => item.type === type); },
                        addWidget(type) { added++; const w = {type: type, index: 0}; this.list.push(w); return w; }};
            }
            var primary = panel(0), secondary = panel(1);
            function panels() { return [secondary, primary]; }
            function desktops() { return []; }
        """
        self.assertFalse(engine.evaluate(fixture).isError())
        script = (ROOT / "plasma-panel.js").read_text()
        self.assertFalse(engine.evaluate(script).isError())
        self.assertFalse(engine.evaluate(script).isError())
        self.assertEqual(engine.evaluate("added").toInt(), 1)
        self.assertEqual(engine.evaluate("primary.widgets('org.freebsd.vmbhyve')[0].index").toInt(), 3)
        self.assertEqual(engine.evaluate("secondary.widgets('org.freebsd.vmbhyve').length").toInt(), 0)
        del engine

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


if __name__ == "__main__":
    unittest.main()
