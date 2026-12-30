# SPDX-License-Identifier: BSD-2-Clause
"""Printer, camera and removable media setup without touching host devices."""

import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import devices


HERE = Path(__file__).resolve().parent
CUPS = "Listen localhost:631\nListen /var/run/cups/cups.sock\n"


class WorkstationDevices(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        paths = patch.multiple(devices, LOCAL=root / "local", RUN=root / "run",
                               DEV=root / "dev", ETC=root / "etc")
        paths.start()
        self.addCleanup(paths.stop)
        devices.ETC.mkdir()
        devices.RUN.mkdir()
        ownership = patch.object(devices.os, "fchown")
        self.addCleanup(ownership.stop)
        self.chown = ownership.start()
        groups = patch.object(devices.grp, "getgrnam")
        self.addCleanup(groups.stop)
        groups.start().return_value.gr_gid = 193

    def put(self, file, data=""):
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(data)
        return file

    def socket(self, file):
        s = socket.socket(socket.AF_UNIX)
        self.addCleanup(s.close)
        file.parent.mkdir(parents=True, exist_ok=True)
        s.bind(str(file))

    def stock(self, name, content):
        path = devices.LOCAL / "etc" / name
        self.put(path, content)
        self.put(path.with_name(path.name + ".sample"), content)
        return path

    def prepare(self):
        for path in ("etc/rc.d/cupsd", "etc/rc.d/webcamd", "etc/rc.d/avahi-daemon",
                     "sbin/mount.exfat-fuse", "share/applications/kcm_kamera.desktop"):
            self.put(devices.LOCAL / path)
        self.stock("cups/cupsd.conf", CUPS)
        self.stock("cups/cups-files.conf", "SystemGroup wheel\n")
        self.stock("avahi/avahi-daemon.conf", "[server]\n")

    def configure(self, *existing):
        settings = []

        def sysrc(args, **kwargs):
            self.assertEqual(args[0], "/usr/sbin/sysrc")
            if args[1] == "-qc":
                return subprocess.CompletedProcess(args, int(args[2] not in existing))
            self.assertTrue(kwargs["check"])
            settings.extend(args[1:])

        with patch.object(devices.subprocess, "run", side_effect=sysrc):
            devices.configure()
        return settings

    def test_local_services_and_narrow_usb_access(self):
        self.prepare()
        settings = self.configure()
        for setting in ("cupsd_enable=YES", "webcamd_enable=YES", "webcamd_group=video",
                        "kld_list+=fusefs", "avahi_daemon_enable=YES"):
            self.assertIn(setting, settings)
        self.assertIn("avahi_daemon_flags=-D -f /usr/local/etc/adamantium/avahi-discovery.conf",
                      settings)
        avahi = (devices.LOCAL / "etc/adamantium/avahi-discovery.conf").read_text()
        self.assertIn("disable-publishing=yes", avahi)
        self.assertIn("enable-reflector=no", avahi)
        rule = (devices.ETC / "devd/adamantium-ptp.conf").read_text()
        for key, value in (("mode", "host"), ("intclass", "0x06"), ("intsubclass", "0x01"),
                           ("intprotocol", "0x01"), ("cdev", "ugen[0-9]+[.][0-9]+")):
            self.assertIn(f'match "{key}" "{value}";', rule)
        self.assertIn("chgrp video /dev/$cdev", rule)
        self.assertIn("chmod g+rw /dev/$cdev", rule)
        self.assertEqual(self.configure(*[v.split("=")[0] for v in settings]), ["kld_list+=fusefs"])

    def test_custom_configuration_and_missing_packages(self):
        self.assertEqual(self.configure(), [])
        self.prepare()
        self.put(devices.LOCAL / "etc/cups/cupsd.conf", CUPS + "Listen 0.0.0.0:631\n")
        self.put(devices.LOCAL / "etc/avahi/avahi-daemon.conf", "custom")
        rule = self.put(devices.ETC / "devd/adamantium-ptp.conf", "local")
        self.assertEqual(self.configure("webcamd_enable"), ["kld_list+=fusefs"])
        self.assertEqual(rule.read_text(), "local")
        self.prepare()
        self.assertEqual(self.configure("cupsd_enable", "webcamd_group", "avahi_daemon_flags"),
                         ["webcamd_enable=YES", "kld_list+=fusefs"])

    def test_cups_runtime_only_adjusts_stock_directory(self):
        path = devices.RUN / "cups"
        (path / "certs").mkdir(parents=True)
        with patch.object(devices.os, "fstat") as info:
            info.return_value.st_uid = info.return_value.st_gid = 0
            info.return_value.st_mode = 0o40755
            devices.cups_runtime()
            self.chown.assert_called_once()
            self.assertEqual(self.chown.call_args.args[1:], (0, 193))
            self.put(path / "cupsd.pid", "111")
            devices.cups_runtime()
            self.chown.assert_called_once()

    def test_never_enable_remote_cups_even_if_the_stock_template_changes(self):
        self.prepare()
        for directive in ("Listen *:631", "Port 631", "SSLListen *:443", "Include config"):
            with self.subTest(directive=directive):
                self.stock("cups/cupsd.conf", CUPS + directive + "\n")
                self.assertNotIn("cupsd_enable=YES", self.configure())

    def test_directories_and_links_are_preserved(self):
        self.prepare()
        outside = self.put(devices.LOCAL / "outside", "custom")
        (devices.LOCAL / "etc/adamantium").symlink_to(outside.parent)
        self.assertNotIn("avahi_daemon_enable=YES", self.configure())
        self.assertFalse((devices.LOCAL / "avahi-discovery.conf").exists())
        rule = devices.ETC / "devd/adamantium-ptp.conf"
        rule.unlink()
        rule.symlink_to(outside)
        self.configure()
        self.assertEqual(outside.read_text(), "custom")

    def test_local_print_inventory_validates_names_and_never_queries_jobs(self):
        self.put(devices.LOCAL / "bin/lpstat")
        self.socket(devices.RUN / "cups/cups.sock")
        self.socket(devices.RUN / "avahi-daemon/socket")
        status = ("scheduler is running\nprinter HP-laser_2 is idle.\n"
                  "printer Colour.1 disabled since Fri\nprinter HP-laser_2 is idle.\n"
                  "printer --bad is idle.\nprinter bad/path is idle.\n"
                  "printer exec;touch is idle.\nprinter " + "x" * 128 + " is idle.\n")
        with patch.object(devices.subprocess, "run",
                          return_value=subprocess.CompletedProcess([], 0, status)) as call:
            info = devices.inventory()
        call.assert_called_once()
        self.assertEqual(call.call_args.args[0], [str(devices.LOCAL / "bin/lpstat"),
                         "-h", str(devices.RUN / "cups/cups.sock"), "-r", "-p"])
        self.assertEqual(info["queues"], ["Colour.1", "HP-laser_2"])
        self.assertIn("2 queues", info["printing"])
        self.assertIn("discovery on", info["printing"])
        json.dumps(info)

    def test_no_printers_and_unresponsive_scheduler(self):
        self.put(devices.LOCAL / "bin/lpstat")
        self.assertIn("offline", devices.inventory()["printing"])
        self.socket(devices.RUN / "cups/cups.sock")
        with patch.object(devices.subprocess, "run", return_value=subprocess.CompletedProcess(
                [], 1, "scheduler is running\n")):
            self.assertIn("0 queues", devices.inventory()["printing"])
        with patch.object(devices.subprocess, "run", side_effect=subprocess.TimeoutExpired([], 1)):
            info = devices.inventory()
        self.assertEqual(info["queues"], [])
        self.assertIn("did not respond", info["printing"])

    def test_camera_access_and_storage_formats(self):
        self.prepare()
        self.put(devices.LOCAL / "sbin/webcamd")
        self.put(devices.DEV / "video0")
        self.assertIn("No webcam", devices.inventory()["cameras"])
        (devices.DEV / "video1").symlink_to("/dev/null")
        self.assertIn("Video input available", devices.inventory()["cameras"])
        with patch.object(devices.os, "access", return_value=False):
            self.assertIn("permissions", devices.inventory()["cameras"])
        self.put(devices.LOCAL / "bin/bsdisks")
        self.put(devices.LOCAL / "share/dbus-1/system-services/org.freedesktop.UDisks2.service")
        self.assertIn("offline", devices.inventory()["media"])
        self.socket(devices.RUN / "dbus/system_bus_socket")
        self.assertNotIn("exFAT", devices.inventory()["media"])
        (devices.DEV / "fuse").symlink_to("/dev/null")
        self.put(devices.LOCAL / "bin/ntfs-3g")
        self.assertIn("FAT, exFAT, NTFS", devices.inventory()["media"])

    def test_both_profiles_include_the_matching_print_manager(self):
        groups = {parts[0]: parts[1:] for line in (HERE / "desktop-packages").read_text().splitlines()
                  if (parts := line.split()) and not line.startswith("#")}
        for name, flavor in (("lts", "plasma6lts"), ("latest", "plasma6")):
            self.assertIn(flavor + "-print-manager", groups[name])
        self.assertTrue({"cups", "cups-filters", "gutenprint", "avahi-app", "bsdisks",
                         "webcamd", "kamera", "kamoso", "fusefs-ntfs", "fusefs-exfat"}
                        <= set(groups["devices"]))

    def test_old_media_never_requests_missing_device_packages(self):
        setup = (HERE / "setup.sh").read_text()
        start = setup.index("devices_profile=yes")
        end = setup.index("if ! in_target /usr/sbin/pkg info -e pipewire", start)
        helper = setup[setup.index("media_package()"):setup.index("# The administrator group policy")]
        script = """
            set -eu
            in_target() { shift; "$python" "$@"; }
            packages_for() { echo "$1"; }
            python=$1 repo_source=$2 reuse_platform=$3 repo_work=$4
            set -- desktop
        """ + helper + setup[start:end] + 'echo "$*"'
        bundle = devices.ETC / "bundle.json"
        for names, reuse, repo, expected in (
            (["cups"], "no", "offline", "desktop waypipe-libs waypipe"),
            (["cups", "webcamd"], "no", "offline", "desktop devices waypipe-libs waypipe"),
            ([], "yes", "", "desktop waypipe-libs waypipe"),
            ([], "no", "", "desktop browser browser-proxy devices connectivity waypipe-libs waypipe"),
            (["tor", "falkon"], "no", "offline", "desktop browser browser-proxy waypipe-libs waypipe"),
            (["tor"], "no", "offline", "desktop waypipe-libs waypipe"),
            (["webcamd", "falkon"], "no", "offline", "desktop browser devices waypipe-libs waypipe"),
            (["webcamd", "blocky"], "no", "offline", "desktop devices connectivity waypipe-libs"),
        ):
            with self.subTest(reuse=reuse, repo=repo, names=names):
                if "blocky" in names:
                    (devices.ETC / "waypipe").mkdir()
                bundle.write_text(json.dumps({"files": [{"name": n} for n in names]}))
                result = subprocess.check_output(
                    ["sh", "-c", script, "setup", sys.executable, devices.ETC, reuse, repo],
                    text=True)
                self.assertEqual(result.splitlines()[-1], expected)

    def test_shell_bootstrap_is_common_and_older_core_media_stays_offline(self):
        setup = (HERE / "setup.sh").read_text()
        main = setup[setup.index("\npublic_commands check\n"):]
        self.assertLess(main.index("\ninstall_sudo\n"), main.index('if [ "$graphics" = core ]; then'))
        functions = setup[setup.index("media_package()"):setup.index("# Build the manager")]
        script = """
            set -eu
            python=$1 target=$2 assets=$3 repo_source=$2
            repo_work=offline reuse_platform=no
            install_packages() { echo "install $*"; }
            fail() { exit 1; }
            in_target() {
                if [ "$1" = /usr/local/bin/python3 ]; then
                    shift
                    "$python" "$@"
                else
                    echo "check $*"
                fi
            }
        """ + functions + "\ninstall_sudo\n"
        self.put(devices.ETC / "usr/local/etc/sudoers", "@includedir /usr/local/etc/sudoers.d\n")
        for names in (["sudo"], ["sudo", "bash"]):
            with self.subTest(names=names):
                self.put(devices.ETC / "bundle.json", json.dumps({"files": [{"name": n} for n in names]}))
                result = subprocess.run(["sh", "-c", script, "setup", sys.executable, devices.ETC, HERE],
                                        capture_output=True, text=True, check=True)
                self.assertIn("install sudo python3", result.stdout)
                self.assertIn("/usr/local/sbin/visudo -c", result.stdout)
                self.assertEqual("install bash" in result.stdout, "bash" in names)
                self.assertEqual("lacks Bash" in result.stderr, "bash" not in names)


if __name__ == "__main__":
    unittest.main()
