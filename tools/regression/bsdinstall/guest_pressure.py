#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Run two cloud-init guests concurrently in a disposable FreeBSD installation."""

import argparse
from pathlib import Path
import re
import selectors
import shutil
import subprocess

from workstation_iso import Console, check_console, numa_topology


# The guest stays below its floor for several controller intervals. Use a
# bounded allocation and exercise file integrity while the balloon changes.
USER_DATA = r"""#!/bin/bash
trap '' HUP
systemctl mask --runtime --now serial-getty@ttyS0.service || true
set -eu
exec >/dev/ttyS0 2>&1
trap 'sync; systemctl poweroff --no-block' EXIT
grep ^PRETTY_NAME= /etc/os-release
test "$(systemd-detect-virt)" = bhyve
test "$(getconf _NPROCESSORS_ONLN)" = 2
python3 - <<'PY'
import os, tempfile, time

def available():
    with open('/proc/meminfo') as info:
        return int(next(x.split()[1] for x in info if x.startswith('MemAvailable:'))) // 1024

print('GUEST_INITIAL', available(), flush=True)
time.sleep(35)
size = min(850, available() - 360)
if size <= 0:
    raise RuntimeError('insufficient guest memory for test')
hold = bytearray(size * 1024 * 1024)
print('GUEST_LOW', available(), flush=True)
data = bytes(range(256)) * 4096
with tempfile.TemporaryFile(dir='/var/tmp') as file:
    for i in range(25):
        file.seek(0)
        file.write(data)
        file.flush()
        os.fsync(file.fileno())
        file.seek(0)
        if file.read() != data:
            raise RuntimeError('guest data mismatch')
        time.sleep(1)
print('GUEST_RECOVERY', available(), flush=True)
del hold
print('GUEST_RESTORED', available(), flush=True)
PY
echo CLOUD_GUEST_PASS
sleep 5
"""

