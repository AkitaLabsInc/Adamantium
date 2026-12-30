# SPDX-License-Identifier: BSD-2-Clause
"""Workstation connection and device integration without changing the host."""

import configparser
import importlib.util
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import networksettings as net


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("admin", HERE / "desktop-admin.py")
admin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(admin)
ETHERNET = """vtnet0: flags=1008843<UP,BROADCAST,RUNNING,SIMPLEX,MULTICAST,LOWER_UP> metric 0 mtu 1500
        ether 52:54:00:12:34:56
        inet 10.0.2.15 netmask 0xffffff00 broadcast 10.0.2.255
        media: Ethernet autoselect
        status: active
"""
WIFI = """wlan0: flags=8843<UP,BROADCAST,RUNNING,SIMPLEX,MULTICAST> metric 0 mtu 1500
        ether 70:11:22:33:44:55
        groups: wlan
        status: associated
        parent interface: iwlwifi0
"""
ROUTE = "    gateway: 10.0.2.2\n  interface: vtnet0\n"


class Connections(unittest.TestCase):
    def test_link_inventory_excludes_host_virtual_networks_and_bridge_members(self):
        for name in ("tap1", "epair0a", "lo0", "bridge0", "vlan100", "lagg0", "vmnet0"):
            self.assertFalse(net.links(ETHERNET.replace("vtnet0", name)))
        self.assertFalse(net.links(ETHERNET + "bridge0: flags=1\n        member: vtnet0 flags=1\n"))
        report = net.inventory(lambda *args, **options: {net.IFCONFIG: WIFI + ETHERNET,
                               net.ROUTE: ROUTE, "/sbin/sysctl": "iwlwifi0 iwn1"}.get(args[0]))
        self.assertEqual(report["default"], "vtnet0")
        self.assertEqual(report["gateway"], "10.0.2.2")
        self.assertEqual(report["radios"], ["iwn1"])
        self.assertEqual(report["links"][0]["address"], "10.0.2.15/24")
        self.assertEqual(report["links"][1]["state"], "associated")
        self.assertTrue(net.links(ETHERNET + "        inet 10.1.2.3 netmask 255.255.255.0\n")[0]["multiple"])
        self.assertEqual(net.inventory(lambda *args, **options: None)["links"], [])

    def test_rate_uses_link_rows_and_restarts_after_a_counter_reset(self):
        import hostsettings
        text = """Name Mtu Network Address Ipkts Ierrs Idrop Ibytes Opkts Oerrs Obytes Coll
vtnet0 1500 <Link#1> 52:54:00:12:34:56 5 0 0 1000 8 0 2000 0
vtnet0 - 10.0.2.0/24 10.0.2.15 5 - - 1000 8 - 2000 -
vtnet1 1500 <Link#2> 52:54:00:12:34:57 1 0 0 - 1 0 - 0
"""
        with patch.object(net.time, "monotonic_ns", return_value=5_000_000_000):
            links = net.link_counters(text)
        self.assertEqual(list(links), ["vtnet0"])
        first = links["vtnet0"]
        second = dict(first, time_ns=7_000_000_000, received=251000, sent=4000)
        self.assertEqual(hostsettings.traffic_summary(first, second), "Down 1.0 Mbit/s  ·  Up 8.0 kbit/s")
        for sample in (dict(second, time_ns=1), dict(second, sent=0), dict(second, link="<Link#3>"),
                       dict(second, address="other"), dict(second, time_ns=99_000_000_000)):
            self.assertEqual(hostsettings.traffic_summary(first, sample), "Measuring…")

    def test_counter_identity_survives_admin_up(self):
        header = "Name Mtu Network Address Ipkts Ierrs Idrop Ibytes Opkts Oerrs Obytes Coll\n"
        row = "1500 <Link#1> 52:54:00:12:34:56 0 0 0 0 0 0 0 0"
        down = net.link_counters(header + "vtnet0* " + row)
        up = net.link_counters(header + "vtnet0 " + row)
        self.assertEqual(list(down), ["vtnet0"])
        self.assertEqual(down["vtnet0"]["received"], 0)
        self.assertEqual(down["vtnet0"]["address"], up["vtnet0"]["address"])

    def test_targeted_status_and_offline_daemons(self):
        for provider in (net.mullvadsettings, net.tailscalesettings):
            self.assertFalse(provider.service_running(lambda *a, **kw: None))
            self.assertTrue(provider.service_running(lambda *a, **kw: ""))
        with patch.object(net.vpnsettings, "inventory", return_value={"state": "Disconnected"}), \
                patch.object(net.mullvadsettings, "inventory") as mullvad:
            self.assertEqual(net.inventory(None, "vpn"), {"vpn": {"state": "Disconnected"}})
            mullvad.assert_not_called()
        with patch.object(net, "run", return_value="YES"):
            self.assertTrue(net.tailscalesettings.boot_enabled(net))

    def test_disappearing_wifi_does_not_leave_a_phantom_interface(self):
        import hoststate
        with patch.object(hoststate, "output", side_effect=["wlan0", None]) as run:
            self.assertEqual(hoststate.wireless(), [])
            self.assertEqual(run.call_count, 2)

    def test_access_point_is_neither_a_station_nor_a_free_radio(self):
        import hoststate
        ap = WIFI + "        media: IEEE 802.11 Wireless Ethernet <hostap>\n"
        self.assertEqual(net.links(ap), [])
        self.assertEqual(net.attached(ap), {"iwlwifi0"})
        with patch.object(hoststate, "output", side_effect=["wlan0", ap]):
            self.assertEqual(hoststate.wireless(), [])
        with patch.object(net, "run", side_effect=["iwlwifi0", ap]):
            with self.assertRaisesRegex(ValueError, "in use"):
                net.enable_wifi("iwlwifi0")

    def test_authorization_scope(self):
        for args in (["network", "ipv4", "vtnet0"], ["network", "dns"], ["network", "enable-wifi", "iwlwifi0"]):
            self.assertEqual(admin.operation(args), args)
        for args in (["network", "restart", "em0"], ["network", "ipv4", "-a"],
                     ["network", "enable-wifi", "em0;reboot"], ["network", "ipv4", "em0", "extra"],
                     ["network", "dns", "8.8.8.8"]):
            with self.assertRaises(ValueError):
                admin.operation(args)

    def test_bounded_input(self):
        for data in (b"", b"dhcp\ndhcp\n", b"x"*256 + b"\n", b"\xFF\n"):
            with patch.object(net.sys, "stdin") as stream, self.assertRaises(ValueError):
                stream.buffer = io.BytesIO(data)
                net.request()

    def test_manual_ipv4_and_untrusted_values(self):
        address, gateway = net.parse_ipv4(["manual", "10.0.2.60/24", "10.0.2.2"])
        self.assertEqual(str(address.netmask), "255.255.255.0")
        self.assertEqual(str(gateway), "10.0.2.2")
        for ip, gw in (("10.0.2.0/24", "10.0.2.2"), ("10.0.2.1/24", "10.0.3.2"),
                       ("10.0.2.1/24", "10.0.2.1"), ("10.0.2.1/24", "10.0.2.255"),
                       ("10.0.2.1", "10.0.2.2"), ("::1/64", "::2"), ("127.0.0.1/8", "127.0.0.2"),
                       ("10.0.2.1/24", "10.0.2.2;reboot")):
            with self.assertRaises(ValueError):
                net.parse_ipv4(["manual", ip, gw])
        for values in (["10.0.2.1\nreboot"], ["--delete"], ["::1"], ["1.1.1.1"] * 4):
            with self.assertRaises(ValueError):
                net.dns_values(values)

    def test_dns_rollback_and_preservation(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(net, "run") as run, \
                patch.object(net, "RESOLVER", Path(folder) / "resolvconf.conf") as path:
            net.configure_dns(["10.0.2.3", "2001:db8::1"])
            original = path.read_text()
            self.assertIn('name_servers="10.0.2.3 2001:db8::1"', original)
            run.side_effect = [ValueError("apply failed"), ""]
            with self.assertRaisesRegex(ValueError, "apply failed"):
                net.configure_dns(["10.0.2.4"])
            self.assertEqual(path.read_text(), original)
            run.side_effect = None
            net.configure_dns([])
            self.assertFalse(path.exists())
            path.write_text("# Administrator\nname_servers=127.0.0.1\n")
            with self.assertRaises(ValueError):
                net.configure_dns(["10.0.2.2"])
            self.assertIn("127.0.0.1", path.read_text())

    def test_unset_sysrc_values_are_distinct_from_command_errors(self):
        with patch.object(net.subprocess, "run") as command:
            command.return_value = net.subprocess.CompletedProcess([], 1, "", "")
            self.assertEqual(net.rc("ifconfig_wlan0"), "")
            net.change("ifconfig_wlan0", "")
            with self.assertRaises(ValueError):
                net.change("ifconfig_wlan0", "WPA DHCP")
            command.return_value = net.subprocess.CompletedProcess([], 1, "", "Read error")
            with self.assertRaises(ValueError):
                net.rc("ifconfig_wlan0")

    def test_wifi_reserves_saved_interfaces_and_keeps_existing_profiles(self):
        def read(*args, **kwargs):
            return {("/sbin/sysctl", "-n", "net.wlan.devices"): "iwlwifi0 rtwn0",
                    (net.IFCONFIG, "-l"): "vtnet0 lo0", (net.IFCONFIG, "-a"): ETHERNET,
                    (net.IFCONFIG, "wlan1"): WIFI.replace("wlan0", "wlan1")}.get(args, "")
        with patch.object(net, "run", side_effect=read) as run, patch.object(net, "rc",
                side_effect=lambda key: {"wlans_rtwn0": "wlan0"}.get(key, "")):
            self.assertEqual(net.enable_wifi("iwlwifi0"), "wlan1")
            run.assert_any_call(net.SYSRC, "wlans_iwlwifi0=wlan1")
            run.assert_any_call(net.SYSRC, "ifconfig_wlan1=WPA DHCP")
            run.assert_any_call(net.SERVICE, "netif", "start", "wlan1")
            with self.assertRaises(ValueError):
                net.enable_wifi("em0")

    def test_other_gateway_and_custom_ifconfig_are_preserved(self):
        for config, primary in (("DHCP", "em0"), ("mtu 9000 DHCP", "vtnet0")):
            with patch.object(net, "run", return_value=ETHERNET), \
                    patch.object(net, "active_route", return_value=(primary, "10.0.2.2")), \
                    patch.object(net, "rc", side_effect=[config, "NO"]), patch.object(net, "change") as write:
                with self.assertRaises(ValueError):
                    net.configure("vtnet0", ["manual", "10.0.2.7/24", "10.0.2.2"])
                write.assert_not_called()

    def test_station_without_a_lease_can_use_manual_ipv4(self):
        with patch.object(net, "run", return_value=WIFI) as run, \
                patch.object(net, "active_route", return_value=("", "")), \
                patch.object(net, "rc", side_effect=["WPA DHCP", "NO"]), \
                patch.object(net, "change") as write, patch.object(net, "apply_address") as apply:
            net.configure("wlan0", ["manual", "192.168.1.20/24", "192.168.1.1"])
            run.assert_any_call(net.SERVICE, "dhclient", "faststop", "wlan0")
            write.assert_any_call("ifconfig_wlan0", "WPA inet 192.168.1.20 netmask 255.255.255.0")
            apply.assert_called_once()

    def test_manual_failure_restores_dhcp(self):
        with patch.object(net, "run", return_value=ETHERNET), \
                patch.object(net, "active_route", return_value=("vtnet0", "10.0.2.2")), \
                patch.object(net, "rc", side_effect=["DHCP", "NO"]), patch.object(net, "change") as write, \
                patch.object(net, "apply_address", side_effect=[ValueError("no route"), None]) as apply:
            with self.assertRaisesRegex(ValueError, "restored"):
                net.configure("vtnet0", ["manual", "10.0.2.7/24", "10.0.2.2"])
            write.assert_any_call("ifconfig_vtnet0", "DHCP")
            write.assert_any_call("defaultrouter", "NO")
            apply.assert_called_with("vtnet0", None, None)

    def test_systemsettings_entries(self):
        for page, category in (("network", "networksettings"), ("vpn", "networksettings"), ("devices", "hardware"),
                               ("workstation", "system-administration")):
            entry = configparser.ConfigParser()
            entry.read(HERE / f"adamantium-{page}.desktop")
            data = entry["Desktop Entry"]
            self.assertEqual(data["X-KDE-System-Settings-Parent-Category"], category)
            arg = "system" if page == "workstation" else page
            self.assertEqual(data["Exec"], f"/usr/local/bin/desktop-settings --page {arg}")


class ControlPages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            import hostsettings as gui
        except ModuleNotFoundError as exc:
            if exc.name == "PyQt6":
                raise unittest.SkipTest("PyQt6 unavailable")
            raise
        cls.gui = gui
        cls.app = gui.QApplication.instance() or gui.QApplication([])

    def test_settings_updates_queues_connections_and_device_actions(self):
        gui = self.gui
        with patch.object(gui.shutil, "which", return_value="/usr/local/bin/plasma-print-queue"):
            window = gui.Workstation("devices", initial_refresh=False)
        report = {"version": 1, "power": {}, "graphics": {}, "audio": {}, "memory": {},
                  "devices": {"queues": ["Office", "USB"], "media": "FAT"},
                  "connections": {"links": net.links(ETHERNET), "gateway": "10.0.2.2",
                                  "default": "vtnet0", "dns": ["10.0.2.3"], "radios": ["iwlwifi0"]}}
        with patch.object(window, "admin_ready", return_value=True):
            window.show_inventory(report)
            window.queues.setCurrentIndex(1)
            window.show_inventory(report)
            with patch.object(window, "launch") as launch:
                window.jobs.click()
                launch.assert_called_once_with("/usr/local/bin/plasma-print-queue", "USB")
            self.assertEqual(window.fields["media"].text(), "FAT")
            self.assertEqual(window.fields["link_media"].text(), "Ethernet autoselect")
            window.show_setting("Ethernet")
            self.assertEqual(window.tabs.currentIndex(), gui.PAGES.index("network"))
            self.assertTrue(window.ip_button.isEnabled())
            self.assertFalse(window.radio_button.isHidden())
            self.assertEqual(window.fields["ipv4"].text(), "10.0.2.15/24")
            with patch.object(gui.QDialog, "exec", return_value=gui.QDialog.DialogCode.Accepted), \
                    patch.object(window, "privileged") as call:
                window.edit_address()
                call.assert_called_once_with("network", "ipv4", "vtnet0", input_data=b"dhcp\n")
            window.clear_inventory("Offline")
            self.assertFalse(window.ip_button.isEnabled())
            self.assertFalse(window.jobs.isEnabled())
            self.assertTrue(window.radio_button.isHidden())
        window.timer.stop()
        window.deleteLater()
