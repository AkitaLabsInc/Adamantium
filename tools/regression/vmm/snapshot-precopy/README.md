# Test bhyve pre-copy and restore

Use a disposable FreeBSD amd64 host with hardware virtualization. Build
`vmm.ko` with `options BHYVE_SNAPSHOT` and matching userland with
`WITH_BHYVE_SNAPSHOT=yes`. Load the matching module before the run.
The [nested VMX settings](../linux-smoke/README.md#nested-vmx) are
useful on Intel KVM.

## RAM restore paths

For each unwired RAM region of at least 8 MiB with the progress display
off, bhyve reads alternating 4 MiB chunks in two threads. The two
temporary buffers use 8 MiB in total. If the extra thread cannot start,
the calling thread processes both sets of chunks. Wired memory, smaller
regions, interactive progress and buffer allocation failure use direct
reads into guest RAM.

The buffered path reads the entire checkpoint. For each page-aligned
zero run of at least 16 KiB within a chunk, bhyve asks the VMM to
discard the corresponding guest pages. If the VMM cannot discard every
page in the run, bhyve copies the full run to overwrite any stale data.
The checkpoint format stays the same.

Run `sh restore_test.sh` without a VM to check the parallel and fallback
paths with a high guest address, a partial last chunk, short reads and
interrupted reads. The test deliberately truncates the file under each
worker. Expect two input/output error messages before the success line.

## Incoming TAP traffic

The final migration checkpoint can index the MAC within a ready VirtIO
NIC's saved device record. A receiver with an exclusive restore claim
can request `-o migration.early_announce=true` to move traffic to its
open TAP while RAM loads. The device remains paused. Test the eligibility
checks and RARP frame without a VM using `sh announce_test.sh`.
Use the [application lab](https://github.com/sh4un-dot-com/vm-bhyve/tree/master/tests/migration-lab#keep-one-linux-tcp-session-open-through-migration)
to check a real TCP session across the move.

## Direct round trip

Run as root in this directory with a compiler and objcopy available.
Allow at least 200 MiB of temporary space. Each invocation uses a new
VM name, private IPC directory, 64 MiB guest and an 8 MiB VirtIO disk.

```sh
sh run.sh
lab=$(mktemp -d)
cc -c pit.S -o "$lab/pit.o"
objcopy -O binary -j .text "$lab/pit.o" "$lab/pit.bin"
sh run.sh "$lab/pit.bin"
```

The first run builds [counter.S](counter.S). It increments a register
and writes it to guest RAM at `0x8000`. The second uses [pit.S](pit.S),
which halts between interrupts. Each IRQ0 handler checks an x87 value,
the SSE rounding mode in MXCSR and all 128 bits of XMM7 before advancing
the counter. The guest loads those values once at startup. A failed
check leaves the counter stopped and continues servicing interrupts.
Both images are 64 KiB reset ROMs. They use no external guest OS.

The runner checks that a different file of the same size cannot replace
the pre-copy image. It then checks the suspend exit code, metadata and
kernel state files, restores the guest and takes a second pre-copy.
The three readings must increase from seed to stopped image to restored
guest. The restored counter must advance at least twice because an IRQ
already in flight could have passed the register checks at suspend.
If only the timer run stalls, inspect the floating-point state, PIT
deadline, master PIC request and pending interrupt delivery. Time spent
in transit is excluded from the restored PIT countdown.

Use a matching snapshot-enabled `vmm.ko` on both hosts. Older images
omit the guest floating-point registers. Loading one initializes these
registers to reset values and cannot recover the lost values.

## Two-vCPU register format check

On the same disposable FreeBSD amd64 host, build and run the
[FPU checkpoint test](fpu_test.c) against the matching libvmmapi.

```sh
cc -O2 -Wall -Wextra -o "$lab/fpu_test" fpu_test.c -lvmmapi
"$lab/fpu_test"
```

This creates a temporary VM with two vCPUs and checks the kernel's
save and restore operations without executing guest code. It supplies
distinct XMM contents per vCPU, plus upper YMM halves when supported.
It then restores a checkpoint ending at the legacy boundary and checks
that both sets of registers return to their reset values. Look for
`FPUPROBE PASS cpus=2`. The field `avx=1` confirms YMM coverage.
Run the interrupt-driven ROM separately to check execution after resume.

## Interrupts and restore readiness

Run the following checks from this directory with a C compiler and
POSIX threads. They exercise the production functions in user space.

```sh
sh lapic_test.sh
sh vmx_event_test.sh
sh startup_test.sh
```

The [LAPIC test](lapic_test.c) expires a one-shot timer while the saved
page is being copied out. It checks both ordinary and posted interrupts,
overdue timers, divider changes and delayed rearming. The [VMX test](vmx_event_test.c)
checks pending delivery, incompatible interrupt modes, malformed records
and the legacy format. The [startup test](startup_test.c) holds two vCPU
threads at registration and checks that the IPC handler withholds the
PID until startup completes.

On a disposable FreeBSD Intel VMX host, also test the kernel interface
against matching libvmmapi and a snapshot-enabled module.

```sh
cc -O2 -Wall -Wextra -o "$lab/vmx_event_probe" vmx_event_probe.c -lvmmapi
"$lab/vmx_event_probe"
```

Look for `VMXEVENT PASS cpus=2`. The [probe](vmx_event_probe.c) checks
two distinct pending events against the VMCS fields and rejects a
malformed second record and a truncated image. The vCPUs never execute
guest instructions. Use the Linux application test to measure service
continuity across an actual move.

## ZFS and timer checks

To measure RAM writes independently of SSH and ZFS replication, build
[ram_bench.c](ram_bench.c) from the source root. The benchmark creates
one temporary file in its working directory. Choose a scratch directory
on the filesystem you want to measure.

```sh
scratch=$(mktemp -d)
cc -O2 tools/regression/vmm/snapshot-precopy/ram_bench.c \
    usr.sbin/bhyve/snapshot_precopy.c -o "$scratch/ram_bench"
(cd "$scratch" && ./ram_bench)
rm "$scratch/ram_bench"
rmdir "$scratch"
```

Each row reports bytes submitted and elapsed milliseconds including
sync for a 128 MiB image. The final pass changes 4 MiB and compares
the entire recovered image against RAM. An all-zero seed can write
zero bytes while still creating a full-size sparse file.

From the matching vm-bhyve checkout on the same disposable host, reuse
the absolute path to the PIT firmware with the optional integration test.

```sh
VM_MIGRATION_TEST_ROM="$lab/pit.bin" make test-freebsd
rm "$lab/pit.o" "$lab/pit.bin"
rmdir "$lab"
```

Look for `migration-counter: ok`. This exercises the manager's preflight,
two ZFS transfers, single restore claim and bhyve IPC against separate
datasets in a temporary pool. Local function calls stand in for SSH and
the service workers. Test cross-host compatibility and application
behavior separately using the [migration guide](../../../../docs/VIRTUALIZATION.md).

For a portable check without a running VMM, run `sh timer_test.sh`.
It tests clock rebasing, one-shot expiry, partly read counters and
legacy checkpoint data using simulated time. Older images omit the
timer phase and armed flag. Periodic timers restart at a full period
and old one-shots remain stopped to avoid duplicate delivery.

## Tracked refresh and host writes

Use the same build of `vmm.ko`, libvmmapi, bhyve, bhyvectl and development
headers. On a host with hardware accessed and dirty bits, run the following
from this directory.

```sh
sh run.sh --track
sh run.sh --burst
sh run.sh --track --burst
```

The first command checks the counter at four stages, including one live
refresh. It rejects a replacement file, a second refresh and an untracked
seed. To repeat with the timer, pass its compiled ROM after `--track`.

The last two commands use [burst.S](burst.S). After the seed, a
[test helper](burst.c) signals the guest to write a 16 MiB pattern
across the 16 MiB bitmap boundary. It also writes a marker at 32 MiB
through a separate shared mapping, like an emulated device. The tracked
run checks that the refresh captured the pattern and missed the host
marker. Both runs verify the pattern and marker in the stopped and
restored RAM. Compare the bytes written at the **first suspend**. With
tracking, the counter and the host marker should account for two pages.
The helper also checks invalid ioctl ranges, overflow, ROM and holes.

For the negative test, boot a disposable Intel host with the loader
setting `hw.vmm.ept.use_hw_ad_bits="0"` and run
`sh run.sh --expect-unsupported`. The probe and tracked seed must both
fail before file creation. The ordinary round trip must still pass.

To exercise the same burst across two hosts, use `TRACK=burst` in the
[vm-bhyve transfer lab](https://github.com/sh4un-dot-com/vm-bhyve/tree/master/tests/migration-lab).
