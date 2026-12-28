# SPDX-License-Identifier: BSD-2-Clause
"""Network profile validation, persistence, recovery and UI dispatch."""

import base64
from contextlib import nullcontext, redirect_stdout
from copy import deepcopy
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import tempfile
import types
import unittest
from unittest.mock import patch

import mullvadsettings as mv
import networksettings as net
import securedns as dns
import torsettings as torcfg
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

    def test_tor_mullvad_policykit_allowlist(self):
        allowed = [
            ["network", "tor", "system", "on"],
            ["network", "tor", "system", "off"],
            ["network", "tor", "vm", "vm1", "enable"],
            ["network", "tor", "vm", "vm.2", "disable"],
            ["network", "mullvad", "login"],
            ["network", "mullvad", "logout"],
            ["network", "mullvad", "connect"],
            ["network", "mullvad", "disconnect"],
            ["network", "mullvad", "reconnect"],
            ["network", "mullvad", "lockdown", "on"],
            ["network", "mullvad", "lockdown", "off"],
            ["network", "mullvad", "auto-connect", "on"],
            ["network", "mullvad", "auto-connect", "off"],
            ["network", "mullvad", "daemon", "on"],
            ["network", "mullvad", "daemon", "off"],
        ]
        for args in allowed:
            self.assertEqual(admin.operation(args), args)
        rejected = [
            ["network", "tor", "status"],
            ["network", "tor", "system"],
            ["network", "tor", "system", "toggle"],
            ["network", "tor", "vm", "vm1"],
            ["network", "tor", "vm", ".", "enable"],
            ["network", "tor", "vm", "..", "enable"],
            ["network", "tor", "vm", "-vm", "enable"],
            ["network", "tor", "vm", "vm/1", "enable"],
            ["network", "tor", "vm", "vm1", "toggle"],
            ["network", "mullvad", "login", "1234567890123456"],
            ["network", "mullvad", "login", "extra"],
            ["network", "mullvad", "logout", "extra"],
            ["network", "mullvad", "lockdown"],
            ["network", "mullvad", "lockdown", "maybe"],
            ["network", "mullvad", "auto-connect", "true"],
            ["network", "mullvad", "daemon"],
            ["network", "mullvad", "daemon", "restart"],
            ["network", "mullvad", "account", "login"],
        ]
        for args in rejected:
            with self.assertRaises(ValueError):
                admin.operation(args)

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


class TorFake:
    def __init__(self):
        self.commands = []
        self.rules = {}
        self.forward = "0"
        self.ipfw = "1"
        self.services = {"tor": False, "blocky": False}
        self.switches = []
        self.vms = {"vm1": {"NAME": "vm1", "STATE": "stopped"}}
        self.nics = {"vm1": [
            {"INDEX": "0", "MODEL": "virtio-net", "SWITCH": "public",
             "BACKEND": "tap", "MTU": "1500"},
            {"INDEX": "1", "MODEL": "e1000", "SWITCH": "public",
             "BACKEND": "tap", "MTU": ""}]}
        self.ifconfig = (
            "vtnet0: flags=1008843<UP,BROADCAST> mtu 1500\n"
            "    inet 192.0.2.10 netmask 0xffffff00\n")
        self.rc_values = {}
        self.nic_moves = []
        self.fail_restore_index = None
        self.fail_add_slots = set()

    def rc(self, key):
        return self.rc_values.get(key, "")

    def run(self, *args, **options):
        args = [str(arg) for arg in args]
        self.commands.append(args)
        command = args[0]
        if command == torcfg.IFCONFIG and args[1:] == ["-a"]:
            return self.ifconfig
        if command == torcfg.SYSCTL:
            key = args[-1]
            if key == "net.inet.ip.fw.enable":
                return self.ipfw
            if key.startswith("net.inet.ip.fw.enable="):
                self.ipfw = key.split("=", 1)[1]
                return ""
            if key == "net.inet.ip.forwarding":
                return self.forward
            if key.startswith("net.inet.ip.forwarding="):
                self.forward = key.split("=", 1)[1]
                return ""
        if command == torcfg.IPFW:
            if args[1:] == ["list"]:
                return "".join(f"{slot:05d} {body}\n"
                               for slot, body in sorted(self.rules.items()))
            if args[1:3] == ["-q", "add"]:
                slot = int(args[3])
                if slot in self.fail_add_slots:
                    raise ValueError("injected firewall failure")
                self.rules[slot] = " ".join(args[4:])
                return ""
            if args[1:3] == ["-q", "delete"]:
                self.rules.pop(int(args[3]), None)
                return ""
        if command == torcfg.SERVICE_CMD:
            name, action = args[1], args[2]
            if action == "onestatus":
                if self.services.get(name):
                    return ""
                raise ValueError("service is not running")
            if action == "onestart":
                self.services[name] = True
                return ""
            if action == "onestop":
                self.services[name] = False
                return ""
        if command == torcfg.SOCKSTAT:
            if not self.services.get("tor"):
                return ""
            return ("tor tor 1 4 tcp4 127.0.0.1:9040\n"
                    "tor tor 1 5 udp4 127.0.0.1:9053\n")
        if command == torcfg.VM:
            if args[1:] == ["switch", "list", "-J"]:
                return json.dumps(self.switches)
            if args[1:] == ["list", "-J"]:
                return json.dumps(list(self.vms.values()))
            if args[1:3] == ["switch", "create"]:
                name, address = args[-1], args[5]
                self.switches.append({"NAME": name, "TYPE": "standard",
                                      "IFACE": "vm-" + name, "PRIVATE": "yes",
                                      "ADDRESS": address})
                return ""
            if args[1:3] == ["switch", "destroy"]:
                name = args[-1]
                self.switches = [row for row in self.switches if row.get("NAME") != name]
                return ""
            if args[1:3] == ["perf", "nics"]:
                return json.dumps(self.nics.get(args[-1], []))
            if args[1:3] == ["perf", "nic"]:
                guest, index = args[3], args[4]
                model, target = args[5], args[6]
                mtu = args[7] if len(args) > 7 else ""
                self.nic_moves.append((guest, index, model, target, mtu))
                if target != torcfg.SWITCH and index == self.fail_restore_index:
                    raise ValueError("injected restore failure")
                for nic in self.nics.get(guest, []):
                    if str(nic["INDEX"]) == index:
                        nic["SWITCH"] = target
                        nic["MTU"] = mtu
                return ""
        if command == torcfg.KLDLOAD:
            return ""
        raise AssertionError(args)


