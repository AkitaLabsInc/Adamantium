# SPDX-License-Identifier: BSD-2-Clause
"""Network profile validation, persistence, recovery and UI dispatch."""

import base64
from contextlib import redirect_stdout
from copy import deepcopy
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

import networksettings as net
import securedns as dns
import vpnsettings as vpn

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("desktop_admin", HERE / "desktop-admin.py")
admin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(admin)
PRIVATE = base64.b64encode(b"test"*8).decode()
PEER = base64.b64encode(b"peer"*8).decode()
EXAMPLE = f"""[Interface]
Address = 10.1.1.3/32
PrivateKey = {PRIVATE}
[Peer]
PublicKey = {PEER}
Endpoint = example.org:51820
AllowedIPs = 10.1.1.0/24
PersistentKeepalive = 20
"""
INLINE = """client
dev tun
remote vpn.example.org 1194 udp
remote-cert-tls server
<ca>
-----BEGIN CERTIFICATE-----
dGVzdA==
-----END CERTIFICATE-----
</ca>
<cert>
-----BEGIN CERTIFICATE-----
dGVzdA==
-----END CERTIFICATE-----
</cert>
<key>
-----BEGIN PRIVATE KEY-----
dGVzdA==
-----END PRIVATE KEY-----
</key>
"""
ETH = """vtnet0: flags=1008843<UP,BROADCAST> metric 0 mtu 1500
    ether 52:54:00:12:34:56
    status: active
"""


