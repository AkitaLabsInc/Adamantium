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
    parser.add_argument("--log", type=Path, required=True, help="serial output")
    parser.add_argument("--qemu", default="qemu-system-x86_64")
    args = parser.parse_args()
    if args.cycles < 1 or args.memory < 1024:
        parser.error("cycles must be positive and memory must be at least 1024 MiB")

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
                   "-device", "virtio-blk-pci,disable-legacy=on,drive=hibdisk",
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
            guest.send("sync; reboot\n")
            guest.boot()
            guest.command("mount -uw / && test \"$(sysctl -n kern.power.hibernate)\" = sw_hibernate")
            guest.command(f"gpart create -s gpt vtbd1 && "
                          f"gpart add -t freebsd-hibernate -a 1m -s {args.memory + 512}m vtbd1")
            guest.command("sysctl hw.hibernate.storage=vtbd1p1 && "
                          "test \"$(sysctl -n hw.hibernate.polled_writer)\" = 1")
            marker = uuid.uuid4().hex
            guest.command(f"S4_MARKER={marker}; S4_PID=$$; sleep 6")
            for cycle in range(1, args.cycles + 1):
                guest.send("/tmp/s4-zzz -H\n")
                guest.poweroff()
                guest.close()
                guest = Guest(command, log)
                guest.expect(b"Attempting one-shot hibernation resume")
                guest.expect(b"Restoring verified hibernation image")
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
                print(f"S4 poweroff, live process restoration and disk I/O cycle {cycle} passed", flush=True)
                guest.command("sleep 6")
            guest.send("sync; halt -p\n")
            guest.poweroff(60)
        finally:
            guest.close()


if __name__ == "__main__":
    main()
