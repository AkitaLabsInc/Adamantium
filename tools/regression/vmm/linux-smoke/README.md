# Linux kernel boot smoke test

This test runs a minimal initramfs with the selected Linux kernel.
It exercises the guest boot and VirtIO paths. To validate an installed
desktop, follow the [CachyOS Wayland procedure](../../bsdinstall/README.md#installed-cachyos-wayland-guest).
For the host image and remaining physical tests, see the
[workstation validation record](../../bsdinstall/VALIDATION.md).

Build a disposable EFI boot image on a Linux workstation with an installed
kernel. This requires a static C toolchain, systemd-boot EFI binary, kmod,
cpio, mtools, dosfstools and util-linux. Compressed kernel modules require
their corresponding decompressor.

```sh
sh make-image.sh /tmp/bhyve-linux-test
```

Copy `linux-boot.raw` to a FreeBSD test host with the VMM loaded and the
`BHYVE_UEFI.fd` firmware installed. The desktop profile uses
`bhyve-firmware` on amd64. Confirm the installed firmware path before
launch. Use a dedicated temporary directory,
VM name and unbridged TAP interface for the test.

```sh
work=$(mktemp -d -t bhyve-linux-smoke)
vm=linux-smoke-$$
cp linux-boot.raw "$work/boot.raw"
truncate -s 4m "$work/scratch.raw"
tap=$(ifconfig tap create)
ifconfig "$tap" inet 192.0.2.1/24 up
bhyve -c 2 -m 768M -AHP -s 0,hostbridge -s 1,lpc \
    -s 2,virtio-blk,"$work/boot.raw" \
    -s 3,virtio-blk,"$work/scratch.raw" \
    -s 4,virtio-net,"$tap" -l com1,stdio \
    -l bootrom,/usr/local/share/edk2-bhyve/BHYVE_UEFI.fd "$vm"
bhyvectl --vm="$vm" --destroy
ifconfig "$tap" destroy
```

Successful output includes the Linux kernel release, the bhyve hypervisor
identity, two online CPUs, memory and disk integrity, VirtIO network ICMP
exchange and `BHYVE_LINUX_SMOKE_PASS`. The VM powers off with bhyve exit status
1. The initramfs only writes its dedicated 4 MiB scratch disk.

For multiqueue testing, append `,modern=true,num_queues=2` to both block
devices and `,modern=true,queues=2,rx_direct=true` to the network device.
Shaun Ollivierre [extended the Linux probe](init.c) to check that
traffic resumes after a live queue change. When the driver advertises
at least two queue pairs, the probe sets the count to one and then two,
reads it back and verifies ICMP after each change.
Require `BHYVE_LINUX_MQ_PASS` in addition to the boot
marker when testing that configuration. The [workstation installer
regression](../../bsdinstall/README.md) automates both checks.

### Migration workload

Build a separate image for the [two-host migration lab](https://github.com/sh4un-dot-com/vm-bhyve/tree/master/tests/migration-lab).
The lab supplies the observer, bridge, firmware, guest configuration and
disposable 4 MiB scratch disk. Never attach a data disk as `/dev/vdb`.

```sh
BHYVE_MIGRATION=1 sh make-image.sh /tmp/bhyve-linux-migration
python3 -B test_migration.py
```

This image runs [migration.c](migration.c) instead of the normal boot
smoke test. It uses one TCP connection from `192.0.2.3` to the observer
at `192.0.2.2:45000`. Each request has a run ID and sequence number.
The guest uses direct I/O, writes a distinct 4 KiB record to `/dev/vdb`,
calls `fsync` and then acknowledges the request. It checks the entire
acknowledged prefix before reporting completion and waiting for the lab
to suspend it. A disconnect fails the test. The guest never reconnects.

Compile the same C file on FreeBSD for the observer and offline verifier.
The observer records the previous acknowledgement, request and reply
for its longest gap in `APP GAP`. The lab timestamps migration steps
with `migration clock` on that same host. Both use monotonic nanoseconds.
Where available, `APP TCP` reports the connection's cumulative sender
retransmissions before the readback request.

With two online vCPUs the guest pins the write worker to CPU 0 for
odd-numbered requests and CPU 1 for even-numbered requests. The worker
checks the selected CPU after each change. On successful readback it
prints `BHYVE_MIGRATION_SMP` with the count and run ID to the console.
Use `APP_CPUS=2` in the manager lab to require this result. Rebuild
both the EFI image and observer when changing the workload.

On a short or failed exchange the observer reports `APP FAILURE` before
closing the connection. Record zero denotes the readback request.
`remaining` counts the outstanding bytes in that operation and
`elapsed_ms` measures time since the request began. On supported FreeBSD
hosts, `unacked_bytes` counts TCP sequence space awaiting acknowledgement,
`retransmits` counts retransmitted packets on this connection and
`rto_us` gives the current retransmission timeout. A TCP acknowledgement
alone cannot establish whether the application synced the write.

The Python tests exercise good, partial and mismatched replies over
a local socket pair. They also check the verifier against temporary
files with stale run IDs, wrong counts, corruption of the last
acknowledged byte, short images and invalid file types.

### Balloon test

Build with `BHYVE_BALLOON=1 sh make-image.sh /tmp/bhyve-balloon-test`
to include the Linux balloon driver. Attach
`-s 5,virtio-balloon,balloon_size=0,page_reporting=true` to the unwired VM.
The image prints `BHYVE_LINUX_BALLOON_READY` and waits 20 seconds before
poweroff. The installer regression's `--balloon` option uses that interval
to test guest reports and live target changes.

### Periodic wake-up test

Set `BHYVE_WAKEUP=1` to run [vmwake](../../../../share/examples/bhyve/vmwake.c)
on Linux vCPU 1 after the disk and network tests. Build from this
directory. Retain the complete guest serial log, including the raw JSON
line after `BHYVE_LINUX_WAKEUP`. The collector writes only after the
10,000 one-millisecond deadlines have elapsed. Allow extra time for
serial transmission.

```sh
BHYVE_WAKEUP=1 sh make-image.sh /tmp/bhyve-wake-test
```

Boot the resulting image as above. Summarize the log without recording
the analysis machine as the guest.

```sh
python3 -B ../../../../share/examples/bhyve/vmbench.py wakeup --serial /path/to/installed.log
```

The summary requires one complete capture followed by the Linux success
marker. The reported vCPU is a guest CPU. Record host affinity separately.
The [physical comparison](../../../../usr.sbin/bsdinstall/desktop/PERFORMANCE.md#periodic-wake-up-delay)
uses longer runs on an installed guest.

### Nested VMX

For a nested KVM test of FreeBSD on Intel, retain VPID and INVVPID and disable
the outer VMX APIC virtualization features if KVM cannot emulate nested entry.
The local successful QEMU configuration used
`-cpu host,vmx-apicv-vid=off,vmx-apicv-register=off,vmx-apicv-x2apic=off,vmx-posted-intr=off`.
The full release acceptance matrix also requires installed guest OS reports,
physical GPU and device recovery, VR and measured native/guest latency.
