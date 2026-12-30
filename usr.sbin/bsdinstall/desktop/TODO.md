# Workstation engineering checklist

**Isolated testing only.** R9, R10 and R24 are withdrawn. Use the
[validation record](../../../tools/regression/bsdinstall/VALIDATION.md)
for results by build, including historical R11 checks. A checked entry records the
specific implementation or test described. Hardware and end-to-end results
remain open until someone runs them on the target system.

## Workstation settings after R26

- [x] Register networking, device and Workstation controls in System
  Settings. Exercise DHCP, manual IPv4, DNS and a simulated WPA2 station.
- [x] Print a PDF to an emulated IPP Everywhere printer as a desktop user
  and compare the received text. Mount and unmount a virtual FAT USB drive
  through the desktop storage service.
- [x] Start with Original and offer nine additional themes and five icon styles through Workstation Settings → Appearance.
  Adapt System Monitor pages to the sensors reported by the host.
- [x] Group open windows and child processes in System Monitor. Verify
  live readings, search, sorting, activation and History on Plasma LTS.
- [x] Add a VPN and DNS panel and matching `adam network` operations.
  Verify an MTU change, WireGuard handshake, OpenVPN certificate login,
  six encrypted DNS configurations and automatic rollback in a guest.
- [x] Add transparent IPv4 Tor routing with `ipfw`, local Tor DNS and
  TransPort listeners, conflict checks, rollback and boot reapply. Add
  per-VM Tor routing on an isolated private `torvms` switch with static
  addressing and NIC/switch restoration. Cover desktop and VM Manager
  actions in unit and UI regression tests.
- [ ] Verify transparent Tor routing, per-VM Tor routing for multiple
  guests, conflict refusal and reboot reapply on a physical FreeBSD
  workstation with the Tor package.
- [x] Add optional Mullvad VPN status, daemon, account, connection,
  lockdown and auto-connect controls with standard-input-only login.
  Verify admin allowlisting and argument rejection in desktop tests.
- [ ] Exercise Mullvad login, connection, package update display and
  Tor conflict handling on a physical host with the package installed.
- [x] Add unprivileged GnuPG key inventory, key generation, public-key
  import/export and confirmed deletion, including packaging tests.
  Exercise a real GnuPG 2.4 generate/export/delete lifecycle in a
  temporary home directory.
- [ ] Exercise GnuPG key creation, import/export and deletion through
  the Workstation Settings UI on a FreeBSD workstation.
- [x] Install the new desktop modules and Tor boot service, enable
  `adamantium_tor`, and require them in desktop package and ISO checks.
- [x] Add Alpine, Fedora Silverblue, Nobara and SteamOS to vm-bhyve.
  Resolve the three online catalogues and boot Alpine media in QEMU.
- [ ] Install all four guests on bhyve. Verify the SteamOS recovery drive,
  target disk selection and first boot with supported graphics hardware.
- [x] Verify the fresh offline package sets with a signed Waypipe
  supplement. Install and check Bash and sudo on Core without a network.
- [x] Verify Plasma shell exit before X11 teardown on two direct
  power-offs. Check normal logout to the SDDM greeter separately.
- [x] Include an active KDE configuration migration in the shutdown
  grace period. Check for new cores after an early power-off.
- [x] Stop the same-session KDE authorization agent before X teardown.
  Verify the first-login shutdown log and check for per-process cores.
- [ ] Repeat power-off under load on slow hardware. Check the shared
  shutdown timeout and retain per-process cores for any recurring faults.
- [ ] Build fresh offline media, install both Plasma profiles and verify
  the Settings panels, application list and History on each. Qualify the
  exact NVIDIA module before promoting the image.
- [ ] Test USB and network printers, physical Wi-Fi, webcam capture,
  photo import, SD readers and read/write/eject on FAT, exFAT and NTFS
  removable media. Check recovery after reconnect and suspend.

## R26 candidate

- [x] Include the USB reset and ELF core fixes in a private Workstation
  candidate. Verify identical live and installed kernel, VMM, Linux,
  NTSync and bhyve binaries and exercise the installer on BIOS and UEFI.
- [x] Boot an 8 GiB emulated USB device using both automatic discovery
  and explicit priority. Verify GPT, both boot partitions and the bundle.
- [x] Complete Core update trial, fallback, confirmation and rollback.
  Boot the branded loader with the theme enabled, disabled and removed.
- [x] Avoid blocking desktop input on a busy workspace file. Coalesce
  high-resolution wheel events and release held keys and buttons when
  the GPU display disappears.
- [x] Remove the gaming profile's latency marker during recovery.
  Reject incomplete PCI inventories and unavailable prebound devices.
  Distinguish the Venus driver from a directly assigned NVIDIA GPU.
- [x] Run simultaneous VM windows at 1080p and 4K. Verify the installed
  Linux AppImage launcher at 1440p, four Debian boots with dual xHCI and
  recovery of all four guest disks across two simultaneous ZFS workloads.
- [ ] Investigate the 237 ms peak key response at 4K with guest paint and
  host scheduling traces. Retain both fresh and reused drawing buffers.
- [ ] Reproduce the Q35 OVMF stall before the host loader. Compare the
  same test payload on SATA and VirtIO SCSI and retain failures.
