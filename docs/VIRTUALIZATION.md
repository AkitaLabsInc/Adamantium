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

```sh
bhyvectl --vm=devbox --check-snapshot
vm migrate -lp -d fast devbox admin@node2
vm migrate -l -d fast devbox admin@node2
```

During the [initial RAM copy](../usr.sbin/bhyve/snapshot_precopy.c)
the guest keeps running. The receiver keeps the first ZFS image
unmounted. The sender then pauses CPUs and devices, compares all RAM
against that copy, updates changed pages and saves the CPU, kernel and
device state. The receiver checks the final snapshot, takes a single
restore authorization and launches bhyve with `-r`. The pause includes
the comparison, last send and restore. A write-heavy workload may
change most of RAM. This implementation has no hardware dirty-page log
or promised downtime bound.

**If the SSH connection drops, keep the source blocked.** Check both
hosts and establish which one owns the disks before taking action.
The local `.vm-migration` directory blocks another managed start and
contains sensitive RAM. Received ZFS snapshots can also retain that RAM.
Review the [interrupted transfer and retirement procedure](https://github.com/sh4un-dot-com/vm-bhyve/blob/master/docs/migration.md)
before testing. The manager provides no cluster quorum or hardware fencing.

### Measure a handoff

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

The [NVIDIA quirk](../usr.sbin/bhyve/pci_passthru_quirks.c) advertises
INTA. The [passthrough code](../usr.sbin/bhyve/pci_passthru.c) uses
MSI or MSI-X delivery. Native level-triggered guest INTx still needs
routing, interrupt acknowledgement, rearming and reset testing. A
successful driver load alone does not establish that interrupt path.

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

### What has been exercised

On January 1, 2027, an isolated FreeBSD 16.0-CURRENT amd64 VM ran the
[RAM comparison test](../usr.sbin/bhyve/tests/snapshot_precopy_test.c)
and the manager's [FreeBSD integration tests](https://github.com/sh4un-dot-com/vm-bhyve/blob/master/tests/freebsd-integration.sh).
The test pool covered a stopped guest with a child volume, linked
recovery, a missing snapshot member, hold cleanup, NVMe and 9P guest
creation, and full and incremental receives into a second ZFS tree.
The migration test substituted local commands for SSH and a simulated
guest for bhyve. The TCP probe was exercised on loopback. Two physical
hosts, a running guest restore and GPU reset cycles remain unverified.
