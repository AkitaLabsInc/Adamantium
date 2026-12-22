#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Check NVIDIA module startup and unload on a disposable FreeBSD live VM."""

import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess

from desktop_profile import machine


def check_graph(lines):
    """Check actual WITNESS edges, not just a quiet console."""
    for child in (11, 9):
        edge = f'"os.rwlock_sx.init.8","os.rwlock_sx.init.{child}"'
        if edge not in lines:
            raise RuntimeError(f"Missing NVIDIA WITNESS edge {edge}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    parser.add_argument("module", type=Path, help="locally built nvidia.ko for the ISO kernel")
    parser.add_argument("output", type=Path)
    parser.add_argument("--cycles", type=int, default=10)
    parser.add_argument("--drm-dir", type=Path,
                        help="also exercise matching NVIDIA modeset, DRM and DMA-BUF modules")
    parser.add_argument("--cpu", default="host")
    parser.add_argument("--code", type=Path, default=Path("/usr/share/OVMF/x64/OVMF_CODE.4m.fd"))
    parser.add_argument("--vars", type=Path, default=Path("/usr/share/OVMF/x64/OVMF_VARS.4m.fd"))
    args = parser.parse_args()
    args.output = args.output.absolute()
    if args.cycles < 1 or not args.module.is_file() or not args.iso.is_file():
        parser.error("A positive cycle count, regular ISO and module are required")
    if any("," in str(p) for p in (args.iso, args.output, args.vars, args.code)):
        parser.error("QEMU paths must not contain commas")
    out = args.output
    out.mkdir(mode=0o700)
    stage = out / "stage"
    stage.mkdir()
    module = stage / "nvidia.ko"
    shutil.copyfile(args.module, module)
    load = "kldload /mnt/nvidia.ko"
    unload = "kldunload nvidia"
    if args.drm_dir:
        for name in ("dmabuf.ko", "drm.ko", "nvidia-modeset.ko", "nvidia-drm.ko"):
            shutil.copyfile(args.drm_dir / name, stage / name)
        load += (" && kldload /mnt/nvidia-modeset.ko && kldload /mnt/nvidia-drm.ko"
                 " && kldstat -n nvidia-drm.ko")
        unload = "kldunload nvidia-drm && kldunload nvidia-modeset && " + unload
    with module.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    print(f"Testing nvidia.ko SHA-256 {digest}", flush=True)
    subprocess.run(["xorriso", "-as", "mkisofs", "-quiet", "-R", "-V", "NV_TEST",
                    "-o", out / "payload.iso", stage], check=True)
    disk = out / "disk.qcow2"
    subprocess.run(["qemu-img", "create", "-f", "qcow2", disk, "1G"], check=True)
    with machine(args, disk, True) as c:
        # No host PCI devices are attached. Never run this against a live desktop.
        c.command('mount -t cd9660 /dev/iso9660/NV_TEST /mnt && '
                  'sysctl -n debug.witness.watch | grep -x 1 && '
                  f'test "$(sha256 -q /mnt/nvidia.ko)" = {digest} && '
                  'kldload -n linux && ! kldstat -n nvidia.ko >/dev/null 2>&1')
        if args.drm_dir:
            c.command("kldload /mnt/dmabuf.ko && kldload /mnt/drm.ko")
        c.command(f'{load} && kldstat -n nvidia.ko && sysctl hw.nvidia.version')
        c.command('sysctl debug.witness.fullgraph | grep os.rwlock_sx')
        c.command(f'for i in $(jot {args.cycles}); do '
                  f'{unload} && ! kldstat -n nvidia.ko >/dev/null 2>&1 && '
                  f'{load} && kldstat -n nvidia.ko && '
                  'sysctl -n debug.witness.watch | grep -x 1 || exit 1; '
                  'echo "Reloaded NVIDIA $i"; done', 90 + 10 * args.cycles)
        c.command('sysctl debug.witness.fullgraph | grep os.rwlock_sx')
        c.command(f'{unload} && ! kldstat -n nvidia.ko >/dev/null 2>&1')
    check_graph((out / "installer.log").read_text(errors="replace").splitlines())
    print(f"Passed startup, {args.cycles} reloads, final unload and WITNESS order checks")


if __name__ == "__main__":
    main()
