# FreeBSD workstation and virtualization host

This fork develops FreeBSD as a bare-metal workstation and low-latency bhyve
host. The native desktop, jails, ZFS and system services provide the daily
working environment. Dedicated Linux guests provide the complete Linux kernel,
GPU drivers, Steam, Proton, development tooling, and radio stacks. CachyOS is
the gaming target. The prepared-guest profile workflow also accommodates
Fedora, Debian, Windows and OpenBSD. The performance goal is native Linux
driver compatibility and near-bare-metal latency for GPU, storage, networking
and input while the FreeBSD desktop remains available.

## Modernization

| Area | Implementation |
| --- | --- |
| GPU and devices | Journalled PCI ownership, dedicated NVIDIA secondary-bus and link reset recovery with bounded retries, per-function PCI identity verification and DMA isolation, Resizable BAR reporting, opt-in write-combining GPU apertures with guest PAT support, IOMMU large pages, interrupt placement and dedicated USB-controller assignment. Managed single-device USB assignment includes physical configuration and alternate-interface changes, two in-flight isochronous batches per endpoint and SuperSpeedPlus reporting. |
| Guest performance | Modern VirtIO block, input, network and console, parallel storage queues, direct TAP reception, optional network multiqueue and RSS, per-pair netmap/VALE rings, physical-core placement with preferred local NUMA memory, wired memory admission, and live VirtIO balloon control and free-page reclamation for unwired guests |
| VM management | Companion [vm-bhyve](https://github.com/sh4un-dot-com/vm-bhyve) Plasma manager, session D-Bus VM controls, live panel and tray actions, workspace shortcuts, suspend inhibition, native capability detection, optimized Linux templates, shared PCI/USB, storage and CPU reservations, guest-agent lifecycle control, coordinated sleep and a local VirtIO GPU or IVSHMEM capture viewer |
| Guest display | Native VM Center with local RFB console, modern VirtIO GPU 2D, isolated VirGL OpenGL and experimental Venus Vulkan rendering, host-visible DMA-BUF, SHM and renderer-owned memory mappings, EGL import of GPU-only linear DMA-BUF scanouts, asynchronous context/queue fences, PCI aperture relocation, scanout up to 4K, integrated input, shared GPU capture, fullscreen display selection and Moonlight/Sunshine streaming |
| Shared memory | Private VirtIO GPU scanout and IVSHMEM regions, latest-frame publication with checked sequence counters, Linux ScreenCast capture and native-versus-guest round-trip measurement. Device regions and VirtIO GPU resource pools are included in host memory admission. |
| Storage | ZFS snapshots and boot environments, read working-set learning and ARC warming, file-backed disk and firmware-variable locks, profile storage and network reservations |
| Desktop | Current or LTS Plasma installer, SDDM login, Breeze Dark, sudo, PolicyKit Workstation Settings, integrated VM panel, PipeWire, WirePlumber, configurable audio buffers, Vulkan and GEOM Disk Manager |
| Wireless and Bluetooth | Offline wireless firmware and package bootstrap, verified installer association, directed access point switching, modern and compatibility radio modes, HE/EHT station negotiation, WPA3 SAE, OWE and BIP-CMAC/GMAC protection, secure 6 GHz admission and 320 MHz channel geometry, MLO association admission and switch preparation, HaLow channel inventory and Morse SDIO firmware staging, Bluetooth 7.0 HCI tracking, bonded HID input, private-address rediscovery, stereo and duplex LC3 over connected ISO, and automatic PipeWire routing |
| Power and recovery | Managed guest shutdown before host sleep, durable workspace journal, PCI readiness and device retry after wake, checked filesystem freeze, VirtIO and NVMe storage restoration, dedicated GPT hibernation storage, reserved-memory polled modern VirtIO and NVMe writes with DMA fencing, durable SHA-256 image commits, one-shot EFI boot selection tied to PCI endpoint identity and a memory restore trampoline |
| Performance validation | Reproducible frame-time, input latency, HID report timing, OpenVR compositor statistics, shared-memory, fio and iperf3 comparisons with hardware inventories. A release acceptance matrix covers five guest operating systems, GPU rendering, native/guest capture provenance and repeated device recovery. |
| Linux applications | LinuxBox with Linux ABI, Debian jails with optional VNET, on-demand SSH/VM application launch, per-app Wayland windows, file and clipboard transfers from VM Center and guest package managers |
| Communications | Independently assignable wireless and USB radio profiles, Wireshark, MeshCore, Meshtastic, Reticulum and Linux radio gateway integration |

## Getting started

- [Desktop installation and workstation guide](usr.sbin/bsdinstall/desktop/README.md)
- [Companion VM manager and workspace profiles](https://github.com/sh4un-dot-com/vm-bhyve)
- [Bhyve profiles, GPU streaming, shared memory and performance measurement](share/examples/bhyve/README.profile)
- [Implementation and hardware acceptance checklist](usr.sbin/bsdinstall/desktop/TODO.md)
- [Performance engineering research and measurement plan](usr.sbin/bsdinstall/desktop/PERFORMANCE.md)

The source-built base and VMM are developed together. AMD64 GENERIC kernel
and userland cross-builds, synthetic protocol and recovery tests, and renderer
integration with the native RTX 3070 exercise the implementation. Native Vulkan
DMA-BUF CPU/GPU coherence, Venus device and memory allocation, a real Vulkan
transfer, asynchronous GPU fences, renderer-owned mapped scanout, and full and
cropped scanout from non-CPU-mappable device-local Vulkan allocations have
passed on the CachyOS workstation's RTX 3070. A locally rebuilt FreeBSD kernel under
KVM passed direct and child-renderer VMM mapping, dedicated GPT storage
registration, HE/EHT parsing, hibernation image, BLE ATT and Core 7.0 command
regressions, including live LE connection state through the native HCI and
L2CAP layers. Native tests also passed BIP-CMAC integrity/replay vectors, LE
Secure Connections pairing vectors, authenticated bond persistence, GATT server
transactions, HID input-report discovery and Bluetooth 7.0 encryption events. Ten
complete synthetic hibernation image write, verify, load, consume and disk
restoration cycles passed through the polled VirtIO writer with PCI bus-master
fencing. Three full-driver ACPI suspend rehearsals fenced seven PCI endpoints
and restored the original permissions with resumed disk I/O. The rebuilt EFI
loader restored a synthetic saved memory image
and consumed its commit in OVMF. Automatic resume also passed partition UUID,
image digest and one-shot firmware request tests. Early Q35 PCI and ACPI
timer restoration also passed ten consecutive real S3 transitions with disk
I/O after wake. Nested guest CPU execution encountered the
same KVM emulation failure on both the rebuilt and upstream FreeBSD kernels
with full nested APIC virtualization exposed. Disabling the outer KVM APICv
features allowed the rebuilt VMM to execute guest code, including shared
host-memory reads and writes. The subsequent Linux boot exposed an unsupported
IBPB capability inherited from KVM on Intel. The legacy CPUID mask now covers
both host vendors, following [FreeBSD review D61316](https://reviews.freebsd.org/D61316).
The CachyOS 7.3.9 kernel subsequently booted with two vCPUs in bhyve, using a
minimal initramfs and official UEFI firmware. Guest memory checks, VirtIO block
write/flush/read, VirtIO network ICMP and guest poweroff all passed.
Seven real software-hibernation poweroff and cold EFI restoration cycles
preserved live FreeBSD process state and disk I/O under KVM. The synced
amd64 buildworld using an external Clang toolchain and GENERIC buildkernel
passed on CachyOS, including the standard Lua and Forth EFI loaders and
native LC3 utility. The local build excludes the bundled compiler toolchain.
Native BLE HID
input reached two evdev collections. The native HCI ISO, PACS/ASCS,
LC3 codec, secure RSN and 320 MHz channel geometry regressions passed.
The NVMe writer also completed actual poweroff and cold restoration with
512-byte and 4 KiB logical sectors, including continued I/O to a mounted
filesystem on the same NVMe namespace, including two additional cycles on
the synced legacy `nvd` stack. Three
consecutive S3 wake cycles restored both the VirtIO root disk and NVMe data
disk. A longer KVM run verified driver rollback, both disks and network
reconnection over 100 S3 cycles, then launched the CachyOS kernel fixture
under bhyve. EFI resume requests now bind the original PCI topology, which the loader
verifies before image consumption. The loader fences endpoint DMA after EFI
boot services exit. With the revised EFI allocation logic, four additional
NVMe and three VirtIO cold-restoration cycles passed, including recovery from
actual firmware allocation conflicts. A changed PCI topology was rejected
before consuming the image, and the original commit marker remained readable
after the cold boot.
Native regressions passed BIP-GMAC-128/256, a simulated AP/station association
with 520 response IE bytes delivered through the native routing socket, MLO
mapping and S1G geometry checks, LE private-address resolution against
persisted bonds and ASCS endpoint states. Native scan results now carry beacon
TSF and age, and the SDIO bridge passed a simulated multi-function card's
attachment, register and FIFO transfers, interrupt dispatch and detach.
All 84 desktop Python regressions and 14 companion vm-bhyve regression
scripts passed on the CachyOS build host. VM Center can provision and manage
standalone jails and select a configured monitor input. FreeBSD VM tests
covered VNET restart, station SA Query logic, GPT layout restoration, FAT
and ext formatting, offline ext4 shrink, verified partition moves and
rollback on a memory disk. In nested bhyve, Debian recovered both legacy
and modern VirtIO disks after forced guest poweroff during writes.
Monitor commands and Bluetooth resolving-list operations
were tested with simulated replies. Physical interoperability remains open.
An isolated real PipeWire and
WirePlumber session selected the new LE Audio sink and source automatically
and transferred nonzero PCM in both directions. The companion vm-bhyve
workstation-native regression also passed its hibernation capability and
guest-device checks.

The amd64 test release includes 53 verified FreeBSD Ports packages for
Intel, Realtek, MediaTek and Qualcomm wireless firmware, Intel Bluetooth
firmware, pkg and certificate trust. The installer performs an event-driven
Wi-Fi scan, supports WPA2, WPA3, enhanced open and certificate-validated
enterprise networks, and verifies association before saving credentials.
The modern radio mode is enabled on the installation medium and desktop
installations. Native FreeBSD regressions passed per-link MLO association
admission, Morse HaLow SDIO address-window and firmware staging tests, and
stereo duplex LC3 transport through the native HCI ISO interface. The
workstation ISO booted through UEFI in QEMU/KVM and the live installer
completed a WPA2/CCMP association between two simulated native radios.
The FreeBSD wireless regression also completed WPA3 SAE hash-to-element
and Enhanced Open (OWE) associations on wtap, including mandatory PMF,
group rekey and reconnection. Physical 6 GHz and Wi-Fi 7 testing remains open.
Plasma Workstation Settings can join, remember, reconnect to and forget
personal networks separately on each interface. It can also switch between
access points on a saved network. Two simulated WPA2 access points on
channel 1 passed 101 directed handoffs followed by automatic recovery when
the selected access point disappeared. The restart and incorrect-password
rollback tests also passed.
An isolated PipeWire and WirePlumber session also exchanged stereo
playback and microphone PCM concurrently.
The workstation now supports opt-in adaptive VirtIO batching, direct
multiqueue TAP receive, per-domain balloon reserves, and live guest page
size and interrupt counters. Workstation Settings can check wireless sign-in
on request. The LE Audio launcher restores prior PipeWire preferences on
disconnect. See the [nested TAP and ZFS measurements](usr.sbin/bsdinstall/desktop/PERFORMANCE.md#tap-round-trips)
for limitations and an unresolved Debian boot fault.

The test ISO installed onto a new GPT/UFS virtual disk, installed pkg,
CA roots, Intel Wi-Fi and Bluetooth firmware without network downloads,
and booted from its installed EFI partition. The installed bhyve and VMM
passed nested CachyOS kernel, shared-memory, SMP, VirtIO storage and network
checks. A separate installed CachyOS guest booted twice in bhyve, ran Weston
at 800×600 and 1280×720 and verified keyboard and tablet input through
VM Center's console and shared display workers. The
[128 key-to-frame samples](usr.sbin/bsdinstall/desktop/PERFORMANCE.md#installed-cachyos-wayland-guest)
showed high tail latency with nested software rendering. Installed Debian
13 and Fedora 45 cloud guests also initialized
the VirtIO GPU framebuffer and USB tablet, switched queue counts and
reprogrammed RSS. Both missed some 1 kHz shared-memory deadlines. Tests on
two virtual NUMA nodes verified physical page placement for pinned, wired
guests and the manager's response to changes in available host memory. See
[guest measurements and limits](usr.sbin/bsdinstall/desktop/PERFORMANCE.md#nested-linux-guest-results).
Full workstation test media can include the native compiler and linker,
32-bit compatibility libraries, manual pages, test and source distributions,
and a signed offline Ports repository containing both Plasma desktop
profiles and their application and driver dependencies. The installer
uses the bundled repository when present and retains the normal online
configuration for subsequent package upgrades. Earlier engineering
images used smaller base and kernel sets.

**R9 has been withdrawn. Do not install it.** An additional multi-disk
test reproduced data loss when the requested ZFS pool name matched an
unrelated imported pool. The old installer could also detach unrelated
GELI providers and omit the primary EFI system partition from fstab.

The R10 draft also failed desktop qualification because its D-Bus
activation helper received the wrong group. Use the R11 full amd64 test
image for isolated testing. It checks local
distribution archives before partitioning, refuses imported pool name
conflicts and busy disks, and checks EFI loader installation. The offline
desktop installation stages about 3.2 GiB of packages on the target
temporarily so package scripts run inside the installed system. The release
verifier compares the live installer with the copy in `base.txz` and
the source tree. See the [installer regression instructions](tools/regression/bsdinstall/README.md)
for the offline UFS, ZFS, Plasma and nested guest tests.
Use a disposable target, disconnect valuable drives and keep verified
backups. Physical hardware acceptance is still in progress.

## Beta readiness and hardware validation

The available CachyOS workstation has an Intel AX201/AX1650i-class Wi-Fi 6
adapter (2.4/5 GHz) and Intel Bluetooth 5.2 controller. Firmware selection
for both is integrated into the installer. A native Linux radio scan found
networks on 2.4 and 5 GHz, and the connected Bluetooth peripheral remained
available throughout testing. The current workstation tests exercise the
FreeBSD drivers' protocol and power paths through disposable KVM guests.
Physical FreeBSD-host hibernation and IOMMU restoration, secure 6 GHz/Wi-Fi 7
radio interoperability, full MLO link establishment and switching, a native
HaLow MAC driver, physical LE Audio rediscovery, reconnection and audio routing,
Bluetooth 7.0 radio validation, complete Linux guest Venus
execution and physical device compatibility and latency validation remain
open. The [beta checklist](usr.sbin/bsdinstall/desktop/TODO.md) tracks these
items alongside install and compatibility testing.

The native CachyOS RTX 3070 GPU and device-inventory checks passed, together
with Vulkan DMA-BUF CPU/GPU coherence. A 1 kHz native shared-memory probe
completed all 10,000 exchanges with a 0.700 microsecond p99 round trip and
70.950 microsecond p99 scheduled latency. The processes were unpinned.
The [acceptance manifest](share/examples/bhyve/acceptance.json) provides a
repeatable hardware qualification run with editable profiles, workloads and
limits. Nested runs and missing physical evidence remain pending in the matrix.

The current Plasma installation completed from the FreeBSD package repositories
in a disposable FreeBSD KVM guest. The installer's Plasma 6.6 LTS/X11 option
was exercised on the no-DRM virtual workstation, and an authenticated SDDM login
successfully reached the Plasma desktop with the VM panel widget and tray.
The installed Qt manager and Workstation Settings passed native session-bus
tests, and the Plasma widget's live API passed on CachyOS. The companion VM
manager has also passed native FreeBSD integration
under KVM, including shared host reservations, actual kernel RAM reclamation,
USB driver detach/verify/restore on a QEMU-emulated tablet, independent xHCI
controllers, IVSHMEM initialization and local console/agent access modes.
The guest CPUs were held by the debugger during device initialization.

FreeBSD Source:
---------------
This is the top level of the FreeBSD source directory.

FreeBSD is an operating system used to power modern servers, desktops, and embedded platforms.
A large community has continually developed it for more than thirty years.
Its advanced networking, security, and storage features have made FreeBSD the platform of choice for many of the busiest web sites and most pervasive embedded networking and storage devices.

For copyright information, please see [the file COPYRIGHT](COPYRIGHT) in this directory.
Additional copyright information also exists for some sources in this tree - please see the specific source directories for more information.

The Makefile in this directory supports a number of targets for building components (or all) of the FreeBSD source tree.
See build(7), config(8), [FreeBSD handbook on building userland](https://docs.freebsd.org/en/books/handbook/cutting-edge/#makeworld), and [Handbook for kernels](https://docs.freebsd.org/en/books/handbook/kernelconfig/) for more information, including setting make(1) variables.

For information on the CPU architectures and platforms supported by FreeBSD, see the [FreeBSD
website's Platforms page](https://www.freebsd.org/platforms/).

For official FreeBSD bootable images, see the [release page](https://download.freebsd.org/ftp/releases/ISO-IMAGES/).

Source Roadmap:
---------------
| Directory | Description |
| --------- | ----------- |
| bin | System/user commands. |
| cddl | Source code for third-party software under the Common Development and Distribution License. |
| contrib | Source code for third-party software. |
| crypto | Source code for cryptographic libraries and commands (see [crypto/README](crypto/README)). |
| etc | Template files for /etc. |
| include | System include files. |
| kerberos5 | Build system for Kerberos 5 (Heimdal). |
| krb5 | Build system for Kerberos 5 (MIT). |
| lib | System libraries. |
| libexec | System commands intended to be executed by other commands or daemons. |
| packages | Base system packages. |
| release | Makefiles and scripts used for building releases and VM images. |
| rescue | Build system for statically linked /rescue commands. |
| sbin | System commands. |
| secure | Build system for cryptographic libraries and commands (excluding Kerberos). |
| share | Shared resources. |
| stand | Boot loader sources. |
| sys | Kernel sources (see [sys/README.md](sys/README.md)). |
| targets | Support for experimental `DIRDEPS_BUILD` |
| tests | Tests which can be run by Kyua.  See [tests/README](tests/README) for additional information. |
| tools | Ancillary utilities and tests (not included in the build). |
| usr.bin | User commands. |
| usr.sbin | System administration commands. |

For information on synchronizing your source tree with one or more of the FreeBSD Project's development branches, please see [FreeBSD Handbook](https://docs.freebsd.org/en/books/handbook/cutting-edge/#current-stable).
