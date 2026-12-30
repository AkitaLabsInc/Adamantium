# SPDX-License-Identifier: BSD-2-Clause
"""Exercise the Workstation firmware matrix without requiring KVM."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import firmware_boot


class FirmwareBootTests(unittest.TestCase):
    def test_auto_drive(self):
        for machine in ("pc", "q35"):
            for firmware in ("BIOS", "UEFI"):
                with self.subTest(machine=machine, firmware=firmware):
                    args = firmware_boot.optical_drive("test.iso", machine, firmware, "auto")
                    if firmware == "UEFI":
                        self.assertIn("virtio-scsi-pci,id=scsi", args)
                        self.assertIn("scsi-cd,bus=scsi.0,drive=iso", args)
                        self.assertIn("if=none,id=iso,", args[1])
                    else:
                        self.assertEqual(len(args), 2)
                        self.assertTrue(args[1].startswith("file="))
                    self.assertIn("file=test.iso,format=raw,media=cdrom,readonly=on", args[1])

    def test_payload_shares_uefi_controller(self):
        args = firmware_boot.optical_drive("boot.iso", "q35", "UEFI", payload="probe.iso")
        self.assertEqual(args.count("virtio-scsi-pci,id=scsi"), 1)
        media = [arg for arg in args if "media=cdrom" in arg]
        self.assertEqual(media, [f"if=none,id={name},file={iso},format=raw,media=cdrom,readonly=on"
                                 for name, iso in (("iso", "boot.iso"), ("payload", "probe.iso"))])
        self.assertLess(args.index("scsi-cd,bus=scsi.0,drive=iso"),
                        args.index("scsi-cd,bus=scsi.0,drive=payload"))

    def test_controls(self):
        args = firmware_boot.optical_drive("test.iso", "pc", "UEFI", "ide")
        self.assertEqual(args, ["-drive", "file=test.iso,format=raw,media=cdrom,readonly=on"])
        args = firmware_boot.optical_drive("test.iso", "q35", "BIOS", "virtio-scsi")
        self.assertIn("scsi-cd,bus=scsi.0,drive=iso", args)

    def test_tablet_at_reset(self):
        for extra, model in (([], "qemu-xhci"), (["--controller", "ehci"], "usb-ehci")):
            with self.subTest(model=model), tempfile.TemporaryDirectory() as tmp:
                iso = Path(tmp) / "test.iso"
                iso.touch()
                argv = ["firmware_boot.py", str(iso), str(Path(tmp) / "output"),
                        "--machine", "pc", "--firmware", "UEFI", "--vars", str(iso), *extra]
                with patch("sys.argv", argv), patch("firmware_boot.subprocess.Popen",
                        side_effect=OSError("stop before boot")) as popen:
                    with self.assertRaisesRegex(OSError, "stop before boot"):
                        firmware_boot.main()
                args = popen.call_args.args[0]
                self.assertIn(model + ",id=usb", args)
                self.assertIn("usb-tablet,bus=usb.0", args)
                self.assertIn("scsi-cd,bus=scsi.0,drive=iso", args)


if __name__ == "__main__":
    unittest.main()