class TorMullvad(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = patch.multiple(
            torcfg,
            DIR=self.root / "tor", CONFIG=self.root / "tor" / "torrc",
            SERVICE=self.root / "service", LOCAL_SERVICE=self.root / "local-service",
            STATE_DIR=self.root / "state", STATE=self.root / "state" / "tor.json")
        env.start()
        self.addCleanup(env.stop)
        patches = (
            patch.object(torcfg, "installed", return_value=True),
            patch.object(torcfg, "user_exists", return_value=True),
            patch.object(mv, "installed", return_value=False),
            patch.object(dns, "settings", return_value=(None, None)),
        )
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    @staticmethod
    def state(**values):
        base = {"version": 1, "system": False, "started": False, "vms": {},
                "forwarding_original": None, "rules": {}}
        base.update(values)
        return base

    def test_tor_rules_ipv6_and_vm_guard_slots(self):
        fake = TorFake()
        fake.ifconfig = (
            "lo0: flags=8049<UP,LOOPBACK> mtu 16384\n"
            "    inet 127.0.0.1 netmask 0xff000000\n"
            "    inet6 ::1 prefixlen 128\n"
            "vtnet0: flags=1008843<UP,BROADCAST> mtu 1500\n"
            "    inet 192.0.2.10 netmask 0xffffff00\n"
            "    inet 198.51.100.7 netmask 0xffffff00\n"
            "    inet 10.192.4.5 netmask 0xffff0000\n"
            "    inet6 2001:db8::10 prefixlen 64\n")
        rules = torcfg.system_rules(fake)
        self.assertEqual(rules[0], "allow ip from any to any uid _tor out")
        self.assertIn("allow ip6 from any to any via lo0", rules)
        self.assertIn("fwd 127.0.0.1,9053 udp from any to any 53 out", rules)
        self.assertIn("allow udp from any 68 to any 67 out", rules)
        self.assertIn("allow ip from any to 192.0.2.0/24 out", rules)
        self.assertIn("allow ip from any to 198.51.100.0/24 out", rules)
        self.assertFalse(any("10.192." in rule for rule in rules))
        self.assertLess(rules.index("fwd 127.0.0.1,9040 tcp from any to any out"),
                        rules.index("deny ip6 from any to any out"))
        self.assertEqual(rules[-2:], ["deny ip6 from any to any out",
                                      "deny ip from any to any out"])
        self.assertIn("allow ip6 from any to fe80::/10 out", rules)
        self.assertIn("allow ip6 from any to fc00::/7 out", rules)
        self.assertIn("allow ip6 from any to ff00::/8 out", rules)
        self.assertFalse(any("established" in rule for rule in rules))

        state = self.state(system=True, vms={
            "vm1": {"index": 1, "address": "172.31.253.2", "nic": [
                {"index": 0, "model": "virtio-net", "switch": "public", "mtu": ""}]}})
        desired = torcfg.desired_rules(fake, state)
        self.assertEqual([desired[torcfg.VM_BASE + torcfg.VM_SLOTS + offset]
                          for offset in range(len(torcfg.VM_RULES))],
                         [torcfg.normalize(rule) for rule in torcfg.VM_RULES])
        self.assertEqual(desired[torcfg.VM_GUARD_BASE],
                         f"deny ip6 from any to any in via {torcfg.BRIDGE}")
        self.assertEqual(desired[torcfg.VM_GUARD_BASE + 1],
                         f"deny ip6 from any to any out via {torcfg.BRIDGE}")
        self.assertIn(torcfg.SYSTEM_BASE, desired)
        self.assertLess(max(slot for slot in desired if slot < torcfg.SYSTEM_BASE),
                        torcfg.SYSTEM_BASE)
        self.assertEqual(torcfg.VM_GUARD_BASE + 1, 19097)
        self.assertGreater(torcfg.SYSTEM_BASE, torcfg.VM_GUARD_BASE + 1)
        self.assertNotIn(torcfg.VM_GUARD_BASE, torcfg.desired_rules(fake, self.state()))

        state["system"] = False
        desired = torcfg.desired_rules(fake, state)
        self.assertNotIn(torcfg.SYSTEM_BASE, desired)
        self.assertIn(torcfg.VM_GUARD_BASE, desired)

    def test_tor_switch_rollback_and_disable(self):
        fake = TorFake()
        torcfg.switch(fake, ["on"])
        saved = torcfg.load_state()
        self.assertTrue(saved["system"])
        self.assertTrue(fake.services["tor"])
        self.assertEqual(fake.forward, "0")
        self.assertEqual(torcfg.CONFIG.read_text(), torcfg.TORRC)
        self.assertEqual(torcfg.SERVICE.read_text(), torcfg.RC)
        expected = len(torcfg.system_rules(fake))
        self.assertEqual(sorted(fake.rules), list(range(torcfg.SYSTEM_BASE,
                                                         torcfg.SYSTEM_BASE + expected)))
        self.assertFalse(any("established" in body for body in fake.rules.values()))
        torcfg.switch(fake, ["on"])
        self.assertEqual(torcfg.load_state(), saved)

        torcfg.switch(fake, ["off"])
        self.assertEqual(fake.rules, {})
        self.assertFalse(fake.services["tor"])
        self.assertFalse(torcfg.STATE.exists())
        self.assertFalse(torcfg.CONFIG.exists())
        self.assertFalse(torcfg.SERVICE.exists())

        fake = TorFake()
        fake.fail_add_slots = {torcfg.SYSTEM_BASE + 1}
        with self.assertRaisesRegex(ValueError, "injected firewall failure"):
            torcfg.switch(fake, ["on"])
        self.assertEqual(fake.rules, {})
        self.assertFalse(fake.services["tor"])
        self.assertFalse(torcfg.STATE.exists())
        self.assertFalse(torcfg.CONFIG.exists())
        self.assertFalse(torcfg.SERVICE.exists())
        self.assertEqual(torcfg.load_state(), torcfg.empty_state())

    def test_tor_vm_set_partial_restore_and_cleanup(self):
        fake = TorFake()
        torcfg.vm_set("vm1", True, fake)
        state = torcfg.load_state()
        self.assertIn("vm1", state["vms"])
        meta = state["vms"]["vm1"]
        self.assertEqual(meta["address"], "172.31.253.2")
        self.assertEqual(meta["index"], 0)
        self.assertEqual(meta["nic"][0]["switch"], "public")
        self.assertEqual(meta["nic"][0]["mtu"], "1500")
        self.assertEqual(state["forwarding_original"], "0")
        self.assertTrue(fake.services["tor"])
        self.assertEqual(fake.forward, "1")
        self.assertEqual(len(fake.switches), 1)
        self.assertEqual(fake.switches[0]["NAME"], torcfg.SWITCH)
        self.assertEqual(fake.switches[0]["PRIVATE"], "yes")
        self.assertEqual([nic["SWITCH"] for nic in fake.nics["vm1"]],
                         [torcfg.SWITCH, torcfg.SWITCH])
        self.assertEqual([move[3] for move in fake.nic_moves[-2:]],
                         [torcfg.SWITCH, torcfg.SWITCH])
        vm_slots = {torcfg.VM_BASE + offset for offset in range(len(torcfg.VM_RULES))}
        guard_slots = {torcfg.VM_GUARD_BASE, torcfg.VM_GUARD_BASE + 1}
        self.assertEqual(set(fake.rules), vm_slots | guard_slots)
        self.assertNotIn(torcfg.SYSTEM_BASE, fake.rules)
        self.assertEqual(sorted(state["rules"]), [f"{slot:05d}"
                                                 for slot in sorted(vm_slots | guard_slots)])

        fake.nic_moves.clear()
        fake.fail_restore_index = "0"
        with self.assertRaisesRegex(ValueError, "Could not restore the network interfaces"):
            torcfg.vm_set("vm1", False, fake)
        public_attempts = [move for move in fake.nic_moves if move[3] == "public"]
        self.assertEqual([move[1] for move in public_attempts], ["1", "0"])
        self.assertEqual([move[1] for move in fake.nic_moves[-2:]], ["0", "1"])
        self.assertTrue(all(move[3] == torcfg.SWITCH for move in fake.nic_moves[-2:]))
        self.assertTrue(torcfg.load_state()["vms"].get("vm1"))
        self.assertTrue(fake.services["tor"])
        self.assertEqual(len(fake.switches), 1)
        self.assertEqual(fake.forward, "1")
        self.assertTrue(torcfg.CONFIG.exists())
        self.assertTrue(torcfg.SERVICE.exists())

        fake.fail_restore_index = None
        fake.nic_moves.clear()
        torcfg.vm_set("vm1", False, fake)
        self.assertNotIn("vm1", torcfg.load_state()["vms"])
        self.assertFalse(torcfg.STATE.exists())
        self.assertFalse(torcfg.CONFIG.exists())
        self.assertFalse(torcfg.SERVICE.exists())
        self.assertEqual(fake.switches, [])
        self.assertFalse(fake.services["tor"])
        self.assertEqual(fake.forward, "0")
        self.assertEqual([nic["SWITCH"] for nic in fake.nics["vm1"]], ["public", "public"])
        self.assertEqual(fake.nics["vm1"][0]["MTU"], "1500")
        restore = [move for move in fake.nic_moves if move[3] == "public"]
        self.assertEqual(restore[0][1:], ("1", "e1000", "public", ""))
        self.assertEqual(restore[1][1:], ("0", "virtio-net", "public", "1500"))

    def test_tor_vm_rejections_and_restore_attempts(self):
        fake = TorFake()
        away = self.root / "away"
        away.write_text("unchanged")
        torcfg.STATE.parent.mkdir(parents=True, exist_ok=True)
        torcfg.STATE.symlink_to(away)
        with self.assertRaises(ValueError):
            torcfg.vm_set("vm1", True, fake)
        torcfg.STATE.unlink()
        self.assertFalse(torcfg.STATE.exists())
        self.assertEqual(away.read_text(), "unchanged")

        fake.nics["vm1"][0]["BACKEND"] = "slirp"
        with self.assertRaisesRegex(ValueError, "SLIRP"):
            torcfg.vm_set("vm1", True, fake)
        fake.nics["vm1"][0]["BACKEND"] = "tap"
        fake.vms["vm1"]["STATE"] = "running"
        with self.assertRaisesRegex(ValueError, "Stop the VM"):
            torcfg.vm_set("vm1", True, fake)
        fake.vms["vm1"]["STATE"] = "stopped"
        fake.nics["vm1"] = []
        with self.assertRaisesRegex(ValueError, "Add a network interface"):
            torcfg.vm_set("vm1", True, fake)
        fake.nics["vm1"] = [
            {"INDEX": "0", "MODEL": "virtio-net", "SWITCH": "public",
             "BACKEND": "tap", "MTU": "1500"}]
        fake.nics["vm1"][0]["MODEL"] = "rtl8139"
        with self.assertRaisesRegex(ValueError, "unsupported network adapter"):
            torcfg.vm_set("vm1", True, fake)
        fake.nics["vm1"][0].update(MODEL="virtio-net", MTU="9001")
        with self.assertRaisesRegex(ValueError, "invalid network MTU"):
            torcfg.vm_set("vm1", True, fake)
        with self.assertRaises(ValueError):
            torcfg.vm_set("Bad/Name", True, fake)
        self.assertEqual(fake.switches, [])
        self.assertEqual(fake.nic_moves, [])

        torcfg.STATE.unlink(missing_ok=True)
        fake.nics["vm1"] = [
            {"INDEX": "0", "MODEL": "virtio-net", "SWITCH": "public",
             "BACKEND": "tap", "MTU": "1500"},
            {"INDEX": "1", "MODEL": "e1000", "SWITCH": "public",
             "BACKEND": "tap", "MTU": ""}]
        fake.fail_restore_index = "0"
        nics = torcfg.guest_nics(fake, "vm1")
        fake.nic_moves.clear()
        with self.assertRaisesRegex(ValueError, "Could not restore the network interfaces"):
            torcfg.restore_nics(fake, "vm1", nics)
        self.assertEqual([(move[1], move[3]) for move in fake.nic_moves],
                         [("1", "public"), ("0", "public")])

    def test_tor_state_validation_inventory_and_symlinks(self):
        valid_nic = [{"index": 0, "model": "virtio-net",
                      "switch": "public", "mtu": "1500"}]
        good = self.state(system=True, started=True, vms={
            "vm1": {"index": 0, "address": "172.31.253.2", "nic": valid_nic}},
            forwarding_original="0", rules={"19000": torcfg.VM_RULES[0]})
        torcfg.write_state(good)
        self.assertEqual(torcfg.load_state(), good)
        for change in (
            {"vms": {"vm1": {"index": 0, "address": "172.31.253.2", "nic": valid_nic},
                     "vm2": {"index": 0, "address": "172.31.253.3", "nic": valid_nic}}},
            {"vms": {"vm1": {"index": 0, "address": "172.31.253.2", "nic": valid_nic},
                     "vm2": {"index": 1, "address": "172.31.253.2", "nic": valid_nic}}},
            {"vms": {"vm1": {"index": 16, "address": "172.31.253.2", "nic": valid_nic}}},
            {"vms": {"vm1": {"index": 0, "address": "172.31.253.1", "nic": valid_nic}}},
            {"rules": {"18000": "deny ip from any to any"}},
            {"rules": {"19000": "  deny ip from any to any"}},
            {"rules": {"19000": "deny ip from any to any\n"}},
            {"forwarding_original": None},
            {"version": 2},
            {"system": 1},
        ):
            bad = self.state(**{**good, **change})
            if "vms" in change and "forwarding_original" not in change:
                bad["forwarding_original"] = "0"
            with self.assertRaises(ValueError):
                torcfg.validate_state(bad)
        with self.assertRaises(ValueError):
            torcfg.validate_state({"version": 1})

        torcfg.write_files()
        self.assertEqual(torcfg.CONFIG.read_text(), torcfg.TORRC)
        self.assertEqual(torcfg.SERVICE.read_text(), torcfg.RC)
        torcfg.CONFIG.write_text("administrator config\n")
        torcfg.remove_owned_files()
        self.assertTrue(torcfg.CONFIG.exists())
        self.assertFalse(torcfg.SERVICE.exists())
        torcfg.CONFIG.write_text(torcfg.TORRC)
        torcfg.SERVICE.write_text(torcfg.RC)

        info = torcfg.inventory(lambda *args, **options: "")
        self.assertTrue(info["enabled"])
        self.assertTrue(info["managed"])
        self.assertFalse(info["custom"])
        self.assertTrue(info["state_valid"])
        self.assertFalse(info["running"])
        self.assertEqual(info["vms"]["vm1"]["address"], "172.31.253.2")
        self.assertEqual(info["vms"]["vm1"]["gateway"], torcfg.GATEWAY)

        def readers(*args, **options):
            if args[0] == torcfg.SOCKSTAT:
                return ("tor tor 1 4 tcp4 127.0.0.1:9040\n"
                        "tor tor 1 5 udp4 127.0.0.1:9053\n")
            if args[0] == torcfg.VM:
                return json.dumps([{"NAME": torcfg.SWITCH}])
            return ""

        info = torcfg.inventory(readers)
        self.assertTrue(info["running"])
        self.assertTrue(info["switch"])

        outside = self.root / "outside-state"
        outside.write_text(json.dumps(good))
        torcfg.STATE.unlink()
        torcfg.STATE.symlink_to(outside)
        info = torcfg.inventory(readers)
        self.assertFalse(info["state_valid"])
        self.assertTrue(info["custom"])
        self.assertFalse(info["managed"])
        self.assertEqual(outside.read_text(), json.dumps(good))
        torcfg.STATE.unlink()
        torcfg.write_files()
        torcfg.CONFIG.unlink()
        torcfg.CONFIG.symlink_to(outside)
        info = torcfg.inventory(readers)
        self.assertTrue(info["custom"])
        torcfg.CONFIG.unlink()
        torcfg.CONFIG.write_text(torcfg.TORRC)
        torcfg.SERVICE.write_text(torcfg.RC)
        torcfg.LOCAL_SERVICE.write_text("custom\n")
        info = torcfg.inventory(readers)
        self.assertTrue(info["custom"])

    def test_networksettings_cli_dispatch_and_inventory(self):
        report = {
            "links": [], "gateway": "", "mode": "automatic", "provider": "",
            "dns": [], "running": False,
            "vpn": {"active": "", "state": "Disconnected", "profiles": {}},
            "tor": {"installed": True, "enabled": True, "running": False,
                    "custom": False, "managed": True, "vms": {"vm1": {}}},
            "mullvad": {"installed": True, "state": "Connected",
                        "location": "Stockholm", "endpoint": "1.2.3.4:51820"},
        }
        with patch.object(net, "inventory", return_value=report), patch.object(net, "main") as change:
            with redirect_stdout(io.StringIO()) as output:
                net.cli(["status"], False)
            text = output.getvalue()
            self.assertIn("Tor enabled stopped", text)
            self.assertIn("Mullvad Connected Stockholm 1.2.3.4:51820", text)
            with redirect_stdout(io.StringIO()) as output:
                net.cli(["tor", "status"], False)
            self.assertIn("Tor enabled stopped", output.getvalue())
            with redirect_stdout(io.StringIO()) as output:
                net.cli(["mullvad", "status"], False)
            self.assertIn("Mullvad Connected Stockholm 1.2.3.4:51820", output.getvalue())
            with redirect_stdout(io.StringIO()) as output:
                net.cli(["tor", "status"], True)
            self.assertEqual(json.loads(output.getvalue()), report["tor"])
            with redirect_stdout(io.StringIO()) as output:
                net.cli(["mullvad", "status"], True)
            self.assertEqual(json.loads(output.getvalue()), report["mullvad"])
            with redirect_stdout(io.StringIO()) as output:
                net.cli(["status"], True)
            self.assertEqual(json.loads(output.getvalue()), report)
            change.assert_not_called()
            net.cli(["tor", "system", "on"], False)
            change.assert_called_with(["tor", "system", "on"])
            net.cli(["mullvad", "lockdown", "on"], False)
            change.assert_called_with(["mullvad", "lockdown", "on"])
            with self.assertRaises(ValueError):
                net.cli(["tor", "system", "on"], True)

        tor_info = {"installed": True, "enabled": False, "running": False,
                    "custom": False, "managed": False, "vms": {}}
        mullvad_info = {"installed": False, "state": "Unknown"}
        def read(*command, **options):
            return ETH if command and command[0] == net.IFCONFIG else ""
        with patch.object(torcfg, "inventory", return_value=tor_info) as tor_inventory, \
                patch.object(mv, "inventory", return_value=mullvad_info) as mullvad_inventory, \
                patch.object(vpn, "inventory", return_value={"active": "", "state": "Disconnected", "profiles": {}}), \
                patch.object(dns, "inventory", return_value=("automatic", "", False)), \
                patch.object(net, "RESOLVER", self.root / "resolver"), \
                patch.object(net, "default_route", return_value=("vtnet0", "")), \
                patch.object(net, "parents", return_value=[]):
            info = net.inventory(read)
        self.assertIs(info["tor"], tor_info)
        self.assertIs(info["mullvad"], mullvad_info)
        tor_inventory.assert_called_once_with(read)
        mullvad_inventory.assert_called_once_with(read)

        with patch.object(net.os, "geteuid", return_value=0), \
                patch.object(net.os, "uname", return_value=types.SimpleNamespace(sysname="FreeBSD")), \
                patch.object(net, "lock", side_effect=lambda: nullcontext()), \
                patch.object(torcfg, "main") as tor_main, \
                patch.object(mv, "main") as mullvad_main:
            with redirect_stdout(io.StringIO()) as output:
                net.main(["tor", "system", "on"])
            self.assertIn("Tor routing updated.", output.getvalue())
            tor_main.assert_called_once_with(["system", "on"], net=net, acquire=False)
            with redirect_stdout(io.StringIO()) as output:
                net.main(["mullvad", "login"], values=["1234567890123456"])
            self.assertIn("Mullvad VPN updated.", output.getvalue())
            mullvad_main.assert_called_once_with(["login"], values=["1234567890123456"],
                                                net=net, acquire=False)

    def test_mullvad_inventory_failure_and_conflicts(self):
        reads = {
            (mv.MULLVAD, "--version"): "mullvad 2024.5\n",
            (mv.PKG, "rquery", "-U", "%v", "mullvad-vpn"): "2024.6\n",
            (mv.MULLVAD, "status", "--json"): "not json\n",
            (mv.MULLVAD, "lockdown-mode", "get"): "on\n",
            (mv.MULLVAD, "auto-connect", "get"): "off\n",
            (mv.SERVICE_CMD, mv.SERVICE, "onestatus"): "",
        }

        def read(*args, **options):
            if args in reads:
                return reads[args]
            if len(args) > 2 and args[0] == mv.MULLVAD and args[1] == "account":
                pass
            return ""

        for item in (patch.object(mv, "installed", return_value=True),
                     patch.object(mv, "daemon_installed", return_value=True),
                     patch.object(mv, "service_available", return_value=True)):
            item.start()
            self.addCleanup(item.stop)
        info = mv.inventory(read)
        self.assertTrue(info["installed"])
        self.assertTrue(info["running"])
        self.assertTrue(info["lockdown"])
        self.assertFalse(info["auto_connect"])
        self.assertIn("Could not read the Mullvad connection status", info["error"])
        self.assertTrue(info["update_available"])
        self.assertTrue(mv.blocking(read))

        reads[(mv.MULLVAD, "lockdown-mode", "get")] = "off\n"
        self.assertFalse(mv.blocking(read))
        reads[(mv.MULLVAD, "status", "--json")] = (
            'warning line\n{"connection_state": "connecting", "location": "Test City", '
            '"endpoint": {"host": "1.2.3.4", "port": 51820}}\n')
        self.assertTrue(mv.blocking(read))
        status = mv.parse_status(reads[(mv.MULLVAD, "status", "--json")])
        self.assertEqual(status["state"], "Connecting")
        self.assertEqual(status["location"], "Test City")
        self.assertEqual(status["endpoint"], "1.2.3.4:51820")
        reads[(mv.MULLVAD, "status", "--json")] = "<bad>\n"
        with self.assertRaises(ValueError):
            mv.parse_status(reads[(mv.MULLVAD, "status", "--json")])
        self.assertFalse(mv.blocking(read))

        self.assertTrue(mv.parse_switch(" YES \n"))
        self.assertFalse(mv.parse_switch("off"))
        self.assertIsNone(mv.parse_switch("maybe"))
        self.assertTrue(mv.valid_account("1234567890123456"))
        self.assertFalse(mv.valid_account("1234"))
        self.assertFalse(mv.valid_account(None))
        self.assertEqual(mv.read_secret(io.BytesIO(b"1234567890123456\n")),
                         "1234567890123456")
        for bad in (b"1234567890123456\n1", b"x" * 65,
                    b"\xff", b"123456789012345\x00"):
            with self.assertRaises(ValueError):
                mv.read_secret(io.BytesIO(bad))

        self.assertFalse(mv.tor_active())
        torcfg.write_state(self.state(system=True))
        self.assertTrue(mv.tor_active())
        torcfg.STATE.write_text("not json")
        self.assertTrue(mv.tor_active())
        outside = self.root / "tor-outside"
        outside.write_text(json.dumps(self.state()))
        torcfg.STATE.unlink()
        torcfg.STATE.symlink_to(outside)
        self.assertTrue(mv.tor_active())
        torcfg.STATE.unlink()
        self.assertFalse(mv.tor_active())

    def test_mullvad_client_guards_and_login_stdin(self):
        class ClientNet:
            def __init__(self):
                self.calls = []
                self.services = {"mullvad_daemon": True}
                self.rc_values = {}

            def rc(self, key):
                return self.rc_values.get(key, "")

            def run(self, *args, **options):
                args = [str(arg) for arg in args]
                self.calls.append((args, options))
                if args[0] == mv.SERVICE_CMD:
                    if args[2] == "onestatus":
                        if self.services.get(args[1]):
                            return ""
                        raise ValueError("not running")
                    if args[2] == "onestart":
                        self.services[args[1]] = True
                        return ""
                    if args[2] == "onestop":
                        self.services[args[1]] = False
                        return ""
                return ""

        fake = ClientNet()
        account = "1234567890123456"
        with patch.object(mv, "installed", return_value=True), \
                patch.object(mv, "daemon_installed", return_value=True), \
                patch.object(mv, "service_available", return_value=True), \
                patch.object(mv, "tor_active", return_value=True), \
                patch.object(mv.os, "geteuid", return_value=0), \
                patch.object(mv.os, "uname", return_value=type(
                    "Uname", (), {"sysname": "FreeBSD"})()):
            for args in (["connect"], ["reconnect"], ["lockdown", "on"],
                         ["auto-connect", "on"]):
                with self.assertRaisesRegex(ValueError, "Disable transparent Tor routing"):
                    mv.main(args, net=fake, acquire=False)
            fake.calls.clear()
            mv.main(["disconnect"], net=fake, acquire=False)
            mv.main(["lockdown", "off"], net=fake, acquire=False)
            mv.main(["auto-connect", "off"], net=fake, acquire=False)
            self.assertEqual([call[0] for call in fake.calls if call[0][0] == mv.MULLVAD],
                             [[mv.MULLVAD, "disconnect"],
                              [mv.MULLVAD, "lockdown-mode", "set", "off"],
                              [mv.MULLVAD, "auto-connect", "set", "off"]])
            fake.calls.clear()
            mv.main(["login"], net=fake, acquire=False,
                    stream=io.BytesIO((account + "\n").encode()))
            login_calls = [call for call in fake.calls if call[0][0] == mv.MULLVAD]
            self.assertEqual(login_calls[0][0], [mv.MULLVAD, "account", "login"])
            self.assertEqual(login_calls[0][1]["input_data"], account + "\n")
            self.assertFalse(any(account in arg for arg in login_calls[0][0]))
            with self.assertRaises(ValueError):
                mv.main(["login", account], net=fake, acquire=False)
            with self.assertRaises(ValueError):
                mv.main(["daemon", "maybe"], net=fake, acquire=False)
            fake.calls.clear()
            mv.main(["daemon", "off"], net=fake, acquire=False)
            mv.main(["daemon", "on"], net=fake, acquire=False)
            service_calls = [call[0] for call in fake.calls
                             if call[0][0] == mv.SERVICE_CMD]
            self.assertEqual(service_calls, [
                [mv.SERVICE_CMD, mv.SERVICE, "onestatus"],
                [mv.SERVICE_CMD, mv.SERVICE, "onestop"],
                [mv.SERVICE_CMD, mv.SERVICE, "onestatus"],
                [mv.SERVICE_CMD, mv.SERVICE, "onestart"]])
            fake.calls.clear()
            mv.login(fake, account)
            login_calls = [call for call in fake.calls if call[0][0] == mv.MULLVAD]
            self.assertEqual(login_calls[0][1]["input_data"], account + "\n")
            self.assertFalse(any(account in arg for arg in login_calls[0][0]))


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

    def test_tor_mullvad_controls(self):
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
        report = {
            "version": 1, "power": {}, "graphics": {}, "audio": {}, "memory": {},
            "connections": {
                "links": net.links(ETH), "mode": "automatic", "provider": "",
                "running": False, "encrypted": True, "radios": [],
                "vpn": {"available": ["wireguard"], "profiles": {}, "active": "",
                        "state": "Disconnected"},
                "tor": {"installed": True, "enabled": True, "running": True,
                        "custom": False, "managed": True, "vms": {"vm2": {}, "vm1": {}}},
                "mullvad": {"installed": True, "daemon": True, "service": True,
                            "running": True, "logged_in": True, "state": "Connected",
                            "connected": True, "location": "Stockholm",
                            "endpoint": "1.2.3.4:51820", "lockdown": False,
                            "auto_connect": True, "version": "2024.5",
                            "repository": "2024.6", "update_available": True},
            },
        }
        with patch.object(window, "admin_ready", return_value=True), patch.object(window, "privileged") as call:
            window.show_inventory(report)
            self.assertEqual(window.fields["tor_status"].text(), "Enabled · running")
            self.assertEqual(window.fields["tor_vms"].text(), "vm1, vm2")
            self.assertEqual(window.tor_toggle.text(), "Disable Tor routing")
            self.assertTrue(window.tor_toggle.isEnabled())
            self.assertEqual(window.fields["mullvad_status"].text(),
                             "Connected · Stockholm · 1.2.3.4:51820")
            self.assertEqual(window.fields["mullvad_account"].text(), "Logged in")
            self.assertEqual(window.fields["mullvad_version"].text(),
                             "2024.5 · Update available (2024.6)")
            self.assertEqual(window.mullvad_connect.text(), "Disconnect")
            self.assertTrue(window.mullvad_connect.isEnabled())
            self.assertEqual(window.mullvad_daemon.text(), "Stop daemon")
            self.assertTrue(window.mullvad_daemon.isEnabled())
            self.assertFalse(window.mullvad_lockdown.isEnabled())
            self.assertIn("Disable Tor routing", window.mullvad_lockdown.toolTip())
            self.assertTrue(window.mullvad_auto.isEnabled())
            window.tor_toggle.click()
            call.assert_called_with("network", "tor", "system", "off")
            window.mullvad_connect.click()
            call.assert_called_with("network", "mullvad", "disconnect")
            window.mullvad_daemon.click()
            call.assert_called_with("network", "mullvad", "daemon", "off")
            window.mullvad_auto.click()
            call.assert_called_with("network", "mullvad", "auto-connect", "off")
            window.mullvad_logout.click()
            call.assert_called_with("network", "mullvad", "logout")

            report["connections"]["tor"] = {
                "installed": True, "enabled": False, "running": True, "custom": False,
                "managed": True, "vms": {"vm1": {}}}
            report["connections"]["mullvad"] = {
                "installed": True, "daemon": True, "service": True, "running": True,
                "logged_in": True, "state": "Disconnected", "connected": False,
                "lockdown": False, "auto_connect": False, "version": "2024.5",
                "repository": "2024.6"}
            window.show_inventory(report)
            self.assertEqual(window.fields["tor_status"].text(), "Per-VM routing · running")
            self.assertEqual(window.fields["tor_vms"].text(), "vm1")
            self.assertEqual(window.tor_toggle.text(), "Enable Tor routing")
            self.assertTrue(window.tor_toggle.isEnabled())
            self.assertFalse(window.mullvad_connect.isEnabled())
            self.assertIn("Disable Tor routing", window.mullvad_connect.toolTip())
            self.assertFalse(window.mullvad_lockdown.isEnabled())
            self.assertFalse(window.mullvad_auto.isEnabled())
            window.tor_toggle.click()
            call.assert_called_with("network", "tor", "system", "on")

            report["connections"]["tor"] = {
                "installed": True, "enabled": False, "running": False, "custom": True,
                "managed": False, "vms": {}}
            report["connections"]["mullvad"] = {
                "installed": False, "daemon": False, "service": False, "running": False,
                "logged_in": False, "state": "Unknown", "connected": False}
            window.show_inventory(report)
            self.assertEqual(window.fields["tor_status"].text(),
                             "Administrator-managed configuration")
            self.assertFalse(window.tor_toggle.isEnabled())
            self.assertIn("administrator", window.tor_toggle.toolTip().casefold())
            self.assertEqual(window.fields["mullvad_status"].text(), "Mullvad is not installed")
            self.assertEqual(window.fields["mullvad_account"].text(), "Unavailable")
            self.assertFalse(window.mullvad_connect.isEnabled())
            self.assertFalse(window.mullvad_daemon.isEnabled())
            self.assertFalse(window.mullvad_login.isEnabled())
            self.assertFalse(window.mullvad_logout.isEnabled())

            report["connections"]["tor"] = {
                "installed": False, "enabled": False, "running": False, "custom": False,
                "managed": False, "vms": {}}
            window.show_inventory(report)
            self.assertEqual(window.fields["tor_status"].text(), "Tor is not installed")
            self.assertFalse(window.tor_toggle.isEnabled())

            report["connections"]["tor"] = {
                "installed": True, "enabled": False, "running": False, "custom": False,
                "managed": False, "vms": {}}
            report["connections"]["mullvad"] = {
                "installed": True, "daemon": True, "service": True, "running": True,
                "logged_in": False, "state": "Disconnected", "connected": False,
                "lockdown": False, "auto_connect": False}
            window.show_inventory(report)
            self.assertFalse(window.mullvad_connect.isEnabled())
            self.assertTrue(window.mullvad_login.isEnabled())
            self.assertFalse(window.mullvad_logout.isEnabled())
            call.reset_mock()
            account = "1234567890123456"
            with patch.object(gui.QInputDialog, "getText", return_value=(account, True)):
                window.mullvad_login.click()
            call.assert_called_with("network", "mullvad", "login",
                                    input_data=(account + "\n").encode("ascii"))
            call.reset_mock()
            with patch.object(gui.QInputDialog, "getText", return_value=("1234", True)), \
                    patch.object(gui.QMessageBox, "warning") as warning:
                window.mullvad_login.click()
            warning.assert_called_once()
            call.assert_not_called()

            report["connections"]["mullvad"] = {
                "installed": True, "daemon": True, "service": True, "running": True,
                "logged_in": True, "state": "Error", "connected": False,
                "error": "connection failed", "lockdown": False, "auto_connect": False}
            window.show_inventory(report)
            self.assertEqual(window.mullvad_connect.text(), "Reconnect")
            self.assertIn("connection failed", window.fields["mullvad_status"].text())
            self.assertTrue(window.mullvad_connect.isEnabled())
            window.mullvad_connect.click()
            call.assert_called_with("network", "mullvad", "reconnect")

            report["connections"]["mullvad"] = {
                "installed": True, "daemon": True, "service": True, "running": True,
                "logged_in": True, "state": "Connected", "connected": True,
                "lockdown": True, "auto_connect": False}
            report["connections"]["tor"] = {
                "installed": True, "enabled": True, "running": True, "custom": False,
                "managed": True, "vms": {}}
            window.show_inventory(report)
            self.assertTrue(window.mullvad_lockdown.isEnabled())
            self.assertFalse(window.mullvad_auto.isEnabled())
            window.mullvad_lockdown.click()
            call.assert_called_with("network", "mullvad", "lockdown", "off")
