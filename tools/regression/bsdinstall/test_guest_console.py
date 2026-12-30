# SPDX-License-Identifier: BSD-2-Clause
"""Local tests of the nested boot runner. No hardware or guest images needed."""
import io
from pathlib import Path
import selectors
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import core_notes
import guest_console
import guest_pressure
import nested_guest
from workstation_iso import AUTOBOOT_PROMPT, Console, INSTALLER_WELCOME, SINGLE_USER_PROMPT, check_console


class GuestConsoleTest(unittest.TestCase):
    def test_balloon_requires_concurrent_inflation_and_memory_return(self):
        records = []
        for name in ("debian", "fedora"):
            records.extend([f"1 {name} 900000000 134217728 134217728 4096",
                            f"2 {name} 450000000 67108864 67108864 4096",
                            f"3 {name} 450000000 0 0 4096"])
        guest_pressure.check_reports("\n".join(records))
        for reject in (records[:-1], records[1:], [r.replace("134217728", "134217729") for r in records],
                       [r.replace(" 450000000 ", " 900000000 ") for r in records],
                       ["1" + r if "fedora" in r else r for r in records]):
            with self.subTest(rows=reject), self.assertRaises(RuntimeError):
                guest_pressure.check_reports("\n".join(reject))

    def test_module_check_rejects_mixed_lock_instrumentation(self):
        script = Path(__file__).with_name("check-module.sh")
        with tempfile.TemporaryDirectory() as tmp:
            nm = Path(tmp, "nm")
            nm.write_text('#!/bin/sh\ncat "$2"\n')
            nm.chmod(0o700)
            original, trial = Path(tmp, "installed"), Path(tmp, "trial")
            original.write_text(" U __mtx_lock_flags\n")
            for symbol, accepted in [("__mtx_lock_flags", True), ("__mtx_lock_sleep", False),
                                     ("unknown", False)]:
                trial.write_text(f" U {symbol}\n")
                result = subprocess.run(["sh", script, original, trial],
                                        env={"PATH": f"{tmp}:/usr/bin:/bin"}, capture_output=True)
                self.assertEqual(result.returncode == 0, accepted)

    def test_installer_welcome_wrap(self):
        self.assertRegex(b"Welcome to Adamantium! Install offline from this image.", INSTALLER_WELCOME)
        self.assertRegex(b"Welcome to Adamantium! Would you like   \x1b[0m\r\n"
                         b"to begin an installation", INSTALLER_WELCOME)
        self.assertRegex(b"Welcome to FreeBSD! Would you like to", INSTALLER_WELCOME)
        self.assertNotRegex(b"Welcome to Adamantium!\r\nConsole type [vt100]:", INSTALLER_WELCOME)

    def test_autoboot_prompt(self):
        self.assertRegex(b"Autoboot in 10 seconds.", AUTOBOOT_PROMPT)
        self.assertRegex(b"Autoboot in \x1b[38;5;33m7\x1b[0m\x1b[37m seconds.", AUTOBOOT_PROMPT)
        self.assertNotRegex(b"Autoboot in \x1b[31m5", AUTOBOOT_PROMPT)

    def test_interleaved_shell_prompt(self):
        self.assertRegex(b"Enter full pathncd1 at ahcich2\r\n"
                         b"ame of shell or RETURN for /bin/sh: ", SINGLE_USER_PROMPT)
        self.assertRegex(b"Enter full pathname of shell or RETURN for /bin/sh: ",
                         SINGLE_USER_PROMPT)
        self.assertNotRegex(b"root login: ", SINGLE_USER_PROMPT)

    def test_shutdown_and_startup_diagnostics(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "serial.log"
            log.write_bytes(b"syslogd: exiting on signal 15\r\nAll buffers synced.\r\n")
            check_console(log)
            for symptom in (b"pid 17 (polkit-kde-authenti), jid 0, uid 1001: exited on signal 10",
                            b"pid 2772 (xdg-desktop-portal), jid 0, uid 1001: exited on signal 11",
                            b"pid 4715 (plasmashell), jid 0, uid 1001: exited on signal 6",
                            b"acquiring duplicate lock of same type: os.rwlock_sx",
                            b"Warning: memory type nvidia leaked memory on destroy",
                            b"KVM internal error. Suberror: 1",
                            b"lock order reversal:", b"panic: bad state", b"Fatal trap 12",
                            b"GEOM: da0: the secondary GPT header is not in the last LBA."):
                log.write_bytes(b"__STATUS__0\r\n" + symptom + b"\r\nAll buffers synced.\r\n")
                with self.subTest(symptom=symptom), self.assertRaisesRegex(
                        RuntimeError, "serial.log:2:"):
                    check_console(log)

    def test_controller_probe_delivery(self):
        # The cloud seed is not mounted by the desktop guest. Its copy of
        # the same probe must be accessible to the FreeBSD guest agent client.
        for desktop in (False, True):
            with self.subTest(desktop=desktop), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                firmware = root / "uefi.fd"
                firmware.touch()
                output = root / "test"
                argv = ["guest_console", "host", "guest", str(output), "--bhyve-uefi",
                        str(firmware), "--dual-xhci", "--tablet-serials", "--linuxbox"]
                if desktop:
                    argv.extend(["--cachyos-desktop", "--wired", "--ept-4k", "--no-vpid", "--ept-emulate-ad",
                                 "--vmm", str(firmware)])
                else:
                    argv.extend(["--memory-mib", "1536", "--vcpus", "1", "--disk-queues", "1",
                                 "--disk-sequential", "off", "--disk-workers", "1"])
                with patch("sys.argv", argv), patch.object(nested_guest, "run") as run, \
                        patch.object(nested_guest, "make_iso"), patch("builtins.print"):
                    guest_console.main()
                run.assert_called_once()
                payload, seed = output / "payload", output / "seed"
                self.assertEqual((payload / "wired").is_file(), desktop)
                self.assertEqual((payload / "ept-4k").is_file(), desktop)
                self.assertEqual((payload / "ept-emulate-ad").is_file(), desktop)
                self.assertEqual((payload / "no-vpid").is_file(), desktop)
                self.assertEqual((payload / "check-module.sh").is_file(), desktop)
                self.assertEqual((payload / "vmm.ko").is_file(), desktop)
                self.assertEqual(run.call_args.args[0].loader_settings,
                                 ["set hw.vmm.vmx.use_vpid=0",
                                  "set hw.vmm.ept.use_superpages=0",
                                  "set hw.vmm.ept.use_hw_ad_bits=0"] if desktop else [])
                for module in ("linuxbox.py", "linuxbox_apps.py", "linuxbox_probe.py"):
                    self.assertTrue(((payload if desktop else seed) / module).is_file())
                self.assertEqual((payload / "guest-memory").read_text().strip(),
                                 "2048" if desktop else "1536")
                for name in ("guest-vcpus", "disk-queues"):
                    self.assertEqual((payload / name).read_text().strip(), "2" if desktop else "1")
                host = guest_console.HOST
                spec = host[host.index("disk_queues=$(cat"):host.index("export ADAMANTIUM_TEST_VCPUS")]
                cmd = ["sh", "-eu", "-c", spec.replace("/mnt/", "./")]
                output = subprocess.check_output(cmd, cwd=payload, text=True)
                suffix = "2" if desktop else "1,sequential=false,io_threads=1"
                self.assertEqual(output, "Guest block device 2,virtio-blk,/dev/vtbd1,"
                                         f"modern=true,num_queues={suffix}\n")
                for flag in ("dual-xhci", "tablet-serials"):
                    self.assertTrue((payload / flag).is_file())
                    if not desktop:
                        self.assertTrue((seed / flag).is_file())
                probe = (payload if desktop else seed) / "xhci.sh"
                self.assertEqual(probe.read_bytes(), Path(__file__).with_name("xhci.sh").read_bytes())
                self.assertEqual((payload / "guest_workload.py").is_file(), desktop)
                if not desktop:
                    self.assertIn("/mnt/seed/xhci.sh", (seed / "user-data").read_text())

    def test_only_the_two_core_note_children_may_abort(self):
        markers = b"CORE_EXPECT_ABORT 42\r\nCORE_EXPECT_ABORT 56\r\n"
        exits = core_notes.expected_exits(markers)
        with self.assertRaises(RuntimeError):
            core_notes.expected_exits(markers.replace(b"56", b"42"))
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "serial.log"
            log.write_bytes(b"\r\n".join(exits))
            check_console(log, expected_exits=exits)
            with self.assertRaises(RuntimeError):
                check_console(log)
            for lines in (exits[:1], exits[::-1], exits + exits, exits + [b"lock order reversal:"],
                          [exits[0].replace(b"threads", b"plasmashell"), exits[1]]):
                log.write_bytes(b"\n".join(lines))
                with self.assertRaises(RuntimeError):
                    check_console(log, expected_exits=exits)

    def test_tablet_controller_counts(self):
        host = guest_console.HOST
        spec = host[host.index("controllers=$(cat"):host.index("if [ -f /mnt/evdev_source")]
        spec = spec.replace("/mnt/", "./") + 'printf "%s\\n" "$@"\n'
        cases = [([], 0), (["--single-xhci"], 1), (["--cachyos-desktop"], 1),
                 (["--dual-xhci"], 2), (["--dual-xhci", "--tablet-serials"], 2)]
        for options, expected in cases:
            with self.subTest(options=options), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                firmware = root / "uefi"
                firmware.touch()
                out = root / "result"
                argv = ["probe", "host", "guest", str(out), "--bhyve-uefi", str(firmware), *options]
                with patch("sys.argv", argv), patch.object(nested_guest, "run"), \
                        patch.object(nested_guest, "make_iso"), patch("builtins.print"):
                    guest_console.main()
                cmd = subprocess.check_output(["sh", "-eu", "-c", spec], text=True, cwd=out / "payload")
                self.assertEqual(cmd.count(",xhci,tablet"), expected)
                self.assertEqual((out / "seed/xhci-count").read_text().strip(), str(expected))
                self.assertIn(f"requested: {expected}", cmd)

    def test_cloud_probe_checks_linux_bindings(self):
        guest = guest_console.GUEST
        script = guest[guest.index("shopt -s nullglob"):guest.index("if test -f /mnt/seed/dual-xhci")]
        script = script.replace("/sys/bus/pci/drivers/xhci_hcd/", "./").replace("/mnt/seed/", "./")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for count, slot in enumerate((None, "0000:00:04.0", "0000:00:09.0")):
                if slot:
                    tablet = root / slot / "usb1/1-1"
                    tablet.mkdir(parents=True)
                    (tablet / "idVendor").write_text("fb5d\n")
                    (tablet / "idProduct").write_text("0001\n")
                for requested in range(3):
                    (root / "xhci-count").write_text(f"{requested}\n")
                    result = subprocess.run(["bash", "-eu", "-c", script], cwd=root,
                                            text=True, capture_output=True)
                    self.assertEqual(result.returncode == 0, requested == count)
                    self.assertEqual(result.stdout, f"GUEST_XHCI_CONTROLLERS {count}\n")

    def test_invalid_disk_options(self):
        for option in (["--disk-workers", "0"], ["--disk-workers", "33"],
                       ["--disk-sequential", "maybe"]):
            argv = ["guest_console", "host", "guest", "output", "--bhyve-uefi", "fixture", *option]
            with self.subTest(option=option), patch("sys.argv", argv), \
                    patch("sys.stderr", new_callable=io.StringIO) as error, \
                    self.assertRaises(SystemExit):
                guest_console.main()
            self.assertIn(option[0], error.getvalue())

    def test_report_negotiated_disk_queues(self):
        guest = guest_console.GUEST
        probe = guest[guest.index("queues=("):guest.index("mkdir -p /mnt/seed")]
        with tempfile.TemporaryDirectory() as tmp:
            probe = probe.replace("/sys/block/vda/mq/", "./")
            for count in range(3):
                if count:
                    Path(tmp, str(count - 1)).mkdir()
                result = subprocess.check_output(["bash", "-eu", "-c", probe], cwd=tmp, text=True)
                self.assertEqual(result, f"GUEST_BLOCK_QUEUES vda {count}\n" if count else "")

    def test_startup_report_retains_milestones_on_success_and_timeout(self):
        guest = guest_console.GUEST
        milestones = guest[guest.index("milestone()"):guest.index("# Linux can use")]
        units = guest[guest.index("systemctl --no-legend"):guest.index("echo AGENT_READY")]
        probe = ("systemctl() { echo 'slow.service loaded failed failed Sample'; }\n"
                 + milestones + "milestone devices\n" + units)
        host = guest_console.HOST
        report = host[host.index("startup_report()"):host.index("diagnose()")]
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "uptime").write_text("74.12 60.00\n")
            output = subprocess.check_output(
                ["bash", "-eu", "-c", probe.replace("/proc/uptime", "./uptime")],
                cwd=tmp, text=True)
            lines = ["GUEST_UPTIME_SECONDS cloud-init 74.12", "GUEST_UPTIME_SECONDS devices 74.12",
                     "GUEST_FAILED_UNIT slow.service", "GUEST_UPTIME_SECONDS ready 74.12"]
            self.assertEqual(output.splitlines(), lines)
            for count in (0, 1, 4):
                Path(tmp, "reboot.log").write_text("\n".join(lines[:count]) + "\n" + "noise\n" * 2000)
                result = subprocess.check_output(
                    ["sh", "-eu", "-c", report + "mode=reboot\nstartup_report"], cwd=tmp, text=True)
                self.assertEqual(result.splitlines(), lines[:count])

    def test_first_fault(self):
        # Run the same shell functions used by the disposable FreeBSD host.
        host = guest_console.HOST
        functions = host[host.index("fault="):host.index("for mode in reboot shutdown")]
        script = ("set -eu\nmode=reboot\ndisk_queues=2\n" + functions +
                  "\nif guest_fault; then diagnose; exit 1; fi")
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "reboot.bhyve").touch()
            log = Path(tmp, "reboot.log")
            log.write_text("virtio_blk virtio0: 1/0/0 default/read/poll queues\n" +
                           "device context\nTimed out waiting for udev queue to empty.\n" +
                           "late output\n" * 1500)
            result = subprocess.run(["sh", "-c", script + "\ndiagnose"], cwd=tmp,
                                    text=True, capture_output=True, check=True)
            self.assertIn("Guest udev timeout during reboot", result.stdout)
            self.assertIn("Block queues offered by bhyve: 2", result.stdout)
            self.assertIn("1/0/0 default/read/poll queues", result.stdout)
            self.assertIn("device context", result.stdout)
            for line in ("Oops: double fault", "invoked oom-killer:",
                         "Out of memory: Killed process 168", "Kernel panic - not syncing",
                         "general protection fault", "(initramfs) "):
                with self.subTest(line=line):
                    log.write_text("early context\n" + line + "\n" + "late output\n" * 1500)
                    result = subprocess.run(["sh", "-c", script], cwd=tmp, text=True,
                                            capture_output=True)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn("First guest fault during reboot", result.stdout)
                    self.assertIn("early context\n" + line, result.stdout)
            warning = "WARNING: CPU: 0 PID: 1 at fs/kernfs/dir.c:526"
            log.write_text(warning + "\n" + "context\n" * 2000 + "Oops: general protection fault\n")
            result = subprocess.run(["sh", "-c", script], cwd=tmp, text=True, capture_output=True)
            self.assertEqual(result.returncode, 1)
            self.assertIn("First guest warning during reboot", result.stdout)
            self.assertNotIn("First guest kernfs or memory warning", result.stdout)
            self.assertIn(warning, result.stdout)
            self.assertIn("First guest fault during reboot", result.stdout)
            log.write_text("Loading initial ramdisk ...\nUnpacking initramfs...\nAGENT_READY\n")
            subprocess.run(["sh", "-c", script], cwd=tmp, check=True)

    def test_earlier_driver_warning_does_not_hide_memory_failure(self):
        host = guest_console.HOST
        functions = host[host.index("fault="):host.index("for mode in reboot shutdown")]
        script = ("set -eu\nmode=shutdown\ndisk_queues=1\n" + functions +
                  "\nif guest_fault || guest_memory_warning; then diagnose; exit 1; fi")
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "shutdown.bhyve").touch()
            Path(tmp, "shutdown.exit").write_text("1\n")
            log = Path(tmp, "shutdown.log")
            driver = "WARNING: CPU: 0 PID: 25 at drivers/test.c:123\n"
            tail = "AGENT_READY\nPower down\n"
            log.write_text(driver + tail)
            subprocess.run(["sh", "-c", script], cwd=tmp, check=True)
            filler = "unrelated output\n" * 1200
            for location in ("fs/kernfs/dir.c:526", "mm/slub.c:550"):
                warning = f"WARNING: CPU: 1 UID: 0 PID: 1 at {location}"
                log.write_text(driver + filler + "early context\n" + warning +
                               "\ncall trace\n" + filler + tail)
                result = subprocess.run(["sh", "-c", script], cwd=tmp, text=True, capture_output=True)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(driver, result.stdout)
                self.assertIn("First guest kernfs or memory warning during shutdown", result.stdout)
                self.assertIn("early context\n" + warning + "\ncall trace", result.stdout)

    def test_serial_retry_preserves_first_connection_output(self):
        host = guest_console.HOST
        reader = host[host.index(': >"$mode.log"'):host.index("trap diagnose EXIT")]
        script = """set -eu
mode=reboot
jot() { echo 1 2; }
sleep() { :; }
nc() {
    if [ "$n" = 1 ]; then echo "first warning"; return 1; fi
    echo "later fault"
}
""" + reader + '\nwait "$serial_pid"'
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp, "reboot.log")
            log.write_text("stale output")
            subprocess.run(["sh", "-c", script], cwd=tmp, check=True)
            self.assertEqual(log.read_text(), "first warning\nlater fault\n")

    def test_payload_transport_preserves_guest_disks(self):
        parser = nested_guest.options("test")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            variables = root / "template.fd"
            variables.touch()
            for flags in ([], ["--cdrom", "virtio-scsi"], ["--cdrom", "ide"]):
                args = parser.parse_args([str(root / "host.qcow2"), str(root / "guest.raw"),
                                          tmp, "--bhyve-uefi", "bhyve.fd", "--vars", str(variables),
                                          *flags])
                with patch.object(subprocess, "Popen", side_effect=OSError("test launch")) as popen:
                    with self.assertRaisesRegex(OSError, "test launch"):
                        nested_guest._boot(args, root, root / "payload.iso")
                command = popen.call_args.args[0]
                self.assertIn(f"if=virtio,format=qcow2,file={root}/host.qcow2,snapshot=on", command)
                self.assertIn(f"if=virtio,format=raw,file={root}/guest.raw,snapshot=on", command)
                drives = [item for item in command if "media=cdrom" in item]
                self.assertEqual(len(drives), 1)
                self.assertIn(f"file={root}/payload.iso,format=raw,media=cdrom,readonly=on", drives[0])
                self.assertEqual("scsi-cd,bus=scsi.0,drive=iso" in command, "ide" not in flags)

    def test_cycles_stop_on_failure(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(nested_guest, "make_iso") as make_iso, \
                patch.object(nested_guest, "_boot", side_effect=[None, RuntimeError]) as boot:
            args = SimpleNamespace(output=Path(tmp))
            with self.assertRaises(RuntimeError):
                nested_guest.run(args, cycles=3)
            make_iso.assert_called_once()
            self.assertEqual([call.args[1].name for call in boot.call_args_list],
                             ["cycle-01", "cycle-02"])
            self.assertFalse((args.output / "cycle-03").exists())

    def test_loader_nul(self):
        console = Mock()
        console.process.poll.return_value = None
        console.buffer = b"show boot_single\x00"
        console.expect.side_effect = [RuntimeError(), (b"\r\nYES\r\nOK ",)]
        self.assertIn(b"YES", Console.loader_prompt(console, "show boot_single").splitlines())
        console.send.assert_called_once_with("", loader=True)

    def test_loader_lost_cr(self):
        console = Mock()
        console.process.poll.return_value = None
        console.buffer = b"set bsdinstall.multicons_disable=YES"
        console.expect.side_effect = [RuntimeError(), (b"OK ",)]
        Console.loader_prompt(console, console.buffer.decode())
        console.send.assert_called_once_with("", loader=True)

    def test_loader_partial_command(self):
        console = Mock()
        console.process.poll.return_value = None
        console.buffer = b"set boot_sing\x00"
        console.expect.side_effect = RuntimeError()
        with self.assertRaises(RuntimeError):
            Console.loader_prompt(console, "set boot_single=YES")
        console.send.assert_not_called()

    def test_loader_truncated_show_exits_pager_before_retry(self):
        process = SimpleNamespace(stdout=io.BytesIO(
            b"show \0oot_single\r\nYES\r\n"
            b" --more--  <space> page down <enter> line down <q> quit \r\nOK "),
            stdin=io.BytesIO())
        console = Console(process, Mock(), io.BytesIO())
        self.assertEqual(console.loader_prompt("show boot_single"), b"")
        self.assertEqual(process.stdin.getvalue(), b"q")
        self.assertEqual(console.buffer, b"")

    def test_loader_nul_mid_line(self):
        console = Mock()
        console.expect.return_value = (b"set boot_single\x00YES\r\nOK ",)
        Console.loader_prompt(console, "set boot_single=YES")
        console.send.assert_not_called()

    def test_boot_line_lost_return(self):
        for echo in (b"boot", b"boot\x00", b"boo\x00", b"boot\x00other", b""):
            with self.subTest(echo=echo):
                console = Mock(buffer=echo)
                console.process.poll.return_value = None
                console.expect.side_effect = RuntimeError("no newline")
                if echo in (b"boot", b"boot\x00"):
                    Console.start_kernel(console)
                    self.assertEqual(console.send.call_count, 2)
                    console.send.assert_called_with("", loader=True)
                else:
                    with self.assertRaisesRegex(RuntimeError, "no newline"):
                        Console.start_kernel(console)
                    console.send.assert_called_once_with("boot", loader=True)

    def test_boot_line_leaves_prompt_intact(self):
        process = SimpleNamespace(stdout=io.BytesIO(b"boot\r\nOK "), stdin=io.BytesIO())
        console = Console(process, Mock(), io.BytesIO())
        with patch("workstation_iso.time.sleep"):
            console.start_kernel()
        self.assertEqual(process.stdin.getvalue(), b"boot\r")
        self.assertEqual(console.buffer, b"\r\nOK ")

    def test_loader_retries_lost_boot_character(self):
        for install in (False, True):
            with self.subTest(install=install):
                start = b"Autoboot in 10 seconds\r\nOK set bsdinstall.multicons_disable=YES\r\nOK "
                single = b"set boot_single=YES\r\nOK show boot_single\r\nYES\r\nOK "
                if install:
                    target = (b"Console type [vt100]:Welcome to Adamantium! Would you like"
                              b"Live SystemWhen finished, type 'exit' to return to the installer.\r\n")
                else:
                    target = b"Enter full pathname of shell or RETURN for /bin/sh:\r\n"
                switch = b"set console=comconsole" if install else b"set boot_serial=YES"
                output = (start + (b"" if install else single) + switch + b"\r\nOK "
                          b"\x00oot\r\nOK boot\r\n" + target + b"# ")
                process = SimpleNamespace(stdout=io.BytesIO(output), stdin=io.BytesIO())
                selector = Mock()
                selector.select.return_value = True
                console = Console(process, selector, io.BytesIO())
                with patch("workstation_iso.time.sleep"):
                    console.boot(install)
                self.assertEqual(process.stdin.getvalue().count(b"boot\r"), 2)
                self.assertTrue(process.stdin.getvalue().startswith(
                    b"3set bsdinstall.multicons_disable=YES\r" +
                    (b"" if install else b"set boot_single=YES\rshow boot_single\r") +
                    switch + b"\r"))

    def test_received_prompt_at_deadline(self):
        process = SimpleNamespace(stdout=io.BytesIO(b"OK "))
        selector = Mock()
        selector.select.return_value = True
        console = Console(process, selector, io.BytesIO())
        with patch("workstation_iso.time.monotonic", side_effect=[0, 0, 2]):
            self.assertEqual(console.expect(rb"OK ", 1)[0], b"OK ")

    def test_kernel_debugger_terminates_wait(self):
        process = SimpleNamespace(stdout=io.BytesIO(b"er: panic\r\n"))
        console = Console(process, Mock(), io.BytesIO())
        console.buffer = b"KDB: ent"
        with self.assertRaisesRegex(RuntimeError, "kernel debugger"):
            console.expect(rb"__STATUS__", 60)

    def test_outer_kvm_failure_terminates_nested_wait(self):
        process = SimpleNamespace(stdout=io.BytesIO(b"error: 1\nemulation failure\n"))
        console = Console(process, Mock(), io.BytesIO())
        console.buffer = b"KVM internal error. Sub"
        with self.assertRaisesRegex(RuntimeError, "KVM internal error"):
            console.expect(rb"BHYVE_LINUX_MQ_PASS", 180)

    def test_shutdown_drains_full_serial_pipe(self):
        payload = b"x" * (256 * 1024)
        with (selectors.DefaultSelector() as selector,
              subprocess.Popen([sys.executable, "-c",
                                f"import sys; sys.stdout.buffer.write(b'x' * {len(payload)})"],
                               stdout=subprocess.PIPE, bufsize=0) as process):
            log = io.BytesIO()
            console = Console(process, selector, log)
            try:
                self.assertEqual(console.wait_for_exit(5), 0)
                self.assertEqual(log.getvalue(), payload)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()


if __name__ == "__main__":
    unittest.main()
