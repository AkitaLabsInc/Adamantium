#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Power off a real FreeBSD kernel and restore its live state with OVMF/KVM."""

import argparse
import os
from pathlib import Path
import re
import selectors
import shutil
import subprocess
import tempfile
import time
import uuid


class Guest:
    def __init__(self, command, log):
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                        bufsize=0)
        self.log = log
        self.buffer = b""
        self.selector = selectors.DefaultSelector()
        self.selector.register(self.process.stdout, selectors.EVENT_READ)

    def read(self, timeout):
        if self.selector.select(timeout):
            data = os.read(self.process.stdout.fileno(), 65536)
            self.log.write(data)
            self.log.flush()
            self.buffer += data
            return bool(data)
        return True

    def expect(self, pattern, timeout=180):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            match = re.search(pattern, self.buffer)
            if match:
                self.buffer = self.buffer[match.end():]
                return match
            if not self.read(min(1, max(0, deadline - time.monotonic()))):
                break
        raise RuntimeError(f"expected {pattern!r}: {self.buffer[-3500:]!r}")

    def send(self, value):
        self.process.stdin.write(value.encode())
        self.process.stdin.flush()

    def boot(self):
        self.expect(rb"Autoboot in [0-9]+ seconds")
        self.send("3")
        self.expect(b"OK ")
        self.send("set console=comconsole\n")
        self.expect(b"OK ")
        self.send("boot -s\n")
        self.expect(b"Enter full pathname of shell")
        self.send("\n")
        self.expect(b"# ")

    def command(self, command):
        self.send(command + "; echo __S4_TEST_STATUS__$?\n")
        status = self.expect(rb"__S4_TEST_STATUS__(\d+)\r?\n").group(1)
        if status != b"0":
            raise RuntimeError(f"guest command failed ({status!r}): {command}")
        self.expect(b"# ")

    def poweroff(self, timeout=240):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self.read(min(1, max(0, deadline - time.monotonic()))):
                break
        try:
            self.process.wait(timeout=3)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"guest failed to power off: {self.buffer[-3500:]!r}") from exc
        if self.process.returncode != 0:
            raise RuntimeError(f"unexpected QEMU exit {self.process.returncode}")

    def close(self):
        self.selector.close()
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--disk", type=Path, required=True,
                        help="FreeBSD amd64 UFS qcow2 base image")
    parser.add_argument("--kernel", type=Path, required=True)
    parser.add_argument("--loader", type=Path, required=True)
    parser.add_argument("--zzz", type=Path, required=True, help="rebuilt power transition utility")
    parser.add_argument("--firmware", type=Path, required=True)
    parser.add_argument("--variables", type=Path, required=True)
    parser.add_argument("--cycles", type=int, default=3)
    parser.add_argument("--memory", type=int, default=2048, help="guest memory in MiB")
    parser.add_argument("--storage", choices=("virtio", "nvme"), default="virtio")
    parser.add_argument("--sector-size", type=int, choices=(512, 4096), default=512)
    parser.add_argument("--nvd", action="store_true", help="test legacy nvd instead of CAM nda")
    parser.add_argument("--reject-topology-change", action="store_true",
                        help="add a PCI device on cold boot and verify resume refusal")
    parser.add_argument("--log", type=Path, required=True, help="serial output")
    parser.add_argument("--qemu", default="qemu-system-x86_64")
    args = parser.parse_args()
    if args.cycles < 1 or args.memory < 1024:
        parser.error("cycles must be positive and memory must be at least 1024 MiB")
    if args.nvd and args.storage != "nvme":
        parser.error("--nvd requires NVMe storage")
    if args.storage == "nvme":
        device = ("nvme,drive=hibdisk,serial=HIBERNATE-S4,"
                  f"logical_block_size={args.sector_size},physical_block_size={args.sector_size}")
    else:
        device = ("virtio-blk-pci,disable-legacy=on,drive=hibdisk,"
                  f"logical_block_size={args.sector_size},physical_block_size={args.sector_size}")

    with tempfile.TemporaryDirectory(prefix="freebsd-s4-") as temp, args.log.open("wb") as log:
        directory = Path(temp)
        root = directory / "root.qcow2"
        subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", "-F", "qcow2",
                        "-b", str(args.disk.resolve()), str(root)], check=True)
        variables = directory / "vars.fd"
        shutil.copyfile(args.variables, variables)
        payload = directory / "payload"
        payload.mkdir()
        shutil.copyfile(args.kernel, payload / "kernel")
        shutil.copyfile(args.loader, payload / "loader.efi")
        shutil.copyfile(args.zzz, payload / "zzz")
        iso = directory / "payload.iso"
        subprocess.run(["xorriso", "-as", "mkisofs", "-quiet", "-R", "-o", str(iso),
                        str(payload)], check=True, stdout=subprocess.DEVNULL)
        disk = directory / "hibernate.raw"
        with disk.open("wb") as file:
            file.truncate((args.memory + 1024) * 1024 * 1024)
        command = [args.qemu, "-enable-kvm", "-cpu", "host,invtsc=on", "-smp", "2",
                   "-m", str(args.memory), "-machine", "q35",
                   "-drive", f"if=pflash,format=raw,readonly=on,file={args.firmware.resolve()}",
                   "-drive", f"if=pflash,format=raw,file={variables}",
                   "-drive", f"file={root},format=qcow2,if=none,id=rootdisk",
                   "-device", "virtio-blk-pci,drive=rootdisk,bootindex=1",
                   "-drive", f"file={disk},format=raw,if=none,id=hibdisk,cache=writeback",
                   "-device", device,
                   "-drive", f"file={iso},format=raw,media=cdrom,readonly=on",
                   "-nic", "none", "-nographic", "-monitor", "none", "-serial", "stdio"]
        guest = Guest(command, log)
        try:
            guest.boot()
            guest.command("mount -uw / && mount -t cd9660 /dev/cd0 /mnt")
            guest.command("mkdir -p /boot/s4test /tmp/s4esp && cp /mnt/kernel /boot/s4test/")
            guest.command("cp /mnt/zzz /tmp/s4-zzz && chmod 755 /tmp/s4-zzz")
            guest.command("esp=$(gpart show -p vtbd0 | awk '$4 == \"efi\" {print $3; exit}'); "
                          "test -n \"$esp\" && mount -t msdosfs /dev/$esp /tmp/s4esp")
            guest.command("cp /mnt/loader.efi /boot/loader.efi && "
                          "cp /mnt/loader.efi /tmp/s4esp/EFI/BOOT/BOOTX64.EFI && "
                          "umount /tmp/s4esp && umount /mnt")
            guest.command("printf '\\nkernel=\"s4test\"\\nhw.hibernate.enable=\"1\"\\n' "
                          ">> /boot/loader.conf")
            if args.nvd:
                guest.command("printf '\\nhw.nvme.use_nvd=\"1\"\\n' >> /boot/loader.conf")
            guest.send("sync; reboot\n")
            guest.boot()
            guest.command("mount -uw / && test \"$(sysctl -n kern.power.hibernate)\" = sw_hibernate")
            if args.storage == "nvme":
                hibernate_disk = "nvd0" if args.nvd else "nda0"
            else:
                hibernate_disk = "vtbd1"
            guest.command(f"HIB_DISK={hibernate_disk}; test -c /dev/$HIB_DISK")
            guest.command("gpart create -s gpt $HIB_DISK && "
                          f"gpart add -t freebsd-hibernate -a 1m -s {args.memory + 512}m $HIB_DISK")
            guest.command("sysctl hw.hibernate.storage=${HIB_DISK}p1 && "
                          "test \"$(sysctl -n hw.hibernate.polled_writer)\" = 1")
            expected_transport = "nvme-pci" if args.storage == "nvme" else "virtio-pci"
            guest.command(f'test "$(sysctl -n hw.hibernate.storage_transport)" = {expected_transport}')
            guest.command("sysctl hw.hibernate.polled_test=1 && "
                          "sysctl hw.hibernate.polled_test=2")
            guest.command("gpart add -t freebsd-ufs -a 1m $HIB_DISK && "
                          "newfs -U /dev/${HIB_DISK}p2 && mkdir -p /tmp/s4data && "
                          "mount /dev/${HIB_DISK}p2 /tmp/s4data")
            marker = uuid.uuid4().hex
            guest.command(f"S4_MARKER={marker}; S4_PID=$$; sleep 6")
            for cycle in range(1, args.cycles + 1):
                guest.send("/tmp/s4-zzz -H\n")
                guest.poweroff()
                guest.close()
                if args.reject_topology_change:
                    guest = Guest(command + ["-device", "virtio-rng-pci"], log)
                    guest.expect(b"Attempting one-shot hibernation resume")
                    guest.expect(rb"Hibernation resume failed before handoff \(\d+\), PCI endpoint identity")
                    guest.expect(b"Hibernation resume request failed")
                    guest.boot()
                    guest.command('test -z "$S4_MARKER"')
                    guest.command(f'test "$(dd if=/dev/{hibernate_disk}p1 '
                                  f'bs={args.sector_size} count=1 2>/dev/null | head -c 8)" '
                                  '= FBSDHIB1')
                    print("Changed PCI topology rejected before image consumption and cold boot succeeded",
                          flush=True)
                    guest.send("halt -p\n")
                    guest.poweroff(60)
                    return
                guest = Guest(command, log)
                guest.expect(b"Attempting one-shot hibernation resume")
                result = guest.expect(rb"Restoring verified hibernation image|"
                                      rb"Hibernation resume failed before handoff[^\r\n]*")
                if result.group(0).startswith(b"Hibernation resume failed"):
                    raise RuntimeError(result.group(0).decode(errors="replace"))
                # Issue the command only after the restored kernel's console
                # and device tree are available. The process and shell variables
                # exist exclusively in RAM of the powered-off guest.
                guest.expect(rb"(Hibernation resume complete|# )", 240)
                guest.command(f'test "$S4_MARKER" = {marker} && test "$$" = "$S4_PID"')
                guest.command(f'test "$(sysctl -n hw.acpi.sleep_successes)" = {cycle} && '
                              'test "$(sysctl -n hw.acpi.sleep_failures)" = 0 && '
                              'test "$(sysctl -n hw.acpi.resume_pending)" = 0')
                guest.command(f'printf "S4 cycle {cycle}\\n" > /tmp/s4-state && sync && '
                              f'test "$(cat /tmp/s4-state)" = "S4 cycle {cycle}"')
                guest.command(f'printf "S4 cycle {cycle}\\n" > /tmp/s4data/state && sync && '
                              f'test "$(cat /tmp/s4data/state)" = "S4 cycle {cycle}"')
                print(f"S4 poweroff, live process restoration and disk I/O cycle {cycle} passed", flush=True)
                guest.command("sleep 6")
            guest.send("sync; halt -p\n")
            guest.poweroff(60)
        finally:
            guest.close()


if __name__ == "__main__":
    main()