- [ ] Qualify the [R26 candidate](../../../tools/regression/bsdinstall/VALIDATION.md#r26-private-workstation-candidate)
  on physical hardware. Check driver recovery, Wi-Fi, Bluetooth, audio,
  storage, graphics and input latency. Keep the physical acceptance report
  separate from the VM results.

## R25 test priorities

- [x] Show firmware, USB, graphics, wireless, VM ownership and Linux
  runtime checks in [Workstation Settings](../../../docs/images/hardware.png).
  Identify software rendering and check Linux GPU availability separately.
- [x] Test the R25 installer with BIOS and UEFI on two emulated chipsets.
  Check Wi-Fi recovery, Bluetooth ATT and LinuxBox VNET jail teardown in
  disposable guests. Verify the unprivileged view of PCI controller handoffs.
- [x] Keep the xHCI tablet attached on i440FX UEFI by using VirtIO SCSI
  for the installer CD. Verify ten loader starts and three installer boots.
- [ ] Isolate the intermittent OVMF stall with an IDE CD, also seen without USB.
- [ ] Check real chipsets, Wi-Fi, Bluetooth, LE Audio and passthrough under
  load. Verify Proton rendering and input with a physical GPU and a game.
- [x] Back up individual ZFS snapshots to a second pool, retry without
  duplicating a snapshot and send later changes incrementally. Recover
  two generations, a volume and locked encrypted data with the source offline.
- [x] Exercise native Linux commands and Type 2 AppImages in Workstation.
  Check shared storage, damage detection, launch timings and cold and
  cached X11 windows with keyboard input in Plasma.
- [x] Retest two Debian reboot and shutdown cycles with dual xHCI and
  independent LinuxBox service state.
- [x] Verify retry and recovery after a destination quota failure and an
  incomplete incremental receive on disposable pools.
- [ ] Exercise recovery on separate physical storage. Test physical
  device loss and a full pool. Evaluate opt-in scheduling and
  retention without removing the last common incremental base.
- [x] Check Flatpak sandbox metadata, session bus and OpenURI portal in
  LinuxBox. Require a graphical VM profile before adding a desktop shortcut.
- [ ] Test representative third-party AppImages, accelerated applications
  and VM-hosted Flatpaks on physical graphics hardware.
- [x] Fix the R24 VM profile launch failure under FreeBSD sh. Exercise
  preflight with and without the runner lock and verify that bhyve
  receives the expected VM name without inheriting that lock.
- [x] Install R25 Core and Workstation on fresh virtual disks. Exercise
  the installed profile launcher, Linux block and network I/O, signed
  application trials, automatic fallback and explicit rollback on Core.
- [x] Run two CachyOS windows together on the R25 desktop at 1080p and
  4K. Verify independent input, both guest exits and logout to SDDM.
- [x] Service input during large RFB updates and bound temporary storage
  for full-width frames. Record the [decoder measurements](PERFORMANCE.md#compressed-console-updates-in-r24).
- [x] Skip unchanged console bands and compare sparse and busy updates in
  the [RFB benchmark](../../../tools/regression/bsdinstall/VALIDATION.md#console-performance-and-gaming-checks).
- [x] Report agent and bhyve shutdown results independently for both
  windows. Retain early Debian warnings across serial reconnects.
- [x] Require matching VM and PCI identities across all three recovery
  modes. Check ownership during assignment and reset state on return.
- [x] Check the Wi-Fi handoff at the deadline and avoid forcing a stale
  access point after another roam. Exercise both cases with a test double.
- [x] Reproduce writes through stale firmware endpoint mappings during
  xHCI reset. Fix reset, verify the actual controller count and run
  eight patched Debian boots with two controllers and serial checks.
- [x] Reproduce the WITNESS process-tree to ZFS lock ordering in ELF
  core output. Verify both ABIs with 40 threads after releasing the lock.
- [x] Track guest paint progress in the idle watchdog, start both
  shutdown requests together and check serial output through exit.
  Exercise paired shutdown under concurrent VM load and at 4K.
- [x] Exercise snapshot rollback, clone isolation, sparse file reclaim
  and repair on a disposable ZFS mirror. Require verified root identity
  for destructive dataset changes and rollback.
- [x] Recheck concurrent Debian and Fedora balloon recovery and 20
  emulated VT-d controller returns on R25.
- [ ] Repeat with sustained physical storage pressure on a healthy host.
  Track power-off and lock warnings independently. Verify guest-issued
  discard through the full storage stack and compare input latency.
- [ ] Resolve the [remaining release risks](../../../tools/regression/bsdinstall/VALIDATION.md#post-r25-stability-checks).
  Repeat Debian startup and paired input trials on a physical host,
  complete the NVIDIA and USB recovery matrix and check Wi-Fi under
  load across roaming, sleep and resume.

## Workstation integration after R19

- [x] Add trusted x86-64 Type 2 AppImages to Quick Launch from a file,
  a drop or the file manager. Run through the Linux ABI. Verify that
  two imports share the same image and extraction, even after moving
  the source file. Reuse the open picker on warm launches.
- [x] Connect existing Linux VMs, list installed Flatpaks on demand
  and create per-app desktop and dock shortcuts. Run a sandboxed Flatpak
  and a local AppImage side by side and verify input in each window.
- [x] Retain disjoint console changes across updates, discard superseded
  tiles and check bounded batches against the complete framebuffer.
- [x] Compare nested Debian startup with one vCPU, one block queue
  and the standard configuration. Log actual Linux queue counts and
  preserve early failures and two vCPU samples for diagnosis.
- [x] Compare wired RAM and 4 KiB EPT mappings with two CPUs and two
  disk queues. Check the active settings in the disposable host.
- [x] Capture the kernel warning before the Debian allocator failure.
  Test VPID disabled and repeat four pairs with one active block queue.
- [x] Track the slowest matching key response from input through bhyve
  publication, the shared display reader and Qt. Reuse frame storage
  after the last consumer releases it.
- [x] Reject unsupported Linux namespace requests before creating a
  process. Test both x86 ABIs, ordinary threads and child processes.
- [x] Check the selected Flatpak sandbox on demand from Quick Launch
  and the command line using an unprivileged Linux VM account.
- [ ] Keep native Flatpak gated on actual Linux namespace, mount and
  sandbox support. Verify confinement and portal access before enabling
  native launches.
- [ ] Qualify third-party apps with dynamic dependencies, GPU acceleration,
  portals, file opening and audio on X11 and Wayland. Compare time to a
  usable window on matched physical systems. The current
  [measurements](PERFORMANCE.md#linux-application-startup) use a short
  command-line probe.
- [ ] Resolve the intermittent Debian failures. Compare the
  [repeated kernfs warning](../../../tools/regression/bsdinstall/VALIDATION.md#debian-memory-and-translation-tests)
  and subsequent allocator faults on bare metal. Track early udev
  timeouts and stalls after cloud configuration separately.
  Keep the original defaults until a change survives longer tests.

## R19 quick feature list

- [x] Pin a guest or exported Linux application to the Plasma dock.
- [x] Continue Working from Quick Launch with a clearable local history.
- [x] Save and restore guest window positions across display changes.
- [x] Open a Clean Copy through the verified cloud catalog deployment command.
- [x] Defer optional background work during interaction and show host health.
- [x] Show startup progress, reconnect and recovery actions.
- [x] Reduce repeated display copies and instrument input response.
- [x] Reuse verified packages and avoid a second manifest read.
- [x] Repeat nested Debian startup with and without PCID. Both paths have
  recorded failures. R19 passed six boots with PCID masked, then panicked
  on the third boot with PCID exposed.
- [ ] Verify cloud deployment, public key login and deletion with a networked ZFS host.
- [ ] Compare p99 and worst-case input under matched loads on real hardware.
- [ ] Verify NVIDIA unload and passthrough on a physical card.

## Release priorities

| Area | Next evidence needed |
| --- | --- |
| [Installer and login](#beta-release-readiness) | Repeat the interactive install on a spare disk and check login, authorization, portals, logout and a second login on X11 and Wayland. |
| [Devices and graphics](#bhyve-devices-and-latency) | Validate the privately packaged NVIDIA fix on hardware, complete physical reset cycles, verify Venus scanout and test USB, VR and real monitor switching. |
| [CPU, memory and storage](#cpu-memory-storage-and-resource-management) | Measure pressure and tail latency on a physical workstation. Repeat the [two-guest storage tests](PERFORMANCE.md#two-linux-guests-on-one-zfs-pool) before changing defaults. |
| [Power](#suspend-and-resume) | Validate wake, device restoration, image protection and interrupted transitions across storage controllers and firmware. |
| [Radios and audio](#desktop-installation-and-hardware-management) | Complete MLO and HaLow driver work. Validate physical 6 GHz, roaming, Bluetooth bonding, LE Audio and microphone reconnect. |
| [Linux applications](#linux-application-integration) | Validate Steam and Proton on the target drivers. Use a full Linux guest for applications that require Linux kernel services. |
| [Guest matrix](#acceptance-and-verification) | Resolve the intermittent nested Debian failure. Exercise installed guests and record native versus guest frame times, input and VR latency. |

Use the [regression procedures](../../../tools/regression/bsdinstall/README.md)
and [measurement protocol](PERFORMANCE.md#measurement-protocol) when
reporting results. Record the exact builds, device identities, setup and
failure logs.

## Adamantium milestones

The [roadmap](../../../ADAMANTIUM.md) and the
[56-task phase reconciliation](../../../tools/adamantium/ROADMAP.md)
prioritize a recoverable Core release and separately qualify Workstation.
These items track the shared platform work.

- [x] Correct the product spelling throughout the artwork, boot theme,
  CLI, installer and desktop. Verify the generated archive checksums.
- [x] Produce the reusable P0.01 source and build inventory and exercise
  it on a real checkout and fixtures. Retain review and release gates
  in the phase reconciliation.
- [x] Lock the signed FreeBSD 15.2 release revision, quarterly Ports tree,
  Core and firmware packages, native toolchain and stock ABI module
  candidates. Verify the [89 input artifacts](../../../tools/adamantium/core-15.2.lock.json)
  on clean worker checkouts and reject a modified artifact (P0.02).
- [x] Audit the development delta against 15.2 and record each patch,
  affected area and integration conflict in the
  [backport ledger](../../../tools/adamantium/backport-15.2.json).
- [x] Install the stock 15.2 packaged base and Core userspace, build the
  15.2 legacy CPUID backport in FreeBSD, boot the same CachyOS kernel that
  failed on stock bhyve, and restore the stock VMM module.
- [ ] Independently review P0.01 and P0.02, confirm Release ownership and
  approve the [candidate baseline](../../../tools/adamantium/RELEASE_BASE.md).
- [ ] Resolve the 53 conflicting paths on the supported release line and
  rebuild the complete fork against its pinned ABI. Retain upstream
  security fixes and repeat the source and guest compatibility tests.
- [ ] Resolve the pinned Workstation package closure and qualify the
  required Plasma, Qt, portal and out-of-tree kernel module builds.
- [x] On a disposable R11/Core child, stage the corrected Lua theme,
  exercise its video and serial menus, wait for autoboot, verify normal
  login, then disable and remove the theme and verify login again.
- [ ] Stage and remove the corrected Lua theme on rebuilt media.
  Verify its real video and serial menus through login (P1.02).

- [x] Check the current source against the proposed queue work. This fork
  already implements opt-in multiqueue for network and block devices.
- [x] Record periodic wake-up delay, missed periods, p99.99 and maximum.
  Exercise the collector on native CachyOS, FreeBSD under KVM and a
  CachyOS kernel under nested bhyve. Keep these runs separate.
- [ ] Compare pinned and unpinned vCPUs on a physical FreeBSD host.
  Measure tail latency with idle and busy siblings, then add desktop,
  storage, backup and network contention using the [same schedule](PERFORMANCE.md#periodic-wake-up-delay).
- [x] Add hardware inventory and placement previews to
  [Adamantium Control](README.md#adamantium-control). Check whole cores,
  shared caches, local memory, ARC headroom, IRQ masks and PCI ownership.
  Recheck optional cache, PCI and IRQ constraints during managed admission.
- [ ] Compare the actual vm-bhyve and I/O thread masks, IRQ delivery and
  physical device ownership with the preview under sustained load.
- [ ] Compare the fully integrated 15.2 and 16-CURRENT build lines. Verify
  matching kernel modules, bhyve interfaces, package ABI and installer
  assets. The initial stock 15.2 comparison is recorded in the release baseline.
- [x] Install [Core](README.md#headless-core) with the manager's
  `install-core` target. Test offline installation, normal console login,
  the vm-bhyve CLI and a nested CachyOS kernel with VirtIO multiqueue.
- [ ] Repeat Core installation on rebuilt media and a physical machine.
  Measure cold boot and idle memory. Test one installed guest definition
  on both profiles and restore its data from an independent backup.
- [x] Share inventory, placement, boot status and qualification between
  the CLI and Plasma. Test the authorization allowlist and UI offscreen.
- [ ] Test the installed Polkit prompts and stale state on Plasma.
  Define remote authorization, audit and compatibility before browser access.
- [x] Stage a signed test package in an inactive ZFS boot environment.
  Reject a failed clone, cancel a pending trial, verify automatic fallback
  after an unconfirmed boot, confirm a second trial and roll back on a
  [KVM disk](../../../tools/regression/bsdinstall/VALIDATION.md#core-and-adamantium-control-on-december-22).
- [x] Stage [Workstation application updates](../../../tools/regression/bsdinstall/VALIDATION.md#r23-workstation-update-checks)
  on the R23 test VM. Reject file conflicts and changed clones, verify
  fallback after a trial and keep platform packages out of the transaction.
- [x] Separate [Adamantium system notices and managed app updates](../../../tools/regression/bsdinstall/VALIDATION.md#adamantium-release-channels).
  Check the installed edition, channel and architecture, retire the stock
  upstream updater and require explicit app registration.
- [x] Verify the upstream updater exclusion check on the R24 live image
  and base distribution.
- [ ] Repeat the release service and managed application checks on both
  installed profiles before publication.
- [ ] Qualify reviewed kernel and matching module updates on hardware.
  Add a separately verified base system upgrade path.
- [x] Require secure Wi-Fi delivery, matching FreeBSD host evidence, an
  NVIDIA GPU and xHCI recovery, guest USB checks and strict timer results
  in the Workstation acceptance matrix. Reject a virtual host as evidence.
- [ ] Collect the complete physical matrix on the same kernel build.
  Keep Edge pending until a reference board is selected.

## Beta release readiness

- [x] Audit the Linux positional-read path against simultaneous descriptor
  replacement. Run 20,000 reads with a thread replacing the descriptor
  between a directory and a memfd. The previous kernel failed the
  regression. The corrected native FreeBSD kernel passes both Linux
  32-bit and 64-bit ABI tests.
- [x] Require a userland acknowledgement before entering sleep on the
  desktop profile. Exercise missing devd, a missing acknowledgement,
  stale PID preservation, and three repeated S3 wakes with NVMe writes
  and network restoration. Repeat software hibernation through poweroff
  and EFI restoration on a 4 KiB PCI NVMe namespace, preserving the live
  process and filesystem writes across two cycles.
- [x] Build the amd64 world with native Clang, LLD, development libraries,
  32-bit runtime, manual pages and the test suite enabled. Retain the
  external Linux-hosted compiler for the cross-build.
- [x] Resolve and bundle the two independent Plasma package profiles from
  the same signed Ports catalogue, checking every archive. Keep the
  current Dolphin package with current Plasma and supply the KDE
  Krusader file manager with Plasma LTS, whose KDE CLI tools conflict
  with Dolphin's current dependency. Reject future mixed-flavor
  dependency closures during release preparation.
- [x] Configure the firmware framebuffer before SDDM on hosts without
  DRM or a native NVIDIA device. Check Xorg's conflicting automatic probes
  on QEMU EFI VGA and use a single scfb device while preserving
  administrator graphics configurations and removing the generated
  fallback when an accelerated driver becomes available.
- [x] Match the installer account groups to the native sound-device
  permissions and initialize the installed Adamantium palette.
  The graphical preflight exposed audio devices restricted to the audio
  group and a missing first-login KDE defaults directory. Require
  actual OSS playback and capture nodes in the login regression.
- [x] Correct the system hierarchy so the desktop installer is an
  executable command. Support the previous directory layout during
  upgrades, propagate failures when logging through tee, and return
  diagnostic output from unattended installations without opening a
  terminal dialog. Verify the command's archive type and permissions.
- [x] Preserve the complete primary and backup GPT on amd64 hybrid
  installation media. Retain both El Torito boot entries and place the
  backup partition table after the ISO filesystem.
- [x] Verify the full offline test ISO, including all distribution
  checksums and the original signed desktop package repository. Exercise
  a fresh ZFS desktop installation, authenticated SDDM login, PipeWire
  and WirePlumber, the VM manager's session D-Bus interface, and native
  compiler and multilib execution. Repeat the installed bhyve and radio
  regression with the full release media. R11 passed the BIOS, UEFI and
  removable USB boot checks, all five distribution sets, 1,087 desktop
  archives and 53 firmware and bootstrap archives. The fresh ZFS desktop
  exposed real OSS playback and capture nodes, persisted the VM panel
  widget and passed password-authenticated sudo. The separate fresh UFS
  installation passed the nested CachyOS kernel, network and balloon tests.
- [x] Withdraw R9 after reproducing unrelated pool replacement, forced GELI
  detach and a missing primary ESP with a conflicting GPT label. Reject
  collisions and busy disks before partitioning. Track the created pool
  GUID and alternate root and fail on an EFI loader copy or mount error.
- [x] Verify selected local workstation sets before partitioning. Exercise
  missing, corrupt and duplicate manifest entries, a failed dataset creation
  and a retry in a disposable FreeBSD guest. Check the live installer, base
  archive and corresponding sources in the release verifier.
- [x] Remove the nested ISO mount that triggered the WITNESS isofs/ZFS
  lock order reversal. Stage the signed catalogue and packages on the
  target and run desktop package scripts in the target chroot. The R10
  draft used `pkg-static --rootdir` and installed the D-Bus activation
  helper with the wrong group. Check the helper's owner, group and mode,
  staging cleanup, and ConsoleKit activation after a real Plasma login.
- [x] Prepare a 16 GiB USB image from the R11 hybrid ISO, validate both
  GPT copies and reach the live installer under UEFI without a GEOM warning
  using both automatic discovery and an explicit boot index.
- [x] Exclude display devices bound to `ppt` and match the PCI vendor field
  exactly during automatic graphics selection.
- [x] Reproduce the KDE authorization agent fault on logout. Fail the
  regression for kernel crash messages even when SDDM returns normally.
- [x] Keep the packaged KDE Polkit agent out of X11 session management on
  Plasma LTS. Check graphical authorization and verify logout for a fresh
  home and an existing profile on [patched R11 test disks](../../../tools/regression/bsdinstall/VALIDATION.md#changes-after-r11).
- [x] Run a fresh ZFS installation with the updated installer scripts
  mounted over R11's live assets. Test automatic graphics selection, the
  generated X11 startup and logout hooks, and return to SDDM under KVM.
- [ ] Rebuild full media with these assets, verify the live files, base
  and source sets, and repeat the fresh install directly from that image.
- [x] Exercise a rebuilt 1.22.2 portal frontend across repeated Plasma LTS
  X11 logins and logouts. Check D-Bus owner continuity, the returning greeter
  and session logs. Flag older portals and the affected R11 NVIDIA binary
  during setup and reject them in `verify-desktop-iso.py --qualification`.
- [ ] Retest both profiles using complete signed packages. Investigate the
  separate `plasmashell` failure during rapid logout. Repeat on Wayland.
- [x] Isolate the pre-loader OVMF failure using a standalone EFI application.
  Exercise default discovery and explicit selection on xHCI with the
  [boot test scheduling workaround](../../../tools/regression/bsdinstall/README.md#removable-usb-boot).
- [ ] Qualify unrestricted xHCI with updated firmware and QEMU. Test
  physical USB firmware independently using both selection modes.
- [x] Reproduce NVIDIA duplicate lock and unload diagnostics. Exercise the
  [local 620.85.02 changes](../../../tools/tools/nvidia-witness/README.md)
  through 50 NVIDIA stack reloads with WITNESS enabled in a disposable VM.
- [x] Build a private pkg revision of the NVIDIA host driver. Verify
  package replacement, file integrity, stack unload and the old-media
  qualification failure with WITNESS enabled.
- [ ] Qualify a packaged host driver on physical hardware. Retain WITNESS
  logs through display startup, sleep, guest crashes and recovery.
- [x] Synchronize the current source with FreeBSD upstream main. Cross-build
  amd64 world with external Clang and the bundled toolchain disabled, plus
  GENERIC and the VMM, wireless, SDIO, USB and Bluetooth modules. Verify both
  EFI loader interpreters and the companion vm-bhyve workstation-native
  feature checks.
- [x] Inventory the available workstation radios and Linux baseline. Intel
  AX201/AX1650i PCI 8086:06f0 exposes Wi-Fi 6 on 2.4/5 GHz, and USB
  8087:0026 exposes Bluetooth Core 5.2 with LE and privacy capabilities.
  Scan on the idle WLAN interface while retaining the wired connection and
  connected Bluetooth peripheral. Select the corresponding Intel firmware
  packages through installer-integrated `fwget`, including a combined PCI/USB
  fixture executed with the native FreeBSD shell.
- [x] Pass the native FreeBSD KVM protocol regressions for secure Wi-Fi
  management frames, BLE bond reuse and private-address resolution, actual
  evdev HID delivery, connected HCI ISO and LC3 PCM exchange, configured CIG
  tracking, versioned native scan timing and a simulated multi-function
  LinuxKPI SDIO card. Run the desktop Python regressions on CachyOS, including
  Wi-Fi credential handling, LE Audio routes and the acceptance report evaluator.
- [x] Publish playback and capture LE Audio nodes in real PipeWire and
  WirePlumber, select them automatically and exchange nonzero PCM with
  application streams in an isolated local audio session.
- [x] Build the complete amd64 GENERIC module set and base system with CA
  certificates. Create the workstation installer with verified offline
  packages for wireless firmware, Intel Bluetooth, pkg and certificate trust.
  Boot the installation medium through UEFI to the installer welcome menu
  in QEMU/KVM. Verify the bundled firmware, package bootstrap, certificate
  trust, modern radio loader setting and native WPA PSK derivation.
- [x] Install the workstation test ISO onto a fresh GPT/UFS VirtIO disk
  in an EFI Q35 KVM guest. Verify checksums, extract the base and kernel
  distribution sets, bootstrap pkg and CA roots offline, install the
  AX201/AX1650i and Intel Bluetooth firmware archives, and reboot from the
  installed EFI disk with the firmware and desktop radio settings persisted.
  Repeat offline using the [workstation ISO regression](../../../tools/regression/bsdinstall/README.md)
  with fresh firmware variables and no network adapter.
- [x] Run the installed ISO's native bhyve and VMM under nested KVM with
  outer APICv disabled. Verify remote shared-memory access, boot the
  CachyOS 7.3.9 kernel fixture with two vCPUs, and pass its VirtIO disk
  read/write/flush, network ICMP, memory and guest shutdown checks.
- [x] Exercise software S4 with the modern VirtIO and PCI NVMe transports in
  disposable EFI Q35 KVM guests, including 512-byte and 4 KiB NVMe namespaces,
  CAM nda and legacy nvd, and fresh filesystem writes after power restoration.
  Pass two additional legacy nvd cycles on the synced kernel and loader.
  Validate NVMe I/O after three consecutive S3 transitions and reject a changed
  PCI topology before consuming a committed image. Pass four consecutive
  NVMe and three VirtIO S4 cycles with the updated EFI loader including
  recovery from actual restore allocation conflicts. Read the original commit
  marker after topology rejection and cold boot.
- [x] Confirm single-user mode in the EFI loader before starting unattended
  installed-system and S3 tests. Retry dropped serial input at the prompt.
- [x] Add an installer regression mode that runs the AMD-Vi, TAP, adaptive
  batching, MLO and simulated SDIO checks on the installed system and
  starts the nested Linux network test with adaptive batching enabled.
- [ ] Install the current test image on a physical FreeBSD workstation. Verify
  Plasma login and native driver/firmware attachment, repeat S3 and S4, verify
  filesystem integrity, and exercise native Wi-Fi and Bluetooth pairing,
  reconnect and concurrent guest operation on the AX201 and Intel controller.
- [ ] Complete the radio and hibernation engineering and physical acceptance
  below, including a 6 GHz/320 MHz MLO-capable adapter and access point, HaLow
  radio, LE Audio endpoints and a Core 7.0 controller. Test repeated wake and
  interrupted power with IOMMU enabled and real PCI/USB devices.
- [ ] Complete the installed guest OS, GPU, VR and measured latency
  acceptance matrix below. Validate physical installation and upgrade
  media with the synced source and companion vm-bhyve revision.

## Bhyve devices and latency

- [x] Modern VirtIO PCI split-ring transport and VirtIO input, including
  absolute axes, event report delivery and exclusive evdev ownership.
- [x] PCI passthrough ownership tracking, DMA gating, idle device reset,
  PCIe link reset checks, and device recovery journal.
- [x] Recheck prebound PCI functions after preparation. Verify PCI IDs,
  PPT drivers, ownership and kernel readiness after reset on every boot.
  Exercise changed functions, lost ownership and recovery retries with
  simulated devices. Retain claims for devices unsafe to return.
- [x] Handle the padding printed by pciconf when comparing PCI IDs.
  Reject unsupported Intel VT-d caching mode before enabling translation.
  Drain a pending USB bus attachment before detaching a controller for
  immediate reuse. Reproduce both former host panics on disposable q35
  VMs and verify [controller recovery](../../../tools/regression/bsdinstall/README.md#vt-d-and-usb-controller-recovery).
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
- [x] Defer netmap and VALE TX synchronization to the VirtIO network batch
  boundary. Reclaim ring space before packet drops and reserve all packet
  fragments before publication.
- [x] Modern VirtIO console transport, queued control events, scatter/gather
  descriptor validation, socket backpressure, nonblocking transmission and
  clean connection/reset state for guest-agent ports.
- [x] RFB framebuffer server with serialized protocol output, exact-length
  messages, persistent zlib framing, bounded pixel and clipboard messages,
  adaptive scan rate, TCP_NODELAY, reconnect-safe state and input release.
- [x] Monitor-managed UNIX console sockets with explicit access mode and
  identity-safe removal on exit and reboot.
- [x] Advertise the running kernel's shared memory-mapping ABI and actual
  bhyve device schema to the companion vm-bhyve manager. Configure native
  VirtIO GPU, VirGL, Venus, firmware and IVSHMEM capture displays, wheel-only
  local console access, and a root-only QEMU guest-agent port.
- [x] Plain IVSHMEM PCI memory BAR and private host device-memory mapping,
  memory admission, reset clearing and BAR relocation handling.
- [x] Expose the GPU's allocated Resizable BAR size through a read-only
  PCIe capability. Add idle PPT interrupt affinity and profile restoration
  of the previous IRQ placement.
- [x] Implement opt-in modern VirtIO network multiqueue, per-pair TX workers,
  individual netmap/VALE ring descriptors, flow steering and guest-configured
  RSS. Expose the queue count in vm-bhyve with capability detection. Check
  channel changes, RSS writes and readback with Linux drivers.
- [x] Schedule multiqueue netmap and VALE RX rings on independent workers.
  Exercise simultaneous receives, RSS convergence, reset, backpressure and
  queue changes with the CachyOS kernel fixture on a two-ring VALE port.
- [x] Add a read-only TAP operation for a bounded, non-consuming frame prefix.
  Check empty, short and long packets and scatter reads on FreeBSD.
- [x] Steer multiqueue TAP receives without copying each entire packet into
  bhyve's staging buffer. Retain the fallback on older hosts.
- [x] Add optional adaptive RX and TX batch limits with immediate first-packet
  processing after an idle interval and per-queue reset.
- [x] Validate and render per-NIC batch limits and adaptive settings in
  vm-bhyve, with explicit capability checks and an older-host fallback.
- [x] Compare direct single-queue TAP with adaptive two-queue TAP in Debian.
  Measure continuous and paced UDP round trips and check each reply.
- [ ] Add zero-copy host networking where supported and measure adaptive
  interrupt moderation. Compare CPU use
  and tail latency against direct single-queue TAP on physical hardware.
- [x] Expose hardware post and fallback IPI requests per vCPU. Sample both
  counters on running Linux guests with outer APICv disabled.
- [ ] IOMMU-backed device interrupt remapping into posted interrupt
  descriptors where hardware permits it. Measure the existing APICv/AVIC
  fast paths first.
- [x] Opt-in write-combining of complete eligible GPU framebuffer BARs,
  guest PAT validation and VMCS loading/restoration on supported Intel VMX,
  EPT cache-type combination, idle PPT policy with eligible/active masks,
  and profile recovery of the previous setting.
- [x] Single USB device assignment through xHCI for the active physical
  configuration, control/bulk/interrupt transfers, asynchronous cancellation
  and disconnect. Validate TD addresses and lengths, publish transfer events
  in order, and journal USB driver handoff by physical plug generation.
- [x] Exclusive managed USB claim across configuration changes, original
  configuration/alternate-interface recovery, interface-local native libusb
  alternate-setting changes and SuperSpeedPlus speed/lane reporting.
- [x] Two independent bounded isochronous transfer lanes per endpoint,
  monotonic xHCI frame clock, explicit frame lead/late detection, ordered
  packet completions, cancellation, event-ring backpressure and event
  interrupt suppression for block-event-interrupt TDs.
- [x] vm-bhyve guest configuration for independently assigned USB devices
  and exclusive evdev input. Share plug-generation and original-interface
  recovery journals with vmprofile, preserve the claim across guest reboots,
  and verify the stored physical device generation before reusing it.
  Independent emulated xHCI PCI functions allow separate tablet and host USB
  controllers, with checked allocation and synchronized port publication.
- [x] Advertise a 1 ms interrupt interval on the emulated high-speed xHCI
  tablet, check the negotiated Linux interval and bound absolute coordinates
  at the edges of the framebuffer.
- [x] Buffer button transitions and wheel steps across delayed guest polls.
  Test a drag with 1,000 motion events, overflow retaining the final release
  and reset discarding stale reports in the FreeBSD tablet regression.
- [ ] Extend physical USB coverage to bulk streams, precise physical/virtual
  microframe synchronization, physical reset and identity-safe automatic
  reattachment. Validate VR and advanced controller features on real hardware.
  Managed launches now resolve an explicit serial on the same USB bus.
  The virtual tablet moved from 0.2 to 0.5 while a replacement occupied
  0.2. The selector rejected the replacement, absent and duplicate serials.
- [x] NVIDIA-aware configuration readiness checks, bounded reset waits,
  verified PCI power transitions, recorded reset mechanism/error and
  multifunction link recovery.
- [x] Prefer conventional secondary-bus reset for dedicated NVIDIA GPU links,
  fall back to link retraining, verify all functions and command registers,
  track observed reset generations, and retry failed recovery with DMA gated.
  Respect NoSoftReset and retain PPT ownership on failed DMA/IOMMU recovery.
- [ ] Validate NVIDIA Ampere and newer architectures across at least 100 actual
  guest resets, power losses and VMM crashes. Add device/firmware-specific
  recovery sequences as required by the hardware results.
- [x] Modern VirtIO GPU 2D for lightweight guests with bounded resources,
  fragmented backing, fenced transfers, flush, cropped scanout, composited
  cursor and a rate-limited private host-local scanout. Support profile
  selection and automatic firmware/GPU display switching with console
  keyboard and tablet input retained across resolution changes.
- [x] Skip hidden firmware pixel copies and checksums on the local console
  during shared viewing. Keep resize messages active and refresh the full
  image when returning to the same RFB connection.
- [x] Coalesce adjacent changed RFB cells per row. Check disjoint runs,
  row boundaries and partial edges with software and hardware checksums.
- [x] Enforce root and wheel ownership and restrictive scanout modes in
  the viewer. Verify a non-root wheel viewer can map the display read-only,
  a non-member cannot read it and the agent socket stays root-only.
- [x] Isolated optional VirGL OpenGL rendering with DRM/EGL, negotiated
  capsets, explicit contexts, coherent guest backing, bounded resource
  accounting, context/global completion fences, scanout and reset.
- [x] Experimental Venus capset, context timelines, guest and host blob
  commands, exported DMA-BUF/SHM descriptor transfer, bounded VMM host mapping,
  sparse PCI aperture relocation, reset cleanup and linear blob scanout.
- [x] Asynchronous multi-queue/context fence retirement with bounded inflight
  submissions, GPU timeline completion, destructive-operation barriers and
  reset cleanup. Validate actual Vulkan allocation, buffer transfer and
  mapped GPU scanout on the RTX 3070 using the Venus protocol.
- [x] Import renderer-owned shared mappings using capability-checked child
  process descriptors, preserve external memory object lifetime, support
  opaque Vulkan import through virglrenderer, and retry incompatible DMA-BUF
  mappings in the renderer. Verify kernel mapping, overlap, lifetime and
  rollback behavior in a FreeBSD KVM guest.
- [x] Import linear GPU-only DMA-BUF scanout resources through a dedicated
  EGL context, preserve the renderer context, reuse imports across region changes,
  and retire imports on resource destruction/reset. Verify full and cropped
  scanout from a non-CPU-mappable Vulkan allocation on the RTX 3070.
- [ ] Validate fully booted Linux Venus guests on physical FreeBSD DRM/Vulkan
  drivers, including device-specific opaque FD allocations, GPU-only presentation,
  BAR relocation under load and sustained frame pacing.
- [x] Accelerated guest display integration through Sunshine inside the
  guest and the native Moonlight client with codec, decoder, display/audio
  options, HDR requests, frame pacing and performance overlay.
- [x] Versioned latest-frame BGRA protocol, Linux raw/ScreenCast producer,
  FreeBSD native read-only shared viewer, display selection, reconnect,
  automatic firmware-to-GPU display switching, fullscreen and skipped-frame
  statistics.
- [ ] Windows shared-memory capture, GPU DMA/shared rendering, shared input
  and audio, HDR, coordinated checkpoints and IVSHMEM interrupts. Validate
  Linux capture latency and physical DDC/CI switching on both connectors.
- [x] Open-loop shared-memory latency probe with missed requests and
  p50/p95/p99/p99.9/max scheduled latency and actual round-trip distributions.
  Portable vmbench records and compares frame-time, input-latency,
  shared-memory, fio and iperf3 measurements with hardware inventories.
- [x] Evdev HID report/arrival intervals and synchronization-drop reporting,
  VR compositor frame counts, guest hardware/OS acceptance and repeatable
  managed launch, poweroff and VMM-worker crash recovery tests with logs.
- [ ] Guest-native NIC and USB radio passthrough benchmarking, including RSS,
  hardware offloads, interrupt affinity and private management links.
- [ ] End-to-end GPU, USB and interrupt latency measurement against native
  execution. Measure frame pacing (median, p95 and p99), input-to-present
  latency, PCIe throughput and VR missed frames during sustained load.
- [x] Rebind a second emulated xHCI controller three times per boot while
  checking the primary tablet's input path in Fedora and Debian. Repeat
  after guest-agent reboot.
- [x] Give emulated tablets stable serial numbers in bhyve and vm-bhyve.
  Test partial USB string reads and verify both identities in Debian before
  and after each secondary controller rebind on both boots.
- [x] Balance mapped and unmapped guest RAM against configured memory on
  both boots of installed CachyOS, Fedora and Debian with the viewer active.
  Record the initial Debian boot fault separately from the successful rerun.
- [x] Tile two managed native displays on a Plasma desktop. Preserve
  connections on repeated opens, share inventory polling, pause minimized
  viewers and verify the other VM keeps accepting input after one closes.
- [ ] Exercise the vm-bhyve native viewer on Fedora and Debian. Test
  USB/evdev selectors, Venus and memory reporting on all three Linux guests,
  including multiple xHCI controllers and hotplug/recovery under load.
  Optional `input0_serial` is checked on the opened evdev descriptor.
  A synthetic FreeBSD controller produced 12 alternating button reports
  per boot in Debian 13, Fedora 45 and CachyOS 7.3.9-1. The wrong serial
  was rejected before exclusive access. The dual xHCI test also ran
  while Weston was active on CachyOS. The viewer still delivered
  keyboard and tablet input after three rebinds of the spare controller.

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
- [x] Keep the FreeBSD VirtIO block request header, data and status byte
  separate across DMA direction changes, including flushes with adjacent
  header and status allocations. Detect rejected descriptor chains in the
  nested installation and concurrent guest tests.
- [x] Use bhyve's wired guest memory, CPU affinity and host/guest NUMA policy
  infrastructure for exclusive passthrough profiles.
- [x] Coalesce contiguous wired guest memory for IOMMU mappings and implement
  capability-gated Intel VT-d 2 MiB/1 GiB pages, including partial-page
  demotion and teardown. Correct AMD-Vi mapping ranges and page-table depth.
- [x] Bounded per-disk read working-set tracker and ARC warming utility with
  byte/rate budgets, ZFS dataset checks, host/guest memory headroom and
  coordination with memory admission.
- [x] Profile reservations for writable disk files and zvol paths, firmware
  variables, cache hints, input devices and network endpoints, with canonical
  path and inode checks. Shared read-only media and file-backed disk/UEFI
  advisory locking protect cooperating concurrent launches.
- [x] Account for IVSHMEM and VirtIO GPU scanout, resource and image memory in
  host admission and ARC warming budgets. Cache warming takes a shared lock
  on regular disks.
- [x] Cooperative vm-bhyve and vmprofile host registry for VM identities,
  PCI/USB devices, canonical file and network resources, CPU affinity and
  sleep transactions. Apply modern VirtIO options, memory admission and
  optional cache warming through the manager's normal guest launch path.
- [x] Add optional per-domain memory reserves to the host balloon policy.
  Prioritize guests on the affected domain while retaining the host-wide
  change budget, guest pressure overrides and manual target protection.
- [x] Exercise NUMA policy using vm-bhyve placement for concurrent Fedora and
  Debian guests. Require each inflation decision to cite its assigned domain.
- [x] Host resource broker coordinating multiple VMs, jails and desktop
  workloads. Track admission/reservations for concurrent starts, per-domain
  memory pressure, CPU ownership/topology, and I/O prioritization.
  An opt-in [workload policy](README.md#shared-workload-admission)
  separates foreground and background I/O cores. Two competing vm-bhyve
  admissions produced one winner. A second VM on a disjoint core ran with
  that VM and a pinned jail. Both reservations persisted after worker loss
  until cleanup. The independent profile runner rejected a domain shortfall.
- [x] Prefer local guest memory for automatic CPU placement. Rank eligible
  domains by free and inactive memory above the host target in vmprofile and
  vm-bhyve. Recheck pins in bhyve, preserve explicit policies and test both
  directions of wired allocation and planner response to memory pressure
  on a two-domain FreeBSD KVM guest.
- [x] Measure guest CPU mapping coverage with `bhyvectl --get-page-sizes`.
  Implement opt-in aligned AMD-Vi 2 MiB and 1 GiB guest mappings. Test
  partial unmap, collision rollback, adjacent pages and teardown. Physical
  DMA validation is still required before changing the default.
- [x] Modern VirtIO balloon with a configurable inflation size, free-page
  reporting, bounded asynchronous request processing, and a kernel RAM
  reclaim ioctl. Skip busy and temporarily wired pages, exclude device
  mappings and reject wired or active PCI DMA guests. Offer automatic
  free-page reporting for compatible unwired vm-bhyve Linux templates.
- [x] Live balloon target changes and guest-reported inflation, cumulative
  discarded and resident-page reclamation counters through bhyvectl, the
  vm-bhyve CLI and the Plasma live memory action. Reject PPT assignment and
  new wired RAM while a balloon is enabled.
- [x] Integrate VirtIO guest statistics, swap, stall and OOM feedback into
  an opt-in host-wide balloon service with a shared adjustment budget,
  free-page and ARC accounting, per-guest limits, override detection and
  conditional targets. Display driver readings through vm-bhyve and Plasma.
  On a disposable FreeBSD host, verify CachyOS guest reports, stale sample
  rejection, 32 MiB inflation, deflation and automatic control with a forced
  reserve deficit followed by a manual override.
- [x] Run Debian 13 and Fedora 45 cloud guests together under bhyve.
  Verify page reclamation, inflation to 128 MiB per guest, independent
  deflation when available memory falls below the policy floor, and
  repeated disk write, fsync and readback during pressure.
- [ ] Measure sustained host contention, actual swapping and OOM recovery
  under concurrent desktop workloads on physical FreeBSD.
- [x] Compare direct random reads at depths 1 and 8 on equal-sized ZFS
  image and zvol disks with matching virtual queues. Record ARC and pool counters.
- [x] Measure buffered and repeated reads separately from direct guest I/O
  and reject incomplete fio reports.
- [x] Exercise discard on both ZFS backends when advertised and recheck the
  durable files after guest TRIM and block-driver rebind.
- [x] Cut guest power with both ZFS disks mounted and active. Check journal
  recovery, durable data and pool health on the next boot.
- [x] Compare ZFS ARC pressure, guest cache behavior, zvol and image I/O,
  discard, crash consistency, queue depth, and host responsiveness under
  multi-VM workloads. Determine defaults from benchmark results.

## Suspend and resume

- [x] Correctly report firmware sleep failures and cancellation.
- [x] Preserve failed device suspend state for explicit resume retry and
  report driver resume errors. Keep failed PCI legacy interrupts disabled.
- [x] Desktop suspend/resume diagnostics and targeted Wi-Fi recovery,
  including reconstruction of persistently configured missing WLAN
  interfaces and recovery of a missing supplicant.
- [x] Expose configured, hardware-supported hibernate through the generic
  power transition interface and desktopctl. Serialize queued power requests
  and reject unsupported types. Report ACPI pending state and cycle counters.
- [ ] Validate S3 and suspend-to-idle on target firmware, including repeated
  cycles, GPU display/USB restore, Wi-Fi, Bluetooth, audio and VMM operation.
- [x] Integrate the [upstream hibernation ELF metadata](https://github.com/OlCe2/freebsd-src/tree/oc-hibernate),
  reserve low-memory restore pages and exclude them from the payload. Implement
  block-aligned physical-image capture, storage capacity checks, invalidation
  before writing, durable SHA-256 commit, and read-only EFI image/hardware
  memory-map preflight. Exercise corrupted payloads, failed writes, and
  conflicting firmware memory ranges.
- [x] Dedicated `freebsd-hibernate` GPT partition, kernel storage lease with
  capacity and partition-type validation, conflicting-writer protection and
  failure-safe registration replacement. Disk Manager and desktopctl expose
  the partition and required capacity.
- [x] CPU continuation capture on an excluded writer stack, saved PCB/FPU
  handoff, EFI restore planning, direct/staged memory loading and final
  digest verification, relocated trampoline and durable one-shot commit
  consumption. Exercise restoration and rejection of invalid images in OVMF.
- [x] One-shot EFI boot request bound to a unique GPT partition UUID and the
  committed image digest. Add `hibernate_arm`, automatic pre-boot lookup and
  request consumption. Verify automatic resume, changed-image rejection and
  duplicate partition protection with a persistent OVMF variable store.
- [x] Propagate process and filesystem freeze failures, unwind completed
  suspensions, and restore VirtIO block queues and cache policy after device
  reset. Propagate block dump flush errors and preserve full EFER/SFMASK MSRs
  in the amd64 resume path.
- [x] Restore the Q35 virtual chipset's ECAM and ACPI power-management I/O
  decode before AP startup and PCI driver resume. Verify ten consecutive
  real S3 cycles, plus three after the VMM and radio regressions,
  with no pending devices or failed transitions and successful resumed disk I/O.
- [x] Reserved-memory polled modern VirtIO PCI block transport with stable GPT
  partition identity, bounded split queue, DMA bounce buffer, aligned writes,
  byte-range image verification reads, durable flush and driver restoration.
  Fence the storage device's PCI bus mastering at queue handoff, verify PCIe
  pending transactions and retain DMA pages when queue reset cannot be confirmed.
  Exercise sector restoration and ten complete synthetic image transactions
  through the native FreeBSD driver, including occupied commit protection.
- [x] Full-driver ACPI suspend rehearsal with a PCI endpoint DMA permission
  journal, bus-master disable/readback, pending-transaction checks, rollback
  on failure and original permission restoration before device resume.
  Validate three cycles across seven virtual PCI endpoints with disk I/O and
  zero pending devices.
- [x] Kernel-armed software S4 transaction with a unique EFI resume token,
  reserved memory and polled VirtIO writer, full process/filesystem/device
  suspension, PCI DMA fencing, saved CPU context, actual poweroff and
  cold EFI restoration. Restore low memory through staging after EFI boot
  services exit, discover the dedicated storage device, and consume the
  transaction exactly once. Pass two sets of three consecutive Q35 KVM
  poweroff/resume cycles and a further cycle with the standard world-built Lua
  loader, preserving the original shell PID, live memory and fresh disk I/O.
- [x] PCI NVMe reserved-memory polled admin and I/O queues, checked namespace
  identity and capacity, aligned PRPs and bounce transfers, durable flush and
  checked controller shutdown/reset. Add CAM nda and legacy nvd registration,
  normal NVMe suspend failure recovery and transport availability diagnostics
  in desktopctl and Workstation Settings.
- [x] Bind the kernel's EFI resume transaction to its PCI endpoint fingerprint.
  Verify it against the cold-boot enumeration, fence PCI endpoint DMA after
  ExitBootServices and check pending transactions before staged-page copies.
  Split reservations at EFI memory descriptor boundaries and replan within
  bounded retries on firmware allocation conflicts.
- [ ] Extend software S4 acceptance to physical NVMe, SATA and other storage transports,
  IOMMU and remaining DMA sources, full physical chipset and peripheral
  restoration, authenticated/encrypted images and Secure Boot. Validate
  repeated physical wake and interrupted-power recovery.
  Track the [EFI resume loader](https://github.com/OlCe2/freebsd-src/tree/for_kib-hiber).
- [x] VM-aware host sleep and hibernate workflow with all-agent preflight,
  graceful shutdown, device recovery, registry guard, suspend-hook veto,
  journalled profile restart after wake and explicit interrupted recovery.
- [x] Durable sleep journal with boot identity and explicit cold-boot guest
  recovery, bounded PCI configuration readiness before wake restoration,
  suspended-device counters and parent-first identity-matched wake retries.
- [x] Mixed-manager workspace shutdown and restart through the shared registry,
  including vm-bhyve profile transition veto, all-agent preflight, persistent
  guest configuration identity, and cold-boot recovery support.
- [x] Exercise workspace preflight against a live VMM context, then verify
  guard persistence and idempotent cleanup over three emulated S3 cycles
  with the workspace quiescent.
- [ ] Validate complete workspace restoration across actual repeated S3,
  S0ix and future S4OS cycles and failed firmware transitions.

## Desktop installation and hardware management

- [x] Default desktop profile in interactive amd64/aarch64 installation with
  sudo, wheel policy, GPU driver selection, Plasma and SDDM.
- [x] Dark Plasma defaults and user-session theme initialization.
- [x] Current Plasma/LTS selection in the installer, installed-system desktop
  command, explicit Wayland/X11 selection and SDDM initial session detection.
  Bootstrap Linux kernel support and the shared-library cache before package
  installation and sudo validation. Complete a native FreeBSD package install.
- [x] Detect intended DRM support before package selection, select Plasma
  LTS/X11 for a new installation on generic VGA hardware, and securely update
  an explicitly selected SDDM session while preserving the remembered user.
  Exercise the package selection and session-state regression cases.
- [x] Plasma panel and tray guest actions, a per-login D-Bus workspace service,
  single-instance activation, guest and workspace launch shortcuts, live status
  notifications and PowerDevil suspend inhibitor with service-restart recovery.
  Seed the VM widget once in the primary panel using Plasma's shell update API.
- [x] Workstation Settings with asynchronous native memory/ARC, graphics,
  Wi-Fi, Bluetooth, PipeWire and power inventory, LE pairing, VM links, disk
  manager and hibernation storage validation. Typed PolicyKit authorization,
  ConsoleKit power integration and status-based operation availability.
- [x] Bundle, build and install the adjacent vm-bhyve source checkout through
  the desktop installer, initialize its datastore, and launch the companion
  Plasma workspace manager and display-only native viewer from the desktop.
- [x] PipeWire session initialization with WirePlumber, native OSS backend,
  PulseAudio compatibility and desktop portal packages.
- [x] Per-runtime audio startup lock, supervised session audio processes,
  restart on process exit, and configurable live PipeWire graph quantum.
- [x] Existing Wi-Fi management GUI, resume reassociation, status and
  scan controls, bounded interface-specific scan completion and HE/EHT/6 GHz
  and HaLow information element decoding.
- [x] Explicit Wi-Fi recovery command using the existing rc configuration and
  WPA reassociation without restarting unrelated interfaces.
- [x] Native Bluetooth scan/selection and pairing launcher, corrected HID
  configuration detection and safer descriptor/config publication.
- [x] Bluetooth version recognition through Core 7.0, extended controller
  feature queries, legacy and extended LE scans, coded PHY option, bounded
  command/scan waits and length-checked advertising decoders.
- [x] Bluetooth LE controller data-length and buffer diagnostics, negotiated
  PHY reporting, configurable default PHY and suggested TX payload/duration,
  including the Bluetooth 7.0 HDT data-length command variants. Validate
  HCI reply lengths and restrict controller-changing commands to privileged
  access. Provide desktopctl controller status and Wi-Fi capability inventory.
- [x] Per-connection LE PHY and connection interval requests, data-length
  updates including Bluetooth 7.0 HDT variants, negotiated link event
  monitoring, enhanced connection-complete handling and corrected timing fields.
- [x] Core 7.0 HDT default MIC, packet format and rate preferences, per-link
  HDT PHY options, and handle-correlated extended remote feature-page queries.
- [x] Native BLE ATT/GATT client over L2CAP with MTU exchange, service and
  characteristic discovery, long reads, acknowledged writes, indication
  confirmation and bounded exchanges. Correct encrypted-channel timeout
  handling and disconnect on encryption loss.
- [x] Descriptor discovery, verified CCCD notification/indication subscriptions,
  multiple-handle notification decoding and restoration of the prior CCCD.
  Handle asynchronous notifications during request/response exchanges.
- [x] Native cached LE link parameters, negotiated PHY, GFSK/HDT data limits
  and valid remote feature pages. Expose `hccontrol le_link_info`, automatic
  connection-parameter request handling and low-latency initial preferences.
  Accept controller-established LE links into HCI/L2CAP without BR/EDR
  connection timers or fictitious accept requests.
- [x] Automatic LE scan-mode selection from controller feature bits and
  serialized desktop-managed scans per Bluetooth controller.
- [x] Configurable LE scan interval/window and duplicate report filtering,
  bounded Wi-Fi reassociation retries, identity-checked Bluetooth controller
  recovery, wake-device inventory and cycle history.
- [x] Cancellable nonblocking HDA playback/capture, stream-generation
  validation, serialized guest DMA, configurable OSS fragment geometry,
  effective buffer reporting and live PipeWire graph/error statistics.
- [x] Native Vulkan tools, current ABI-compatible desktop package selection,
  package update/upgrade with ZFS boot environment support, and CachyOS
  guest installation script for Steam, Proton and Vulkan measurement tools.
- [x] Default MeshCore CLI, Reticulum, Wireshark, serial tools and isolated
  Meshtastic CLI launcher, plus serial access via the dialer group.
- [x] Dedicated Linux radio gateway profile, private Ethernet bridge
  provisioning and NetworkManager-based routed guest connectivity.
- [x] LinuxKPI channel/frequency conversions for 6 GHz, including channel 2,
  60 GHz and conventional 4.9 GHz channel numbering.
- [x] Integrate the experimental 5 GHz HE station association series,
  negotiated driver state, bounded HE capability/operation parsing, TX key
  and WME handling, and opt-in rtw89 HE capability registration.
- [x] Correct EHT/EML wire masks and PHY rate calculations, preserve received
  HE/EHT metadata and 320 MHz widths, and represent exact sub-GHz channel
  frequencies in LinuxKPI driver capability inventories.
- [x] Extend HE negotiation to 2.4 GHz and add opt-in EHT capability,
  operation, MCS/NSS validation, association and driver state for unpunctured
  20/40/80 MHz 2.4/5 GHz single-link stations.
- [x] Implement LinuxKPI channel-definition validation and comparison,
  constituent-channel regulatory checks, 6 GHz channel grids, 80/160/320 MHz
  EHT puncturing validation, 320 MHz capability checks, and exact S1G
  1/2/4/8/16 MHz widths and primary-sibling selection.
- [x] HE 160 MHz and EHT per-width MCS/NSS intersection, active-width PPE
  threshold repacking, punctured sub-band projection, regulatory checks and
  driver channel-context updates for single-link operation.
- [x] Native passive 6 GHz scan registration, frequency-qualified band
  lookup, HE operation decoding, preferred scanning-channel identification,
  dedicated firmware scan requests and `ifconfig scan6`/desktopctl integration.
- [x] HaLow operation element parsing, exact primary and operating-channel
  geometry, regional driver-channel lookup and constituent-channel regulatory
  validation for 1/2/4/8/16 MHz operation.
- [x] Native station PMF primitives and policy, strict RSN element parsing,
  BIP-CMAC-128/256 authentication, independent IGTK and management replay
  state, protected CCMP/GCMP unicast frames, authenticated group management
  reception, repeated key-install protection and SA Query responses. Share
  the RSN security parser with verbose native wireless scan diagnostics.
- [x] Native external SAE authentication exchange from net80211 to the
  supplicant with transaction-bound frame delivery, WPA3 suite matching,
  required PMF and SAE hash-to-element checks on 6 GHz. Build the supplicant
  with its real SME and preserve RSN Extension information.
- [x] Secure managed LPI 6 GHz association admission, mandatory HE 6 GHz
  capabilities, 20/40/80/160 MHz HE channel selection, 320 MHz EHT geometry
  and LinuxKPI channel context/peer capability propagation. Combine regular
  and passive 6 GHz scans for capable drivers. Require the actual firmware
  regulatory permissions for all constituent channels.
- [x] Basic Multi-Link discovery with validated common information, link IDs,
  fragmented elements, per-STA profiles and MLD capability display. Validate
  discovery metadata through native regressions.
- [x] S1G capability and short-beacon parsing, extension-header compatibility,
  driver-advertised channel-width admission and duplicate-safe channel
  discovery. Validate fractional frequencies and channel restrictions.
- [x] Native BIP-GMAC-128/256 management-frame authentication and independent
  IGTK replay state with integrity vectors, firmware capability exposure and
  RSN group-management cipher selection. Build OWE into the supplicant and
  exchange association IEs and reject status via the BSD driver backend.
  Bound route-event mbuf construction for large association-response IEs and
  deliver 520 response IE bytes through a native wtap AP/station association.
- [x] TID-to-link mapping parsing, transactional immediate mapping updates,
  active/usable link mask validation and affiliated link diagnostics.
  Inventory exact S1G width-admissible frequencies and access restrictions.
  Extend native SDIO with host claims, CMD52/CMD53 error decoding, function
  readiness and block-size verification, bounded card-information tuples,
  bulk and FIFO transfers. Load the rebuilt SDIO module into the native
  FreeBSD regression guest.
- [x] Carry beacon TSF and scan age across the versioned native scan ABI and
  the BSD supplicant backend. Evaluate advertised common link masks, wrapped
  switch timing and stale announcements. Enforce every TID's transmit and
  receive coverage when selecting an active set within a radio concurrency
  budget. Verify old and new scan results during a native wtap association.
- [x] Provide native SDIO function interrupt claim/release and CCCR mask
  verification with a sleepable pending-register polling fallback. Bound bulk
  requests to the host's raw I/O transfer size. Bridge LinuxKPI SDIO driver
  registration, shared card/function discovery, register, bulk and FIFO I/O,
  host claims and IRQ callbacks to the native bus. Pass a simulated card's
  two-function attachment, transfers, interrupt gating and detach in FreeBSD.
- [x] Match supported Intel USB Bluetooth devices to `iwmbt-firmware` in
  `fwget`; install detected PCI and USB firmware for existing desktop hosts.
  Verify duplicate firmware requests collapse and unknown IDs are excluded.
- [x] Carry current firmware for Intel, Realtek, MediaTek and Qualcomm
  devices on workstation releases. Install detected firmware archives with
  checksum verification, including unattended installations. Use actual
  supplicant scan completion events, explicit security modes, safely encoded
  credentials, regulatory and compatibility controls, and verified association
  before saving the installation's wireless configuration. Exercise the
  actual installation ISO's hostapd, wpa_supplicant and scan completion CLI
  through a simulated WPA2/CCMP AP and station with a completed association.
- [x] Parse secondary-link MLO association response capabilities, status,
  addresses, beacon timing, DTIM and BSS parameter change counters.
  Reject inconsistent MLD/link identities, exclude refused links and
  compute preparation deadlines from the advertised switch time and scan
  age. Exercise malformed responses and wrapped timestamps in FreeBSD.
- [x] Implement native Morse SDIO address-window transfers and bounded
  hosted ELF32 firmware staging. Verify that all file-backed load segments
  fit approved RAM, handle the aperture boundary and invalidate cached
  windows on error. Pass native simulated two-function transport and
  firmware-load regressions.
- [x] Initiate bounded station SA Queries for unexpected unprotected class 2
  and class 3 disconnects. Test retry deadlines, late responses, suppression
  and local send failure in the native FreeBSD PMF regression.
- [x] Install and rotate access point integrity group keys independently of
  station receive keys. Apply PMF per association, reject incompatible
  protection policies and send protected management frames on wtap.
- [x] Complete WPA3 Personal SAE hash-to-element authentication on a native
  FreeBSD wtap AP and station. Preserve RSNXE in scan and association data
  and require both SAE H2E and mandatory PMF in the station status.
- [x] Exchange OWE parameters through hostapd and net80211 with a bounded
  per-station request lifetime. Complete the four-way handshake using CCMP
  and mandatory PMF on the simulated 2.4 GHz network.
- [x] Exercise saved WPA2, SAE and OWE desktop profiles through group key
  renewal, supplicant restart, reconnection and removal under FreeBSD.
- [ ] Physical WPA3 H2E and enterprise association at 6 GHz, full PMF
  interoperability including BIP-GMAC and SA Queries, OWE and regulatory
  power policies beyond LPI. Validate 320 MHz EHT on physical Wi-Fi 7 hardware.
- [x] Plan timed MLO transitions with ready-link constraints, TID coverage,
  preparation deadlines and a radio concurrency budget. Optimize single-radio
  selection and reject stale or unreachable plans in native tests.
- [ ] Complete MLO association, per-link keys and address mapping, channel
  contexts, traffic-to-link negotiation and actual scheduled link transitions
  and simultaneous-link data-path state in radio drivers.
- [x] Verify hosted Morse firmware after SDIO staging, reject an entry
  outside loaded bytes, and test injected readback corruption and retry.
  This checks transport integrity only.
- [ ] Complete native HaLow S1G association, MAC, aggregation, chip-specific
  boot and security verification, board calibration and regional regulatory support. Add physical CAM
  SDIO controller interrupt notification, host power management and repeat
  the transport tests with a supported HaLow device.
- [x] GEOM partition management GUI with disk layout, free extents and
  authenticated GPT create/add/grow/delete/empty-table operations.
- [x] Authenticated native UFS/FAT32 creation and UFS filesystem expansion
  for inactive partitions, with geometry and identity revalidation.
- [x] Add per-interface saved personal networks in Workstation Settings,
  including hidden SSIDs and authenticated join, reconnect and forget actions.
  Test WPA2/CCMP scan, join, restart, bad-password rollback, saved reconnect
  and removal on FreeBSD wtap. Join and forget the same network on a second
  simulated adapter while preserving the first connection and primary
  supplicant configuration. Handle station mode explicitly in wtap.
- [x] Join and save per-interface enterprise profiles from Workstation
  Settings with a required server domain and system or embedded CA.
  Report the station frequency on association and reassociation and check
  negotiated security before saving. Test TTLS/PAP, rejection of an
  incorrect server domain, rollback, PEAP/MSCHAPv2, reconnection and removal
  with the native FreeBSD supplicant and hostapd on wtap at 2412 MHz.
- [x] Complete supplicant-directed roaming between two simulated WPA2
  access points. Tear down the old driver station before switching BSS,
  verify the selected radio in Workstation Settings, retain credentials
  and test automatic recovery when the second AP disappears.
- [x] Discover matching DHCP and router-advertised captive portal records
  per interface. Keep client URLs out of inventory and discovery logs.
- [x] Validate the captive portal API on demand with route and certificate
  checks, bounded responses and redirect rejection. Test loopback TLS on FreeBSD.
- [x] Show current BSSID and management frame protection in Workstation
  Settings. Require confirmation before contacting a sign-in service and
  again before opening its HTTPS page.
- [ ] Validate wireless roaming, captive portals, WPA3 and multi-adapter
  selection across physical Wi-Fi drivers.
- [x] Native LE Secure Connections SMP initiator with P-256 ECDH, numeric
  comparison, explicit Just Works, per-controller/per-peer bond persistence,
  controller encryption and ATT reuse, HCI encryption change v1/v2/v3 and
  compatible raw event filters.
- [x] Seed a valid empty classic Bluetooth HID configuration, allow the native
  pairing utility to initialize it, reject malformed configurations, and verify
  native `bthidd` startup before pairing any devices.
- [x] Connected GATT diagnostic server, long reads, transactional writes,
  notifications and indications. Discover HID Report Maps/References, select
  report mode, subscribe to multiple input reports and restore subscriptions.
- [x] Native bonded HID-over-GATT input injection through a privileged
  virtual HID transport, validated report descriptors/IDs/lengths and
  native hidbus/evdev collections with clean detach. Pass two independent
  input report streams through actual FreeBSD evdev devices.
- [x] Native connected LE isochronous HCI data path, CIS lifecycle events
  through Core 7.0, independent controller credits, fragment validation,
  TX/RX path setup/teardown and Bluetooth USB bulk serialization transport.
  Exercise the real HCI/Netgraph nodes against a mock controller.
- [x] Native unicast LE Audio PACS and ASCS control, LC3 codec and QoS
  framing, correlated endpoint responses, CIG/CIS control commands and
  a paced LC3 PCM bridge with bounded credits and loss concealment.
  Integrate the upstream standard LC3 codec in the base build. Pass native
  PCM-to-LC3-to-HCI-to-PCM transport, including a lost SDU, and exercise five
  sample rates and both standard frame durations.
- [x] Distribute and persist peer identity keys and addresses during native
  encrypted SMP pairing. Resolve current private addresses against saved
  bonds, reject ambiguous matches and retain existing bond-file compatibility.
- [x] Discover and subscribe to ASCS endpoint state, validate endpoint payloads
  and direction-specific transitions, correlate asynchronous state and control
  responses, and release owned endpoints and restore CCCDs on exit.
- [x] Track configured CIG identifiers in the native HCI node and serialize
  controller audio sessions. Expose the bonded ACL handle, PACS available
  contexts, ASE QoS preferences and observed QoS. Negotiate a supported
  mono LC3 playback or capture stream and manage its CIS, ISO path and CIG
  lifecycle. Publish a PipeWire sink/source in the unprivileged Plasma session
  with WirePlumber default routing and authenticated native device control.
- [x] Negotiate a two-channel LC3 ASE and concurrent playback/capture over
  one CIS, publish both desktop audio endpoints, and match rediscovered
  private addresses to the original authenticated bond. Pass native stereo
  duplex PCM/ISO fragmentation and cleanup, and desktop duplex negotiation
  and bond rediscovery regressions. Exchange concurrent stereo playback and
  microphone PCM through the real PipeWire/WirePlumber graph in isolation.
- [x] Load a bonded peer's identity into the LE controller resolving list
  and remove managed entries from btgatt and Workstation Settings. Test HCI
  command bytes, capacity errors, activation rollback and removal with a mock.
- [x] Restore WirePlumber sink and source preferences independently on LE
  disconnect or partial setup failure. Preserve manual changes on reconnect.
- [x] Exercise stereo playback and simultaneous microphone capture with a
  private PipeWire graph at both LC3 frame durations, including teardown
  and a second connection.
- [ ] Complete physical LE pairing/bond reuse and HID input with real devices,
  peripheral advertising and listening, controller address resolution and
  physical rediscovery/reconnect, Secure Simple Pairing, physical
  stereo/duplex and broadcast audio, physical WirePlumber LE Audio routing with a supported
  peripheral, Bluetooth 7.0 HDT/encryption and ISO USB radio validation,
  DualSense full features and reliable reconnect on wake.
- [x] Audio backend testing and improvements for USB audio, multiple channels,
  low-period real-time graphs, JACK, microphone, Bluetooth and screen capture.
  FreeBSD played separate 375 and 750 Hz signals through virtual USB Audio.
  The isolated PipeWire graph passed six-channel 64/128-frame JACK checks
  at 48 kHz, captured 60 changing Weston frames per run and restored routes
  after stereo and microphone traffic at 7.5 and 10 ms. The Bluetooth
  transport was simulated. Physical device acceptance remains above.
- [x] Back up supported GPT layouts and restore to idle disks with matching
  geometry and no partition table. Exercise the generated gpart input on a
  FreeBSD memory disk and reject existing tables.
- [x] Format GPT data partitions as FAT12, FAT16 or ext2/3/4. Exercise all
  five formats on a disposable FreeBSD GEOM memory disk.
- [x] Shrink offline ext filesystems before reducing the GPT partition.
  Verify ext4 contents across a 64 to 48 MiB resize with e2fsprogs.
- [x] Move idle, unflagged UFS, Linux data or Microsoft basic data partitions
  to disjoint free space. Verify the copy before GPT commit and exercise
  rollback on an injected copy failure using a FreeBSD memory disk.
- [x] Native dark VM Center with profile inventory, authenticated launch,
  preflight, logs, device recovery, guest-agent shutdown/reboot, local
  viewer, fullscreen and input release, automatic console reconnect,
  GPU streaming settings, jail inventory and live CPU/memory/ARC metrics.
- [x] One-click Gaming VM launcher selects the gaming profile and requests
  start when its guest is stopped.
- [x] Add monitor input control with EDID checks and DDC/CI readback in VM
  Center. Provision Debian jails through LinuxBox and manage standalone
  jail start/stop with JID and workspace reservation checks.

## Linux application integration

- [x] LinuxBox supports native Linux ABI, Debian Linux jail creation,
  configurable jail and SSH/VM backends, package-manager dispatch, local Linux
  archive transfer, CLI launch and application menu shortcuts.
- [x] On-demand startup of configured bhyve profiles or named vm-bhyve
  guests and SSH readiness checks.
- [x] Configure loopback-only and bridged VNET for LinuxBox jails. Exercise
  routing, persistent peer MACs, restart and epair cleanup in a FreeBSD VM.
- [x] Exercise Debian bootstrap and package installation through VNET.
  Provision Fedora and CachyOS VMs and application-specific Linux userlands
  with storage and network isolation. A signed trixie bootstrap used the
  FreeBSD host. Apt fetched `hello` via the jail's private bridge. The
  application ran as UID 1200 after a restart. Each bhyve test VM used
  a separate disposable root overlay and private TAP. LinuxBox provisioned
  two application services per VM with loopback-only networking and
  private, persistent state. Fedora exercised journal output under SELinux
  and CachyOS used stream output. The checks ran the generated services
  directly in the guests. They did not exercise the SSH login path.
- [x] Root-restricted QEMU guest-agent management channel for lifecycle,
  operating system, vCPU and network address discovery. CachyOS setup includes
  the guest agent and available Sunshine package.
- [x] Send and receive files through an unprivileged LinuxBox SSH helper.
  Verify a Debian VM round trip and reject corruption and existing targets.
- [x] Offer explicit clipboard transfers in VM Center and LinuxBox. Exercise
  UTF-8 text in both directions over SSH between isolated X11 displays and
  reject a changed VM Center account selection.
- [x] Forward individual Wayland application windows from a VM via Waypipe.
  Render a Debian guest's shared-memory client in headless Weston on Linux.
- [x] Validate proprietary applications and Linux compatibility gaps
  (system calls, ioctl interfaces, namespaces, sandboxing, graphics and IPC).
  Debian 13 VNET jail, UID 1200. VS Code tunnel 1.151.1 and Edge
  159.0.4402.70 returned versions. NVIDIA SMI 620.85.02 returned help.
  Edge rejected headless rendering with no usable sandbox. User namespaces,
  seccomp query, a DRM render node and Vulkan were unavailable. PTY,
  epoll/eventfd, shared mapping and descriptor transfer passed. Fixed
  Linux memfd offset reads and unsupported seal flags and ran the same
  regression on native Linux and FreeBSD with both 32-bit and 64-bit binaries.
- [ ] Validate native Vulkan for host applications and current Linux Steam,
  Proton and Vulkan drivers inside CachyOS against the guest kernel versions.
  Track upstream releases and measure reproducible guest graphics regressions.
  The Vulkan test reads back and compares every pixel. The two-boot report
  checks the kernel, loader, devices, timings and visible Wayland changes.
  Its hardware mode rejects the CPU renderer used in the nested lab.
  The signed multilib image resolved the 32-bit Steam client dependencies.
  Proton Experimental 11.0 ran a Windows Vulkan executable with readback
  on both boots. Both Linux 32-bit Vulkan runs passed. The separate Steam
  query returned 254 because the client requires an online update.
  Retain the guest version report when testing an update.
- [x] Check the Steam launcher, both Linux Vulkan loaders, standalone
  Wine and the selected Proton runner. Verify offscreen rendering on the
  Linux build host. Guest GPU and Steam gameplay tests are still open.
- [x] Add per-game Proton prefixes, opt-in CachyOS performance settings,
  Gamescope scaling and logging compatible with `vmbench`. Native CachyOS
  imported 240 Gamescope and 229 MangoHud Vulkan frame samples and ran a
  Windows command with Proton-CachyOS through UMU. Adamantium loaded the
  updated NTSync service and passed unprivileged Linux wait tests for both
  process ABIs, including zero-timeout event polling.
- [x] Defer optional disk warming during a latency-sensitive VM profile.
  Check the FreeBSD profile lock and the active vm-bhyve Gaming workspace.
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

- [x] Cross-build bhyve, VMM module, libvmmapi, hccontrol and updated bhyve
  regression test executables for the modern console, IVSHMEM and netmap
  changes. Compile the changed snapshot-enabled sources and stage the
  installer desktop assets.
- [x] Run address/undefined-behavior sanitizer tests of RFB 4K high-entropy
  zlib data, persistent compression, delta/resize updates, invalid pixel
  formats and truncated messages. Exercise VirtIO console control queue
  starvation, RX backpressure, partial TX and reset.
- [x] Exercise IVSHMEM configuration, memory bounds and BAR relocation with
  mocked VMM mapping, and netmap TX batching, fragment boundaries, ring
  reclamation and exhaustion using a synthetic ring.
- [x] Exercise managed console/agent endpoint publication, explicit and
  automatic PCI agent ports, hard-link disk aliases, duplicate tap and UEFI
  variable reservations, read-only sharing, concurrent recovery and cleanup
  with mocked hardware.
- [x] Cross-build the updated bhyve, USB tools, VMM, ACPI/power objects,
  zzz, hccontrol and bhyve regression executables. Compile snapshot-enabled
  xHCI and stage installer desktop assets.
- [x] Run sanitizer-backed xHCI pending-transfer, event-ring backpressure,
  DMA bounds and host USB cancellation/short-transfer tests. Exercise the
  native shared-frame producer and reader, automatic viewer switching,
  malformed frame rejection, profile USB handoff, sleep veto, guest shutdown
  and workspace restart with synthetic devices and mocked power transitions.
- [x] Test local UNIX RFB client framing, compression limits, resizing and
  input delivery during idle updates, guest-agent synchronization and
  shutdown errors, Qt viewer selection and Moonlight argument construction
  using synthetic peers. Render VM Center offscreen.
- [x] Cross-build the modern VirtIO GPU, write-combining VMM and PPT changes,
  USB core/libusb, xHCI/hostusb, LinuxKPI WLAN and LE command updates, including
  snapshot-enabled VMX, xHCI and bhyve objects. Run sanitizer-backed fenced GPU
  command and scanout invalidation tests, ordered isochronous packet and frame
  scheduling checks, mock HCI PHY/data-length commands, LinuxKPI channel tests,
  and profile interrupt/BAR-policy and USB recovery checks. Exercise viewer
  switching and firmware refresh on a synthetic console with local input.
- [x] Cross-build GENERIC with the VMM, LinuxKPI WLAN, rtw89, iwlwifi and
  Bluetooth modules. Cross-build bhyve, the isolated renderer, devinfo,
  ifconfig, hccontrol and the HE parser regression. Exercise malformed HE
  elements and HE/EHT rates, BLE link commands, transient and persistent
  NVIDIA recovery failures, cold-boot sleep journal recovery and desktop tests.
- [x] Run the VirGL command, coherent backing, context fence, cropped scanout
  and reset integration tests on native Linux Mesa software rendering and
  the RTX 3070's actual NVIDIA OpenGL renderer. Verify the native CachyOS
  NVIDIA/Vulkan inventory and guest acceptance tool's disk/device checks.
- [x] Exercise Venus capset/context creation, guest blob scanout and renderer
  SHM allocation/export through SCM_RIGHTS on the RTX 3070. Verify CPU/GPU
  coherence of a real native Vulkan host-visible DMA-BUF allocation.
- [x] Run the Venus Vulkan wire-protocol device, memory and transfer regression
  with the native NVIDIA Vulkan driver, including DMA-BUF export, renderer
  mapping, asynchronous queue completion, direct exported-memory readback
  and the shared scanout pixel check.
- [x] Boot the rebuilt FreeBSD GENERIC kernel under KVM on CachyOS. Run the
  external VMM mapping, shared-memory lifetime/overlap/cleanup, hibernation
  partition lease, image writer and verification, HE/EHT parser, ATT, Core 7.0
  commands and live Netgraph HCI/L2CAP connection lifecycle regressions. Load
  the channel-definition regression module and exercise 320 MHz/puncturing,
  regulatory and fractional S1G checks. Boot the rebuilt EFI loader in OVMF
  and verify restoration of a valid committed image, rejection of corrupted
  images and invalid continuations, durable one-shot boot requests, and
  rejection of changed images and duplicate partition UUIDs.
- [x] Cross-build the updated EFI loader, GENERIC kernel and modules, bhyve,
  libvmmapi, isolated renderer, ifconfig, wpa_supplicant, btgatt, hccontrol and
  the changed regression executables. Run the desktop Python tests.
- [x] Merge FreeBSD upstream main and complete the amd64 cross-buildworld
  and GENERIC buildkernel on CachyOS with external Clang and the target C++
  headers. Validate both standard Lua and Forth EFI loader builds, standalone
  wireless headers, and the native LC3 audio utility. Pass desktop
  integration/power tests, three additional S3 cycles and the native wireless,
  hibernation image, BLE HID and ISO/LC3 regressions.
- [x] Build and install the companion vm-bhyve core in a disposable FreeBSD
  host under KVM. Verify live capability detection, generated bhyve options,
  resource conflicts by inode across managers, local display and balloon
  configuration, mapped RAM zero-refault and wired/device protection, and
  the balloon PFN, poison and report bounds regressions. Attach a QEMU USB
  tablet to the FreeBSD host, detach its native HID driver, verify generation
  ownership across launch preparation, initialize separate xHCI controllers,
  VirtIO balloon and IVSHMEM with the guest CPU held by the debugger, verify
  root:wheel 0660 console, 0600 agent and 0640 shared-memory permissions, and
  restore the original USB driver and interface state. Exercise the shell and
  Plasma tests on CachyOS and the native shell integration on FreeBSD.
  Change the initialized guest's live balloon target through the manager CLI
  from zero to 128 MiB and back, and test kernel inflation and reclamation
  accounting independently of nested guest execution.
- [x] Verify the companion manager's live `venus-remote-map` and
  `hibernate-storage` feature detection, hibernation capacity diagnostics,
  workstation shell regressions and Plasma display settings on the rebuilt
  FreeBSD kernel and CachyOS.
- [x] Cross-build the changed GENERIC kernel, netgraph modules, bhyve renderer,
  ifconfig, wpa_supplicant and Bluetooth utilities. Run native FreeBSD PMF,
  SMP pairing vector, bond persistence, GATT server, HID report, and HCI v3
  encryption event regression tests under KVM. Verify ten polled sector/image
  cycles, byte-for-byte disk restoration and occupied commit refusal, then
  validate real non-mappable GPU scanout using the local NVIDIA Vulkan driver.
- [x] Install the current FreeBSD Plasma package set in a disposable KVM guest
  and exercise the installed GUI manager and Workstation Settings in a native
  Qt session. Verify selected SDDM session, installed KDE authorization policy
  and power hook configuration.
  Install Plasma 6.6 LTS and X11 on the generic VGA KVM workstation and verify
  the selected SDDM session, authenticated Plasma desktop login, default dark
  panel, VM widget and tray, and classic Bluetooth daemon startup.
  Pass the desktop Python regressions and the companion shell/UI and D-Bus
  tests on CachyOS, including the Plasma QML module's live API and the panel
  seeding script.
- [x] Exercise actual L2 guest vCPU execution and local/remote shared-memory
  CPU reads and writes with the rebuilt FreeBSD VMM under KVM. Disable the
  outer KVM APICv features that cause nested VMLAUNCH emulation failures.
  Fix the regression harness to accept the VMM's successful HLT suspension
  and mask unsupported extended CPUID MSR capabilities on Intel and AMD.
- [x] Boot the native CachyOS 7.3.9-1-cachyos Linux kernel with a minimal
  initramfs and official bhyve UEFI firmware under the locally rebuilt
  FreeBSD VMM. Verify two active vCPUs, memory integrity, VirtIO disk write,
  flush/read integrity, an ICMP exchange over VirtIO Ethernet and clean
  guest shutdown. The environment is nested in KVM.
- [ ] Exercise full guest Vulkan execution and accelerated scanout on the
  FreeBSD renderer. Repeat on a physical FreeBSD host with passthrough.
- [x] On installed FreeBSD under KVM, receive firmware and OS frames in
  the native console client, reconnect after a truncated RFB greeting, check
  wheel console and root-only agent access and use agent reboot and shutdown
  with Debian 13 and Fedora 45 on bhyve.
- [x] Reconnect the VM Center console to the installed CachyOS guest.
  Verify guest agent identity, vCPU count, reboot and subsequent clean
  shutdown with the packaged qemu-guest-agent.
- [ ] Repeat paired guest shutdown and measure input latency on a
  dedicated host. The R20 nested test reached a 774 ms key-to-frame
  maximum and logged a CachyOS guest-agent power-off error. Compare the
  guest drawing time, scanout delivery and actual VM exit status.
  [R20 follow-up qualification](../../../tools/regression/bsdinstall/VALIDATION.md#r20-follow-up-qualification)
- [ ] Exercise GUI guest installation, live resize without restarting the
  compositor and further malformed clients. Repeat console and agent
  lifecycle checks on Windows with compatible VirtIO drivers.
- [ ] Verify actual NVIDIA/AMD guest encoding and host hardware decoding
  with Sunshine/Moonlight at 1080p/1440p/4K, high refresh rates and supported
  HDR/audio modes. Compare end-to-end input, capture, encode, transport,
  decode and presentation latency with direct GPU output.
- [x] Map the same 16 MiB IVSHMEM BAR through the Linux guest and the
  FreeBSD host device. Exchange probes at 1 kHz under nested KVM. Record
  missed deadlines and completed-probe percentiles in [PERFORMANCE.md](PERFORMANCE.md).
- [x] Measure 128 ordered key-to-frame round trips through the installed
  viewer workers, bhyve and a Wayland client. Record raw samples and
  p50/p95/p99 under nested KVM with software rendering.
- [ ] Verify frame integrity, reboot and BAR-remap behavior,
  memory headroom and isolation from other guests. Benchmark the latest-frame
  protocol and compare GPU readback/capture/presentation with direct output.
- [x] Start Weston on the CachyOS VirtIO GPU DRM connector, receive an
  800×600 Wayland surface, restart the compositor at 1280×720 in the same
  boot and verify the new dimensions and pixels in the FreeBSD viewer.
- [x] Send keyboard and absolute tablet input over the firmware console.
  Verify the composited cursor, guest click coordinates, press and release
  events and matching Wayland color changes at both resolutions.
- [x] Verify automatic firmware to VirtIO GPU handoff in two concurrent
  CachyOS GUI windows, independent keyboard and tablet input at two
  resolutions and ordered responses under concurrent input.
  See [two tiled displays](PERFORMANCE.md#two-tiled-displays).
- [x] Offer keyboard search and quick launch for local VM profiles. Show
  running displays first and review hardware and jail assignments before
  launch. Test selection changes and missing matches.
- [x] Deliver the latest ready frame to each Qt window by notification and
  measure both viewer handoff and live two-guest responses.
- [ ] Reduce long guest input stalls under load and measure physical
  key-to-screen latency in the host and guest on the same hardware.
- [ ] Exercise CachyOS GPU fences, memory exhaustion, resets and viewer
  recovery under sustained GPU load. Exercise GPU BAR
  write-combining with supported NVIDIA/AMD hardware and compare actual
  framebuffer and PCIe bandwidth, frame times and reset behavior.

- [x] Boot installed Debian 13 and Fedora 45 cloud images on the nested
  FreeBSD host. Verify two vCPUs, VirtIO disk fsync and readback, switching
  network channels 2→1→2 with ICMP, a 128-entry RSS table rewrite, VirtIO
  GPU framebuffer initialization, emulated xHCI HID tablet and shutdown.
- [x] Run repeatable nested reboot and shutdown pairs with fresh overlays,
  separate serial logs, optional vCPU pinning and automatic capture of the
  first Linux fault or out-of-memory kill.
- [ ] Resolve intermittent Debian 13 startup failures under nested KVM
  with two emulated xHCI controllers and adaptive TAP. A repeated run
  recorded a double fault. A separate run with pinned vCPUs recorded an
  out-of-memory kill of systemd-udevd. Four fresh R17 bhyve test overlays
  passed eight boots without pinning. Ten subsequent pinned R17 boots
  passed. The fourth pinned R18 test boot at 2048 MiB panicked in
  `__slab_free` during an RCU callback. Increased RAM alone is insufficient.
  Keep the normal and constrained profiles in the test matrix.
  Verify the fix across repeated boots
  and on a physical FreeBSD host before treating the configuration as stable.
- [x] Repeat two rounds of queue changes and ICMP exchanges on the CachyOS
  kernel fixture using both direct-enabled TAP and separate VALE rings.
- [x] Install a persistent CachyOS test system from signed packages with a
  GPT disk, EFI system partition, systemd-boot, ext4 root and linux-cachyos.
  Boot its installed kernel and userspace in bhyve under KVM.
- [x] Restore isolated TAP connectivity across bhyve exit and restart in
  the [CachyOS regression](../../../tools/regression/bsdinstall/README.md#installed-cachyos-wayland-guest).
  Verify ICMP on each boot, a changed boot ID and the digest of 8 MiB of
  synced random data on the two-queue VirtIO disk.
- [ ] Verify interactive desktop installation, games, graphics, input,
  physical USB and audio workloads across the three Linux guests. Verify
  Windows 11 and OpenBSD with compatible guest drivers and firmware settings.
- [x] Provide the release acceptance manifest and matrix evaluator for CachyOS,
  Fedora, Debian, Windows 11 and OpenBSD. Validate booted guest hypervisor
  identity, PCI/USB presence, GPU workload, network peer, physical-host
  recovery and restoration after each device reset. Collect actual OpenVR
  scene statistics and require matched headset, GPU, device and workload
  identities and configured acceptance limits for native/guest comparisons.
- [x] Capture the native CachyOS hardware/OS baseline, including the RTX 3070
  and selected USB devices, network peer and Vulkan DMA-BUF coherence. The
  unpinned 1 kHz shared-memory probe completed 10,000 exchanges with zero
  missed requests, 0.700 microsecond p99 round trip and 70.950 microsecond
  p99 scheduled latency.
- [ ] Test the target NVIDIA GPU and dedicated USB controller through at
  least 100 start/stop/reboot/crash-recovery cycles and validate IOMMU isolation.
- [ ] Benchmark the same GPU, CPU, disk and input devices natively on Linux
  and in bhyve with matching settings. Compare tail latency and frame times.
- [x] Run parallel verified fio jobs on legacy single-queue and modern
  two-queue bhyve VirtIO disks. Rebind the Debian block driver and check
  queue counts and file digests after each device reset.
- [x] Force guest poweroff during concurrent writes. Replay both ext4
  journals, check the filesystems and verify the durable files on reboot.
  This exercises guest power loss inside a FreeBSD VM on KVM.
- [ ] Test loss of host power with physical storage and device write caches.
- [ ] Compare host desktop responsiveness and ZFS ARC reclaim during wired
  memory allocation and running gaming/development guests.
- [x] Recover from a driver veto and run 100 consecutive S3 cycles on
  FreeBSD under KVM. Verify VirtIO and NVMe filesystem I/O and network
  reconnect after each wake, then boot the CachyOS kernel fixture in bhyve.
- [ ] Repeat 100 cycles on physical firmware for S3 and suspend-to-idle,
  including driver rollback, wireless reconnect and the next guest launch.
- [ ] Exercise Quest VR headset, DualSense, joysticks, SpaceMouse, webcams,
  USB sound and Bluetooth devices on the host or in the passthrough guest.
- [ ] Repeat login, sudo and dark theme checks on a physical desktop. Test
  PipeWire audio/video, Bluetooth, Wi-Fi, LinuxBox application launch and
  Disk Manager with real devices.
- [ ] Validate simultaneous CachyOS GPU passthrough and Linux radio gateway
  passthrough with independent devices. Test modern Wi-Fi modes, HaLow, BLE,
  MeshCore, Meshtastic, Reticulum and Wireshark using real supported radios.
