#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Exercise real ACPI S3 and resumed disk I/O with a disposable Q35 KVM guest."""

import argparse
import json
import os
from pathlib import Path
import re
import selectors
import shutil
import socket
import subprocess
import tempfile
import time


class Guest:
    def __init__(self, process, monitor):
        self.process = process
        self.monitor = monitor
        self.buffer = b""
        self.selector = selectors.DefaultSelector()
        self.selector.register(process.stdout, selectors.EVENT_READ)

    def expect(self, pattern, timeout=90):
        until = time.monotonic() + timeout
        while time.monotonic() < until:
            match = re.search(pattern, self.buffer)
            if match:
                self.buffer = self.buffer[match.end():]
                return match
            if self.selector.select(min(1, max(0, until - time.monotonic()))):
                data = os.read(self.process.stdout.fileno(), 65536)
                if not data:
                    break
                self.buffer += data
        raise RuntimeError(f"expected {pattern!r}: {self.buffer[-4000:]!r}")

    def send(self, command):
        self.process.stdin.write((command + "\n").encode())
        self.process.stdin.flush()

    def boot(self):
        self.expect(rb"Autoboot in [0-9]+ seconds")
        self.process.stdin.write(b"3")
        self.process.stdin.flush()
        self.expect(b"OK ")
        self.send("set console=comconsole")
        self.expect(b"OK ")
        self.send("boot -s")
        self.expect(b"Enter full pathname of shell", 180)
        self.send("")
        self.expect(b"# ")
        self.command("mount -uw /")

    def command(self, command):
        self.send(command + "; echo __S3_TEST_STATUS__$?")
        status = self.expect(rb"__S3_TEST_STATUS__(\d+)\r?\n").group(1)
        if status != b"0":
            raise RuntimeError(f"guest command failed ({status!r}): {command}")
        self.expect(b"# ")

    def qmp(self, command):
        self.monitor.write(json.dumps({"execute": command}).encode() + b"\n")
        while True:
            response = json.loads(self.monitor.readline())
            if "return" in response:
                return response["return"]
            if "error" in response:
                raise RuntimeError(response)

    def sleep_cycle(self, cycle):
        self.send("acpiconf -s 3")
        until = time.monotonic() + 30
        while time.monotonic() < until:
            if self.qmp("query-status")["status"] == "suspended":
                break
            time.sleep(0.2)
        else:
            raise RuntimeError(f"S3 entry failed in cycle {cycle}")
        self.qmp("system_wakeup")
        self.expect(b"# ")
        self.command(f'test "$(sysctl -n hw.acpi.sleep_successes)" = {cycle}')
        self.command('test "$(sysctl -n hw.acpi.sleep_failures)" = 0')
        self.command('test "$(sysctl -n hw.acpi.resume_pending)" = 0')
        self.command('printf "wake test\\n" >/tmp/s3-test && sync && '
                     'test "$(cat /tmp/s3-test)" = "wake test" && rm /tmp/s3-test')
        print(f"S3 wake {cycle} and disk I/O passed", flush=True)
        self.command("sleep 6")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--disk", type=Path, required=True,
                        help="installed FreeBSD amd64 UFS qcow2 image (used with snapshot=on)")
    parser.add_argument("--kernel", type=Path, required=True, help="rebuilt GENERIC kernel")
    parser.add_argument("--qemu", default="qemu-system-x86_64")
    parser.add_argument("--cycles", type=int, default=3)
    parser.add_argument("--smp", type=int, default=2)
    parser.add_argument("--nvme", action="store_true",
                        help="mount a second NVMe filesystem and verify it after resume")
    args = parser.parse_args()
    if args.cycles < 1 or args.smp < 1:
        parser.error("cycles and smp must be positive")

    with tempfile.TemporaryDirectory(prefix="freebsd-s3-") as temp:
        directory = Path(temp)
        payload = directory / "payload"
        payload.mkdir()
        shutil.copyfile(args.kernel, payload / "kernel")
        iso = directory / "payload.iso"
        subprocess.run(["xorriso", "-as", "mkisofs", "-quiet", "-R", "-o",
                        str(iso), str(payload)], check=True, stdout=subprocess.DEVNULL)
        qmp_path = directory / "qmp.sock"
        command = [args.qemu, "-enable-kvm", "-cpu", "host", "-smp", str(args.smp),
                   "-m", "3072", "-machine", "q35", "-drive",
                   f"file={args.disk.resolve()},format=qcow2,if=virtio,snapshot=on",
                   "-drive", f"file={iso},format=raw,media=cdrom,readonly=on",
                   "-nic", "none", "-nographic", "-monitor", "none", "-serial", "stdio",
                   "-qmp", f"unix:{qmp_path},server=on,wait=off"]
        if args.nvme:
            disk = directory / "nvme.raw"
            with disk.open("wb") as file:
                file.truncate(128 * 1024 * 1024)
            command += ["-drive", f"file={disk},format=raw,if=none,id=wakedisk",
                        "-device", "nvme,drive=wakedisk,serial=S3-NVME"]
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, bufsize=0)
        try:
            until = time.monotonic() + 10
            while not qmp_path.exists() and time.monotonic() < until:
                time.sleep(0.05)
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
                conn.settimeout(10)
                conn.connect(str(qmp_path))
                with conn.makefile("rwb", buffering=0) as monitor:
                    assert "QMP" in json.loads(monitor.readline())
                    guest = Guest(process, monitor)
                    guest.qmp("qmp_capabilities")
                    guest.boot()
                    guest.command("mount -t cd9660 /dev/cd0 /mnt")
                    guest.command("mkdir -p /boot/s3test && cp /mnt/kernel /boot/s3test/")
                    guest.command("nextboot -k s3test")
                    guest.send("reboot")
                    guest.boot()
                    if args.nvme:
                        guest.command("if test -c /dev/nda0; then WAKE_DISK=nda0; "
                                      "else WAKE_DISK=nvd0; fi; test -c /dev/$WAKE_DISK")
                        guest.command("newfs -U /dev/$WAKE_DISK && mkdir -p /tmp/s3data && "
                                      "mount /dev/$WAKE_DISK /tmp/s3data")
                    guest.command("sync; sleep 6")
                    for cycle in range(1, args.cycles + 1):
                        guest.sleep_cycle(cycle)
                        if args.nvme:
                            guest.command(f'printf "NVMe wake {cycle}\\n" > /tmp/s3data/state && sync && '
                                          f'test "$(cat /tmp/s3data/state)" = "NVMe wake {cycle}"')
                            print(f"S3 wake {cycle} NVMe filesystem I/O passed", flush=True)
                    guest.send("halt -p")
                    process.wait(timeout=30)
                    guest.selector.close()
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


if __name__ == "__main__":
    main()
