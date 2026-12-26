# SPDX-License-Identifier: BSD-2-Clause
"""Session selection, host inventory and privileged desktop operations."""

import importlib.util
import os
from pathlib import Path
import re
import subprocess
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



class DesktopAuthorization(unittest.TestCase):
    def test_control_authorization_is_read_only(self):
        for request in (["control", "inventory"], ["control", "update", "status"],
                        ["control", "plan", "--guest", "gaming"],
                        ["control", "plan", "--cores", "2", "--memory-mib", "768"]):
            self.assertEqual(admin.operation(request), request)
        for invalid in (["control", "update", "stage"], ["control", "update", "rollback", "old"],
                        ["control", "plan", "--guest", "--help"], ["control", "vm", "stop", "gaming"],
                        ["control", "plan", "--cores", "2", "--memory-mib", "768", "--pci", "pci0:3:0:0"]):
            with self.assertRaises(ValueError):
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
                                       ("stage update", "control"), ("bluetooth", "network")):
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
                'org.adamantium.workspace', 'org.kde.plasma.appmenu', 'org.kde.plasma.trash'];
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
            launchers = engine.evaluate("list[1].entries['org.kde.plasma.icontasks'].launchers").toString()
            self.assertIn("org.adamantium.search.desktop", launchers)
            self.assertIn("org.kde.dolphin" if dolphin else "org.kde.krusader", launchers)
            self.assertEqual("org.kde.discover" in launchers, width >= 1120)
            del engine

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


if __name__ == "__main__":
    unittest.main()