class ClientProfiles(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        for pkg, kwargs in ((vpn, dict(PROFILES=self.root/"saved", RUNTIME=self.root/"running")),
                            (dns, dict(SERVICE=self.root/"service", LOCAL_SERVICE=self.root/"override",
                                       CONFIG=self.root/"block", RESOLV=self.root/"resolv", BLOCKY=Path("/bin/sh"))),
                            (net, dict(RESOLVER=self.root/"resolver"))):
            env = patch.multiple(pkg, **kwargs)
            env.start()
            self.addCleanup(env.stop)

    def test_policykit_dispatch(self):
        for args in (["vpn", "save", "Office", "wireguard"], ["vpn", "connect", "Office"],
                     ["vpn", "edit", "Office"], ["mtu", "vtnet0"]):
            self.assertEqual(admin.operation(["network", *args]), ["network", *args])
        for args in (["vpn", "remove", "../etc"], ["vpn", "save", "-q", "wireguard"],
                     ["vpn", "save", "Office", "other"], ["vpn", "connect", "Profile", "extra"],
                     ["vpn", "edit", "/etc"], ["mtu", "em0", "1280"]):
            with self.assertRaises(ValueError):
                admin.operation(["network", *args])

    def test_cli_displays_offline_dns_and_routes_changes(self):
        report = {"links": [], "gateway": "", "mode": "dot", "provider": "quad9",
                  "dns": ["127.0.0.1"], "running": False,
                  "vpn": {"active": "", "state": "Disconnected", "profiles": {"Lab": "openvpn"}}}
        with patch.object(net, "inventory", return_value=report), patch.object(net, "main") as change:
            with redirect_stdout(io.StringIO()) as output:
                net.cli(["status"], False)
            self.assertIn("DNS dot quad9 127.0.0.1 (service offline)", output.getvalue())
            self.assertIn("VPN Disconnected", output.getvalue())
            with redirect_stdout(io.StringIO()) as output:
                net.cli(["vpn", "list"], True)
            self.assertEqual(json.loads(output.getvalue()), report["vpn"])
            change.assert_not_called()
            net.cli(["dns", "doh", "google"], False)
            change.assert_called_once_with(["dns"], ["doh", "google"])
            net.cli(["vpn", "connect", "Lab"], False)
            change.assert_called_with(["vpn", "connect", "Lab"])
            with self.assertRaises(ValueError):
                net.cli(["vpn", "remove", "Lab"], True)

    def test_mask_edit_and_permissions(self):
        vpn.manage("save", "Office", "wireguard", EXAMPLE.encode())
        dest = vpn.PROFILES/"Office.conf"
        self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o600)
        shown = vpn.manage("edit", "Office")
        self.assertNotIn(PRIVATE, shown)
        self.assertIn(vpn.RETAIN, shown)
        changed = shown.replace("example.org", "new.example.org")
        vpn.wireguard(changed, shown, redacted=True)
        vpn.manage("replace", "Office", "wireguard", changed.encode())
        self.assertIn(PRIVATE, dest.read_text())
        self.assertIn("new.example.org", dest.read_text())
        self.assertNotIn(PRIVATE, json.dumps(vpn.inventory(lambda *args: "")))
        with self.assertRaises(ValueError):
            vpn.manage("save", "Office", "wireguard", EXAMPLE.encode())
        vpn.manage("remove", "Office")
        self.assertFalse(dest.exists())

    def test_desktop_can_list_profiles_saved_with_restrictive_umask(self):
        original = os.umask(0o077)
        try:
            vpn.manage("save", "Desk", "wireguard", EXAMPLE.encode())
            with patch.object(vpn, "client", side_effect=[False, True]):
                vpn.manage("connect", "Desk")
        finally:
            os.umask(original)
        for path in (vpn.PROFILES, vpn.RUNTIME):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o755)
        for path in (vpn.PROFILES/"Desk.conf", vpn.RUNTIME/"adamwg0.conf"):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((vpn.RUNTIME/"active").stat().st_mode), 0o644)
        vpn.PROFILES.chmod(0o700)
        vpn.manage("save", "Other", "wireguard", EXAMPLE.encode())
        self.assertEqual(stat.S_IMODE(vpn.PROFILES.stat().st_mode), 0o700)

    def test_wireguard_rejects_unsafe_and_invalid_settings(self):
        for value in ("PreUp = false", "PostDown = false", "SaveConfig = true", "PrivateKey = other",
                      "AllowedIPs = 10.0.0.1/32", "PresharedKey = notakey", "Table = auto"):
            with self.assertRaises(ValueError):
                vpn.wireguard(EXAMPLE + value)
        for before, after in (("example.org", "host ; exit"), ("51820", "65536"),
                              (PRIVATE, "invalid"), ("10.1.1.0/24", "garbage")):
            with self.assertRaises(ValueError):
                vpn.wireguard(EXAMPLE.replace(before, after))
        self.assertIn("[2001:db8::1]", vpn.wireguard(EXAMPLE.replace("example.org", "[2001:db8::1]")))

    def test_openvpn_client_only(self):
        self.assertIn("remote-cert-tls server", vpn.openvpn(INLINE))
        for line in ("script-security 3", "config /etc/openvpn", "up /bin/sh", "log /tmp/out",
                     "plugin arbitrary", "auth-user-pass secret", "management 127.0.0.1 1234", "--up false"):
            with self.assertRaises(ValueError):
                vpn.openvpn(INLINE + line)
        for data in (INLINE.replace("server", "client"), INLINE.replace("</key>", ""),
                     INLINE.replace("dev tun", "dev tap"), INLINE.replace("<cert>", "<cert>\n</key>"),
                     INLINE.replace("PRIVATE KEY", "ENCRYPTED PRIVATE KEY"),
                     INLINE.replace("-----BEGIN PRIVATE KEY-----\ndGVzdA==\n-----END PRIVATE KEY-----\n", "")):
            with self.assertRaises(ValueError):
                vpn.openvpn(data)

    def test_managed_session_and_recovery(self):
        vpn.manage("save", "lab", "wireguard", EXAMPLE.encode())
        with patch.object(vpn, "client", side_effect=[False, False]), self.assertRaises(ValueError):
            vpn.manage("connect", "lab")
        self.assertEqual(vpn.active(), ("", ""))
        self.assertFalse((vpn.RUNTIME/"adamwg0.conf").exists())
        with patch.object(vpn, "client", side_effect=[False, True, True, True]):
            vpn.manage("connect", "lab")
            self.assertEqual(vpn.active(), ("lab", "wireguard"))
            with self.assertRaises(ValueError):
                vpn.manage("remove", "lab")
            vpn.manage("disconnect", "lab")
        self.assertEqual(vpn.active(), ("", ""))

    def test_mtu_rollback(self):
        with patch.object(net, "rc", return_value="WPA DHCP mtu 1500"), \
                patch.object(net, "run", return_value=ETH) as run, patch.object(net, "change") as change:
            with self.assertRaises(ValueError):
                net.configure_mtu("vtnet0", ["1280"])
            run.assert_called_with(net.IFCONFIG, "vtnet0", "mtu", "1500")
            change.assert_not_called()
        self.assertEqual(net.simple_link("WPA DHCP mtu 1480"), ("WPA DHCP", " mtu 1480"))
        with self.assertRaises(ValueError):
            net.simple_link("DHCP vlan 10")

    def test_encrypted_dns_modes_and_restore(self):
        dns.RESOLV.write_text("nameserver 127.0.0.1\n")
        self.running = False
        def run(*args, **kwargs):
            if args[0] == net.SERVICE:
                if args[-1] == "onestatus" and not self.running:
                    raise ValueError("offline")
                if args[-1] in ("onestart", "onestop"):
                    self.running = args[-1] == "onestart"
            if args[0] == "/usr/bin/drill":
                return "rcode: NOERROR, ANSWER: 1"
            return ""
        with patch.object(net, "run", side_effect=run):
            for mode in ("doh", "dot"):
                dns.switch(net, [mode, "quad9"])
                self.assertEqual(dns.settings(), (mode, "quad9"))
                self.assertTrue(self.running)
                self.assertEqual(net.RESOLVER.read_text(), dns.EXCLUSIVE)
                self.assertIn("127.0.0.1:53", dns.CONFIG.read_text())
                self.assertNotIn("tcp+udp", dns.CONFIG.read_text())
            with patch.object(dns, "ready", side_effect=ValueError("no answer")):
                with self.assertRaisesRegex(ValueError, "no answer"):
                    dns.switch(net, ["doh", "cloudflare"])
            self.assertEqual(dns.settings(), ("dot", "quad9"))
            self.assertTrue(self.running)
            dns.switch(net, ["automatic"])
            for path in (dns.SERVICE, dns.CONFIG, net.RESOLVER):
                self.assertFalse(path.exists())
            self.assertFalse(self.running)

    def test_dns_preserves_custom_settings(self):
        net.RESOLVER.write_text("custom\n")
        with patch.object(net, "run") as run, self.assertRaises(ValueError):
            dns.switch(net, ["doh", "quad9"])
        run.assert_not_called()
        self.assertEqual(net.RESOLVER.read_text(), "custom\n")
        net.RESOLVER.unlink()
        dns.SERVICE.symlink_to(self.root/"other")
        with self.assertRaises(ValueError):
            dns.switch(net, ["doh", "google"])

    def test_unprivileged_dns_status(self):
        dns.CONFIG.write_text(dns.config("dot", "quad9"))
        dns.SERVICE.write_text(dns.RC)
        listener = "root blocky 3038 7 udp4 127.0.0.1:53 *:*\n"
        def sockets(*args):
            self.assertEqual(args, ("/usr/bin/sockstat", "-4l", "-p", "53"))
            return listener
        self.assertEqual(dns.inventory(sockets, "", True), ("dot", "quad9", True))
        listener = listener.replace("blocky", "unbound")
        self.assertEqual(dns.inventory(sockets, "", True), ("dot", "quad9", False))
        self.assertEqual(dns.inventory(sockets, "", False), ("custom", "", False))