# Executed only inside a snapshot of workstation_iso.py's test installation.
# Each bhyve gets a private TAP, a read-only seed and a separate serial log.
HOST_TEST = r"""#!/bin/sh
set -eu
test -f /root/workstation-iso-test
export PATH=/sbin:/bin:/usr/sbin:/usr/bin:/usr/local/sbin:/usr/local/bin
kldload -n vmm
if [ -f /mnt/pkg000.pkg ]; then
    pkg add -q /mnt/pkg*.pkg
fi
mkdir -p /etc/bhyve
ifconfig lo0 inet 127.0.0.1 up
sysctl net.link.tap.up_on_open=1
placement=${1:-default}
if [ "$placement" != default ]; then
    test "$(sysctl -n vm.ndomains)" = 2
    mkdir /tmp/planner
    tar -C /tmp/planner -xf /usr/share/bsdinstall/desktop/vm-bhyve-source.tar.gz lib/vm-perf
    . /tmp/planner/lib/vm-perf
    groups=$(perf::topology)
    domains=$(perf::domains)
    requests=$(printf 'debian 2 1610612736\nfedora 2 1610612736\n')
    plan=$(perf::allocate "$groups" "" "$requests" 1 0 "$domains" yes)
    io=$(printf '%s\n' "$plan" | awk '$1 == "@host" {print $2}')
    test "$io" = 0,1
    previous=
fi
if [ "$placement" = local ]; then
    # Leave the machine-wide reserve satisfied. Only domain pressure can
    # cause inflation. Bind each policy to the actual vm-bhyve plan.
    for vm in debian fedora; do
        pins=$(printf '%s\n' "$plan" | awk -v vm="$vm" '$1 == vm {print $2}')
        domain=$(perf::common_domain "$pins" "$domains")
        case "$domain" in 0|1) echo "$domain" >"/tmp/$vm.domain" ;; *) exit 1 ;; esac
    done
    cat > /etc/bhyve/balloon.json <<EOF
{"reserve_mib":64,"step_mib":64,"domains":{"0":4096,"1":4096},"guests":{
    "debian":{"limit_mib":128,"floor_mib":640,"domain":$(cat /tmp/debian.domain)},
    "fedora":{"limit_mib":128,"floor_mib":640,"domain":$(cat /tmp/fedora.domain)}}}
EOF
else
    cat > /etc/bhyve/balloon.json <<EOF
{"reserve_mib":10000,"step_mib":64,"guests":{
    "debian":{"limit_mib":128,"floor_mib":640},
    "fedora":{"limit_mib":128,"floor_mib":640}}}
EOF
fi
python3 -I -u /usr/share/bsdinstall/desktop/vmpressure.py run >/tmp/policy 2>&1 &
controller=$!
for vm in debian fedora; do
    case "$vm" in
    debian) id=1 ;;
    fedora) id=2 ;;
    esac
    cp /mnt/seed.iso /tmp/$vm.iso
    ifconfig tap$id create
    ifconfig tap$id up
    set --
    if [ "$placement" != default ]; then
        pins=$(printf '%s\n' "$plan" | awk -v vm="$vm" '$1 == vm {print $2}')
        domain=$(perf::common_domain "$pins" "$domains")
        test -n "$domain" && test "$domain" != "$previous" || exit 1
        previous=$domain
        options=$(perf::pin_options "$pins" 2 "$groups")
        set -- $options -o memory.numa_local=true -o "io.cpuset=$io"
        rc=0
        bhyve -c 2 -m 1536M "$@" -o config.dump=true -o config.validate=true \
            "$vm" >"/tmp/$vm.placement" || rc=$?
        test "$rc" = 1
        grep -Fxq "domains.0.domain_policy=prefer:$domain" "/tmp/$vm.placement"
        echo "NUMA $vm domain=$domain pins=$pins io=$io"
    fi
    (
        rc=0
        bhyve -c 2 -m 1536M "$@" -AHP -s 0,hostbridge -s 1,lpc \
            -s 2,virtio-blk,/dev/vtbd$id,modern=true,num_queues=2 \
            -s 4,virtio-net,tap$id,modern=true,queues=2,mac=02:00:00:00:02:02 \
            -s 5,virtio-balloon,balloon_size=0,page_reporting=true \
            -s 7,ahci-cd,/tmp/$vm.iso -l com1,tcp=127.0.0.1:300$id \
            -l bootrom,/mnt/BHYVE_UEFI.fd $vm >/tmp/$vm.bhyve 2>&1 || rc=$?
        echo "$rc" >/tmp/$vm.exit
    ) &
    (for n in $(jot 30); do
        nc -d 127.0.0.1 300$id >/tmp/$vm.log && exit 0
        sleep 0.2
    done) &
done
for tick in $(jot 300); do
    sleep 2
    kill -0 "$controller" || { cat /tmp/policy; exit 1; }
    for vm in debian fedora; do
        if [ -s /tmp/$vm.exit ]; then
            continue
        fi
        status=$(bhyvectl --vm="$vm" --get-balloon 2>/dev/null || :)
        printf '%s\n' "$status" | awk -F= -v vm="$vm" -v tick="$tick" '
            /^balloon_/ { fields[$1] = $2 }
            END { if (fields["balloon_sample"] && fields["balloon_age_ms"] + 0 < 5000)
                print tick, vm, fields["balloon_guest_available"], fields["balloon_target_bytes"],
                    fields["balloon_actual_bytes"], fields["balloon_reclaimed_resident_bytes"] }'
    done
    if [ -s /tmp/debian.exit ] && [ -s /tmp/fedora.exit ]; then break; fi
done
kill "$controller"
cat /tmp/policy
for vm in debian fedora; do
    echo "$vm"
    tail -c 300 /tmp/$vm.bhyve
    grep -aE '^(GUEST_|CLOUD_|PRETTY_NAME=)' /tmp/$vm.log
    grep -aq '^CLOUD_GUEST_PASS' /tmp/$vm.log
    if [ "$placement" = local ]; then
        domain=$(cat "/tmp/$vm.domain")
        grep -Fq "Requested $vm balloon 0 -> 64 MiB (domain $domain below reserve)" /tmp/policy
    fi
    grep -Fq "Requested $vm balloon 64 -> 0 MiB (guest pressure)" /tmp/policy
    test "$(cat /tmp/$vm.exit)" = 1
    bhyvectl --vm="$vm" --destroy
done
"""


def check_reports(log):
    # Ignore device teardown, which zeroes actual inflation and clears
    # the sample. Require fresh reports from both guests on a common tick.
    mib = 1024 * 1024
    active = {name: set() for name in ("debian", "fedora")}
    inflated, low, returned = set(), set(), set()
    for line in log.splitlines():
        if not re.fullmatch(r"[0-9]+ (?:debian|fedora)(?: [0-9]+){4}", line):
            continue
        tick, name, *fields = line.split()
        available, target, actual, reclaimed = map(int, fields)
        active[name].add(tick)
        if max(actual, target) > 128 * mib:
            raise RuntimeError(f"{name} exceeded the balloon limit")
        if target == actual == 128 * mib and reclaimed:
            inflated.add(name)
        if name in inflated and available < 640 * mib:
            low.add(name)
        if name in low and target == actual == 0:
            returned.add(name)
    if not active["debian"].intersection(active["fedora"]):
        raise RuntimeError("No overlapping guest reports")
    if returned != set(active):
        raise RuntimeError(f"Missing transitions. Inflated {inflated}, low {low}, returned {returned}")


