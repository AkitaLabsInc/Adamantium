# Adamantium virtualization guide

Use this guide with an Adamantium source build and the matching
[vm-bhyve manager](https://github.com/sh4un-dot-com/vm-bhyve).
The commands below describe development code. Check the installed
versions with `vm help migrate`, `vm help snapshot` and
`vm desktop features` before relying on a preview image.

## Choose a recovery method

| Need | Use | Preserve separately |
| --- | --- | --- |
| Undo a host update | [ZFS boot environments](../usr.sbin/bsdinstall/desktop/README.md#transactional-ports-updates) | Guest datasets |
| Inspect an earlier guest disk | Checked stopped-guest snapshot and linked clone | An independent backup and the original snapshot |
| Capture disks and RAM from a running guest | Experimental `vm snapshot create -l` with one local resume | Stopped restore points for rollback and cloning |
| Relocate a guest during maintenance | `vm migrate -p` followed by staged ZFS replication | Service checks and a plan to prevent duplicate starts |
| Preserve guest execution across hosts | Experimental `vm migrate -lp` followed by `vm migrate -l` | Exclusive ownership, matching hosts and a tested fallback |

### Restore files without rolling back the original

Shut down the guest and wait for `vm list` to show it stopped. Use
a new snapshot name and an unused clone name.

```sh
vm snapshot create devbox@before-upgrade
vm snapshot verify devbox@before-upgrade
vm snapshot restore devbox@before-upgrade recovery-lab
vm info recovery-lab
```

The manager records the guest dataset names at capture. Verification
checks the original members, ZFS transaction and configured disk
references. A missing child volume prevents recovery. A volume added
after capture stays out of the restored tree. Verification cannot prove
filesystem health inside the guest.

The restored guest starts out powered off. Isolate its network, check
static IPs, attached devices and service identities before booting it.
The clone depends on the source snapshot. Keep an independent backup.
Older snapshots, forced captures, suspended guests and external disk
paths require separate recovery procedures. See the [storage guide](https://github.com/sh4un-dot-com/vm-bhyve/blob/master/docs/storage.md).

### Capture a running guest locally

On a disposable managed amd64 UEFI guest with file-backed disks in a
single unencrypted ZFS filesystem, use the same name in all three steps.

```sh
vm snapshot create -lp devbox@capture
vm snapshot create -l devbox@capture
vm snapshot verify devbox@capture
```

The first command checks eligibility. The second copies RAM while the
guest runs, suspends it for the final RAM and device checkpoint, takes
the ZFS snapshot and resumes the original guest once. Expect a service
interruption. Protect the snapshot like a dump of guest memory. Verification
checks disk references, identity and checkpoint file sizes. Replay of
retained RAM, cloning and rollback of the live image remain disabled.
If startup is unconfirmed, preserve
`.vm-migration` and inspect the worker before taking recovery action.

For a cold recovery, use `vm snapshot restore -d devbox@capture recovery-lab`.
The manager copies the captured disks to an independent, stopped UEFI guest
with a new VM UUID and no NICs. Review disk capacity, credentials and guest
identity before starting or connecting it. See the [disk recovery limits](https://github.com/sh4un-dot-com/vm-bhyve/blob/master/docs/storage.md#recover-disks-from-a-live-checkpoint).

In the nested FreeBSD lab, a two-vCPU Linux guest stayed on one TCP
connection across local capture and resume. All 50 writes verified
after shutdown, including eight issued after confirmation. The boot
disk and first five acknowledged records matched the retained snapshot.
The longest gap between replies was 1.345 seconds. The lab uses the real
manager commands with a small test worker. Two later two-vCPU trials
verified 57 writes each, recovered both disks byte-for-byte and verified
the retained checkpoint again. A further trial with the firmware ordering
fix verified 28 writes and both recovered disks. Its longest reply gap was
585 ms during local capture. None of the recovery guests were started.

## Move a guest

For a first rehearsal use a disposable guest on two FreeBSD hosts
with ZFS. Replace the host and datastore with local values. Run one
of the two workflows, starting from a fresh destination each time.

```sh
vm migrate -p -d fast devbox admin@node2
vm migrate -n -d fast devbox admin@node2
```

The source shuts down before the last incremental send. With `-n`,
inspect the destination before starting it. A matching snapshot GUID
identifies the replication point. Check the application and recent
guest writes independently.

### Experimental RAM pre-copy on amd64

Build the kernel with `options BHYVE_SNAPSHOT` and userland with
`WITH_BHYVE_SNAPSHOT=yes`. Use the same builds, CPU model and features,
firmware, network and configuration on both hosts. Enable
`vm set suspend=yes` on each. Start with a running UEFI guest, serial
console, VirtIO block and bridged VirtIO network. Use file-backed disks
in one unencrypted ZFS filesystem on protected storage. Do not use
passthrough, a TPM, a balloon, NVMe, a graphical console or a host share
for this test.

Before testing on hardware, [collect and compare both host reports](../tools/regression/vmm/migration-hosts/README.md).
These read-only probes compare CPUID, active extended register state,
timer and VMM settings, snapshot support and build fingerprints.
The comparison flags nested hosts. Passing it still requires a separate
application continuity test on the physical pair.

```sh
bhyvectl --vm=devbox --check-snapshot
vm migrate -lp -d fast devbox admin@node2
vm migrate -l -d fast devbox admin@node2
```

### Faster transfers

For a high-latency link, try `vm migrate -lMCp -d fast devbox admin@node2`.
Check the reported ZFS stream mode, then use `-lMC` for the live move.
The same `-M` and `-C` flags work with restart migration.

* `-M` shares one authenticated [OpenSSH connection](https://man.openbsd.org/ssh_config#ControlMaster)
  across the checks, sends and remote launch in one command. The master
  is private to that invocation. Loss of the master stops the operation.
* `-C` negotiates [compressed ZFS records](https://openzfs.github.io/openzfs-docs/man/master/8/zfs-send.8.html)
  and large blocks where supported. This helps most with data already
  compressed on disk. The preview reports when standard sends are needed.
* `-D` adds one live RAM refresh and a third ZFS send. Try it for guests
  that change many pages during the first transfer and then settle down.
  It can move work out of the pause at the cost of extra time and traffic.
  This option requires `-l`.
* `-W` rehearses the receiver's RAM load on a private, read-only mount
  of the first verified snapshot. Try `vm migrate -lDMCWp devbox admin@node2`
  for a protocol check. Remove `p` only for a real test. The receiver
  loads the seed into private memory, releases it and unmounts before
  the sender refreshes RAM. There is no second VM or reserved guest RAM.
  Allow room for guest RAM plus 8 MiB of buffers and 128 MiB of reserve.
  Cache warming can increase total work. The final restore is mandatory.
* `-Z` uses Zstandard long-distance matching within each live send.
  Try it on a bandwidth-limited link when a disk or RAM image contains
  several copies of the same data. The decoder must pass preflight on
  the destination. Unique data can cost extra CPU for little saving.

The [SatMux design](https://github.com/Th0rgal/satmux#how-it-works)
illustrates why repeated handshakes can dominate short remote requests.
The manager applies connection reuse to ordered ZFS streams over SSH.
No relay or additional network service is required.

#### Matching repeated data

Use `vm migrate -lMZp -d fast devbox admin@node2` to test the codec
on both hosts. Omit `p` for the live move. Add `C` to feed the encoder
native compressed ZFS records where supported. Add `D` for a running
refresh if the guest changes many pages during the first send.

The [ZFS send manual in this tree](../sys/contrib/openzfs/man/man8/zfs-send.8)
documents that `zfs send -D` emits an ordinary stream.
The manager uses [Zstandard's long-distance mode](../sys/contrib/zstd/programs/zstd.1.md)
to refer back to matches up to 64 MiB away. It starts fresh for each
send and leaves pool deduplication settings alone. Both hosts need
memory for the match window and additional codec buffers. ZFS
incremental snapshots handle unchanged records between sends.

The receiver checks both decompression and ZFS receive before handoff.
Even if a snapshot exists after a failed transfer, leave it unmounted
and follow the recovery procedure below.

#### What happens at cutover

During the [initial RAM copy](../usr.sbin/bhyve/snapshot_precopy.c)
the guest keeps running. The seed file retains the full logical memory
size while long runs of zero pages can remain sparse. The receiver
keeps each running image unmounted. At cutover the sender pauses CPUs and
devices, compares all RAM against the latest copy, updates changed pages
and saves the CPU, kernel and device state. The receiver checks the
final snapshot, takes a single
restore authorization and launches bhyve with `-r`. The pause includes
the comparison, last send and restore. A write-heavy workload may
change most of RAM. There is no guaranteed downtime bound.

The [amd64 checkpoint](../sys/amd64/vmm/vmm.c) includes a versioned
section for each vCPU's floating-point and vector registers. Use matching
snapshot-enabled kernel modules and CPU features. Restore checks the
save-area size, CPU feature mask and register format before installing
the FPU state. Active MPX state is unsupported. Older checkpoints lack
this section and reset those registers on restore. A new receiver cannot
reconstruct register contents that the sender omitted.

On Intel hosts, the [VMX checkpoint](../sys/amd64/vmm/intel/vmx.c)
stores a versioned `VMXEVT1` section after the existing vCPU records.
This includes events accepted for the next guest entry and the guest
interrupt status when virtual interrupt delivery is enabled. Use the
same interrupt delivery mode on both hosts. A new receiver can load an
older image but cannot recover pending events omitted by the sender.
The updated bhyve rejects a restore when the loaded `vmm.ko` leaves any
of the vCPU checkpoint unread. An older bhyve lacks this check. Update
the receiver's userland and kernel module together before migrating.

The [local APIC](../sys/amd64/vmm/io/vlapic.c) saves the timer count
and pending interrupts together. A one-shot timer that is due and
still armed gets one tick on restore. An expired timer whose interrupt
has already been posted stays disarmed. The receiver waits for the
interrupt state and guest clocks before rearming timers.

During restore, bhyve holds vCPU threads at registration so they cannot
enter the kernel with a partially loaded checkpoint. Control commands,
including `bhyvectl --get-vm-pid`, return a startup error until bhyve
has restored guest time and released every vCPU. The manager uses a
successful PID reply when deciding whether to remove the active
receiver's restore files. Check the application
separately before retiring the source checkpoint.

After restore, [VirtIO net](../usr.sbin/bhyve/pci_virtio_net.c) sends a
broadcast RARP request for an active NIC. This lets switches learn the
new port even when the guest is waiting for incoming traffic. If a
session stalls, check the guest MAC with `ifconfig bridge0 addr` on
both hosts, using the actual bridge names. Confirm that the source
learned the uplink and the receiver learned the new TAP. Check VLANs
and port policies if the old mapping persists.

#### Hardware-assisted refresh

Use matching snapshot-enabled `vmm.ko`, libvmmapi, bhyve and bhyvectl.
Check the source before a tracked move.

```sh
bhyvectl --vm=devbox --check-precopy-track
vm migrate -lDMCp -d fast devbox admin@node2
vm migrate -lDMC -d fast devbox admin@node2
```

The [amd64 VMM](../sys/amd64/vmm/vmm_dev_machdep.c) samples guest
CPU writes through Intel EPT or AMD nested page tables. The probe
requires hardware accessed and dirty bits. Plain `-l` remains available
when these bits are emulated. Starting tracking can split superpages,
which can increase translation overhead even after a cancelled attempt.

After the initial transfer the sender checks the source guest, the
snapshot GUID and the destination's write count. It then compares
candidate pages with the seed and sends a live increment. The manager
repeats those checks against the new base before suspension. Pages can
change again during the refresh. Writes through a host mapping, including
emulated device writes, can bypass the hardware sample entirely. The
paused pass still checks **every byte**. Neither running image can be
restored on its own.

**If the SSH connection drops, keep the source blocked.** Check both
hosts and establish which one owns the disks before taking action.
The local `.vm-migration` directory blocks another managed start and
contains sensitive RAM. Received ZFS snapshots can also retain that RAM.
Run `vm migrate recover status devbox` on each host with a mounted
guest dataset. Only a failed initial copy with its original guest still
running can be cancelled with the reported `cancel-seed` command.
Once suspension has been requested, preserve both copies and their guards.
Review the [interrupted transfer and retirement procedure](https://github.com/sh4un-dot-com/vm-bhyve/blob/master/docs/migration.md)
before testing. The manager provides no cluster quorum or hardware fencing.

### Measure a handoff

Start with the [counter and timer tests](../tools/regression/vmm/snapshot-precopy/README.md)
on a disposable FreeBSD host. These check that the restored vCPU makes
progress and interrupt-driven guest code keeps running. The manager's
optional test also transfers the memory image and VirtIO disk through
two real ZFS datasets on that host. A local test cannot measure network
interruption or establish compatibility between different CPUs.

Use [vmmigrate_test.py](../share/examples/bhyve/vmmigrate_test.py) on
a trusted isolated network. Choose a separate observer and a persistent
guest directory. Replace the example address and tune the duration,
timeout and permitted gap for the test. Run on the observer first.

```sh
python3 vmmigrate_test.py observer --bind 192.0.2.40 --port 45000 --duration 180 --max-gap 45 --timeout 60
```

In the guest, run the following command and wait for heartbeats before
starting migration.

```sh
python3 vmmigrate_test.py guest --observer 192.0.2.40 --port 45000 --directory /var/tmp --timeout 60
```

Record the maximum gap on the observer, the RAM byte counts from
bhyvectl, ZFS stream sizes, elapsed time, and service state after the
move. Repeat with an idle guest, a memory writer and a sync-heavy disk
workload. Check that the source remains blocked. A surviving connection
and file checks cover that test process only. Verify real application
transactions separately.

## Hardware compatibility and troubleshooting

| Configuration | Current scope | First diagnostic |
| --- | --- | --- |
| amd64, VirtIO block and network | Baseline for migration trials | Confirm guest drivers, stable MAC, bridge and matching VLAN |
| amd64, NVMe | Emulated controller for new guest disks | Confirm `nvme` in `vm desktop features` and a bootable guest NVMe driver |
| Linux guest, VirtIO 9P | Opt-in host directory sharing | Check tag, permissions and the guest's 9P VirtIO transport |
| Windows, NVIDIA | Driver and rendering checks available. Physical qualification pending | Inspect Windows display device status, vendor driver, PCI ID and Vulkan device |
| Windows or Linux, AMD | Driver and rendering checks available. Physical qualification pending | Match display PCI ID, verify the vendor driver and repeat after reset |
| FreeBSD arm64 host | U-Boot templates for matching arm64 guests | Check EL2 at boot, GICv3 and a serial console. Apple hardware remains unqualified |

### New guests and shared files

On amd64, use a new name for each example. Supply a local public key
for cloud images, prepare Windows installation media separately, and
create the shared directory with only the files the guest should see.

```sh
vm os deploy -E nvme -k /home/alex/.ssh/id_ed25519.pub freebsd bsddev
vm os deploy -R work=/srv/guest-files -k /home/alex/.ssh/id_ed25519.pub debian buildbox
vm os install -E nvme windows11 winbox
```

The new `-R` shortcut requests a read-only share. Existing manual
definitions need an explicit `ro` option for the same protection.
See [guest setup and Linux mounts](https://github.com/sh4un-dot-com/vm-bhyve/blob/master/docs/guests.md).
A host directory lives outside the guest backup. Benchmark a new
controller with the same disk backing, queue settings and workload
before choosing it for performance.

### GPU qualification

Keep a separate host display, input and management network. Record the
board firmware and IOMMU assignment, then follow the
[GPU qualification procedure](../share/examples/bhyve/README.profile)
for the guest. Recollect reports from builds that lack `gpu_pci`.
A Windows device that enumerates but reports a driver error fails
qualification. Test guest reboot, full power-off, another start and
return of host devices. Include failed cycles.

On the host, use `vmaccept windows-gpu` to check a saved cycle report.
The [Windows GPU procedure](../share/examples/bhyve/README.profile)
requires two boots in chronological order, matching host and guest PCI
subsystem IDs, the same Windows build and display driver, a rendered
Vulkan workload and recovery after each shutdown. Recapture older host
reports that omit the subsystem IDs.
Use `--require-intx` when testing pin interrupts. A passing report covers
the tested hardware, driver and guest configuration only.

### Experimental PCIe INTx on amd64

MSI and MSI-X remain the default. The [NVIDIA quirk](../usr.sbin/bhyve/pci_passthru_quirks.c)
advertises INTA even with those defaults. To test physical pin interrupts,
use a matching build of `vmm.ko`, `libvmmapi` and `bhyve`. For a PCIe
function already reserved for the guest, add `intx=on` to its existing
passthrough options. For example, use `-S -s 6,passthru,1/0/0,intx=on`
for host function 1/0/0, or set `passthru0_options="intx=on"` in vm-bhyve.
Keep any other options in that comma-separated list.

The [PPT driver](../sys/amd64/vmm/io/ppt.c) requires a routable host
interrupt and a function with a working interrupt pin, status bit and
mask. The guest must use a level-triggered I/O APIC route. A legacy PIC
or an edge-triggered route cannot acknowledge the pin correctly. The
host masks the asserting function until guest acknowledgement. The
[PCI backend](../usr.sbin/bhyve/pci_passthru.c) releases the pin when
the guest disables INTx or enables MSI or MSI-X.

Compare `sysctl dev.ppt.0.intx_interrupts dev.ppt.0.intx_rearms`
before and after the workload, substituting the assigned PPT unit.
Both counters should increase if the guest exercises the pin repeatedly.
An unchanged pair can mean the driver chose MSI. Verify the guest's
interrupt mode as well as rendering and reset. Physical Windows NVIDIA
and AMD results are still needed. See the [portable interrupt tests](../tools/regression/vmm/ppt-intx/run.sh)
for coverage without hardware. The [nested e1000e lab](../tools/regression/vmm/ppt-intx/qemu/README.md)
exercises an emulated PCIe function through the host IOMMU, PPT, guest
interrupt handler, acknowledgement, rearm and release.

### Lab results on January 1, 2027

An amd64 FreeBSD 16.0-CURRENT host ran under Intel KVM with a Q35
machine, two virtual CPUs and 3 GiB of RAM. Each bhyve test used one
vCPU and 64 MiB of RAM. The migration and passthrough tests ran in
separate guests.

| Test | Observation |
| --- | --- |
| [Register counter](../tools/regression/vmm/snapshot-precopy/counter.S) | Guest RAM held 19,899 at pre-copy, 42,985 at suspend and 63,766 after restore. The final copy rewrote 4 KiB |
| [IRQ0 counter](../tools/regression/vmm/snapshot-precopy/pit.S) | The halted guest woke on timer interrupts. Its counter advanced from 99 to 205 to 302 |
| Manager handoff with the IRQ0 counter and an 8 MiB VirtIO disk | The received seed held 333, the suspended source held 356 and the restored guest reached 553. The disk files matched |
| [Emulated e1000e](../tools/regression/vmm/ppt-intx/qemu/README.md) | Three assertions, three guest handler calls, three rearms and successful device release |

This first handoff used real ZFS send and receive on one host with
local calls in place of SSH and service workers.

### Two-host transfer measurements

The [vm-bhyve transfer lab](https://github.com/sh4un-dot-com/vm-bhyve/tree/master/tests/migration-lab)
booted two separate FreeBSD kernels under Intel KVM on one machine.
They connected over a private link with 40 ms of added round-trip delay.
The workload used the IRQ0 counter, 64 MiB RAM and a deliberately
repetitive 16 MiB VirtIO disk on LZ4 datasets. The table shows medians
of three runs per configuration with the test order varied.

| Live migration | Elapsed time | Source NIC bytes sent | SSH authentications |
| --- | ---: | ---: | ---: |
| `-l` | 9.00 s | 18,172,558 | 8 |
| `-lM` | 5.68 s | 18,136,586 | 1 |
| `-lC` | 8.17 s | 314,500 | 9 |
| `-lMC` | 5.08 s | 276,104 | 1 |

All twelve handoffs preserved the disk checksum and resumed the guest
timer. The extra authentication with `-lC` checks the destination pool.
Every row used sparse RAM pre-copy. Elapsed time covers the whole
command, including preflight and confirmation. Measure application
downtime separately. Expect less compression on ordinary disks and
different timing on physical hosts. The lab substitutes small workers
for installed guest services. Physical GPU tests remain open.

### Cutover traffic after a write burst

The same two-host lab ran with `TRACK=burst` and 40 ms of added RTT.
After the seed, [the guest](../tools/regression/vmm/snapshot-precopy/burst.S)
wrote a 16 MiB pattern once and kept incrementing a counter. A
[host helper](../tools/regression/vmm/snapshot-precopy/burst.c) wrote a
marker through a separate mapping. The table gives medians of three runs
per mode, reversing the order for the middle pair.

| Mode | RAM bytes rewritten while paused | Source NIC bytes during cutover | Source NIC bytes overall |
| --- | ---: | ---: | ---: |
| `-lMC` | 16,789,504 | 17,650,364 | 17,901,096 |
| `-lDMC` | 8,192 | 26,656 | 17,911,136 |

Cutover traffic counts outgoing bytes from just before the suspend
request until the command returned, including protocol overhead. The
refresh moved the burst before suspension. The final scan caught the
host marker and the still-changing counter. All six restores passed
the pattern, marker, counter and disk checks. With hardware bits disabled,
the source rejected tracking and ordinary pre-copy still worked.

The extra send increased overall traffic slightly. Command times varied
from 6.39 to 12.67 seconds without tracking and 7.13 to 11.63 seconds
with tracking. These tests did not measure service downtime. A guest
that keeps rewriting the same memory can send it twice. AMD nested
page tables and production workloads still need testing.

### Repetition and guest progress on a limited link

The two-host lab then used a 20 Mbit/s limit in each direction, 40 ms
of added RTT and the same 16 MiB guest write burst. Each guest also had
a 16 MiB disk on LZ4 storage. The repeated disk held four copies of
one random 4 MiB block. The unique disk held independent random bytes.
All modes within a group used the same disk contents.

| Disk | Mode | Source NIC bytes overall | Command time | Observed guest gap |
| --- | --- | ---: | ---: | ---: |
| Repeated | `-lMC` | 35,322,362 | 22.18 s | 10.79 s |
| Repeated | `-lDMC` | 35,341,720 | 22.58 s | 1.93 s |
| Repeated | `-lDMCZ` | 22,117,170 | 15.88 s | 1.61 s |
| Unique | `-lMC` | 35,321,768 | 18.26 s | 8.14 s |
| Unique | `-lDMC` | 35,339,932 | 22.30 s | 2.25 s |
| Unique | `-lDMCZ` | 35,358,706 | 21.30 s | 1.24 s |

With tracking enabled, adding `-Z` saved 37.4% of the bytes on the
repeated workload and added 18,774 bytes on the unique workload.
The main benefit of `-D` was moving the memory burst out of the pause.
In a separate uncapped timer test with the repeated disk, `-Z` saved
74.9% of the bytes but extended the command from 6.35 to 9.42 seconds.

Each row is one trial. All six restored guests passed the memory and
disk checks. The [lab observer](https://github.com/sh4un-dot-com/vm-bhyve/tree/master/tests/migration-lab)
sampled the counter about every 25 ms. One outer clock measured the gap
between the last source advance and the first destination value above
the suspended counter. Sampling, host scheduling and serial delivery
affect this measurement. Use an external workload to measure service
availability before choosing flags for a real guest.

### Linux service continuity on a limited link

The [application lab](https://github.com/sh4un-dot-com/vm-bhyve/tree/master/tests/migration-lab#keep-one-linux-tcp-session-open-through-migration)
booted the same [Linux image](../tools/regression/vmm/linux-smoke/README.md#migration-workload)
for each trial. The guest used CachyOS kernel `7.4.0-6-cachyos`, UEFI,
one vCPU, 384 MiB of RAM, two VirtIO block devices and a bridged
VirtIO NIC. The two FreeBSD hosts ran under nested Intel KVM on one
machine. The private link added 40 ms RTT and limited each direction
to 20 Mbit/s. Both bridges used normal MAC learning.

The sender issued one write at a time over a single TCP connection,
about ten per second. Each acknowledgement followed a 4 KiB direct
write and `fsync`. Requests stayed local until migration and crossed
the private link afterward. The guest read back all records, then
the receiver independently checked the stopped disk file against
the observer's run ID and final count. The boot image checksums
also matched. This first comparison used the original RAM restore path.

| Mode | Source NIC bytes | Command time | Longest acknowledgement gap | Verified writes |
| --- | ---: | ---: | ---: | ---: |
| `-lMC` | 86,278,248 | 48.86 s | 5.62 s | 427 |
| `-lDMC` | 86,144,754 | 53.00 s | 8.35 s | 441 |
| `-lDMCZ` | 55,457,320 | 33.54 s | 6.86 s | 285 |

All three connections survived and completed eight requests issued
after confirmed restore. Each trial had one request over one second.
The write count varies with transfer duration. Adding `-Z` to `-lDMC`
reduced traffic by 35.6% in this comparison. The shortest observed
gap was with `-lMC`. Each row is one trial. The gap includes the
request interval, TCP retransmission and scheduling. The test uses
memory-backed pools and cannot establish durability across power loss
or predict service availability on physical hosts.

### Measuring the restore improvement

On January 1, 2027, the same lab alternated the original and updated
builds for three pairs of `-lDMCZ` runs. The original builds used
FreeBSD source `ce0184a1bc93` and vm-bhyve `b083bc9`. Both builds
used the same observer, Linux image and 20 Mbit/s link with 40 ms
added RTT. Each run started with a fresh guest.

The update [restores RAM in two threads](../tools/regression/vmm/snapshot-precopy/README.md#ram-restore-paths)
and avoids populating confirmed zero pages. It also clears only the
used portion of each save buffer and groups four receiver ZFS property
checks into one query. The comparison measures these changes together.

| Pair | Build | Resume request to MAC move | Suspend request to MAC move | Longest acknowledgement gap | Verified writes |
| --- | --- | ---: | ---: | ---: | ---: |
| 1 | Original | 2.009 s | 3.115 s | 3.308 s | 271 |
| 1 | Updated | 0.939 s | 1.917 s | 2.160 s | 282 |
| 2 | Original | 2.229 s | 3.126 s | 3.460 s | 277 |
| 2 | Updated | 1.247 s | 2.131 s | 3.296 s | 272 |
| 3 | Original | 3.010 s | 3.897 s | 5.391 s | 264 |
| 3 | Updated | 1.187 s | 2.203 s | 2.578 s | 276 |

The median longest acknowledgement gap fell **25.5%**, from 3.460 s
to 2.578 s. The median interval from resume request to observed MAC
move fell **46.7%**, from 2.229 s to 1.187 s. Median outbound traffic
changed by less than 0.1%. All six sessions survived and all 1,642
writes passed both readbacks. Each run still had one request over a
second.

The sender sampled its bridge about every 50 ms. The MAC move shows
when the sender learned the new route to the guest. In the second
updated run, the next acknowledgement arrived 1.13 s after that
observation. TCP retransmission and scheduling can extend the gap.
Three pairs on one nested host give a local comparison only.

### Moving traffic while RAM loads

Three more pairs used `-lDMCZ` with 128 KiB ZFS records, the same
384 MiB Linux guest, 20 Mbit/s cap and 40 ms added RTT. The baseline
already included parallel RAM restore (FreeBSD source `944b453375f9`,
vm-bhyve `1309edb`). Each baseline run preceded its updated run.

The update returns the snapshot GUID with the final receive result.
The sender verifies that receipt and confirms the source is stopped
before granting a separate restore request. The receiver rechecks the
GUID. The updated trials also opted in to
[`migration.early_announce`](../usr.sbin/bhyve/bhyve_config.5)
after claiming the restore. To reproduce them, set `APP_EARLY=1`
in the application lab. This option is **off by default**.
For a matching TAP-backed VirtIO NIC, bhyve announces the MAC before
loading RAM and again at resume. The TAP can hold incoming packets
while the device stays paused. Queue capacity and packet loss still
matter. A MAC move alone cannot confirm restore success.

| Pair | Build | Handoff checks | Suspend to MAC move | Longest reply gap | Cutover bytes | Verified writes |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | Baseline | 121.9 ms | 1.748 s | 2.502 s | 742,380 | 285 |
| 1 | Updated | 16.1 ms | 1.141 s | 1.729 s | 848,060 | 280 |
| 2 | Baseline | 116.0 ms | 1.753 s | 2.124 s | 730,420 | 284 |
| 2 | Updated | 16.5 ms | 1.112 s | 1.761 s | 870,486 | 284 |
| 3 | Baseline | 112.4 ms | 1.522 s | 2.162 s | 745,268 | 278 |
| 3 | Updated | 17.3 ms | 1.195 s | 1.929 s | 764,856 | 277 |

The median longest gap fell **18.6%**. Each session stayed open, with
five sender retransmissions per baseline connection and four per updated
connection. Both readbacks verified all 1,688 writes. Median command
time fell from 28.47 to 28.10 seconds. The median time from suspend
to remote restore confirmation was about 2.90 seconds for both builds.

Handoff checks span the end of the final receive to the resume request.
Returning the GUID moves part of the verification into the receive
interval. Median receive time rose from 460 to 494 ms. Median cutover
traffic rose **14.2%** and total traffic rose 0.6%. The sender counts
all outbound NIC bytes during cutover, including SSH and application
traffic through command completion. These trials measure the two changes
together and do not isolate the cause of the traffic increase.

The lab also created a fresh dataset with 16 KiB records for one run
per build, using the same flags and link. The baseline sent 196,414
cutover bytes with a 3.333 s reply gap. The updated run sent 155,616
cutover bytes with a 2.214 s gap. Compared with the updated 128 KiB
median, that last run sent **81.7% fewer cutover bytes**, but suspension
took 492 ms instead of 260 ms and total traffic was 56,486,124 bytes.
Try `APP_RECORDSIZE=16K` in the lab before choosing a record size for a
new dataset. The manager leaves the existing record size alone.

Two final checks used the same limited link and 128 KiB records with
the updated manager. With `APP_EARLY=1`, the longest gap was 2.881 s
and 279 writes verified. With the default setting, the longest gap was
2.155 s and 280 writes verified. The first run overlapped the manager
test suite. These checks confirm the setting took effect and are
excluded from the three pairs above.

### Uncapped link and failure checks

Six separate Linux trials used `-lDMC` with 128 KiB records, no rate
cap and no added delay. These runs omitted `-Z` and the combined GUID
receipt. One early-announcement trial ran alongside the regression
suite. The next two used the same settings after the suite finished.

| Early announcement | Longest reply gap in run order | Verified writes |
| --- | --- | --- |
| On | 2.724 s, 0.959 s, **timeout** | 56, 51, unverified |
| Off | 1.149 s, 1.270 s, 1.089 s | 44, 42, 46 |

In the failed run both bridges learned the new MAC and the manager
reported success. The sender timed out reading a reply after 60 seconds.
The run did not complete disk verification. The logs could not
distinguish a guest stall from a delivery failure. These observations
do not establish the cause or a reliable sub-second interruption.
Leave early announcement disabled outside disposable tests.

In a separate two-host `-lMCZ` failure test, the lab added a digit
to the returned GUID after a successful receive. The on-disk snapshot
GUIDs matched. The sender rejected the reply before handoff, kept its
complete checkpoint and blocked local restart. The destination remained
unmounted with `canmount=noauto` and neither host ran the guest.

The updated build also passed all three 16 MiB firmware burst tests
on the repeated disk with 40 ms added RTT and no rate cap. Adding
`-Z` to `-lDMC` reduced traffic from 35,354,308 to 22,243,254 bytes
(37.1%) while command time rose from 5.31 to 7.37 seconds. This
workload checks the counter and recovered memory and disk contents.
It has no application TCP session.

### Interrupt and readiness checks

The 60-second timeout above did not recur in three reruns on the prior
build. The longest gaps were 1.300, 2.477 and 4.377 seconds. To test
readiness separately, a disposable build delayed guest clock restore
by 12 seconds. The old manager check accepted a PID while the guest
was still paused. A six-second observer timeout caught 12 unacknowledged
bytes and five TCP retransmissions. After the first RARP the link
carried seven TCP frames toward the guest and none back.

With the new startup check, a separate four-second delay caused 14
early PID requests to fail before startup succeeded. All 47 writes
verified with the usual observer timeout. These injected delays exercise
startup ordering. The cause of the original timeout remains unknown.

A separate test paired updated bhyve on both hosts with the previous
kernel module on the destination. The receiver rejected the unread
VMX event section. The source stayed blocked, the destination retained
the checkpoint and the manager did not confirm the handoff.

The following Linux trials used 384 MiB of RAM and 128 KiB ZFS records
under nested Intel KVM. The first six alternated between default and
early network announcement, starting with the default. Host load varied.
Each gap is the longest interval between application replies in one run.

| vCPUs | Link | Mode | Early announcement | Gaps in run order | Verified writes |
| ---: | --- | --- | --- | --- | --- |
| 1 | Uncapped | `-lDMC` | Off | 3.322 s, 1.745 s, 3.684 s | 47, 41, 95 |
| 1 | Uncapped | `-lDMC` | On | 2.123 s, 0.944 s, 1.163 s | 49, 46, 45 |
| 2 | Uncapped | `-lDMC` | Off | 1.470 s, 1.733 s | 41, 38 |
| 1 | 20 Mbit/s, 40 ms RTT | `-lDMCZ` | Off | 3.460 s | 280 |
| 2 | 20 Mbit/s, 40 ms RTT | `-lDMCZ` | Off | 2.033 s | 286 |

All ten TCP sessions survived. Each completed eight new writes after
confirmed restore. Both the guest and the stopped disk check verified
all 968 writes across the ten trials. Only one run stayed below a
one-second gap. These trials span incremental builds. The two-vCPU
repeat on the uncapped link used the final build in this series.
The two-vCPU worker alternated CPUs on every write and reported both
CPUs in use after migration. The [VMX probe](../tools/regression/vmm/snapshot-precopy/vmx_event_probe.c)
also passed with two vCPUs. This lab had virtual interrupt delivery
disabled. The APICv checks used simulated VMCS fields.

In the first default run, the first TCP frame toward the guest arrived
1.449 seconds after the first RARP and the first return frame followed
49 ms later. The trace includes ACKs. It shows how long the link waited
for traffic, without identifying which frame carried a particular write.
Early announcement remains experimental and off by default.

### Testing subsecond service recovery

The [application lab](https://github.com/sh4un-dot-com/vm-bhyve/tree/master/tests/migration-lab)
accepts `APP_GAP_LIMIT_MS=1000` to require a reply gap strictly below a
second. It compares timestamps from one monotonic clock after checking
the observer and independent disk readback. Keep failed runs in the
results. Neither the total command duration nor the time to MAC learning
measures this interval.

The sender can compare complete 1 MiB holes in the seed against zero
without reading them back. It discovers the low and high memory holes
before writing any changed pages. The receiver skips reads of complete
4 MiB holes when the filesystem
identifies the entire range as sparse and the VMM successfully discards
every page in the range. The source still compares every byte in the
paused pass, including writes from emulated devices. See the
[RAM reuse study](MIGRATION_RESEARCH.md) for the separate offline test
of identical pages at other offsets.

With `migration_preserve_rx="yes"` set before the original launch,
matching bhyve builds can carry up to eight pending unicast frames in
the existing 64 KiB TAP buffer. The receiver stages them before device
resume, then polls the receive ring. This may save a network retry when
a request arrived during the final RAM scan. Later packets can still
be lost. This experiment and early announcement default to off.

Four trials on the updated build used 384 MiB Linux guests, 128 KiB
ZFS records and normal MAC learning. Early announcement stayed off.
The three uncapped runs used `-lDMC`. The last used `-lDMCZ` and 40 ms
added RTT. Each row represents a fresh pair of nested FreeBSD hosts.

| Link | vCPUs | TAP frames carried | Resume request to MAC move | Longest reply gap | Verified writes |
| --- | ---: | ---: | ---: | ---: | ---: |
| Uncapped | 1 | Disabled | 1.303 s | 2.134 s | 77 |
| Uncapped | 1 | 2 | 1.512 s | 2.371 s | 73 |
| Uncapped | 2 | 2 | 2.645 s | 3.476 s | 75 |
| 20 Mbit/s | 1 | 1 | 1.590 s | 3.640 s | 336 |

All four connections survived and all 561 writes verified. No run met
the one-second target. Host load varied. This sample shows that packets
survived the move but establishes no latency improvement. The receiver
startup interval alone exceeded one second in every row. In a separate
instrumented run the receiver spent 306 ms from entry into the manager's
resume function to bhyve opening the checkpoint, 823 ms restoring RAM
and 334 ms between starting device resume and releasing the vCPUs.
Those timings come from the receiver's own clock.

### Receiver preparation and firmware integrity

An IRQ0 regression guest marked the MP, SMBIOS and ACPI table locations
at boot. On the previous build the counter stayed at 262 after restore.
The receiver had rebuilt the tables over the restored RAM. Platform
setup now runs before loading the checkpoint, with vCPUs and devices
held. All five modes advanced on the next run. The tracked transfer
advanced from 287 to 479. This test exercises a specific RAM overwrite.
The original Linux TCP timeout remains unexplained. To collect evidence
while a connection is still open, the lab now samples the TAP and vCPU
counters twice if the observer remains active after confirmed migration.
Delaying the test's completion marker by 13 seconds exercised both
samples on a two-vCPU guest. Both instruction pointers appeared unchanged
while timer interrupt counts rose from 603 to 1029 and 571 to 964.
The connection completed all 212 writes. This was a diagnostic exercise
with the application still running normally.

The following trials used that fix and sparse comparison on a fresh
nested pair for each 384 MiB, one-vCPU Linux guest. They used 128 KiB
ZFS records, an uncapped link with no added delay and normal MAC
learning. Early announcement and TAP packet capture were disabled.

| Trial in order | Source suspend | Resume request to MAC move | Longest reply gap | Verified writes |
| --- | ---: | ---: | ---: | ---: |
| `-lDMC` | 158 ms | 989 ms | 2.008 s | 44 |
| `-lDMCW` | 192 ms | 1087 ms | 1.626 s | 79 |
| `-lDMCW` | 161 ms | 1469 ms | 2.292 s | 71 |
| `-lDMC` | 157 ms | 689 ms | 1.121 s | 49 |

The guest and the independent disk check verified all 243 writes. Each
connection survived and completed eight new writes after confirmation.
None met the one-second target. These timings show substantial variation
with and without rehearsal. Keep it opt-in for checking receiver capacity
and seed readability. They provide no consistent evidence of faster
application recovery.

### Five trials with a strict one-second limit

The next five fresh pairs used `-lDMCW` with TAP packet capture enabled
and early announcement disabled. The link and guest sizes stayed the same.
The [lab procedure](https://github.com/sh4un-dot-com/vm-bhyve/tree/master/tests/migration-lab#measure-the-application-interruption)
checks the unrounded reply interval after both readbacks.

| Trial | TAP frames carried | Suspend | Resume request to MAC move | Longest reply gap | Verified writes | Below 1 s |
| ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| 1 | 1 | 153 ms | 803 ms | 1146 ms | 67 | No |
| 2 | 1 | 134 ms | 517 ms | 834 ms | 53 | Yes |
| 3 | 0 | 159 ms | 411 ms | 838 ms | 50 | Yes |
| 4 | 2 | 146 ms | 379 ms | 692 ms | 54 | Yes |
| 5 | 1 | 147 ms | 1571 ms | 1925 ms | 52 | No |

All five sessions survived and verified all 276 writes. Three met the
limit. The median longest gap was 838 ms. The interval from the resume
request to MAC movement varied by almost 1.2 seconds while the source
suspend interval varied by 25 ms. These runs do not isolate the effects
of packet capture, cache warming and host scheduling. Physical host
validation and consistent subsecond recovery remain open.

### Timing the receiver

Use [APP_TIMING=1 in the migration lab](https://github.com/sh4un-dot-com/vm-bhyve/tree/master/tests/migration-lab#measure-the-receiver)
to separate manager and worker startup, firmware generation, RAM load,
device and kernel state, and vCPU release. The sender measures the
application gap independently. The clocks on the two hosts need no
common origin.

The next build returned the final snapshot name and GUID over the same
SSH channel as the ZFS receive when running without `-Z`. It kept the
separate release request and the receiver's independent checks. It also
batched runtime directory checks and invoked the ACPI compiler directly.
When discarding a range with no resident pages, the VMM now skips
individual page lookups and still removes swap backing for that range.

Five more `-lDMCW` trials used the same one-vCPU workload, queued TAP
frames, early announcement off, and receiver timing enabled. Each row
used a fresh pair. Values are milliseconds rounded to the nearest ms.
Manager and launch together cover receiver command entry through
bhyve option parsing. Tables and RAM are included in bhyve time.

| Trial | Manager and launch | Tables | RAM | bhyve | Longest reply gap | Verified writes |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 279 | 463 | 555 | 1080 | 1720 | 57 |
| 2 | 352 | 82 | 437 | 553 | 1252 | 55 |
| 3 | 213 | 68 | 233 | 332 | 1023 | 54 |
| 4 | 327 | 141 | 351 | 528 | 1315 | 54 |
| 5 | 144 | 104 | 309 | 450 | 1142 | 58 |

All 278 writes verified on disk. Every run missed the one-second limit.
The median gap was 1252 ms versus 838 ms in the previous series. Host
load varied and the lab collected extra timestamps. These results give
no evidence of an overall speedup. On this link without added delay,
the final transfer took 44–76 ms. Loading RAM took 233–555 ms and was
the largest individual bhyve stage every time. Device and kernel
state restoration together took under 1 ms per run.

Two additional runs sampled process resource usage during RAM load.
With the two lab hosts on separate CPU sets, the reply gap was 1194 ms
and RAM load took 548 ms. With default scheduling, those intervals were
937 ms and 317 ms. The two loads recorded 37,505 and 37,480 minor
faults respectively and no major faults. System CPU time was 772 ms and
605 ms across all bhyve threads, which can run concurrently. These
samples warrant profiling kernel work during restore on physical hosts.
One run per configuration cannot establish the effect of CPU placement.

The sender now exercises the same combined receive and GUID query on
the initial copy and refresh. If the peer rejects that command, the
source guest is still running. A separate integration run with this
change verified all 69 writes and missed the target with a 1639 ms gap.

The separate two-vCPU local snapshot run restored disk and execution
state. The longest reply gap was 609 ms and all 37 writes verified.

The standard lab disables nested APICv. In separate trials the two-vCPU
VMX probe passed with virtual interrupt delivery enabled. KVM then
reported an emulation failure at VM entry during Linux startup, both
with the host CPU defaults and with posted interrupts disabled. Neither
trial reached migration. The earlier 60-second timeout occurred after
handoff with nested APICv disabled and remains unexplained.

### Bulk RAM restore

In a separate comparison on January 2, 2027, the receiver tried copying
data directly into the guest RAM backing object. The default path copies
through bhyve's memory mapping. Both paths read the same checkpoint format
and reclaim long runs of zero pages. A preliminary experiment writing via
the VMM device still recorded about 37,500 minor faults per restore.

Each row below used a fresh nested FreeBSD pair. We ran the bulk trial
first in each pair of trials, then the default, with the same binaries.
The one-vCPU Linux guest had 384 MiB of RAM. Both used `-lDMCW`, receiver
timing, queued TAP frames and an uncapped link without added delay.
Early network announcement stayed off. Times are milliseconds. Minor
faults cover the whole bhyve process during RAM load.

| Pair | Copy path | Minor faults | RAM load | Longest reply gap | Verified writes |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1 | Bulk | 2,078 | 302.126 | 1273.001 | 66 |
| 1 | Default | 37,083 | 235.398 | 1432.125 | 57 |
| 2 | Bulk | 2,078 | 349.370 | 1124.454 | 59 |
| 2 | Default | 37,487 | 380.690 | 1429.121 | 58 |
| 3 | Bulk | 2,078 | 240.155 | 1472.621 | 55 |
| 3 | Default | 37,475 | 211.109 | 913.354 | 55 |
| 4 | Bulk | 2,078 | 195.464 | 2253.871 | 87 |
| 4 | Default | 37,477 | 303.507 | 811.875 | 56 |
| 5 | Bulk | 2,078 | 250.485 | 1565.580 | 83 |
| 5 | Default | 37,573 | 378.058 | 1574.006 | 86 |

All ten TCP sessions survived and all 662 writes verified on disk.
Across five bulk restores, the VMM copied 726,908,928 bytes with zero
fallback. Median minor faults fell from 37,477 to 2,078. Median RAM load
fell from 303.507 to 250.485 ms. Less work setting up process mappings
can defer page faults until the guest or a device accesses memory.

Median longest reply gaps were 1,429 ms by default and 1,473 ms with
bulk copying. Two default trials and zero bulk trials came in under one
second. Host load varied. The fixed order and small samples limit what
we can infer about speed. The default stays unchanged.

In bulk trial 4 the sender saw the MAC move at 954 ms, then the longest
gap began at 2,222 ms after pause. The application was already answering
on the receiver. The cause of this later stall is unknown. The lab now
retains the boundaries of long gaps between guest TCP payload frames
even after later frames displace them from its rolling trace. The original
60-second timeout did not recur.

To [repeat the comparison](https://github.com/sh4un-dot-com/vm-bhyve/tree/master/tests/migration-lab#compare-bulk-ram-restore),
use matching snapshot-enabled amd64 builds of bhyve, libvmmapi and
vmm.ko. Set `APP_TIMING=1` for both paths and add `APP_BULK=1` for the
experimental path. A bulk trial requires a positive byte count and no
fallback. See the [native memory tests](../tools/regression/vmm/reclaim/README.md)
for the supported ranges and failure cases.

### Transfer designs considered for live migration

Shaun Ollivierre, CEO of Akita Labs Inc., directed the Adamantium
work on shorter interruptions and reducing repeated transfers. The
application lab measures both the longest wait for a reply and the
amount sent during cutover. They can move in different directions.

| Project | Lesson for the migration path |
| --- | --- |
| [Akita Supermodem](https://github.com/AkitaEngineering/Akita-Supermodem) | Its compact feedback and per-piece compression checks informed the decision to return a final snapshot receipt and measure the actual bytes saved. |
| [WDT](https://github.com/meta/wdt) and [FDT](https://github.com/fast-data-transfer/fdt) | Overlap independent stages and keep buffers bounded. A claimed receiver can queue traffic on its existing TAP while the two RAM readers work. The ordered ZFS stream still uses a single SSH transport with `-M`. |
| [CramBK quick-file-transfer](https://github.com/CramBK/quick-file-transfer) | Evaluate compression on representative files. The lab compares unique and repeated blocks and can vary ZFS record size before creating the guest files. |
| [croc](https://github.com/schollz/croc) and [TudbuT qft](https://github.com/TudbuT/qft) | File transfers can continue after interruptions. A VM would also need an immutable snapshot identity and proof that the destination has not consumed its restore claim. Automatic live retry remains disabled. |
| [transfer.sh](https://github.com/dutchcoders/transfer.sh) | Storage limits and expiry policies suit temporary uploads. A failed migration may hold the only complete checkpoint, so recovery files remain under operator control. |

### Register continuity

The [IRQ0 firmware](../tools/regression/vmm/snapshot-precopy/pit.S)
now checks x87, MXCSR and XMM7 before incrementing its counter. With
the earlier kernel module, the counter remained at 865 after restore.
With the new module, it advanced from 912 to 1,231 in the same `-l`
test. The `-lM`, `-lC`, `-lMC` and `-lDMC` runs also passed.
The separate [two-vCPU format test](../tools/regression/vmm/snapshot-precopy/fpu_test.c)
preserved distinct XMM and upper YMM values for each vCPU and checked
legacy reset behavior. That test exercises the kernel serializer.
The later two-vCPU Linux trials also exercised both CPUs during migration.

### Memory and architecture

For launch admission on a busy ZFS host, see
[strict memory admission](../usr.sbin/bsdinstall/desktop/PERFORMANCE.md#strict-memory-admission).
The opt-in broker policy excludes reclaimable ARC and inactive pages.
It checks capacity at launch. It does not reserve a preallocated pool.

For arm64 servers use the [vmm prerequisites](../share/man/man4/vmm.4)
and an arm64 guest image. A QEMU accelerator backed by `vmm.ko` would
still need a CPU capable of executing the guest instruction set.
Running ARM or RISC-V instructions on an x86 host requires translation
or emulation. There is no such acceleration path in this checkout.

## Contribute a result

Use the [hardware report template](../.github/ISSUE_TEMPLATE/virtualization.md)
and the [contribution guide](../CONTRIBUTING.md). Include both source
revisions. A reproducible failure is useful even without a patch.
Keep a FreeBSD-specific fix separate from packaging or manager changes
so it can be tested against the matching upstream tree.

### Earlier integration checks

On January 1, 2027, an isolated FreeBSD 16.0-CURRENT amd64 VM ran the
[RAM comparison test](../usr.sbin/bhyve/tests/snapshot_precopy_test.c)
and the manager's [FreeBSD integration tests](https://github.com/sh4un-dot-com/vm-bhyve/blob/master/tests/freebsd-integration.sh).
The test pool covered a stopped guest with a child volume, linked
recovery, a missing snapshot member, hold cleanup, NVMe and 9P guest
creation, and full and incremental receives into a second ZFS tree.
The migration test substituted local commands for SSH and a simulated
guest for bhyve. The Python TCP probe was exercised on loopback.
The separate two-host lab above exercises real SSH and bhyve restore
under nested virtualization. A move between two physical hosts and
physical GPU reset cycles remain unverified.
