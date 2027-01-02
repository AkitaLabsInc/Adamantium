# Adamantium product direction

**Adamantium Workstation is the flagship and the default interactive install.**
Akita Labs Inc. publishes Adamantium. The [desktop tour](docs/README.md)
shows how to check the installed version, explore the default desktop and
open the [offline guide](usr.sbin/bsdinstall/desktop/HELP.md). Choose a
look under **Workstation Settings → Appearance**. Ten themes and five icon styles
ship on the image. New accounts start with **Original**, the Veil wallpaper,
graphite and copper colors and Studio icons. Core shares the
same management and storage tools for hosts without a display.

The Workstation milestone is to launch CachyOS from Plasma, play on a
dedicated GPU and USB controller, then return to a responsive desktop.
Steam, Proton and the NVIDIA guest driver run in CachyOS.
Shaun Ollivierre made [crash recovery](docs/ENGINEERING.md#test-device-recovery-after-a-guest-crash)
part of the [acceptance criteria for GPU passthrough](share/examples/bhyve/README.profile).
If the guest crashes, the host must keep its own display, input and
network access and be able to reclaim the assigned devices.

The [release record](tools/regression/bsdinstall/VALIDATION.md#r42-private-workstation-preview) describes
what has passed. The [engineering checklist](usr.sbin/bsdinstall/desktop/TODO.md)
tracks outstanding work. R42 is a private amd64 preview for isolated
testing. Both Workstation profiles include the [Falkon browser](usr.sbin/bsdinstall/desktop/README.md#web-browser).
Workstation also offers five optional [Akita Labs apps](usr.sbin/bsdinstall/desktop/README.md#akita-labs-applications)
from the ISO. Akita Labs Inc. licenses the bundled apps for
[evaluation on Adamantium](usr.sbin/bsdinstall/desktop/AKITA-EVALUATION.txt).
Keep this image local because it includes a private NVIDIA package.

The [engineering roadmap reconciliation](tools/adamantium/ROADMAP.md)
identifies the 56 phase tasks and the evidence available in this tree.
The [identity record](tools/adamantium/NAMING.md) covers the corrected
name, artwork, installed commands and compatibility with earlier tests.

## Installation profiles

| Profile | Intended installation | First acceptance test |
| --- | --- | --- |
| **Core** | The headless installer uses the manager's `install-core` target and the same CLI, VM configuration and workload policy as Workstation. | Boot without a display, import a Workstation guest definition, start it from a console, recover it and measure idle memory and startup time. |
| **Workstation** | Adamantium with ZFS, bhyve, jails, Plasma 6 and the companion VM manager. Prefer Wayland on qualified graphics hardware. Keep the LTS X11 fallback for the generic framebuffer. | Install offline, sign in twice, authorize a VM action, run a guest under load and recover from guest failure without losing host access. |
| **Edge** | Minimal, board-specific selection of drivers, services, jails and optional virtualization. | Name a reference board and its storage and network devices. Test power loss, unattended boot and recovery before adding another platform. |

The installer defaults to **Workstation** and offers **Base** and **Plasma LTS**, plus
[Core](usr.sbin/bsdinstall/desktop/README.md#headless-core) when the companion
manager sources are present. Core shares installation media with Workstation.
Edge still needs a reference device. Installation profiles are separate
from runtime workspaces such as Gaming and Development.

## Implementation and validation

| Area | Implemented | Next verification |
| --- | --- | --- |
| Placement | [Adamantium Control](usr.sbin/bsdinstall/desktop/README.md#adamantium-control) plans around physical cores, IRQ masks, cache groups, NUMA memory, PCI locality and ARC headroom. The launch broker checks optional cache, IRQ and device constraints. | Compare the applied guest and I/O affinities under load on physical hardware. |
| Management | Plasma and `adamantiumctl` share local commands. The CLI delegates VM actions and workspace planning to vm-bhyve. | Test the installed Plasma page with real Polkit prompts. Keep browser access deferred until the remote authorization and audit design is reviewed. |
| Qualification | The [Workstation matrix](share/examples/bhyve/README.profile) links Wi-Fi delivery and guest recovery evidence to the same installation and kernel build. | Complete the physical test runs, including the 100 CachyOS GPU and USB cycles and native latency comparisons. |
| Updates | [Transactional Ports updates](usr.sbin/bsdinstall/desktop/README.md#transactional-ports-updates) use an inactive ZFS clone, a temporary jail and an explicit one-boot trial. | Exercise driver updates and independent guest disk restore on target hardware. |
| Core | The [installer regression](tools/regression/bsdinstall/README.md#headless-core-and-zfs-recovery) runs offline on an isolated KVM disk. | Repeat the offline installation and boot environment tests on a spare physical host. |

## Release base

The [release workflow](tools/adamantium/RELEASING.md) maps Adamantium
versions to FreeBSD, Ports and package inputs. It covers upstream review,
branding, the proposed release calendar and promotion checks. The current private preview is **0.1.0-dev.42 (R42)**.
The first mapped preview was **0.1.0-dev.14**. R12 and R13 retain their original IDs.

Keep the current **16.0-CURRENT** implementation as the development and
regression reference. The [15.2-RELEASE candidate](tools/adamantium/RELEASE_BASE.md)
now has an authenticated source tag, exact Ports, firmware and module
inputs, a fresh-worker checksum verification and a native Core test.
The standalone VMM backport also passed the CachyOS SMP, memory, disk and
network smoke test. The [integration ledger](tools/adamantium/backport-15.2.json)
identifies 53 conflicting paths in the complete development delta.
Resolve those paths, rebuild world, kernel, packages and media against the
selected ABI, and repeat the compatibility tests before release approval.

The single-queue examples in the proposal describe the stock 15.2 tree.
This fork already implements opt-in multiqueue in
[virtio-net](usr.sbin/bhyve/pci_virtio_net.c) and
[virtio-blk](usr.sbin/bhyve/pci_virtio_block.c). Preserve those changes
in any backport. The next question is which queue, worker and interrupt
placements improve tail latency on each machine.

## Next engineering and validation work

1. **Qualify Core media on the selected release line.** Review the source
   inventory, lock the upstream and Ports inputs, rebuild and verify the
   image, then repeat installation and recovery. Workstation qualification
   also needs the corrected NVIDIA host module and portal packages, rapid
   logout tests, physical USB boot, Wi-Fi, Bluetooth audio and suspend.
2. **Verify placement under load.** Compare the [vm-bhyve planner](https://github.com/sh4un-dot-com/vm-bhyve)
   and [host preview](usr.sbin/bsdinstall/desktop/README.md#adamantium-control)
   with the actual vCPU and I/O worker masks, IRQ distribution, NUMA memory
   use and PCI owners. Exercise cancellation, launch failure and cleanup.
   A vCPU pin alone still permits host activity on that CPU.
3. **Compare placement policies.** Start with Interactive for the desktop,
   Performance for throughput and Deterministic for a bounded set of
   latency-sensitive guests. Use the existing scheduler and change one
   control at a time. Record p99, p99.9, p99.99, maximum and deadline misses
   at idle and under simultaneous graphics, network, disk and backup load.
   Investigate a scheduler change only when traces attribute a repeatable
   delay to scheduling.
4. **Verify management across Core and Workstation.** Run the same VM
   definition and workload policy on both installations. Exercise expired
   authorization and stale plans in Plasma. Define permissions, authentication,
   audit records and version compatibility before adding browser access.
5. **Prove recovery with workstation packages.** Repeat the [Core trial and
   rollback](tools/regression/bsdinstall/VALIDATION.md#core-and-adamantium-control-on-december-22)
   with drivers and a graphical login. Test independent recovery of the
   base system and EFI partition. Restore a VM disk to a clone and verify
   its data. Record whether the guest was quiesced. A disk snapshot excludes
   live CPU, memory and assigned-device state.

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
- **Guest migration.** Qualify the [experimental RAM pre-copy path](docs/VIRTUALIZATION.md)
  with virtual devices and a persistent guest connection. Measure downtime
  through final restore. Require fencing, quorum and verified recovery
  before unattended failover. Evaluate confidential VMs and accelerated
  virtual graphics separately.

## How to judge progress

The [performance targets](usr.sbin/bsdinstall/desktop/PERFORMANCE.md#proposed-adamantium-targets)
are engineering goals. Publish results per hardware and software combination,
including regressions. Compare native Linux on the same hardware with
stock bhyve and this fork first. Add KVM/Proxmox, ESXi and Xen runs where
the hardware, guest image, device path and workload can be matched.

For each reference machine, record board and firmware, CPU and memory
topology, GPU and USB controller IDs, NIC and radio revisions, storage,
display and input path, driver versions, source revisions and test logs.
Qualify each workload independently. A successful boot, a synthetic
radio test or a nested VM run alone cannot qualify a hardware model.
