# SPDX-License-Identifier: BSD-2-Clause
"""Read-only inventory and on-demand graphics checks for Workstation."""

import os
import unittest
from unittest.mock import patch

import hoststate

try:
    import hostsettings
except ModuleNotFoundError as error:
    if error.name != "PyQt6":
        raise
    hostsettings = None


PCI = """hostb0@pci0:0:0:0: class=0x060000 rev=0x00 vendor=0x8086 device=0x29c0
    vendor     = 'Intel Corporation'
    device     = 'Host Bridge'
vgapci0@pci0:0:1:0: class=0x030000 rev=0x01 vendor=0x1234 device=0x1111
hdac0@pci0:0:1:1: class=0x040300 rev=0x02 vendor=0x1122 device=0xabcd
    device     = 'Audio'
ppt3@pci1:2:3:0: class=0x0c0330 rev=0x03 vendor=0x1b36 device=0x000d
    device     = 'USB Controller'
ppt4@pci1:2:3:1: class=0x040300 rev=0x01 vendor=0x1122 device=0x1234
iwlwifi0@pci0:9:0:0: class=0x028000 vendor=0x8086 device=0x1234
"""
VULKAN = """Devices:
========
GPU0:
    apiVersion = 1.4.354
    deviceType = PHYSICAL_DEVICE_TYPE_CPU
    deviceName = llvmpipe
    driverName = llvmpipe
GPU1:
    deviceType = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU
    deviceName = External GPU
GPU2:
    apiVersion = 1.2.0
    deviceName = Incomplete
"""


class Inventory(unittest.TestCase):
    def test_pci_functions_and_descriptions_are_independent(self):
        rows = hoststate.pci_devices(PCI)
        self.assertEqual([r["kind"] for r in rows], ["bridge", "graphics", "usb", "other", "network"])
        self.assertEqual(rows[0]["device"], "Host Bridge")
        self.assertNotIn("device", rows[1])
        self.assertEqual(rows[2]["address"], "pci1:2:3:0")
        self.assertEqual(rows[3]["id"], "1122:1234")
        self.assertIsNone(hoststate.pci_devices(None))

    def test_availability_requires_owner_and_reset_state(self):
        for props, expected in (({"vm": "", "available": "1"}, "idle"),
                                ({"vm": "", "available": "0"}, "busy"),
                                ({"vm": "", "available": "1", "reset_error": "5"}, "recovery"),
                                ({"vm": "", "available": "1", "needs_bus_reset": "1"}, "recovery"),
                                ({"vm": "dev", "available": "0"}, "assigned"),
                                ({"vm": ""}, "unknown"), ({"available": "1"}, "unknown")):
            with self.subTest(props=props):
                values = {"dev.ppt.7." + key: value for key, value in props.items()}
                values["dev.ppt.7.description"] = "mock"
                self.assertEqual(hoststate.passthrough(values),
                                 {"ppt7": {"owner": props.get("vm", ""), "state": expected}})

    def test_usb_inventory(self):
        result = hoststate.usb_devices("""ugen0.1: <XHCI root HUB> at usbus0
ugen0.2: <Lab Tablet> at usbus0, cfg=0 md=HOST spd=FULL (12Mbps) pwr=ON (100mA)
ugen1.5: <Bluetooth Radio> at usbus1, cfg=0""")
        self.assertEqual(result, [{"port": "ugen0.2", "name": "Lab Tablet", "speed": "12Mbps"},
                                  {"port": "ugen1.5", "name": "Bluetooth Radio", "speed": ""}])
        self.assertIsNone(hoststate.usb_devices(None))
        self.assertEqual(hoststate.usb_devices(""), [])
        denied = "No device match or lack of permissions."
        tree = """    usbhid0 <QEMU USB Tablet, class 0/0, rev 2.00/0.00, addr 1> pnpinfo sernum="private" at ugen=ugen0.2
    usbhid1 <Secondary interface> pnpinfo vendor=0x1111 at bus=0 interface=1 ugen=ugen0.2"""
        self.assertIsNone(hoststate.usb_devices(denied))
        self.assertEqual(hoststate.usb_devices(denied, tree),
                         [{"port": "ugen0.2", "name": "QEMU USB Tablet", "speed": ""}])

    def test_vulkan_does_not_mix_drivers(self):
        devices = hoststate.vulkan_devices(VULKAN)
        self.assertEqual(len(devices), 2)
        self.assertEqual(devices[0]["driver"], "llvmpipe")
        self.assertEqual(devices[1], {"name": "External GPU", "driver": "", "api": "",
                                      "type": "PHYSICAL_DEVICE_TYPE_DISCRETE_GPU"})
        self.assertIsNone(hoststate.vulkan_devices(None))

    def test_inventory_does_not_invoke_the_graphics_stack(self):
        output = {"/sbin/sysctl": "machdep.bootmethod: UEFI\nhw.vmm.ppt.devices: 0\nnet.wlan.devices: wlan0",
                  "/usr/sbin/jls": "jid=9\njid=40\n", "/usr/sbin/pciconf": PCI,
                  "/bin/kenv": "unknown", "/usr/sbin/usbconfig": None, "/usr/sbin/devinfo": None}
        with patch.object(hoststate, "output", side_effect=lambda cmd, *args: output[cmd]):
            report = hoststate.hardware()
        self.assertEqual(report["jails"], 2)
        self.assertEqual(report["wireless"], ["wlan0"])
        self.assertEqual(report["boot"], "UEFI")
        self.assertIsNone(report["usb"])


