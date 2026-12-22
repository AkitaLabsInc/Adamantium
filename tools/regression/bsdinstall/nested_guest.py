# SPDX-License-Identifier: BSD-2-Clause
"""Common isolated two-level bhyve test runner."""

import argparse
from pathlib import Path
import selectors
import shutil
import subprocess

from workstation_iso import Console


def make_iso(source, target, label):
    subprocess.run(["xorriso", "-as", "mkisofs", "-quiet", "-J", "-R", "-V", label,
                    "-o", target, source], check=True)


def options(description):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("freebsd", type=Path, help="workstation_iso.py installed qcow2 image")
    parser.add_argument("linux", type=Path, help="trusted Linux guest raw disk")
    parser.add_argument("output", type=Path, help="new output directory")
    parser.add_argument("--bhyve-uefi", type=Path, required=True)
    parser.add_argument("--cpu", default="host")
    parser.add_argument("--code", type=Path, default=Path("/usr/share/OVMF/x64/OVMF_CODE.4m.fd"))
    parser.add_argument("--vars", type=Path, default=Path("/usr/share/OVMF/x64/OVMF_VARS.4m.fd"))
    return parser


def prepare(parser, args, script):
    out = args.output.absolute()
    if any("," in str(p.absolute()) for p in (out, args.freebsd, args.linux, args.code)):
        parser.error("QEMU drive paths cannot contain commas")
    out.mkdir(mode=0o700)
    payload = out / "payload"
    payload.mkdir()
    (payload / "test.sh").write_text(script)
    shutil.copyfile(args.bhyve_uefi, payload / "BHYVE_UEFI.fd")
    seed = out / "seed"
    seed.mkdir()
    (seed / "network-config").write_text("""version: 2
ethernets:
  isolated:
    match:
      macaddress: "02:00:00:00:02:02"
    dhcp4: false
    dhcp6: false
    addresses: [192.0.2.2/24]
""")
    return seed, payload


def run(args, *, cycles=1):
    if not 1 <= cycles <= 25:
        raise ValueError("cycles must be between 1 and 25")
    out = args.output.absolute()
    payload = out / "payload"
    iso = out / "payload.iso"
    make_iso(payload, iso, "bhyvetest")
    for cycle in range(1, cycles + 1):
        target = out
        if cycles > 1:
            target = out / f"cycle-{cycle:02}"
            target.mkdir(mode=0o700)
            print(f"Cycle {cycle}/{cycles} logging to {target}/serial.log", flush=True)
        _boot(args, target, iso)


def _boot(args, out, iso):
    # Start each pair of guest boots with fresh firmware and disk overlays.
    shutil.copyfile(args.vars, out / "vars.fd")
    command = ["qemu-system-x86_64", "-enable-kvm", "-cpu", args.cpu, "-smp", "4", "-m", "4096",
               "-machine", "q35", "-nic", "none", "-nographic", "-monitor", "none", "-serial", "stdio",
               "-drive", f"if=pflash,format=raw,readonly=on,file={args.code.absolute()}",
               "-drive", f"if=pflash,format=raw,file={out}/vars.fd"]
    for path, fmt in ((args.freebsd, "qcow2"), (args.linux, "raw")):
        command += ["-drive", f"if=virtio,format={fmt},file={path.absolute()},snapshot=on"]
    command += ["-drive", f"file={iso},format=raw,media=cdrom,readonly=on"]
    with (selectors.DefaultSelector() as selector, (out / "serial.log").open("wb") as log,
          subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, bufsize=0) as process):
        try:
            console = Console(process, selector, log)
            console.boot(False)
            console.command("mount -uw / && mount -t cd9660 /dev/cd0 /mnt && sh /mnt/test.sh", 900)
            console.send("sync; halt -p")
            if process.wait(timeout=60):
                raise RuntimeError("QEMU exited abnormally")
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
