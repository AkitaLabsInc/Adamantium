#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Exercise real ACPI S3 and resumed disk I/O with a disposable Q35 KVM guest."""

import argparse
from contextlib import nullcontext
import json
import os
from pathlib import Path
import re
import selectors
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bsdinstall"))
from workstation_iso import Console


class Guest(Console):
    def __init__(self, process, monitor, log):
        self.process = process
        self.monitor = monitor
        self.log = log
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
                if self.log:
                    self.log.write(data)
                    self.log.flush()
                self.buffer = self.buffer[-65536:] + data
        raise RuntimeError(f"expected {pattern!r}: {self.buffer[-4000:]!r}")

    def send(self, command, loader=False):
        # The firmware console can drop input that exceeds its UART FIFO.
        data = (command + ("\r" if loader else "\n")).encode()
        size = 1 if loader else 12
        for start in range(0, len(data), size):
            self.process.stdin.write(data[start:start + size])
            time.sleep(0.065 if loader else 0.035)

    def boot(self, require_ack=False):
        settings = ("set hw.acpi.suspend_require_ack=1",) if require_ack else ()
        super().boot(False, loader_settings=settings)
        self.command("mount -uw /")

    def command(self, command):
        self.send(command + "; echo __S3_TEST_STATUS__$?")
        status = self.expect(rb"__S3_TEST_STATUS__(\d+)\r?\n").group(1)
        if status != b"0":
            raise RuntimeError(f"guest command failed ({status!r}): {command}")
        self.expect(b"# ")

    def qmp(self, command, **arguments):
        request = {"execute": command, "arguments": arguments}
        self.monitor.write(json.dumps(request).encode() + b"\n")
        while True:
            response = json.loads(self.monitor.readline())
            if "return" in response:
                return response["return"]
            if "error" in response:
                raise RuntimeError(response)

    def request_sleep(self, require_ack):
        if require_ack:
            # Keep the control shell inside the real rc hook until the
            # kernel returns from sleep. The devd fixture does not ack.
            self.command("acpiconf -s 3 && "
                         'test "$(sysctl -n hw.acpi.pending_sleep_type)" = fw_suspend')
            self.send("/etc/rc.suspend acpi 3; echo __S3_HOOK_RETURN__$?")
        else:
            self.send("acpiconf -s 3")

    def veto(self, initial_failures=0, require_ack=False):
        self.command("kldload /mnt/s3veto.ko && sysctl debug.s3veto_arm=1")
        self.request_sleep(require_ack)
        self.expect(b"s3veto0: refusing test suspend", 30)
        self.expect(b"# ")
        self.command('test "$(sysctl -n debug.s3veto_arm)" = 0 && '
                     'test "$(sysctl -n debug.s3veto_resumes)" = 1 && '
                     f'test "$(sysctl -n hw.acpi.sleep_failures)" = {initial_failures + 1} && '
                     'test "$(sysctl -n hw.acpi.sleep_successes)" = 0 && '
                     'test "$(sysctl -n hw.acpi.resume_pending)" = 0')
        print("Device veto rolled back the suspended sibling", flush=True)
        self.command("sleep 6")

    def reconnect(self):
        self.qmp("set_link", name="wake-net", up=False)
        self.command("i=0; until ifconfig vtnet0 | grep -q 'status: no carrier'; do "
                     "i=$((i+1)); test $i -lt 10 || break; sleep 1; done; test $i -lt 10")
        self.qmp("set_link", name="wake-net", up=True)
        self.command("ping -n -o -c 5 10.0.2.2")

    def require_ack(self):
        self.command('test "$(sysctl -n hw.acpi.suspend_require_ack)" = 1 && '
                     'if acpiconf -s 3; then false; else true; fi && '
                     'test "$(sysctl -n hw.acpi.pending_sleep_type)" = awake')
        self.command("mount -t cd9660 /dev/cd0 /mnt && "
                     "install -m 0555 /mnt/rc.suspend /mnt/rc.resume /etc/ && umount /mnt")
        config = ('options { pid-file "/var/run/devd-ack-test.pid"; }; '
                  'notify 10 { match "system" "ACPI"; match "subsystem" "Suspend"; '
                  'action "/usr/bin/touch /tmp/suspend-notified"; }; '
                  'notify 10 { match "system" "ACPI"; match "subsystem" "Resume"; '
                  'action "/usr/bin/touch /tmp/cancel-notified"; };')
        self.command(f"printf '%s\\n' {shlex.quote(config)} >/tmp/devd-ack.conf && "
                     "devd -f /tmp/devd-ack.conf && sleep 1")
        self.command("acpiconf -s 3 && "
                     "for n in $(jot 45); do test -f /tmp/cancel-notified && break; sleep 1; done; "
                     "test -f /tmp/suspend-notified && test -f /tmp/cancel-notified && "
                     'test "$(sysctl -n hw.acpi.pending_sleep_type)" = awake && '
                     'test "$(sysctl -n hw.acpi.sleep_successes)" = 0 && '
                     'test "$(sysctl -n hw.acpi.sleep_failures)" = 2')
        if self.qmp("query-status")["status"] != "running":
            raise RuntimeError("Unacknowledged sleep changed the VM power state")
        self.command('sleep 60 & stale=$!; printf "%s\\n" "$stale" >/var/run/rc.suspend.pid; '
                     '/etc/rc.resume acpi 3 && kill -0 "$stale" && kill "$stale"')
        print("Missing suspend acknowledgement cancelled both requests; stale PID survived", flush=True)
        return 2

    def sleep_cycle(self, cycle, veto, failures, require_ack=False):
        self.request_sleep(require_ack)
        until = time.monotonic() + 30
        while time.monotonic() < until:
            if self.qmp("query-status")["status"] == "suspended":
                break
            # Retain serial output while polling QMP, especially if the
            # requested sleep was rejected before reaching the firmware.
            if self.selector.select(0):
                data = os.read(self.process.stdout.fileno(), 65536)
                if not data:
                    raise RuntimeError("Guest exited while entering S3")
                if self.log:
                    self.log.write(data)
                    self.log.flush()
                self.buffer = self.buffer[-65536:] + data
                if re.search(rb"__S3_HOOK_RETURN__\d+\r?\n", self.buffer):
                    raise RuntimeError("Suspend hook returned before entering S3")
            time.sleep(0.2)
        else:
            raise RuntimeError(f"S3 entry failed in cycle {cycle}")
        self.qmp("system_wakeup")
        if require_ack:
            match = self.expect(rb"__S3_HOOK_RETURN__(\d+)\r?\n")
            if match.group(1) != b"0":
                raise RuntimeError("Suspend hook returned an error after wake")
        self.expect(b"# ")
        resumed = time.monotonic()
        self.command(f'for step in $(jot 15); do test "$(sysctl -n hw.acpi.sleep_successes)" = {cycle} '
                     f'&& break; sleep 1; done; test "$(sysctl -n hw.acpi.sleep_successes)" = {cycle}')
        self.command(f'test "$(sysctl -n hw.acpi.sleep_failures)" = {failures}')
        if veto:
            self.command(f'test "$(sysctl -n debug.s3veto_resumes)" = {cycle + 1}')
        self.command('test "$(sysctl -n hw.acpi.resume_pending)" = 0')
        if require_ack:
            self.command("/etc/rc.resume acpi 3 && test ! -s /var/run/rc.suspend.pid")
        self.command('printf "wake test\\n" >/tmp/s3-test && sync && '
                     'test "$(cat /tmp/s3-test)" = "wake test" && rm /tmp/s3-test')
        print(f"S3 wake {cycle} and disk I/O passed", flush=True)
        return resumed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--disk", type=Path, required=True,
                        help="installed FreeBSD amd64 UFS qcow2 image (used with snapshot=on)")
    parser.add_argument("--kernel", type=Path, required=True, help="rebuilt GENERIC kernel")
    parser.add_argument("--firmware", type=Path, help="OVMF code for a UEFI installation")
    parser.add_argument("--variables", type=Path, help="matching OVMF variable store template")
    parser.add_argument("--log", type=Path, help="save guest serial output")
    parser.add_argument("--qemu", default="qemu-system-x86_64")
    parser.add_argument("--cpu", default="host")
    parser.add_argument("--veto", type=Path, help="test module built from s3/veto")
    parser.add_argument("--require-ack", action="store_true",
                        help="test the desktop suspend acknowledgement policy and rc hooks")
    parser.add_argument("--network", action="store_true", help="cycle an isolated VirtIO link after wake")
    parser.add_argument("--linux-image", type=Path, help="boot a nested linux-smoke guest after wake")
    parser.add_argument("--bhyve-uefi", type=Path, help="matching bhyve UEFI firmware")
    parser.add_argument("--workspace-python-pkg", type=Path, action="append", default=[],
                        help="exercise workstation sleep transaction hooks with offline Python packages")
    parser.add_argument("--cycles", type=int, default=3)
    parser.add_argument("--smp", type=int, default=2)
    parser.add_argument("--nvme", action="store_true",
                        help="mount a second NVMe filesystem and verify it after resume")
    args = parser.parse_args()
    if args.cycles < 1 or args.smp < 1:
        parser.error("cycles and smp must be positive")
    if bool(args.firmware) != bool(args.variables):
        parser.error("supply --firmware and --variables together")
    if bool(args.linux_image) != bool(args.bhyve_uefi):
        parser.error("supply --linux-image and --bhyve-uefi together")

    log_file = args.log.open("xb") if args.log else nullcontext()
    with log_file as log, tempfile.TemporaryDirectory(prefix="freebsd-s3-") as temp:
        directory = Path(temp)
        payload = directory / "payload"
        payload.mkdir()
        shutil.copyfile(args.kernel, payload / "kernel")
        if args.require_ack:
            rc = Path(__file__).resolve().parents[4] / "libexec/rc"
            for script in ("rc.suspend", "rc.resume"):
                shutil.copyfile(rc / script, payload / script)
        for i, package in enumerate(args.workspace_python_pkg):
            shutil.copyfile(package, payload / f"pkg{i:03}.pkg")
        if args.veto:
            shutil.copyfile(args.veto, payload / "s3veto.ko")
        if args.linux_image:
            shutil.copyfile(args.linux_image, payload / "linux.raw")
            shutil.copyfile(args.bhyve_uefi, payload / "BHYVE_UEFI.fd")
        iso = directory / "payload.iso"
        subprocess.run(["xorriso", "-as", "mkisofs", "-quiet", "-R", "-o",
                        str(iso), str(payload)], check=True, stdout=subprocess.DEVNULL)
        qmp_path = directory / "qmp.sock"
        command = [args.qemu, "-enable-kvm", "-cpu", args.cpu, "-smp", str(args.smp),
                   "-m", "3072", "-machine", "q35", "-drive",
                   f"file={args.disk.resolve()},format=qcow2,if=none,id=rootdisk,snapshot=on",
                   "-device", "virtio-blk-pci,drive=rootdisk,bootindex=1",
                   "-drive", f"file={iso},format=raw,media=cdrom,readonly=on",
                   "-nographic", "-monitor", "none", "-serial", "stdio",
                   "-qmp", f"unix:{qmp_path},server=on,wait=off"]
        if args.network:
            command += ["-netdev", "user,id=wake-net,restrict=on",
                        "-device", "virtio-net-pci,netdev=wake-net"]
        else:
            command += ["-nic", "none"]
        if args.firmware:
            variables = directory / "vars.fd"
            shutil.copyfile(args.variables, variables)
            command += ["-drive", f"if=pflash,format=raw,readonly=on,file={args.firmware.resolve()}",
                        "-drive", f"if=pflash,format=raw,file={variables}"]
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
                    guest = Guest(process, monitor, log)
                    guest.qmp("qmp_capabilities")
                    guest.boot()
                    guest.command("mount -t cd9660 /dev/cd0 /mnt")
                    guest.command("mkdir -p /boot/s3test && cp /mnt/kernel /boot/s3test/")
                    guest.command("nextboot -k s3test")
                    guest.send("reboot")
                    guest.boot(require_ack=args.require_ack)
                    guest.command('test "$(sysctl -n kern.bootfile)" = /boot/s3test/kernel')
                    failures = guest.require_ack() if args.require_ack else 0
                    if args.veto or args.linux_image or args.workspace_python_pkg:
                        guest.command("mount -t cd9660 /dev/cd0 /mnt")
                    if args.linux_image or args.workspace_python_pkg:
                        # nextboot points the module search path at s3test,
                        # which contains just the replacement kernel.
                        guest.command("sysctl 'kern.module_path=/boot/s3test;/boot/kernel' && "
                                      "kldload -n vmm")
                    if args.workspace_python_pkg:
                        guest.command("test -f /root/workstation-iso-test && pkg add -q /mnt/pkg*.pkg")
                        guest.command("cd /usr/share/bsdinstall/desktop && "
                                      "hooks() { /usr/local/bin/python3 -B vmsleep.py \"$1\"; }")
                        guest.command("bhyvectl --vm=sleep-blocker --create && "
                                      "if hooks preflight >/tmp/busy 2>&1; then false; else "
                                      "grep -q sleep-blocker /tmp/busy; fi && "
                                      "bhyvectl --vm=sleep-blocker --destroy")
                        print("Live VMM context blocked workspace preflight", flush=True)
                    if args.network:
                        guest.command("ifconfig vtnet0 inet 10.0.2.15/24 up && ping -n -o -c 5 10.0.2.2")
                    if args.nvme:
                        guest.command("if test -c /dev/nda0; then WAKE_DISK=nda0; "
                                      "else WAKE_DISK=nvd0; fi; test -c /dev/$WAKE_DISK")
                        guest.command("newfs -U /dev/$WAKE_DISK && mkdir -p /tmp/s3data && "
                                      "mount /dev/$WAKE_DISK /tmp/s3data")
                    guest.command("sync; sleep 6")
                    if args.veto:
                        guest.veto(failures, args.require_ack)
                        failures += 1
                        if args.network:
                            guest.reconnect()
                    for cycle in range(1, args.cycles + 1):
                        if args.workspace_python_pkg:
                            guest.command("hooks preflight && test -f /var/run/bhyve-profile/sleep.guard "
                                          "&& hooks status | grep -q suspending && sync")
                        resumed = guest.sleep_cycle(cycle, bool(args.veto), failures,
                                                    args.require_ack)
                        if args.workspace_python_pkg:
                            guest.command("hooks resume && hooks resume && hooks status | grep -q idle && "
                                          "test ! -e /var/run/bhyve-profile/sleep.guard && "
                                          "test ! -e /var/db/freebsd-desktop/sleep.json")
                            print(f"S3 wake {cycle} workspace guard and journal cleanup passed", flush=True)
                        if args.nvme:
                            guest.command(f'printf "NVMe wake {cycle}\\n" > /tmp/s3data/state && sync && '
                                          f'test "$(cat /tmp/s3data/state)" = "NVMe wake {cycle}"')
                            print(f"S3 wake {cycle} NVMe filesystem I/O passed", flush=True)
                        if args.network:
                            guest.reconnect()
                            print(f"S3 wake {cycle} network reconnect passed", flush=True)
                        # Respect ACPI_MINIMUM_AWAKETIME, including time spent
                        # checking the devices that just resumed.
                        if cycle < args.cycles:
                            time.sleep(max(0, resumed + 6 - time.monotonic()))
                    if args.linux_image:
                        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bsdinstall"))
                        from workstation_iso import check_linux
                        check_linux(guest, "tap", False, False)
                    guest.send("halt -p")
                    if process.wait(timeout=30):
                        raise RuntimeError("QEMU failed to power off cleanly")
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
