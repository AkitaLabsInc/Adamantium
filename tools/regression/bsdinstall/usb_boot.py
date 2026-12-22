#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Boot a workstation USB image on disposable QEMU storage."""

import argparse
import os
from pathlib import Path
import selectors
import shutil
import subprocess

from workstation_iso import Console, check_console


CONTROLLERS = {"xhci": "qemu-xhci", "ehci": "usb-ehci"}


def probe_image(work):
    """A standalone EFI executable on FAT, with no partition table or OS."""
    obj = work / "probe.obj"
    binary = work / "BOOTX64.EFI"
    image = work / "probe.img"
    source = Path(__file__).with_name("efi_usb_probe.c")
    subprocess.run(["clang", "--target=x86_64-pc-windows-msvc", "-ffreestanding",
                    "-fno-stack-protector", "-Os", "-c", source, "-o", obj], check=True)
    subprocess.run(["lld-link", "/subsystem:efi_application", "/entry:efi_main",
                    "/nodefaultlib", f"/out:{binary}", obj], check=True)
    with image.open("xb") as f:
        f.truncate(64 * 1024 * 1024)
    subprocess.run(["mkfs.fat", "-F", "32", image], check=True)
    subprocess.run(["mmd", "-i", image, "::EFI", "::EFI/BOOT"], check=True)
    subprocess.run(["mcopy", "-i", image, binary, "::EFI/BOOT/BOOTX64.EFI"], check=True)
    return image


def affinity(controller, requested):
    """Constrain only the disposable QEMU process and its threads."""
    if requested == "unrestricted" or (requested == "auto" and controller == "ehci"):
        return []
    allowed = os.sched_getaffinity(0)
    cpu = min(allowed) if requested == "auto" else int(requested)
    if cpu not in allowed:
        raise ValueError(f"CPU {cpu} is outside the allowed CPU set")
    if not shutil.which("taskset"):
        raise ValueError("Install taskset or select --boot-cpu unrestricted")
    return ["taskset", "-c", str(cpu)]