@unittest.skipUnless(hostsettings, "PyQt6 unavailable")
class HardwareView(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = hostsettings.QApplication.instance() or hostsettings.QApplication([])

    def setUp(self):
        self.window = hostsettings.Workstation("system", initial_refresh=False)
        self.window.timer.stop()
        self.addCleanup(self.window.deleteLater)

    def test_navigation_and_explicit_graphics_check(self):
        win = self.window
        with (patch.object(win.hardware_process, "start") as inventory,
              patch.object(win.graphics_process, "start") as driver):
            win.refresh_hardware()
            inventory.assert_not_called()
            win.search.setText("GPU passthrough")
            win.find_setting()
            inventory.assert_called_once_with(hostsettings.CTL, ["hardware-json"])
            win.show_hardware({"pci": hoststate.pci_devices(PCI), "firmware": "unknown", "boot": "BIOS"})
            self.assertEqual(win.hardware_fields["platform"].text(), "Legacy BIOS")
            driver.assert_not_called()
            win.test_vulkan.click()
            driver.assert_called_once_with(hostsettings.CTL, ["vulkan-json"])
            win.show_hardware({"pci": []})
            with patch.object(win, "read_report", return_value={"devices": hoststate.vulkan_devices(VULKAN)}):
                win.graphics_ready(0, 0)
            self.assertNotIn("External GPU", win.hardware_fields["vulkan"].text())
            win.search.setText("ble")
            win.find_setting()
            self.assertEqual(win.tabs.currentIndex(), hostsettings.PAGES.index("network"))

    def test_unknown_devices_and_stale_state(self):
        win = self.window
        win.show_hardware({"linux64": True, "userland": True})
        self.assertFalse(win.linux_check.isEnabled())
        self.assertIn("unavailable", win.hardware_fields["ownership"].text())
        win.show_hardware({"linux64": True, "userland": True, "linux_python": True,
                           "ppt": {"ppt3": {"state": "assigned", "owner": "debian"}}})
        self.assertTrue(win.linux_check.isEnabled())
        self.assertIn("debian", win.hardware_fields["ownership"].text())
        win.clear_hardware()
        self.assertFalse(win.linux_check.isEnabled())
        self.assertFalse(win.test_vulkan.isEnabled())
        self.assertNotIn("debian", win.hardware_fields["ownership"].text())

    def test_linux_results_require_native_evidence(self):
        win = self.window
        ready = {"linux64": True, "userland": True, "linux_python": True}
        with patch.object(win.linux_process, "start") as probe:
            win.show_hardware(ready)
            probe.assert_not_called()
            win.linux_check.click()
            probe.assert_called_once_with("/usr/local/bin/linuxbox", ["doctor", "native", "--json"])
            self.assertFalse(win.linux_check.isEnabled())
        result = b'{"backend":"native","checks":{"epoll_eventfd":"ok","vulkan_device":"ok"}}'
        with patch.object(win.linux_process, "readAllStandardOutput", return_value=result):
            win.linux_ready(0, hostsettings.QProcess.ExitStatus.NormalExit)
        summary = win.hardware_fields["compatibility"].text()
        self.assertIn("1 of 5", summary)
        self.assertIn("No Vulkan GPU detected", summary)
        self.assertIn("Linux VM for Flatpak", summary)
        win.show_hardware(ready)
        self.assertEqual(win.hardware_fields["compatibility"].text(), summary)
        win.show_hardware({"linux64": False})
        self.assertFalse(win.hardware_fields["compatibility"].text())
        with self.assertRaises(ValueError):
            hostsettings.linux_label({"backend": "vm", "checks": {"vulkan_gpu": "ok"}})

    def test_renderer_and_layout(self):
        text = hostsettings.vulkan_label(hoststate.vulkan_devices(VULKAN))
        self.assertIn("Software rendering · llvmpipe · Vulkan 1.4.354", text)
        self.assertIn("Discrete GPU · External GPU", text)
        win = self.window
        win.resize(1100, 720)
        win.show()
        self.app.processEvents()
        self.assertEqual(win.hardware_columns, 2)
        win.resize(640, 480)
        self.app.processEvents()
        self.assertEqual(win.hardware_columns, 1)
        win.hide()