class Panels(unittest.TestCase):
    def test_vpn_dns_controls(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            import hostsettings as gui
        except ModuleNotFoundError as exc:
            if exc.name == "PyQt6":
                self.skipTest("PyQt6 unavailable")
            raise
        self.app = app = gui.QApplication.instance() or gui.QApplication([])
        window = gui.Workstation("vpn", initial_refresh=False)
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.timer.stop)
        report = {"version": 1, "power": {}, "graphics": {}, "audio": {}, "memory": {},
                  "connections": {"links": net.links(ETH), "mode": "doh", "provider": "quad9",
                                  "running": True, "encrypted": True,
                                  "vpn": {"available": ["wireguard"], "profiles": {"Office": "wireguard"}}}}
        with patch.object(window, "admin_ready", return_value=True), patch.object(window, "privileged") as call:
            window.show_inventory(report)
            window.show_setting("WireGuard")
            self.assertEqual(window.tabs.currentIndex(), gui.PAGES.index("vpn"))
            self.assertEqual(window.fields["provider"].text(), "Quad9")
            self.assertEqual(window.fields["dns"].text(), "DNS over HTTPS · Quad9")
            self.assertTrue(window.mtu_button.isEnabled())
            window.connect_vpn.click()
            call.assert_called_with("network", "vpn", "connect", "Office")
            report["connections"]["vpn"]["active"] = "Office"
            window.show_inventory(report)
            self.assertFalse(window.edit_vpn.isEnabled())
            window.connect_vpn.click()
            call.assert_called_with("network", "vpn", "disconnect", "Office")
            report["connections"]["vpn"]["profiles"]["Remote"] = "wireguard"
            window.show_inventory(report)
            window.profiles.setCurrentText("Remote")
            self.assertFalse(window.connect_vpn.isEnabled())
            self.assertTrue(window.edit_vpn.isEnabled())
            window.show_inventory(report)
            self.assertEqual(window.profiles.currentText(), "Remote")
            disconnected = deepcopy(report)
            disconnected["connections"]["vpn"]["active"] = ""
            window.show_inventory(disconnected)
            report["connections"]["running"] = False
            window.show_inventory(report)
            self.assertEqual(window.profiles.currentText(), "Office")
            self.assertIn("Service offline", window.fields["dns"].text())
            with patch.object(gui.QDialog, "exec", return_value=gui.QDialog.DialogCode.Accepted):
                masked = EXAMPLE.replace(PRIVATE, vpn.RETAIN)
                window.wireguard_dialog("Remote", masked)
                call.assert_called_with("network", "vpn", "replace", "Remote", "wireguard",
                                        input_data=masked.replace("[Peer]", "\n[Peer]").encode())
                window.edit_dns()
                call.assert_called_with("network", "dns", input_data=b"doh quad9\n")
            window.show()
            app.processEvents()
            for width in (720, 1010):
                window.resize(width, 716)
                app.processEvents()
                self.assertEqual(window.tabs.currentWidget().horizontalScrollBar().maximum(), 0)
            window.hide()
