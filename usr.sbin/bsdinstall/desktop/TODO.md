# Desktop host development checklist

Checked items have an implementation in this source tree or an integrated
Ports/base-system component. The validation lists track the hardware and guest
results required before declaring the workstation production-ready.

## Bhyve devices and latency

- [x] Modern VirtIO PCI split-ring transport and VirtIO input, including
  absolute axes, event report delivery and exclusive evdev ownership.
- [x] PCI passthrough ownership tracking, DMA gating, idle device reset,
  PCIe link reset checks, and device recovery journal.
- [x] Launch and recover exclusive GPU + USB controller profiles, including
  guest reboot handling, ZFS snapshots and existing jails.
- [x] Independent VM profiles can run concurrently, including disjoint
  passthrough devices and jails. Per-VM locks, a serialized reservation journal
  and recovery by name protect shared devices and arbitrary host hooks.
- [x] Modern VirtIO block, per-queue MSI-X, configurable 1–16 request queues
  and I/O workers, event indexes, accurate completion lengths, discard and
  flush ordering across request queues, drain outstanding I/O on reset.
- [x] Modern VirtIO network transport, event-index notification suppression,
  bounded packet batches, split headers, merged RX buffers, queue fault
  handling, reset synchronization and optional direct TAP receive.
- [x] Expose the GPU's allocated Resizable BAR size through a read-only
  PCIe capability. Add idle PPT interrupt affinity and profile restoration
  of the previous IRQ placement.
- [ ] VirtIO network multiqueue/RSS with independently scheduled backend
  queues, zero-copy host networking where supported, and measured adaptive
  interrupt moderation.
- [ ] IOMMU-backed device interrupt remapping into posted interrupt
  descriptors where hardware permits it. Measure the existing APICv/AVIC
  fast paths first. Investigate safe write-combining of discrete GPU
  framebuffer apertures with validated guest PAT attributes.
- [ ] Generic single USB device assignment independent of controller
  ownership. Integrate asynchronous USB transfers into xHCI emulation,
  including configuration, alternate settings, hotplug, cancellation,
  interrupts and isochronous streams. Preserve endpoint timing and ordering.
- [ ] GPU-specific reset paths for NVIDIA Ampere and newer architectures,
  including FLR support where exposed, power-state and firmware recovery,
  multifunction devices and repeated VM termination without host reboot.
- [ ] Accelerated VirtIO GPU for lightweight guests. Implement resource
  mapping, rendering/presentation, scanout, fences and guest-driver protocols
  before selecting a shared renderer backend.
- [ ] Low-latency shared framebuffer/presentation integration with Linux and
  Windows guest agents, monitor-input switching and audio routing.
- [ ] End-to-end GPU, USB and interrupt latency measurement against native
  execution. Measure frame pacing (median, p95 and p99), input-to-present
  latency, PCIe throughput and VR missed frames during sustained load.

## CPU, memory, storage and resource management

- [x] Preserve guest vCPU topology and automatically place virtual core
  threads on physical sibling groups with configurable host core headroom.
- [x] Affinity for the bhyve event loop and device workers using the reserved
  host cores. Automatic placement avoids CPUs pinned by active profiles.
- [x] Admission check for guest allocation plus host memory headroom,
  including free/inactive pages and bounded evictable ZFS ARC estimates.
- [x] Serialize root launches with a memory reserve through memory setup,
  accounting for completed wired allocations by earlier guests.
- [x] Adjustable disk parallelism and prefetch ordering for SSD/HDD workloads.
- [x] Use bhyve's wired guest memory, CPU affinity and host/guest NUMA policy
  infrastructure for exclusive passthrough profiles.
- [x] Coalesce contiguous wired guest memory for IOMMU mappings and implement
  capability-gated Intel VT-d 2 MiB/1 GiB pages, including partial-page
  demotion and teardown. Correct AMD-Vi mapping ranges and page-table depth.
- [x] Bounded per-disk read working-set tracker and ARC warming utility with
  byte/rate budgets, ZFS dataset checks, host/guest memory headroom and
  coordination with memory admission.
- [ ] Host resource broker coordinating multiple VMs, jails and desktop
  workloads. Track admission/reservations for concurrent starts, per-domain
  memory pressure, CPU ownership/topology, and I/O prioritization.
- [ ] NUMA-local memory placement for automatically pinned guests, huge-page
  coverage in guest CPU mappings and AMD-Vi large-page mappings.
