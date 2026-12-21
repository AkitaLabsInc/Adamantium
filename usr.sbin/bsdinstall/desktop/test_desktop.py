#!/usr/local/bin/python3
# SPDX-License-Identifier: BSD-2-Clause
"""Exercise partition operations and LinuxBox without privileged system calls."""

import argparse
import json
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import disks
import linuxbox


GEOM_XML = """<mesh>
<class id="0x1"><name>DISK</name>
  <geom id="0x2"><name>nda0</name>
    <provider id="0x3">
      <name>nda0</name><mode>r0w0e0</mode>
      <mediasize>68719476736</mediasize><sectorsize>512</sectorsize>
      <config><descr>NVMe SSD</descr><ident>example-serial</ident></config>
    </provider>
  </geom>
  <geom id="0x4"><name>da0</name>
    <provider id="0x5">
      <name>da0</name><mode>r0w0e0</mode>
      <mediasize>4294967296</mediasize><sectorsize>4096</sectorsize>
    </provider>
  </geom>
</class>
<class id="0x6"><name>PART</name>
  <geom id="0x7"><name>nda0</name>
    <config><scheme>GPT</scheme><first>40</first><last>134217694</last>
      <state>OK</state><modified>false</modified></config>
    <consumer><provider ref="0x3"/></consumer>
    <provider id="0x8">
      <name>nda0p1</name><mode>r0w0e0</mode>
      <config><index>1</index><type>efi</type><start>2048</start>
        <end>131071</end><label>EFI</label><rawuuid>uuid-one</rawuuid></config>
    </provider>
    <provider id="0x9">
      <name>nda0p2</name><mode>r0w0e0</mode>
      <config><index>2</index><type>freebsd-zfs</type><start>262144</start>
        <end>67108863</end><label>VMs</label><rawuuid>uuid-two</rawuuid></config>
    </provider>
  </geom>
</class>
</mesh>"""


class DiskTests(unittest.TestCase):
    def setUp(self):
        self.blank, self.disk = disks.parse_disks(GEOM_XML)

    def test_geometry(self):
        self.assertEqual(self.disk.description, "NVMe SSD")
        self.assertEqual(self.disk.ident, "example-serial")
        self.assertEqual(self.disk.scheme, "GPT")
        self.assertEqual([(start, end) for start, end, part in self.disk.extents()
                          if part is None], [(40, 2047), (131072, 262143),
                                            (67108864, 134217694)])
        self.assertEqual(self.blank.extents(), [(0, 1048575, None)])

    def test_operations(self):
        self.assertEqual(disks.operation_command(self.blank, {"op": "init"}),
                         [disks.GPART, "create", "-s", "GPT", "da0"])
        self.assertEqual(disks.operation_command(self.disk, {"op": "add", "type": "linux-data",
                         "start": 131072, "size": 4096, "label": "Linux VM"}),
                         [disks.GPART, "add", "-b", "131072", "-s", "4096", "-t", "linux-data",
                          "-l", "Linux VM", "nda0"])
        self.assertEqual(disks.operation_command(self.disk, {"op": "grow", "index": 1,
                         "size": 200704}), [disks.GPART, "resize", "-i", "1", "-s", "200704", "nda0"])
        self.assertEqual(disks.operation_command(self.disk, {"op": "delete", "index": 2}),
                         [disks.GPART, "delete", "-i", "2", "nda0"])

    def test_filesystem_operations(self):
        self.assertEqual(disks.operation_command(self.disk, {"op": "format", "index": 1,
                         "filesystem": "FAT32"}), ["/sbin/newfs_msdos", "-F", "32", "/dev/nda0p1"])
        with self.assertRaises(ValueError):
            disks.operation_command(self.disk, {"op": "format", "index": 1, "filesystem": "UFS"})
        with self.assertRaises(ValueError):
            disks.operation_command(self.disk, {"op": "growfs", "index": 2})
        self.disk.parts[1].type = "freebsd-ufs"
        self.assertEqual(disks.operation_command(self.disk, {"op": "format", "index": 2,
                         "filesystem": "UFS"}), ["/sbin/newfs", "-j", "/dev/nda0p2"])
        self.assertEqual(disks.operation_command(self.disk, {"op": "growfs", "index": 2}),
                         ["/sbin/growfs", "-y", "/dev/nda0p2"])
        self.disk.parts[1].name = "other-disk"
        with self.assertRaises(ValueError):
            disks.operation_command(self.disk, {"op": "growfs", "index": 2})

    def test_refuse_invalid_changes(self):
        for operation in ({"op": "destroy"}, {"op": "init"},
                          {"op": "grow", "index": 1, "size": 262144},
                          {"op": "add", "type": "linux-data", "start": 131073, "size": 2048},
                          {"op": "add", "type": "linux-data", "start": 131072, "size": -1}):
            with self.subTest(operation=operation), self.assertRaises(ValueError):
                disks.operation_command(self.disk, operation)
        for state in ({"busy": True}, {"modified": True}, {"state": "CORRUPT"}):
            with self.subTest(state=state):
                changed = disks.parse_disks(GEOM_XML)[1]
                for name, value in state.items():
                    setattr(changed, name, value)
                with self.assertRaises(ValueError):
                    disks.operation_command(changed, {"op": "delete", "index": 1})
        self.disk.parts[0].busy = True
        self.assertFalse(self.disk.editable)

    def test_privileged_revalidation(self):
        request = json.dumps({"disk": self.disk.name, "signature": self.disk.signature(),
                              "operation": {"op": "delete", "index": 1}})
        with (patch.object(disks.os, "geteuid", return_value=0),
              patch.object(disks, "read_disks", return_value=[self.disk]),
              patch.object(disks.subprocess, "run") as run):
            disks.apply_operation(request)
            run.assert_called_once_with([disks.GPART, "delete", "-i", "1", "nda0"], check=True)
            run.reset_mock()
            self.disk.provider_id = "0x10"
            with self.assertRaises(ValueError):
                disks.apply_operation(request)
            run.assert_not_called()


class LinuxBoxTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.enterContext(patch.object(linuxbox, "CONFIG", self.directory / "config"))
        self.enterContext(patch.object(linuxbox, "DATA", self.directory / "data"))
        self.profile = {"backend": "vm", "target": "fedora-dev", "user": "developer",
                        "manager": "dnf", "display": "x11", "start_profile": "fedora"}
        linuxbox.save_profile("fedora", self.profile)

    def test_registration_and_launcher(self):
        self.assertEqual(linuxbox.read_profile("fedora"), self.profile)
        with self.assertRaises(ValueError):
            linuxbox.save_profile("fedora", self.profile)
        with self.assertRaises(ValueError):
            linuxbox.profile_path("../outside")
        argv = ["editor", "file name", "$(command);$"]
        linuxbox.export_application(argparse.Namespace(profile="fedora", launcher="editor",
                                                        title="Linux Editor", command=argv))
        launch = linuxbox.CONFIG / "launchers/editor.json"
        self.assertEqual(json.loads(launch.read_text())["argv"], argv)
        entry = linuxbox.DATA / "applications/linuxbox-editor.desktop"
        self.assertIn("Exec=/usr/local/bin/linuxbox launch editor\n", entry.read_text())

    def test_ssh_quoting(self):
        argv = ["app", "some file", "$(touch file)", "x; y", "'quote'"]
        command = linuxbox.command(self.profile, argv, gui=True)
        self.assertEqual(command[:3], [linuxbox.SSH, "-X", "developer@fedora-dev"])
        self.assertEqual(shlex.split(command[-1]), argv)
        command = linuxbox.command(self.profile, argv, root=True, tty=True)
        self.assertEqual(shlex.split(command[-1]), ["sudo", "--", *argv])

    def test_manager_guest_on_demand(self):
        profile = {key: value for key, value in self.profile.items() if key != "start_profile"}
        profile["start_guest"] = "fedora-dev"
        linuxbox.save_profile("managed", profile)
        self.assertEqual(linuxbox.read_profile("managed"), profile)
        with self.assertRaises(ValueError):
            linuxbox.save_profile("ambiguous", {**profile, "start_profile": "fedora"})
        stopped = subprocess.CompletedProcess([], 1)
        ready = subprocess.CompletedProcess([], 0)
        with (patch.object(linuxbox, "privileged", side_effect=lambda argv: argv),
              patch.object(linuxbox.subprocess, "run", side_effect=[stopped, ready, ready]) as run):
            linuxbox.ensure_vm(profile)
            run.assert_any_call(["/usr/local/sbin/vm", "desktop", "ensure", "fedora-dev"], check=True)
        with patch.object(linuxbox.subprocess, "run", return_value=ready) as run:
            linuxbox.ensure_vm(profile)
            self.assertEqual(run.call_count, 1)

    def test_linux_jail_user_environment(self):
        profile = {"backend": "jail", "target": "debian", "user": "developer",
                   "manager": "apt", "display": "x11", "xauthority": "/home/developer/.Xauthority"}
        argv = ["application", "a b", "$(command);$"]
        with (patch.object(linuxbox, "privileged", side_effect=lambda command: command),
              patch.dict(linuxbox.os.environ, {"DISPLAY": ":0"})):
            command = linuxbox.command(profile, argv, gui=True)
            self.assertEqual(command[0], linuxbox.JEXEC)
            self.assertNotIn("-U", command)
            self.assertIn("DISPLAY=:0", command)
            self.assertIn("XAUTHORITY=/home/developer/.Xauthority", command)
            self.assertEqual(command[command.index("debian") + 1:][:4],
                             ["/usr/sbin/runuser", "-u", "developer", "--"])
            self.assertEqual(command[-len(argv):], argv)
            command = linuxbox.command(profile, ["/usr/bin/apt-get", "update"], root=True)
            self.assertEqual(command[-3:], ["debian", "/usr/bin/apt-get", "update"])

    def test_local_install_cleanup(self):
        archive = self.directory / "application with spaces.rpm"
        archive.write_bytes(b"test package")
        commands = []

        def run(argv, *, stdin=None, check):
            args = shlex.split(argv[-1])
            commands.append(args)
            if stdin:
                self.assertEqual(stdin.read(), b"test package")
            if args[:3] == ["sudo", "--", "/usr/bin/dnf"]:
                raise subprocess.CalledProcessError(1, argv)
            return subprocess.CompletedProcess(argv, 0)

        with (patch.object(linuxbox, "ensure_vm"),
              patch.object(linuxbox.subprocess, "check_output", return_value="/tmp/linuxbox.example\n"),
              patch.object(linuxbox.subprocess, "run", side_effect=run)):
            with self.assertRaises(subprocess.CalledProcessError):
                linuxbox.install("fedora", [str(archive)])
        self.assertEqual(commands[0][-1], "/tmp/linuxbox.example/package-0.rpm")
        self.assertEqual(commands[1], ["sudo", "--", "/usr/bin/dnf", "install", "--",
                                      "/tmp/linuxbox.example/package-0.rpm"])
        self.assertEqual(commands[2], ["/bin/rm", "-rf", "--", "/tmp/linuxbox.example"])


if __name__ == "__main__":
    unittest.main()