def boot(args, name, priority):
    work = args.output / name
    work.mkdir()
    disk = work / "media.qcow2"
    firmware = work / "vars.fd"
    log = work / "serial.log"
    shutil.copyfile(args.vars, firmware)
    subprocess.run(["qemu-img", "create", "-f", "qcow2", "-F", "raw",
                    "-b", args.image, disk], check=True)
    device = "usb-storage,drive=media,removable=on"
    if priority:
        device += ",bootindex=1"
    cmd = ["qemu-system-x86_64", "-enable-kvm", "-cpu", "host", "-machine", "q35",
           "-nic", "none", "-smp", "2", "-m", "4096", "-display", "none",
           "-monitor", "none", "-vga", "std", "-serial", "stdio",
           "-drive", f"if=pflash,format=raw,readonly=on,file={args.code}",
           "-drive", f"if=pflash,format=raw,file={firmware}",
           "-device", CONTROLLERS[args.controller],
           "-drive", f"if=none,id=media,format=qcow2,file={disk}",
           "-device", device]
    if args.efi_probe:
        # Only the EFI program can produce this marker. Keep the firmware
        # serial log separate, even when OVMF never reaches the application.
        cmd[cmd.index("stdio")] = f"file:{log}"
        cmd.extend(["-chardev", "stdio,id=probe", "-device",
                    "isa-debugcon,iobase=0x402,chardev=probe"])
        with (selectors.DefaultSelector() as selector,
              (work / "marker.log").open("wb") as marker,
              subprocess.Popen(args.prefix + cmd, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, bufsize=0) as process):
            try:
                Console(process, selector, marker).expect(rb"EFI probe started\r?\n", 30)
            except RuntimeError as error:
                raise RuntimeError(f"Missing EFI marker, see {work}") from error
            finally:
                if process.poll() is None:
                    process.terminate()
        print(f"{args.controller} {name} passed standalone EFI probe. Log saved to {log}",
              flush=True)
        return
    with (selectors.DefaultSelector() as selector, log.open("wb") as stream,
          subprocess.Popen(args.prefix + cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, bufsize=0) as process):
        try:
            console = Console(process, selector, stream)
            try:
                console.boot(True)
            except RuntimeError as error:
                if b"BdsDxe: failed to load" in console.buffer and b"Autoboot" not in log.read_bytes():
                    raise RuntimeError(f"UEFI failed to load the {args.controller} USB "
                                       f"device before the FreeBSD loader, see {log}") from error
                raise
            # gpart can return success even when the secondary GPT is stale.
            console.command("gpart show da0 > /tmp/layout && cat /tmp/layout && "
                            "grep -Eq 'da0[[:space:]]+GPT' /tmp/layout && "
                            "! grep -q CORRUPT /tmp/layout && "
                            "grep -q freebsd-boot /tmp/layout && grep -q ' efi ' /tmp/layout")
            console.command("diskinfo -v da0 && "
                            f'test "$(diskinfo da0 | cut -f3)" = {args.image.stat().st_size} && '
                            "test -s /usr/freebsd-dist/MANIFEST && "
                            "test -s /usr/freebsd-desktop/bundle.json && "
                            "test -x /usr/libexec/bsdinstall/zfsboot && "
                            "kenv -q desktop.wifi.mode | grep -x modern")
            console.send("sync; halt -p")
            if console.wait_for_exit(75):
                raise RuntimeError(f"USB boot failed during shutdown, see {log}")
        finally:
            if process.poll() is None:
                process.kill()
    check_console(log)
    print(f"{args.controller} {name} passed USB boot and GPT checks. Log saved to {log}",
          flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path, nargs="?", help="regular image file prepared for USB")
    parser.add_argument("output", type=Path, help="new directory for test disks and logs")
    parser.add_argument("--efi-probe", action="store_true",
                        help="build a small EFI-only control instead of using an installer image")
    parser.add_argument("--controller", choices=CONTROLLERS, default="xhci",
                        help="emulated host controller (default xhci)")
    parser.add_argument("--boot-cpu", default="auto", metavar="auto|unrestricted|N",
                        help="bind the boot test VM to one allowed CPU (auto for xHCI)")
    parser.add_argument("--rounds", type=int, default=1,
                        help="repeat both modes with new disks and firmware, stop on first failure")
    parser.add_argument("--code", type=Path, default=Path("/usr/share/OVMF/x64/OVMF_CODE.4m.fd"))
    parser.add_argument("--vars", type=Path, default=Path("/usr/share/OVMF/x64/OVMF_VARS.4m.fd"))
    args = parser.parse_args()
    args.output = args.output.absolute()
    if args.efi_probe:
        if args.image is not None:
            parser.error("Omit the installer image for --efi-probe")
    else:
        if not args.image or not args.image.is_file():
            parser.error("Use a regular USB image file")
        args.image = args.image.resolve()
    if args.rounds < 1:
        parser.error("A positive round count is required")
    try:
        args.prefix = affinity(args.controller, args.boot_cpu)
    except ValueError as error:
        parser.error(str(error))
    if any("," in str(p) for p in (args.image, args.output, args.code, args.vars)):
        parser.error("QEMU paths must not contain commas")
    args.output.mkdir(mode=0o700)
    if args.efi_probe:
        args.image = probe_image(args.output)
    policy = " ".join(args.prefix) if args.prefix else "unrestricted"
    print(f"QEMU boot test CPU policy: {policy}", flush=True)
    (args.output / "affinity.txt").write_text(policy + "\n")
    for i in range(1, args.rounds + 1):
        prefix = f"round-{i:02d}-" if args.rounds > 1 else ""
        boot(args, prefix + "discovery", False)
        boot(args, prefix + "priority", True)


if __name__ == "__main__":
    main()
