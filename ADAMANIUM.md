# Adamanium product direction

**Draft for the FreeBSD workstation fork.** The first milestone is a
workstation where someone can start a CachyOS guest from Plasma, play on
a dedicated GPU and USB controller, and return to a responsive desktop.
The host must retain a display, input, network access and a recovery path
through a guest crash. Gaming, Steam, Proton and the NVIDIA guest driver
run in CachyOS.

The [release record](tools/regression/bsdinstall/VALIDATION.md) describes
what has passed. The [engineering checklist](usr.sbin/bsdinstall/desktop/TODO.md)
tracks outstanding work. R11 remains an isolated test image.

## One system, three proposed profiles

| Profile | Intended installation | First acceptance test |
| --- | --- | --- |
| **Workstation** | FreeBSD, ZFS, bhyve, jails, Plasma 6 and the companion VM manager. Prefer Wayland on qualified graphics hardware. Keep the LTS X11 fallback for the generic framebuffer. | Install offline, sign in twice, authorize a VM action, run a guest under load and recover from guest failure without losing host access. |
| **Core** | Headless host with the same VM configuration and local management commands. Package the manager's `install-core` components independently of Qt, SDDM and Plasma. | Boot without a display, import the Workstation guest definition, start it from a console, recover it and measure idle memory and startup time. |
| **Edge** | Minimal, board-specific selection of drivers, services, jails and optional virtualization. | Name a reference board and its storage and network devices. Test power loss, unattended boot and recovery before adding another platform. |

The installer currently offers **Base**, **Desktop** and **Plasma LTS**.
Core needs a defined installation and update path beyond Base. Edge needs
a reference device. Installation profiles are separate from runtime
workspaces such as Gaming and Development.

## Release base

Keep the current **16.0-CURRENT** implementation as the development and
regression reference. Evaluate [15.2-RELEASE](https://www.freebsd.org/releases/15.2R/announce/)
on a separate branch for a supported release base. Compare the kernel,
bhyve, libvmmapi, loader, driver interfaces and installer as a set. Rebuild
world, kernel, packages and media against the chosen ABI. Repeat the same
tests on both branches before choosing a release line.

The single-queue examples in the proposal describe the stock 15.2 tree.
This fork already implements opt-in multiqueue in
[virtio-net](usr.sbin/bhyve/pci_virtio_net.c) and
[virtio-blk](usr.sbin/bhyve/pci_virtio_block.c). Preserve those changes
in any backport. The next question is which queue, worker and interrupt
placements improve tail latency on each machine.

## What to build first

1. **Qualify Workstation media.** Replace the affected NVIDIA host module
   and portal packages in a signed repository. Rebuild and verify the ISO,
   repeat the clean install and test rapid logout. Qualify physical USB
   boot separately from QEMU's CPU-affinity workaround. Test Wi-Fi,
   Bluetooth audio and suspend on the reference workstation.
2. **Make placement visible before starting a guest.** Extend the existing
   [vm-bhyve planner](https://github.com/sh4un-dot-com/vm-bhyve) and
   [host controls](usr.sbin/bsdinstall/desktop/README.md#high-performance-guests-and-resource-placement).
   Show physical cores and SMT siblings, shared caches, NUMA preferences,
   wired memory and ARC headroom, I/O workers, device owners and interrupt
   affinity in one plan. Explain conflicts and what the host retains.
   Recheck reservations at launch and restore temporary assignments on
   failure. A vCPU pin alone still permits host activity on that CPU.
3. **Compare placement policies.** Start with Interactive for the desktop,
   Performance for throughput and Deterministic for a bounded set of
   latency-sensitive guests. Use the existing scheduler and change one
   control at a time. Record p99, p99.9, p99.99, maximum and deadline misses
   at idle and under simultaneous graphics, network, disk and backup load.
   Investigate a scheduler change only when traces attribute a repeatable
   delay to scheduling.
4. **Share management across Core and Workstation.** Begin Adamanium
   Control with read-only inventory, capability discovery and a placement
   preview. Reuse the same backend for CLI and Plasma. For changes, require
   explicit authorization, revalidate ownership, record the result and
   expose recovery actions. Add a remote API only after defining its
   permissions, authentication, audit records and version compatibility.
5. **Prove recovery.** Update an inactive ZFS boot environment, boot it,
   check management access and return to the previous environment after
   an induced failure. Restore a VM disk to a clone and verify its data.
   Record whether the guest was quiesced. A disk snapshot excludes live
   CPU, memory and assigned-device state.

## Design boundaries

- **Guest I/O.** Offer VirtIO on a bridge, opt-in netmap/VALE, and
  direct assignment of qualified PCI functions or SR-IOV VFs. Preserve a
  management connection. Surface reset, isolation, migration and snapshot
  restrictions before granting a device. A passed-through GPU needs a
  separate host display path.
- **Desktop.** Use the same guest identity in the launcher, VM Center,
  tray, console and workspace controls. Show launch progress, unavailable
  devices and a way back to the host. Measure direct display output,
  shared-memory presentation and streaming independently.
- **Storage and memory.** Use OpenZFS ARC with admission limits. Protect
  the host reserve and DMA-wired guests under memory pressure. Compare
  zvol and file-backed storage, flush behavior and restore times before
  changing defaults. Keep a verified independent backup.
- **Applications.** Use FreeBSD packages and jails for native workloads,
  LinuxBox for compatible userland applications and full guests for
  workloads that need a different kernel or a native GPU driver.
- **Later work.** Evaluate live migration, failover, confidential VMs
  and accelerated virtual graphics separately. Start migration with a
  virtual-device-only guest. Require fencing, quorum and verified restore
  procedures before automatic cross-host restart.

## How to judge progress

The [performance targets](usr.sbin/bsdinstall/desktop/PERFORMANCE.md#proposed-adamanium-targets)
are engineering goals. Publish results per hardware and software combination,
including regressions. Compare native Linux on the same hardware with
stock bhyve and this fork first. Add KVM/Proxmox, ESXi and Xen runs where
the hardware, guest image, device path and workload can be matched.

For each reference machine, record board and firmware, CPU and memory
topology, GPU and USB controller IDs, NIC and radio revisions, storage,
display and input path, driver versions, source revisions and test logs.
Qualify each workload independently. A successful boot, a synthetic
radio test or a nested VM run alone cannot qualify a hardware model.
