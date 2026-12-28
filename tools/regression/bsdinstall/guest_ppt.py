#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Check PCI ownership and fast USB controller reuse on two disposable VT-d hosts."""

from argparse import Namespace
from pathlib import Path
import shutil

import nested_guest
from workstation_iso import check_console


HOST = r"""#!/bin/sh
set -eu
test -f /root/workstation-iso-test
if test -f /mnt/hoststate.py; then
    test "$(sysctl -n kern.vm_guest)" = kvm
    zfs mount -a
    /etc/rc.d/ldconfig start
    install -m 0555 /mnt/hoststate.py /usr/local/libexec/freebsd-desktop/hoststate
    install -m 0555 /mnt/desktopctl.sh /usr/local/sbin/desktopctl
fi

inventory()
{
    test -f /mnt/hoststate.py || return 0
    su - desktoptest -c '/usr/local/sbin/desktopctl hardware-json' |
        /usr/local/bin/python3 -IB /mnt/check_state.py "$1" "$unit"
}

kldload -n vmm
active=$(mktemp -d)
cd "$active"
# Use the installed claim, return and boot checks. Only the outer QEMU
# controller is involved. Its BDF, PCI ID and host driver must all match.
sed '/^\[ "$(id -u)" /,$d' /usr/share/examples/bhyve/vmprofile.sh >functions
. ./functions
active=$PWD
dev=pci0:0:10:0
driver_is "$dev" xhci
test "$(device_id "$dev")" = 000d1b36
printf '%s xhci 000d1b36\n' "$dev" >devices

start()
{
    set -- /usr/sbin/bhyve -AHP -S -c 1 -m 256M -s 0,hostbridge -s 1,lpc \
        -s 3,passthru,0/10/0 -l bootrom,/mnt/BHYVE_UEFI.fd pci-lab
    if test -e /mnt/deny; then
        rc=0
        timeout 15 "$@" </dev/null >guest.log 2>&1 || rc=$?
        cat guest.log
        test "$rc" -gt 0 && test "$rc" -lt 124 || exit 1
        dmesg | grep -F 'requires unsupported caching mode'
        if test -e /dev/vmm/pci-lab; then bhyvectl --vm=pci-lab --destroy; fi
        echo PCI_UNSUPPORTED_MODE_REJECTED
        return
    fi
    "$@" </dev/null >guest.log 2>&1 &
    pid=$!
    for tick in $(jot 60); do
        if ! kill -0 "$pid" 2>/dev/null; then cat guest.log; exit 1; fi
        if test "$(sysctl -n "dev.ppt.${unit#ppt}.vm")" = pci-lab; then break; fi
        sleep .2
    done
    test "$(sysctl -n "dev.ppt.${unit#ppt}.vm")" = pci-lab
    test "$(sysctl -n "dev.ppt.${unit#ppt}.available")" = 0
    inventory assigned
    if (verify_device_claims); then exit 1; fi
    if return_devices; then exit 1; fi
    test -f "claim-$dev"
    sleep 2
    kill -0 "$pid"
    bhyvectl --vm=pci-lab --destroy
    wait "$pid" || :
    cat guest.log
}

for i in $(jot "$(cat /mnt/count)"); do
    claim_devices
    verify_device_claims
    unit=$(device_unit "$dev")
    inventory idle
    start
    test ! -e /dev/vmm/pci-lab
    verify_device_claims
    return_devices
    driver_is "$dev" xhci
    test ! -e "claim-$dev"
    # Deliberately do not wait for the asynchronous root-hub attachment.
    echo "PCI_RETURN_PASS $i"
done
for tick in $(jot 40); do
    if usbconfig | grep -Eq 'QEMU (USB )?Tablet'; then break; fi
    sleep .25
done
usbconfig | grep -E 'QEMU (USB )?Tablet'
inventory returned
echo PCI_HOST_RECOVERED
"""


CHECK_STATE = """import json
import sys

state, unit = sys.argv[1:]
report = json.load(sys.stdin)
owners = report['ppt']
if state == 'returned':
    if owners or report['ppt_count'] != 0:
        sys.exit('Stale PCI ownership after return')
elif owners.get(unit) != {'state': state, 'owner': 'pci-lab' if state == 'assigned' else ''}:
    sys.exit(f'Expected {state} for {unit}, got {owners}')
print(f'PCI_INVENTORY {state}')
"""


def main():
    parser = nested_guest.options(__doc__, linux=False)
    parser.add_argument("--cycles", type=int, default=10, help="rapid controller handoffs (1 to 100)")
    parser.add_argument("--check-inventory", action="store_true",
                        help="verify the desktop user's device status in a ZFS Workstation snapshot")
    args = parser.parse_args()
    if not 1 <= args.cycles <= 100:
        parser.error("use 1 to 100 cycles")
    args.output.mkdir(mode=0o700)
    for mode, count in (("on", 1), ("off", args.cycles)):
        host = Namespace(**vars(args))
        host.test_vtd = mode
        host.output = args.output / ("caching-" + mode)
        _, payload = nested_guest.prepare(parser, host, HOST)
        if args.check_inventory:
            desktop = Path(__file__).resolve().parents[3] / "usr.sbin/bsdinstall/desktop"
            for name in ("hoststate.py", "desktopctl.sh"):
                shutil.copyfile(desktop / name, payload / name)
            (payload / "check_state.py").write_text(CHECK_STATE)
        (payload / "count").write_text(f"{count}\n")
        if mode == "on":
            (payload / "deny").touch()
        nested_guest.run(host)
        log = host.output / "serial.log"
        check_console(log)
        data = log.read_bytes()
        if args.check_inventory:
            states = [line for line in data.splitlines() if line.startswith(b"PCI_INVENTORY ")]
            expected = [b"PCI_INVENTORY idle"]
            if mode == "off":
                expected.append(b"PCI_INVENTORY assigned")
            if states != expected * count + [b"PCI_INVENTORY returned"]:
                raise RuntimeError(f"Incorrect desktop PCI inventory sequence in {log}")
        if (data.count(b"PCI_RETURN_PASS ") != count or b"PCI_HOST_RECOVERED" not in data or
                (mode == "on" and b"PCI_UNSUPPORTED_MODE_REJECTED" not in data)):
            raise RuntimeError(f"Missing PCI recovery markers in {log}")
        print(f"VT-d caching {mode}, {count} controller return(s) passed", flush=True)


if __name__ == "__main__":
    main()
