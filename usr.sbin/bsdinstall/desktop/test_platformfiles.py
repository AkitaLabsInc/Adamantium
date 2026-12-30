# SPDX-License-Identifier: BSD-2-Clause
"""Exercise the offline platform guard using synthetic boot environments."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import platformfiles as platform


HERE = Path(__file__).resolve().parent


class PlatformFiles(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "clone"
        self.root.mkdir()

    def put(self, path, text="original"):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)
        return file

    def test_installed_appearance_and_discover(self):
        # Detect new overlays left out of the protected selection.
        self.put("usr/share/misc/adamantium-release",
                 "0.1.0-dev.23 preview R23 16.0-CURRENT 1600033 amd64 main latest " + "1" * 40 + "\n")
        self.put("usr/local/share/applications/org.kde.discover.desktop",
                 "[Desktop Entry]\nExec=plasma-discover %F\n")
        for script in ("appearance/install.sh", "install-discover.sh"):
            subprocess.run(["sh", HERE / script, self.root], check=True)
        files = platform.snapshot(self.root)
        installed = {"/" + str(path.relative_to(self.root)) for path in self.root.rglob("*")
                     if path.is_symlink() or path.is_file()}
        self.assertEqual(installed - files.keys(), set())
        self.assertEqual({path for path in installed if not platform.protected(path)}, set())

    def test_protected_package_files(self):
        # File ownership must also hold on Core and before a file exists.
        for path in ("/usr/local/sbin/vm", "/usr/local/lib/vm-bhyve",
                     "/compat/linux/dev/shm/file", "/compat/linux/proc/file", "/compat/linux/sys/file",
                     "/etc/motd.template", "/usr/local/bin/adam", "/usr/local/bin/adamantium",
                     "/usr/local/lib/vm-bhyve/os/new", "/usr/local/etc/adamantium/ports/test.conf",
                     "/usr/local/libexec/freebsd-desktop/__pycache__/new.pyc", "/boot/efi/new",
                     "/usr/local/share/plasma/plasmoids/org.adamantium.workspace/metadata.json",
                     "/usr/local/share/plasma/plasmoids/org.adamantium.quicklaunch/metadata.json",
                     "usr/local/sbin/vm", "/usr/local/x/../sbin/vm", "//usr/local/sbin/vm",
                     "/usr/./local/sbin/vm", "/usr/local/bin/app\0"):
            with self.subTest(path=path):
                self.assertTrue(platform.protected(path))
        for path in ("/usr/local/bin/app", "/usr/local/share/applications/editor.desktop",
                     "/usr/local/lib/vm-bhyve-extra/app", "/usr/local/sbin/vmstat",
                     "/usr/local/share/plasma/plasmoids/org.example.widget/metadata.json"):
            with self.subTest(path=path):
                self.assertFalse(platform.protected(path))

    def test_host_coverage_and_same_size_replacement(self):
        for path in ("boot/kernel/kernel", "boot/kernel/vmm.ko", "boot/modules/iwlwifi.ko",
                     "boot/loader.conf.d/desktop-vmm.conf", "bin/sh", "lib/libc.so.7",
                     "usr/sbin/bhyve", "sbin/zfs", "usr/lib/libzfs.so", "etc/rc.conf",
                     "etc/wpa_supplicant.conf", "etc/desktop-wifi/wlan0.conf", "etc/bhyve/dev.profile",
                     "usr/local/sbin/vm", "usr/local/lib/vm-bhyve/vm-native", "usr/local/etc/rc.d/vm",
                     "usr/local/share/edk2-bhyve/BHYVE_UEFI.fd", "usr/local/bin/sddm-greeter-qt6",
                     "usr/local/libexec/freebsd-desktop/wifi-profiles", "usr/local/bin/desktop-settings",
                     "usr/local/share/plasma/systemsettings/externalmodules/adamantium-network.desktop",
                     "usr/local/share/plasma/systemsettings/externalmodules/adamantium-vpn.desktop",
                     "usr/local/share/ksysguard/sensorfaces/org.adamantium.applications/contents/ui/FullRepresentation.qml",
                     "usr/local/etc/adamantium/vpn/Office.conf", "etc/rc.conf.d/blocky",
                     "usr/local/etc/xdg/autostart/adamantium-systemmonitor.desktop",
                     "usr/local/share/icons/AdamantiumLight/index.theme",
                     "usr/local/share/icons/AdamantiumAlloy/scalable/apps/adamantium.svg",
                     "usr/local/share/color-schemes/AdamantiumOnyx.colors",
                     "usr/local/share/wallpapers/AdamantiumOnyx/metadata.json",
                     "usr/local/share/plasma/look-and-feel/org.adamantium.desktop.onyx/contents/defaults",
                     "usr/local/share/plasma/look-and-feel/org.adamantium.desktop.original/contents/defaults",
                     "usr/local/etc/xdg/ksplashrc",
                     "usr/local/share/adamantium/AKITA-EVALUATION.txt",
                     "usr/local/share/color-schemes/AdamantiumLight.colors",
                     "usr/local/share/plasma/look-and-feel/org.adamantium.desktop.light/metadata.json",
                     "usr/local/etc/xdg/kdeglobals", "usr/local/bin/kwin_x11"):
            with self.subTest(path=path):
                file = self.put(path)
                before = platform.snapshot(self.root)
                info = file.stat()
                file.write_text("modified")
                os.utime(file, ns=(info.st_atime_ns, info.st_mtime_ns))
                after = platform.snapshot(self.root)
                with self.assertRaises(ValueError) as error:
                    platform.verify(before, after)
                self.assertIn("/" + path, str(error.exception))
                self.assertNotIn("modified", str(error.exception))
                self.assertNotEqual(platform.digest(before), platform.digest(after))

    def test_add_remove_chmod(self):
        saved = self.put("usr/local/etc/adamantium/ports/FreeBSD.conf")
        saved.chmod(0o644)
        before = platform.snapshot(self.root)
        saved.chmod(0o666)
        with self.assertRaisesRegex(ValueError, "FreeBSD.conf"):
            platform.verify(before, platform.snapshot(self.root))
        saved.unlink()
        self.put("usr/local/etc/adamantium/ports/other.conf")
        with self.assertRaisesRegex(ValueError, "FreeBSD.conf.*other.conf"):
            platform.verify(before, platform.snapshot(self.root))

    def test_runtime_state_and_unrelated_apps(self):
        self.put("boot/kernel/kernel")
        self.put("boot/zfs/zpool.cache")
        self.put("usr/local/libexec/freebsd-desktop/hoststate")
        before = platform.snapshot(self.root)
        for name in ("boot/efi/EFI/BOOT/BOOTX64.EFI", "boot/entropy", "boot/nextboot.conf",
                     "compat/linux/proc/1/status", "compat/linux/sys/devices/info", "compat/linux/dev/shm/cache",
                     "boot/zfs/zpool.cache", "var/db/pkg/local.sqlite", "etc/group", "var/vm/disk",
                     "usr/local/libexec/freebsd-desktop/__pycache__/hoststate.pyc",
                     "usr/local/bin/editor", "usr/local/share/applications/editor.desktop"):
            self.put(name, "updated")
        after = platform.snapshot(self.root)
        platform.verify(before, after)
        self.assertEqual(platform.digest(before), platform.digest(after))

    def test_symlink_target_is_never_walked(self):
        outside = self.root.parent / "outside"
        outside.mkdir()
        os.mkfifo(outside / "vm")
        link = self.root / "usr/local/sbin"
        link.parent.mkdir(parents=True)
        link.symlink_to(outside)
        before = platform.snapshot(self.root)
        self.assertIn("/usr/local/sbin", before)
        self.assertNotIn("/usr/local/sbin/vm", before)
        link.unlink()
        link.symlink_to("../../../outside")
        with self.assertRaisesRegex(ValueError, "/usr/local/sbin"):
            platform.verify(before, platform.snapshot(self.root))
        with self.assertRaises(OSError):
            platform.snapshot(link)
        with self.assertRaises(OSError):
            platform.snapshot(link / "vm")
        with self.assertRaises(ValueError):
            platform.snapshot(self.root / "../outside")

    def test_special_files_fail_closed(self):
        (self.root / "boot").mkdir()
        os.mkfifo(self.root / "boot/loader")
        with self.assertRaisesRegex(ValueError, "boot/loader"):
            platform.snapshot(self.root)

    def test_hardlink_and_stable_receipt(self):
        first = self.put("rescue/sh")
        os.link(first, first.with_name("ls"))
        with patch("platformfiles.hashlib.sha256", wraps=platform.hashlib.sha256) as sha:
            before = platform.snapshot(self.root)
            sha.assert_called_once()
        new_path = self.root.with_name("remounted")
        self.root.rename(new_path)
        after = platform.snapshot(new_path)
        receipt = platform.digest(before)
        self.assertRegex(receipt, "^[0-9a-f]{64}$")
        self.assertEqual(receipt, platform.digest(dict(reversed(after.items()))))


if __name__ == "__main__":
    unittest.main()