- [ ] VirtIO ballooning / memory reclaim for compatible non-DMA guests.
  Negotiate page reporting and protect every active passthrough DMA mapping.
- [ ] Compare ZFS ARC pressure, guest cache behavior, zvol and image I/O,
  discard, crash consistency, queue depth, and host responsiveness under
  multi-VM workloads. Determine defaults from benchmark results.

## Suspend and resume

- [x] Correctly report firmware sleep failures and cancellation.
- [x] Preserve failed device suspend state for explicit resume retry and
  report driver resume errors. Keep failed PCI legacy interrupts disabled.
- [x] Desktop suspend/resume diagnostics and Wi-Fi reassociation hook.
- [x] Expose hardware-supported firmware hibernate through desktopctl.
- [ ] Validate S3 and suspend-to-idle on target firmware, including repeated
  cycles, GPU display/USB restore, Wi-Fi, Bluetooth, audio and VMM operation.
- [ ] Implement software suspend-to-disk (S4OS). Add a kernel image writer and
  loader restore path, coordinated process/filesystem/CPU and device freeze,
  DMA/IOMMU quiescing, reserved restore pages and a boot-time resume handshake.
  Use separate hibernation storage with capacity checks, integrity validation,
  protected saved memory and atomic image validity. Test cancellation, power
  loss, stale/incompatible kernel images and restoration of failed devices.
- [ ] Support a VM-aware host sleep workflow that safely quiesces or suspends
  guests and restores device ownership after waking. Active passthrough VM
  sleep remains subject to the PPT driver veto.

## Desktop installation and hardware management

- [x] Default desktop profile in interactive amd64/aarch64 installation with
  sudo, wheel policy, GPU driver selection, Plasma and SDDM.
- [x] Dark Plasma defaults and user-session theme initialization.
- [x] PipeWire session initialization with WirePlumber, native OSS backend,
  PulseAudio compatibility and desktop portal packages.
- [x] Per-runtime audio startup lock, supervised session audio processes,
  restart on process exit, and configurable live PipeWire graph quantum.
- [x] Existing Wi-Fi management GUI, resume reassociation, status and
  scan controls, bounded interface-specific scan completion and HE/EHT/6 GHz
  and HaLow information element decoding.
- [x] Native Bluetooth scan/selection and pairing launcher, corrected HID
  configuration detection and safer descriptor/config publication.
- [x] Bluetooth version recognition through Core 7.0, extended controller
  feature queries, legacy and extended LE scans, coded PHY option, bounded
  command/scan waits and length-checked advertising decoders.
- [x] Native Vulkan tools, current ABI-compatible desktop package selection,
  package update/upgrade with ZFS boot environment support, and CachyOS
  guest installation script for Steam, Proton and Vulkan measurement tools.
- [x] Default MeshCore CLI, Reticulum, Wireshark, serial tools and isolated
  Meshtastic CLI launcher, plus serial access via the dialer group.
- [x] Dedicated Linux radio gateway profile, private Ethernet bridge
  provisioning and NetworkManager-based routed guest connectivity.
- [ ] Complete native HE (Wi-Fi 6), 6 GHz (Wi-Fi 6E), EHT (Wi-Fi 7), MLO
  and S1G (HaLow) support in net80211 and LinuxKPI with regulatory, channel,
  rate, authentication, aggregation and driver validation.
- [x] GEOM partition management GUI with disk layout, free extents and
  authenticated GPT create/add/grow/delete/empty-table operations.
- [x] Authenticated native UFS/FAT32 creation and UFS filesystem expansion
  for inactive partitions, with geometry and identity revalidation.
- [ ] Wireless roaming, captive portals, connection credential management,
  WPA3 and multi-adapter selection validation across supported Wi-Fi drivers.
- [ ] Bluetooth SMP/GATT, HID over GATT, Secure Simple Pairing, LE Audio,
  Bluetooth 7.0 higher-rate PHY and connection feature integration, audio
  codecs, DualSense full features and reliable reconnect on wake.
- [ ] Audio backend testing and improvements for USB audio, multiple channels,
  low-period real-time graphs, JACK, microphone, Bluetooth and screen capture.
- [ ] Add additional filesystems, shrinking, partition-table backup/restore
  and partition movement to Disk Manager using native filesystem tools and GEOM.
- [ ] Integrate profile selection, active VM status, device recovery, display
  input and hardware metrics with a native graphical workspace switcher.

