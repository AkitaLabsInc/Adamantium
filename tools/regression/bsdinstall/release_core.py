#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Probe Core userspace on an officially staged FreeBSD 15.2 test worker."""

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import secrets
import shutil
import subprocess

from desktop_profile import machine
from workstation_iso import ROOT


CPUID_PATCH = ROOT / "tools/adamantium/backports/0001-vmm-legacy-cpuid.patch"
VMM_SOURCE_SHA256 = "1f59e8d4046c499b6e7c2f3e34bde7648d853b4edb5fae61f513cc8616eba60e"
SOURCE_PACKAGES = ("FreeBSD-src-15.2.pkg", "FreeBSD-src-sys-15.2.pkg")

INSTALL = """export nonInteractive=YES
export ZFSBOOT_DISKS=vtbd0
export ZFSBOOT_VDEV_TYPE=stripe
export ZFSBOOT_CONFIRM_LAYOUT=
export ZFSBOOT_POOL_NAME=zroot
export ZFSBOOT_SWAP_SIZE=2g
export COMPONENTS="base devel"
export BSDINSTALL_PKG_REPOS_DIR=/usr/freebsd-packages/repos
#!/bin/sh
set -eu
sysrc hostname=adamantium-release-probe
sysrc dumpdev=NO
sed -i '' '/^ttyu0[[:space:]]/s/onifconsole/on/' /etc/ttys
touch /root/p02-core-stock
"""

GUARD = """set -eu
export PATH=/sbin:/bin:/usr/sbin:/usr/bin:/usr/local/sbin:/usr/local/bin
test -f /root/p02-core-stock
test "$(sysctl -n kern.vm_guest)" = kvm
test "$(sysctl -n kern.osreldate)" = 1502000
"""

LINUX = GUARD + r"""work=$(mktemp -d /var/tmp/p02-linux.XXXXXX)
tap=
vm=p02-stock-linux
cleanup()
{
    bhyvectl --vm="$vm" --destroy >/dev/null 2>&1 || :
    [ -z "$tap" ] || ifconfig "$tap" destroy
    rm -f "$work/boot.raw" "$work/scratch.raw"
    rmdir "$work"
}
trap cleanup EXIT
cp /mnt/linux.raw "$work/boot.raw"
truncate -s 4m "$work/scratch.raw"
tap=$(ifconfig tap create)
ifconfig "$tap" inet 192.0.2.1/24 up
sysctl net.link.tap.up_on_open=1
status=0
timeout -k 15s 180s bhyve -c 2 -m 768M -AHP -s 0,hostbridge -s 1,lpc \
    -s 2,virtio-blk,"$work/boot.raw" \
    -s 3,virtio-blk,"$work/scratch.raw" \
    -s 4,virtio-net,"$tap" -l com1,stdio \
    -l bootrom,/usr/local/share/edk2-bhyve/BHYVE_UEFI.fd "$vm" || status=$?
test "$status" -eq 1
"""

VMM_BUILD = GUARD + r"""pkg add /mnt/FreeBSD-src-15.2.pkg /mnt/FreeBSD-src-sys-15.2.pkg
cd /usr/src
test "$(sha256 -q sys/amd64/vmm/x86.c)" = """ + VMM_SOURCE_SHA256 + r"""
patch -C -p1 < /mnt/legacy-cpuid.patch
patch -p1 < /mnt/legacy-cpuid.patch
cd sys/amd64/conf
config -d /var/tmp/p02-kernel GENERIC
cd ../../modules/vmm
make -j4 KERNBUILDDIR=/var/tmp/p02-kernel
obj=$(make KERNBUILDDIR=/var/tmp/p02-kernel -V .OBJDIR)
test -f "$obj/vmm.ko"
sha256 /boot/kernel/vmm.ko "$obj/vmm.ko"
kldunload vmm
kldload "$obj/vmm.ko"
kldstat -n vmm.ko
"""


