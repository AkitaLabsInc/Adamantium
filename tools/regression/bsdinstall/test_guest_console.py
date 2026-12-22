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

import guest_console
import nested_guest
from workstation_iso import Console


class GuestConsoleTest(unittest.TestCase):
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
                        str(firmware), "--dual-xhci", "--tablet-serials"]
                if desktop:
                    argv.append("--cachyos-desktop")
                with patch("sys.argv", argv), patch.object(nested_guest, "run") as run, \
                        patch.object(nested_guest, "make_iso"), patch("builtins.print"):
                    guest_console.main()
                run.assert_called_once()
                payload, seed = output / "payload", output / "seed"
                for flag in ("dual-xhci", "tablet-serials"):
                    self.assertTrue((payload / flag).is_file())
                    if not desktop:
                        self.assertTrue((seed / flag).is_file())
                probe = (payload if desktop else seed) / "xhci.sh"
                self.assertEqual(probe.read_bytes(), Path(__file__).with_name("xhci.sh").read_bytes())
                self.assertEqual((payload / "guest_workload.py").is_file(), desktop)
                if not desktop:
                    self.assertIn("/mnt/seed/xhci.sh", (seed / "user-data").read_text())

    def test_first_fault(self):
        # Run the same shell functions used by the disposable FreeBSD host.
        host = guest_console.HOST
        functions = host[host.index("fault="):host.index("for mode in reboot shutdown")]
        script = "set -eu\nmode=reboot\n" + functions + "\nif guest_fault; then diagnose; exit 1; fi"
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "reboot.bhyve").touch()
            log = Path(tmp, "reboot.log")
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
            log.write_text("Loading initial ramdisk ...\nUnpacking initramfs...\nAGENT_READY\n")
            subprocess.run(["sh", "-c", script], cwd=tmp, check=True)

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

    def test_loader_nul_mid_line(self):
        console = Mock()
        console.expect.return_value = (b"set boot_single\x00YES\r\nOK ",)
        Console.loader_prompt(console, "set boot_single=YES")
        console.send.assert_not_called()

    def test_received_prompt_at_deadline(self):
        process = SimpleNamespace(stdout=io.BytesIO(b"OK "))
        selector = Mock()
        selector.select.return_value = True
        console = Console(process, selector, io.BytesIO())
        with patch("workstation_iso.time.monotonic", side_effect=[0, 0, 2]):
            self.assertEqual(console.expect(rb"OK ", 1)[0], b"OK ")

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
