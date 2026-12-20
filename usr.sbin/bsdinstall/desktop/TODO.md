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
- [x] Independent ordinary VM profiles can run concurrently with each other
  and with an exclusive passthrough guest. Per-VM locks and recovery journals
  prevent duplicate starts and support recovery by name.
- [x] Modern VirtIO block, per-queue MSI-X, configurable 1–16 request queues
  and I/O workers, event indexes, accurate completion lengths, discard and
  flush ordering across request queues, drain outstanding I/O on reset.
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
- [x] Existing Wi-Fi management GUI, resume reassociation and diagnostics.
- [x] Native Bluetooth scan/selection and pairing launcher, corrected HID
  configuration detection and safer descriptor/config publication.
- [x] Vulkan tools, Linux Steam launcher, Wine Proton, current ABI-compatible
  package selection, package update/upgrade with ZFS boot environment support.
- [x] GEOM partition management GUI with disk layout, free extents and
  authenticated GPT create/add/grow/delete/empty-table operations.
- [x] Authenticated native UFS/FAT32 creation and UFS filesystem expansion
  for inactive partitions, with geometry and identity revalidation.
- [ ] Wireless roaming, captive portals, connection credential management,
  WPA3 and multi-adapter selection validation across supported Wi-Fi drivers.
- [ ] Bluetooth BLE/GATT, HID over GATT, Secure Simple Pairing, audio codecs,
  hands-free audio, DualSense full features and reliable reconnect on wake.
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
- [ ] Validate native Vulkan drivers, Linux Steam and Proton releases against
  compatible ports and kernel versions. Track upstream releases and add
  reproducible driver/guest graphics regression testing.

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
