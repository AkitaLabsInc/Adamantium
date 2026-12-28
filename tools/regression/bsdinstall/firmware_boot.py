#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Boot an amd64 Workstation ISO on legacy and modern emulated chipsets."""

import argparse
from pathlib import Path
import selectors
import shutil
import subprocess

from workstation_iso import Console, check_console


def optical_drive(iso, machine, firmware, drive):
    # The i440FX firmware can stall even with USB entirely absent. Keep
    # xHCI and its tablet present from reset and move the CD off PIIX IDE.
    if drive == "auto":
        drive = "virtio-scsi" if (machine, firmware) == ("pc", "UEFI") else "ide"
    media = f"file={iso},format=raw,media=cdrom,readonly=on"
    if drive == "virtio-scsi":
        return ["-drive", f"if=none,id=iso,{media}",
                "-device", "virtio-scsi-pci,id=scsi",
                "-device", "scsi-cd,bus=scsi.0,drive=iso"]
    return ["-drive", media]


def boot(args, machine, firmware):
    controller = args.controller
    model = {"ehci": "usb-ehci", "xhci": "qemu-xhci"}[controller]
    stage = args.output / f"{machine}-{firmware.lower()}-{controller}"
    stage.mkdir()
    cmd = ["qemu-system-x86_64", "-enable-kvm", "-cpu", args.cpu, "-machine", machine,
           "-smp", "2", "-m", "3072", "-nic", "none", "-monitor", "none",
           "-serial", "stdio", "-vga", "std", "-boot", "order=d",
           *optical_drive(args.iso, machine, firmware, args.cdrom),
           "-device", f"{model},id=usb", "-device", "usb-tablet,bus=usb.0"]
    if firmware == "UEFI":
        cmd.extend(["-display", "none"])
        variables = stage / "vars.fd"
        shutil.copyfile(args.vars, variables)
        cmd.extend(["-drive", f"if=pflash,format=raw,readonly=on,file={args.code}",
                    "-drive", f"if=pflash,format=raw,file={variables}"])
    else:
        cmd.append("-nographic")
    log = stage / "serial.log"
    with (selectors.DefaultSelector() as selector, log.open("wb") as stream,
          subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, bufsize=0) as process):
        try:
            console = Console(process, selector, stream)
            console.boot(True)
            console.command(f"sysctl -n machdep.bootmethod | grep -x {firmware} && "
                            "test -s /usr/freebsd-dist/MANIFEST && "
                            "test -s /usr/freebsd-desktop/bundle.json")
            console.command("pciconf -lv && usbconfig list")
            console.command(f"pciconf -l | grep '^{controller}' && "
                            "usbconfig list | grep -Ei 'QEMU (USB )?Tablet'")
            console.send("sync; halt -p")
            if console.wait_for_exit(75):
                raise RuntimeError(f"Shutdown failed in {stage.name}")
        finally:
            if process.poll() is None:
                process.kill()
    check_console(log)
    print(f"{stage.name} reached the installer and detected the USB tablet", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--cpu", default="host")
    parser.add_argument("--machine", choices=("pc", "q35"))
    parser.add_argument("--firmware", choices=("BIOS", "UEFI"))
    parser.add_argument("--controller", choices=("ehci", "xhci"), default="xhci")
    parser.add_argument("--cdrom", choices=("auto", "ide", "virtio-scsi"), default="auto",
                        help="default to VirtIO SCSI on i440FX UEFI and the chipset drive elsewhere")
    parser.add_argument("--code", type=Path, default=Path("/usr/share/OVMF/x64/OVMF_CODE.4m.fd"))
    parser.add_argument("--vars", type=Path, default=Path("/usr/share/OVMF/x64/OVMF_VARS.4m.fd"))
    args = parser.parse_args()
    if not args.iso.is_file() or any("," in str(p) for p in (args.iso, args.output, args.code)):
        parser.error("use a regular ISO and comma-free QEMU paths")
    args.output.mkdir(mode=0o700)
    for machine in ([args.machine] if args.machine else ("pc", "q35")):
        for firmware in ([args.firmware] if args.firmware else ("BIOS", "UEFI")):
            boot(args, machine, firmware)


if __name__ == "__main__":
    main()