def sha256(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def copy_verified(source, destination, records):
    seen = set()
    for entry in records:
        name = entry["file"]
        relative = PurePosixPath(name)
        if (relative.is_absolute() or str(relative) != name or ".." in relative.parts
                or name in seen or "\\" in name):
            raise ValueError(f"invalid package path {name!r}")
        seen.add(name)
        path = source / relative
        if (not path.is_file() or path.is_symlink()
                or not path.resolve().is_relative_to(source.resolve())
                or sha256(path) != entry["sha256"]):
            raise ValueError(f"package input changed: {name}")
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    return seen


def build_payload(args, password):
    stage = args.output / "payload"
    stage.mkdir()
    (stage / "install.conf").write_text(INSTALL)
    (stage / "password").write_text(subprocess.check_output(
        ["openssl", "passwd", "-6", "-stdin"], input=password + "\n", text=True))
    assets = args.source / "usr.sbin/bsdinstall/desktop"
    destination = stage / "desktop"
    shutil.copytree(assets, destination)
    shutil.copyfile(args.source / "usr.sbin/bsdinstall/scripts/offline-firmware.subr",
                    stage / "offline-firmware.subr")
    examples = stage / "examples"
    examples.mkdir()
    for name in ("vmprofile.sh", "vmaccept.py", "acceptance.json", "vmbench.py", "vmcache.py"):
        shutil.copyfile(args.source / "share/examples/bhyve" / name, examples / name)
    manager = stage / "manager"
    manager.mkdir()
    # Archive only the tracked companion sources consumed by install-core.
    with subprocess.Popen(
            ["git", "-C", str(args.manager), "archive", "HEAD",
             "Makefile", "vm", "vm.8", "lib", "os", "sample-templates", "rc.d", "src", "ui"],
            stdout=subprocess.PIPE) as archive:
        subprocess.run(["bsdtar", "-xf", "-", "-C", str(manager)], stdin=archive.stdout, check=True)
        archive.stdout.close()
        if archive.wait():
            raise RuntimeError("cannot archive companion source")

    bundle_root = args.packages / "desktop-ports"
    bundle = json.loads((bundle_root / "bundle.json").read_text())
    if (bundle["abi"] != "FreeBSD:15:amd64" or bundle.get("profile") != "core"
            or bundle["version"] != 1):
        raise ValueError("expected a Core bundle for the FreeBSD 15 ABI")
    repo = stage / "freebsd-desktop"
    seen = copy_verified(bundle_root, repo, bundle["files"])
    if not {"meta.conf", "data.pkg", "packagesite.pkg"} <= seen:
        raise ValueError("Core bundle is missing signed catalogue files")
    shutil.copyfile(bundle_root / "bundle.json", repo / "bundle.json")
    metadata = json.loads((args.packages / "packages.json").read_text())
    if metadata["abi"] != bundle["abi"]:
        raise ValueError("firmware package ABI differs from Core")
    firmware = stage / "freebsd-firmware"
    copy_verified(args.packages, firmware, metadata["packages"])
    (firmware / "MANIFEST").write_text("".join(
        f"{row['name']} {row['file']} {row['sha256']}\n" for row in metadata["packages"]))
    pkg_static = stage / "local/sbin/pkg-static"
    pkg_static.parent.mkdir(parents=True)
    with pkg_static.open("wb") as file:
        subprocess.run(["bsdtar", "-xOf", str(args.iso), "usr/local/sbin/pkg-static"],
                       stdout=file, check=True)
    pkg_static.chmod(0o555)
    if args.linux_image:
        shutil.copyfile(args.linux_image, stage / "linux.raw")
        (stage / "linux.sh").write_text(LINUX)
    if args.cpuid_backport:
        for name in SOURCE_PACKAGES:
            with (stage / name).open("wb") as file:
                subprocess.run(["bsdtar", "-xOf", str(args.iso),
                                "usr/freebsd-packages/offline/" + name],
                               stdout=file, check=True)
        shutil.copyfile(CPUID_PATCH, stage / "legacy-cpuid.patch")
        (stage / "vmm-backport.sh").write_text(VMM_BUILD)
    subprocess.run(["xorriso", "-as", "mkisofs", "-quiet", "-R", "-V", "RELEASE_CORE",
                    "-o", str(args.output / "payload.iso"), str(stage)], check=True)


def check_worker(args, disk, password):
    mount = "mount -t cd9660 /dev/iso9660/RELEASE_CORE /mnt"
    with machine(args, disk, headless=True) as c:
        c.command("test -f /root/p02-core-stock && mount -uw / && zfs mount -a && "
                  "/etc/rc.d/ldconfig start && " + mount)
        c.command('test "$(sysctl -n kern.vm_guest)" = kvm && '
                  'test "$(sysctl -n kern.osreldate)" = 1502000 && '
                  "freebsd-version -kru && /usr/bin/cc --version && "
                  "/usr/sbin/pkg info -e FreeBSD-bhyve")
        c.command("install -d /usr/share/bsdinstall/desktop /usr/share/examples/bhyve && "
                  "cp -R /mnt/desktop/. /usr/share/bsdinstall/desktop && "
                  "cp /mnt/examples/* /usr/share/examples/bhyve/ && "
                  "install -m 444 /mnt/offline-firmware.subr /usr/libexec/bsdinstall/offline-firmware.subr")
        c.command("BSDINSTALL_DESKTOP_REPOSITORY=/mnt/freebsd-desktop "
                  "BSDINSTALL_VM_BHYVE_SOURCE=/mnt/manager "
                  "sh /usr/share/bsdinstall/desktop/setup.sh / core", 600)
        c.command("test /usr/local/sbin/adamaniumctl -ef /usr/local/sbin/adamantiumctl && "
                  "test ! -e /usr/local/bin/vm-bhyve-plasma && "
                  "pw usermod root -H 0 </mnt/password && umount /mnt")
        c.send("sync; reboot")
        c.expect(rb"login: ", 300)
        c.send("root")
        c.expect(rb"[Pp]assword:")
        c.send(password)
        c.expect(rb"# ")
        c.command("test -f /root/p02-core-stock && " + mount + " && "
                  "visudo -c && kldstat -q -n vmm.ko && vm init && adamantiumctl --json vm list")
        c.command("adamantiumctl --json inventory && adamantiumctl plan --cores 2 --memory-mib 768")
        c.command("adamantiumctl --json update status && pkg query '%n' >/tmp/packages && "
                  "! grep -E '^(qt6-|plasma|sddm|xorg)' /tmp/packages")
        c.command("pkg --version && /usr/bin/ld.lld --version")
        print("Stock FreeBSD 15.2 Core userspace checks passed", flush=True)
        if args.cpuid_backport:
            c.command("sh /mnt/vmm-backport.sh >/var/tmp/p02-vmm-build.log 2>&1 & builder=$!; "
                      'while kill -0 "$builder" 2>/dev/null; do sleep 15; '
                      "tail -4 /var/tmp/p02-vmm-build.log; done; "
                      'status=0; wait "$builder" || status=$?; '
                      'tail -60 /var/tmp/p02-vmm-build.log; test "$status" -eq 0', 900)
        if args.linux_image:
            c.command("sh /mnt/linux.sh", 300)
        if args.cpuid_backport:
            c.command("kldunload vmm && kldload /boot/kernel/vmm.ko && kldstat -n vmm.ko && "
                      "sha256 /boot/kernel/vmm.ko")
        c.command("umount /mnt")
    if args.linux_image and b"BHYVE_LINUX_SMOKE_PASS" not in (args.output / "installed.log").read_bytes():
        raise RuntimeError("missing bhyve Linux smoke marker")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    parser.add_argument("packages", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--iso-sha256", required=True, help="digest from the verified release signature")
    parser.add_argument("--source", type=Path, default=ROOT,
                        help="source checkout containing the Core userspace overlay")
    parser.add_argument("--manager", type=Path, default=ROOT.parent / "vm-bhyve")
    parser.add_argument("--linux-image", type=Path)
    parser.add_argument("--cpuid-backport", action="store_true",
                        help="build and temporarily load the pinned 15.2 CPUID backport before Linux boot")
    parser.add_argument("--cpu", default="host")
    parser.add_argument("--code", type=Path, default=Path("/usr/share/OVMF/x64/OVMF_CODE.4m.fd"))
    parser.add_argument("--vars", type=Path, default=Path("/usr/share/OVMF/x64/OVMF_VARS.4m.fd"))
    args = parser.parse_args()
    args.iso = args.iso.resolve()
    args.output = args.output.absolute()
    if any("," in str(p) for p in (args.iso, args.output, args.code, args.vars)):
        parser.error("QEMU paths must not contain commas")
    if not re.fullmatch(r"[0-9a-f]{64}", args.iso_sha256) or sha256(args.iso) != args.iso_sha256:
        parser.error("official ISO checksum mismatch")
    if args.cpuid_backport and not args.linux_image:
        parser.error("--cpuid-backport requires --linux-image")
    args.output.mkdir(mode=0o700)
    password = secrets.token_hex(10)
    build_payload(args, password)
    disk = args.output / "disk.qcow2"
    subprocess.run(["qemu-img", "create", "-f", "qcow2", disk, "48G"], check=True)
    with machine(args, disk, True, headless=True) as c:
        c.command("mount -t tmpfs -o size=256m tmpfs /tmp && "
                  "mount -t cd9660 /dev/iso9660/RELEASE_CORE /mnt && "
                  "cp /mnt/install.conf /tmp/install.conf && umount /mnt")
        # Report progress even when the stock installer blocks on pkg or a
        # firmware prompt. Preserve the final installer exit code.
        c.command("BSDINSTALL_LOG=/tmp/install.log bsdinstall script /tmp/install.conf "
                  "</dev/null >/tmp/profile.log 2>&1 & installer=$!; "
                  'while kill -0 "$installer" 2>/dev/null; do sleep 15; '
                  "tail -4 /tmp/profile.log; done; "
                  'status=0; wait "$installer" || status=$?; '
                  'tail -60 /tmp/profile.log; test "$status" -eq 0', 1200)
        c.command("tail -20 /tmp/profile.log")
    check_worker(args, disk, password)
    if args.cpuid_backport:
        print("FreeBSD 15.2 CPUID backport and stock module restoration passed", flush=True)
    print("FreeBSD 15.2 pkgbase and Adamantium Core probe passed", flush=True)


if __name__ == "__main__":
    main()
