# Test bhyve pre-copy and restore

Use a disposable FreeBSD amd64 host with hardware virtualization. Build
`vmm.ko` with `options BHYVE_SNAPSHOT` and matching userland with
`WITH_BHYVE_SNAPSHOT=yes`. Load the matching module before the run.
The [nested VMX settings](../linux-smoke/README.md#nested-vmx) are
useful on Intel KVM.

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
which halts between interrupts. It can only increment the counter
when the 8254 interval timer fires and the virtual PIC delivers IRQ0.
Both images are 64 KiB reset ROMs. They use no external guest OS.

The runner checks that a different file of the same size cannot replace
the pre-copy image. It then checks the suspend exit code, metadata and
kernel state files, restores the guest and takes a second pre-copy.
The three readings must increase from seed to stopped image to restored
guest. Equal readings after restore indicate a stalled guest. If only
the timer run stalls, inspect the PIT deadline, master PIC request and
pending interrupt delivery. Time spent in transit is excluded from the
restored PIT countdown.

## ZFS and timer checks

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
