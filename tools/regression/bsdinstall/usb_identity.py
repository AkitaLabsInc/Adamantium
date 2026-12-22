#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Exercise serial selection across a QEMU xHCI unplug and address reuse."""
import json
from pathlib import Path
import shutil
import socket
import tempfile
import time

import nested_guest

HOST = r"""#!/bin/sh
set -eu
test -f /root/workstation-iso-test
kldload -n vmm
install -m 0555 /mnt/vmusb /usr/sbin/vmusb
usbconfig list
bus=$(usbconfig list | sed -n '/[Tt]ablet/s/^ugen\([0-9]*\)\..*/\1/p' | head -1)
test -n "$bus"
echo "$bus" >/tmp/usb-bus
set -- "$bus" 0x0627 0x0001
addr=$(vmusb resolve "$@" gamepad)
echo "$addr" >/tmp/usb-addr
vmusb plan "$bus" "$addr" 0x0627 0x0001 gamepad >/tmp/usb-plan
if vmusb resolve "$@" missing; then exit 1; fi
if vmusb resolve "$@" ""; then exit 1; fi
if vmusb resolve "$@" duplicate; then exit 1; fi
echo "USB unique, missing, empty and duplicate serial tests passed at $bus.$addr"
"""

CHECK = r"""#!/bin/sh
set -eu
bus=$(cat /tmp/usb-bus)
old=$(cat /tmp/usb-addr)
for n in $(jot 25); do
    if addr=$(vmusb resolve "$bus" 0x0627 0x0001 gamepad 2>/dev/null); then break; fi
    sleep 0.2
done
usbconfig list
test -n "$addr" && test "$addr" != "$old"
test "$(vmusb resolve "$bus" 0x0627 0x0001 other)" = "$old"
if vmusb plan "$bus" "$old" 0x0627 0x0001 gamepad; then exit 1; fi
vmusb plan "$bus" "$addr" 0x0627 0x0001 gamepad
printf 'vm=usbprobe\nconfig=/tmp/boot\n' >/tmp/profile
cat >/tmp/boot <<EOF
bootrom=/mnt/BHYVE_UEFI.fd
memory.size=256M
pci.0.8.0.device=xhci
pci.0.8.0.slot.1.device=hostusb
pci.0.8.0.slot.1.bus=$bus
pci.0.8.0.slot.1.address=auto
pci.0.8.0.slot.1.vendor=0x0627
pci.0.8.0.slot.1.product=0x0001
pci.0.8.0.slot.1.serial=gamepad
EOF
sh /mnt/vmprofile.sh check /tmp/profile >/tmp/dump 2>&1 || { cat /tmp/dump; exit 1; }
grep -Fx "pci.0.8.0.slot.1.address=$addr" /tmp/dump
echo "USB serial followed $bus.$old to $bus.$addr without claiming its replacement"
"""


def replace(path, console):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(10)
        sock.connect(str(path))
        with sock.makefile("rb") as messages:
            def command(name, **arguments):
                sock.sendall(json.dumps({"execute": name, "arguments": arguments}).encode() + b"\n")
                while True:
                    reply = json.loads(messages.readline())
                    if "error" in reply:
                        raise RuntimeError(reply["error"])
                    if "return" in reply:
                        break
            command("qmp_capabilities")
            command("device_del", id="pad")
            console.command("for n in $(jot 25); do "
                            "usbconfig list | grep -q \"^ugen$(cat /tmp/usb-bus)[.]$(cat /tmp/usb-addr):\" "
                            "|| break; sleep 0.2; done; "
                            "vmusb resolve $(cat /tmp/usb-bus) 0x0627 0x0001 gamepad; test $? = 69")
            for identity in ("other", "gamepad"):
                command("device_add", driver="usb-tablet", id=identity, serial=identity, bus="hostusb.0")
                time.sleep(1)
    console.command("sh /mnt/check.sh")


def main():
    parser = nested_guest.options(__doc__, linux=False)
    parser.add_argument("--vmusb", required=True, type=Path)
    args = parser.parse_args()
    _, payload = nested_guest.prepare(parser, args, HOST)
    shutil.copyfile(args.vmusb, payload / "vmusb")
    shutil.copyfile(Path(__file__).resolve().parents[3] / "share/examples/bhyve/vmprofile.sh",
                    payload / "vmprofile.sh")
    (payload / "check.sh").write_text(CHECK)
    with tempfile.TemporaryDirectory(prefix="usb-") as tmp:
        path = Path(tmp) / "monitor"
        args.test_devices = ["-qmp", f"unix:{path},server=on,wait=off",
                             "-device", "qemu-xhci,id=hostusb,p2=8,p3=8"]
        for name, serial in (("pad", "gamepad"), ("left", "duplicate"), ("right", "duplicate")):
            args.test_devices.extend(["-device", f"usb-tablet,bus=hostusb.0,id={name},serial={serial}"])
        args.after_setup = lambda console: replace(path, console)
        nested_guest.run(args)


if __name__ == "__main__":
    main()