def make_payload(args):
    seed = args.output / "seed"
    seed.mkdir()
    (seed / "meta-data").write_text("instance-id: pressure-test\nlocal-hostname: pressure\n")
    (seed / "user-data").write_text(USER_DATA)
    (seed / "network-config").write_text("""version: 2
ethernets:
  isolated:
    match:
      macaddress: "02:00:00:00:02:02"
    dhcp4: false
    dhcp6: false
    addresses: [192.0.2.2/24]
""")
    payload = args.output / "payload"
    payload.mkdir()
    (payload / "test.sh").write_text(HOST_TEST)
    shutil.copyfile(args.bhyve_uefi, payload / "BHYVE_UEFI.fd")
    for i, package in enumerate(args.python_pkg):
        shutil.copyfile(package, payload / f"pkg{i:03}.pkg")
    for label, source, target in (("cidata", seed, payload / "seed.iso"),
                                  ("pressure", payload, args.output / "payload.iso")):
        subprocess.run(["xorriso", "-as", "mkisofs", "-quiet", "-J", "-R",
                        "-V", label, "-o", target, source], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("freebsd", type=Path, help="workstation_iso.py disk.qcow2")
    parser.add_argument("debian", type=Path, help="raw Debian generic cloud image")
    parser.add_argument("fedora", type=Path, help="raw Fedora Cloud Base image")
    parser.add_argument("output", type=Path, help="new directory for serial output and test media")
    parser.add_argument("--bhyve-uefi", type=Path, required=True)
    parser.add_argument("--python-pkg", type=Path, action="append", default=[],
                        help="offline FreeBSD Python package, repeat in dependency order")
    parser.add_argument("--cpu", default="host")
    parser.add_argument("--numa", action="store_true",
                        help="use vm-bhyve to plan two guests on separate host memory domains")
    parser.add_argument("--domain-pressure", action="store_true",
                        help="use per-domain reserves with vm-bhyve NUMA placement and host surplus")
    parser.add_argument("--code", type=Path, default=Path("/usr/share/OVMF/x64/OVMF_CODE.4m.fd"))
    parser.add_argument("--vars", type=Path, default=Path("/usr/share/OVMF/x64/OVMF_VARS.4m.fd"))
    args = parser.parse_args()
    if args.domain_pressure:
        args.numa = True
    for path in (args.freebsd, args.debian, args.fedora, args.code, args.output):
        if "," in str(path.absolute()):
            parser.error("QEMU paths cannot contain commas")
    args.output = args.output.absolute()
    args.output.mkdir(mode=0o700)
    make_payload(args)
    variables = args.output / "vars.fd"
    shutil.copyfile(args.vars, variables)
    topology = numa_topology(3072, 3072) if args.numa else ["-smp", "6"]
    command = ["qemu-system-x86_64", "-enable-kvm", "-cpu", args.cpu, *topology, "-m", "6144",
               "-machine", "q35", "-nic", "none", "-nographic", "-monitor", "none", "-serial", "stdio",
               "-drive", f"if=pflash,format=raw,readonly=on,file={args.code.absolute()}",
               "-drive", f"if=pflash,format=raw,file={variables}"]
    for path, fmt in ((args.freebsd, "qcow2"), (args.debian, "raw"), (args.fedora, "raw")):
        command += ["-drive", f"if=virtio,format={fmt},file={path.absolute()},snapshot=on"]
    command += ["-drive", f"file={args.output}/payload.iso,media=cdrom,format=raw,readonly=on"]
    with (selectors.DefaultSelector() as selector, (args.output / "pressure.log").open("wb") as log,
          subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, bufsize=0) as process):
        try:
            console = Console(process, selector, log)
            console.boot(False)
            mode = "local" if args.domain_pressure else "numa" if args.numa else "default"
            console.command(f"mount -uw / && mount -t cd9660 /dev/cd0 /mnt && sh /mnt/test.sh {mode}", 720)
            console.send("sync; halt -p")
            if console.wait_for_exit(60):
                raise RuntimeError("QEMU exited abnormally")
        finally:
            if process.poll() is None:
                process.kill()
    report = args.output / "pressure.log"
    check_console(report)
    check_reports(report.read_text(errors="replace"))
    print("Concurrent guest memory return and disk integrity passed")


if __name__ == "__main__":
    main()