## Linux application integration

- [x] LinuxBox supports native Linux ABI, Debian Linux jail creation,
  configurable jail and SSH/VM backends, package-manager dispatch, local Linux
  archive transfer, CLI launch and application menu shortcuts.
- [x] On-demand startup of configured bhyve profiles and SSH readiness checks.
- [ ] Provision/configure Fedora and CachyOS VMs, Debian VNET jails and
  application-specific Linux userlands with storage and network isolation.
- [ ] Guest agent for file/clipboard integration and native-feeling GUI
  surfaces for LinuxBox VM applications.
- [ ] Validate proprietary applications and Linux compatibility gaps
  (system calls, ioctl interfaces, namespaces, sandboxing, graphics and IPC).
- [ ] Validate native Vulkan for host applications and current Linux Steam,
  Proton and Vulkan drivers inside CachyOS against the guest kernel versions.
  Track upstream releases and measure reproducible guest graphics regressions.
- [ ] Measure Satmux for TCP downloads and development on an actual
  high-delay link. Keep latency-sensitive guest game traffic on the direct path.

## Acceptance and verification

- [x] Cross-build amd64 FreeBSD bhyve, vmm.ko, changed ACPI/PCI/bus objects,
  Bluetooth parser and bhyve regression test executables. Compile the
  snapshot-enabled VirtIO and block code paths.
- [x] Run the VirtIO input and block transport tests and block scheduler
  tests with address and undefined-behavior sanitizers using host ABI shims.
  Exercise the Intel IOMMU mapping algorithm, demotion, overlap, and cleanup
  with mocked page-table allocation and translation.
- [x] Exercise mocked hardware profile recovery, concurrent independent
  guests, physical-core placement, memory admission/locking, installer
  staging, Bluetooth pairing, LinuxBox, and PipeWire session supervision.
- [x] Exercise Disk Manager geometry and operation validation and render
  the Qt interface using synthetic GEOM data.
- [x] Cross-build the modern VirtIO network frontend, updated PCI passthrough
  and VMM module, HCI/socket modules, hccontrol and ifconfig. Compile the
  snapshot-enabled network, block and VirtIO transport objects.
- [x] Run sanitizer-backed VirtIO network split-header, merged RX,
  receive-buffer starvation, malformed descriptor and feature-rejection
  tests, plus read working-set counter tests. Exercise mocked Bluetooth
  and wireless element lengths and Resizable BAR capability filtering.
- [x] Verify cached-read ranking and budget limits using mock ZFS/VM counters,
  including read-only disk access. Exercise disjoint PCI profiles, duplicate
  ownership rejection, independent recovery and desktop package selection.

- [ ] Boot and install an amd64 desktop image from this source tree on actual
  FreeBSD hardware with the selected GPU driver and package repository.
- [ ] Boot CachyOS, Fedora and Debian guests with the modern VirtIO transport
  and verify storage, network, USB/HID, audio and GPU driver operation. Verify
  Windows 11 and OpenBSD with compatible guest drivers and firmware settings.
- [ ] Test the target NVIDIA GPU and dedicated USB controller through at
  least 100 start/stop/reboot/crash-recovery cycles and validate IOMMU isolation.
- [ ] Benchmark the same GPU, CPU, disk and input devices natively on Linux
  and in bhyve with matching settings. Compare tail latency and frame times.
- [ ] Test parallel storage requests with fio, filesystem integrity and
  power-loss recovery. Exercise guest queue resets and both VirtIO transports.
- [ ] Compare host desktop responsiveness and ZFS ARC reclaim during wired
  memory allocation and running gaming/development guests.
- [ ] Exercise at least 100 S3/suspend-to-idle cycles and test failed driver
  recovery, network reconnect and next guest launch after resume.
- [ ] Exercise Quest VR headset, DualSense, joysticks, SpaceMouse, webcams,
  USB sound and Bluetooth devices on the host or in the passthrough guest.
- [ ] Verify desktop login, sudo, dark theme, PipeWire audio/video, Bluetooth,
  Wi-Fi, LinuxBox application launch and Disk Manager on installed FreeBSD.
- [ ] Validate simultaneous CachyOS GPU passthrough and Linux radio gateway
  passthrough with independent devices. Test modern Wi-Fi modes, HaLow, BLE,
  MeshCore, Meshtastic, Reticulum and Wireshark using real supported radios.
