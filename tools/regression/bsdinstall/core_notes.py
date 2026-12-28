#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Test ELF thread notes and WITNESS lock ordering in a disposable ZFS installation."""

from pathlib import Path
import re
import shutil

import nested_guest


SETUP = r"""#!/bin/sh
set -eu
test -f /root/workstation-iso-test
test "$(sysctl -n kern.vm_guest)" = kvm
if [ -f /mnt/kernel ]; then
    # nested_guest always opens the installed disk with snapshot=on.
    install -m 0555 /mnt/kernel /boot/kernel/kernel.qa
    mv /boot/kernel/kernel.qa /boot/kernel/kernel
fi
"""


PROBE = r"""#!/bin/sh
set -eu
umask 077
test -f /root/workstation-iso-test
test "$(sysctl -n debug.witness.watch)" -ge 1
test "$(df -T / | awk 'NR == 2 {print $2}')" = zfs
if [ -f /mnt/kernel ]; then cmp /mnt/kernel /boot/kernel/kernel; fi
echo "CORE_KERNEL $(sha256 -q /boot/kernel/kernel)"
work=$(mktemp -d /root/core-notes.XXXXXXXX)
cd "$work"
cat >threads.c <<'EOF'
#include <pthread.h>
#include <stdio.h>
#include <unistd.h>
static void *worker(void *unused)
{
    for (;;) pause();
    return NULL;
}
int main(void)
{
    pthread_t thread;
    for (int i = 0; i < 39; i++)
        if (pthread_create(&thread, NULL, worker, NULL) != 0)
            return 1;
    puts("ready");
    fflush(stdout);
    pause();
    return 0;
}
EOF
check_tree()
{
    sysctl -n debug.witness.fullgraph >graph
    grep -q '^"' graph
    if grep -Fx '"proctree","zfs"' graph; then
        echo "CORE_TREE_TO_ZFS $1"
        return 1
    fi
}
check_tree before
ulimit -c unlimited
sysctl kern.coredump=1 kern.compress_user_cores=0 kern.corefile=sample.core
for abi in 64 32; do
    cc -m"$abi" -pthread -o threads threads.c
    # Clear the previous helper's readiness before the asynchronous fork.
    : >state
    ./threads >state &
    pid=$!
    trap 'kill "$pid" 2>/dev/null || :' EXIT
    for i in $(jot 100); do
        grep -q ready state && break
        sleep 0.1
    done
    grep -q ready state
    procstat -t "$pid" >live
    test "$(awk -v pid="$pid" '$1 == pid {n++} END {print n+0}' live)" = 40
    # Only the test helper is signalled. Its real kernel core writer
    # must run the same sbuf drain as a crashing desktop process.
    echo "CORE_EXPECT_ABORT $pid"
    kill -ABRT "$pid"
    rc=0
    wait "$pid" || rc=$?
    trap - EXIT
    test "$rc" = 134
    /usr/local/bin/python3 -IB /mnt/verify.py sample.core "$abi"
    check_tree "$abi"
    rm sample.core
done
rm threads threads.c live state graph
cd /
rmdir "$work"
echo CORE_NOTES_PASS
"""


VERIFY = r"""import struct
import sys

with open(sys.argv[1], 'rb') as core:
    ident = core.read(16)
    bits = int(sys.argv[2])
    assert ident[:4] == b'\x7fELF' and ident[4] == bits // 32 and ident[5] == 1
    header = struct.Struct('<HHI' + ('III' if bits == 32 else 'QQQ') + 'IHHHHHH')
    fields = header.unpack(core.read(header.size))
    assert fields[0] == 4
    program = struct.Struct('<8I' if bits == 32 else '<II6Q')
    assert fields[8] == program.size
    found = 0
    for index in range(fields[9]):
        core.seek(fields[4] + index * program.size)
        entry = program.unpack(core.read(program.size))
        if entry[0] != 4:
            continue
        start, length = (entry[1], entry[4]) if bits == 32 else (entry[2], entry[5])
        core.seek(start)
        while core.tell() < start + length:
            namesz, size, kind = struct.unpack('<III', core.read(12))
            name = core.read((namesz + 3) & ~3)
            data = core.read((size + 3) & ~3)
            if name.rstrip(b'\0') == b'FreeBSD' and kind == 8:
                record, = struct.unpack_from('<I', data)
                # KINFO_PROC_SIZE from the amd64 and i386 machine/proc.h.
                assert record == {64: 1088, 32: 768}[bits]
                assert size == 4 + 40 * record and len(data) >= size
                for i in range(40):
                    assert struct.unpack_from('<I', data, 4 + i * record)[0] == record
                found += 1
                print('CORE_PROCSTAT', bits, 'threads=40', 'record=' + str(record))
    assert found == 1
"""


def expected_exits(log):
    pids = re.findall(rb"^CORE_EXPECT_ABORT ([1-9][0-9]*)\r?$", log, re.MULTILINE)
    if len(pids) != 2 or len(set(pids)) != 2:
        raise RuntimeError("Expected two different core-note helpers")
    return [b"pid " + pid + b" (threads), jid 0, uid 0: exited on signal 6 (core dumped)"
            for pid in pids]


def main():
    parser = nested_guest.options(__doc__, linux=False)
    parser.add_argument("--kernel", type=Path,
                        help="boot a matching test kernel in the temporary QEMU overlay")
    args = parser.parse_args()
    _, payload = nested_guest.prepare(parser, args, SETUP)
    (payload / "probe.sh").write_text(PROBE)
    (payload / "verify.py").write_text(VERIFY)
    if args.kernel:
        shutil.copyfile(args.kernel, payload / "kernel")

    def check(console):
        if args.kernel:
            console.send("sync; reboot")
            console.boot(False)
            console.command("mount -uw / && mount -t cd9660 /dev/cd0 /mnt")
        console.command("sh /mnt/probe.sh && umount /mnt", 180)
        args.expected_exits = expected_exits((args.output / "serial.log").read_bytes())

    args.after_setup = check
    nested_guest.run(args)
    print("ELF32 and ELF64 core notes and WITNESS checks passed")


if __name__ == "__main__":
    main()
