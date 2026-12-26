# Workstation release validation

**December 26, 2026. Use isolated test systems only.** Use a blank VM
or spare hardware. Disconnect unrelated storage. Keep a tested backup
before installing. The [checklist](../../../usr.sbin/bsdinstall/desktop/TODO.md)
records the remaining release work.

See the [R18 results and Debian test instructions](#r18-private-workstation-preview)
for the current preview.

## R18 private Workstation preview

The December 26 amd64 build is an incremental update of R17. It reuses the
R17 userland, distribution sets for lib32 and tests, boot code, package
catalogs and manager. It includes rebuilt GENERIC and affected modules,
updated installer and desktop files, an updated source set and a separate
[private driver package](../../tools/nvidia-witness/README.md). The kernel's
original build string alone cannot identify the image. Use the release
stamp and hashes. The [upstream review](../../adamantium/RELEASING.md#r18-upstream-review)
lists the seven incorporated changes and unresolved merge conflicts.

Verify `Adamantium-0.1.0-dev.18-amd64-workstation.iso` against the SHA-256
and SHA-512 files that accompany the private build.
The ISO verifier checked BIOS and UEFI metadata, the hybrid GPT, live
installer, all five distribution sets, 53 firmware and 1,089 desktop
archives, source consistency and the package plans for all three profiles.
Keep this unsigned build local and use a disposable disk.

| Check | Evidence and limits |
| --- | --- |
| Installer | A fresh 48 GiB ZFS VM with the NVIDIA option preserved unrelated storage and verified the installed package revision, files and kernel module digest. |
| NVIDIA | The module extracted from the private package on the ISO passed startup, 50 full-stack reloads, final unload and WITNESS order checks without the previous leak or duplicate lock warning. No physical GPU was attached. |
| PCI | An emulated xHCI controller returned to the host once with VT-d caching enabled and ten times with caching disabled, including refusal of premature reuse. Physical GPU reset remains open. |
| USB audio | QEMU captured 98,304 active samples per channel at the expected 375 and 750 Hz. |
| Linux jail | A signed Debian trixie bootstrap, VNET apt, unprivileged `hello`, Linux memfd reads, seals and error checks, and jail restart passed. The kernel logged an unsupported madvise operation (102). |
| Displays | Both software-rendered guests passed independent input and resolution changes. [Viewer results](../../../usr.sbin/bsdinstall/desktop/PERFORMANCE.md#r18-viewer-response) distinguish the improved Qt handoff from occasional slow guest responses. |

### Post-build checks on the private ISO

The final ISO contains 5,054,332,928 bytes. Its SHA-256 is
`5c3e474c1287d6e99b3c62903e869d8e51e2add01a044bc7d4ddcf756d9dd2a7`.
The fresh 48 GiB ZFS install on this image reached SDDM and authenticated
Plasma X11 with the NVIDIA packages installed on a virtual framebuffer.
Portals, sudo, audio, VM D-Bus, two independent guest displays, guest
shutdown and logout passed. The ISO verifier and 251 automated tests passed.

These 1080p runs sent 64 simultaneous key pairs each. Entries show
p50 / p95 / maximum milliseconds to the matching guest pixels in Qt.

| Run | Atlas | Boreal |
| --- | ---: | ---: |
| First install with the display fix on an overlay, another install and ISO verification running | 78.4 / 147.3 / 205.1 | 75.1 / 245.0 / 518.5 |
| Final fresh install using the nested Intel settings below | 51.4 / 93.4 / 222.1 | 49.8 / 122.1 / 275.4 |

The CPU model and load differed between runs. The measurements cannot
isolate the effect of either change. The viewer itself delivered frames
faster, but the end-to-end maximum still exceeded R17 in both tests.

### Firmware graphics with NVIDIA installed

With the driver deliberately installed on a machine without an NVIDIA
card, Xorg hit a bus error in `libnvidia-egl-gbm.so.1` during software
GLX startup. Booting without the NVIDIA kernel module still failed.
Selecting the Mesa EGL vendor for SDDM restored login and logout.
The service override only runs for an Adamantium-managed scfb or VESA
display with both vendor manifests present and no GPU device node.
An explicit EGL selection or service environment file takes precedence.

### Repeating the Debian 13 startup test

On an Intel i7-11700F running nested KVM, five pinned 1536 MiB R17 pairs
passed. The pinned 2048 MiB R18 test with PCID exposed panicked during
boot four in `__slab_free` on the guest's RCU path. This differs from
earlier double-fault and out-of-memory reports. Keep the failure in the
regression set. Removing VPID prevented this FreeBSD host from initializing
vmm at all.

For a compatibility run, keep VPID and mask PCID and INVPCID in the
**outer QEMU CPU model**. The two bhyve vCPUs stay pinned to distinct
FreeBSD CPUs. Use the [console fixtures](README.md) with a trusted
cloud image and a fresh output directory.

```sh
cpu=host,vmx-apicv-vid=off,vmx-apicv-register=off,vmx-apicv-x2apic=off,vmx-posted-intr=off
python3 -B tools/regression/bsdinstall/guest_console.py \
    "$host_disk" "$debian_disk" "$output" --cpu "$cpu,pcid=off,invpcid=off" \
    --bhyve-uefi "$BHYVE_UEFI" --agent-dir "$agent_dir" \
    --performance --dual-xhci --tablet-serials --pin-vcpus --memory-mib 2048 --cycles 6
```

With these flags, all 12 boots passed. The test verified two unique
tablet serials, three secondary controller rebinds per boot, raw and
compressed console reconnects and guest-agent reboot or shutdown.

The compatibility setting only applies to this nested test. It leaves
the physical host and normal guest CPU settings unchanged. For comparison
repeat with `--cpu "$cpu"` in a separate directory. Use `--memory-mib 1536`
for the earlier memory limit. A clean sample cannot establish the underlying
cause or prove long-term stability.

### Remaining upstream work

Review [VirtIO PCI cleanup](https://github.com/freebsd/freebsd-src/commit/2cd2ed56a7ec)
on the FreeBSD guest driver, [Intel Bluetooth firmware loading](https://github.com/freebsd/freebsd-src/commit/b7e8f277eb26)
and [RTL8723BE interrupt handling](https://github.com/freebsd/freebsd-src/commit/00d19621a23e)
with the corresponding hardware or failure fixtures. These are separate
from the seven changes included in R18. The wireless authentication
changes still need integration with Adamantium's net80211 and WPA work.

## Identify the image

| Image | Decision | Evidence |
| --- | --- | --- |
| R9 | Withdrawn | A multi-disk test replaced a different imported ZFS pool with the requested name, detached an unrelated GELI provider and missed the primary ESP when a label was taken. |
| R10 | Rejected draft | The D-Bus activation helper was installed with the wrong group. ConsoleKit activation failed. |
| R11 | Disposable tests | The installer checked the selected archives, protected the other devices and ran package scripts in the target chroot. The desktop still needs the checks below. |

The local full R11 image is
`FreeBSD-16.0-CURRENT-desktop-amd64-20261222-r11-full-test.iso`
(4,693,991,424 bytes). Its SHA-256 is
`c45ae59f0ae9ea4f270ec14fb6aa3843f42ef2c5031510b30c526b93c2c995ae`.
The digest identifies this particular build. Rebuilding the same sources
can produce a different digest.

| Component | R11 revision |
| --- | --- |
| FreeBSD installer and source distribution | `48e74864767b589678811d9236aec216007a0b92` |
| Companion vm-bhyve | `3f27543b07bcd8e83901f0e4e7ec1d3246acac08` |
| Reused amd64 world and GENERIC build | Kernel reports `main-n293109-ee761c5748d6` with WITNESS enabled |

R11 reused the compiled world and kernel. The installer scripts, base and
source archives, manifest and hybrid image were regenerated. For historical
verification run `verify-desktop-iso.py` **from the R11 revision** with
the matching source and manager checkouts. The newer verifier requires
additional files. Comparing an older ISO against today's checkout can
correctly report a mismatch.

## What ran on R11

The host ran CachyOS. The FreeBSD machines ran under QEMU/KVM with
disposable disks. Linux ran under bhyve inside one of those machines.

| Check | Observed result | Coverage limit |
| --- | --- | --- |
| Boot and packaging | BIOS and UEFI reached the installer. The five distribution manifests, 1,087 desktop archives and 53 firmware and bootstrap archives verified. | Physical USB firmware remains untested. |
| Storage safety | Missing or corrupt sets, duplicate disks, mounted targets and imported pool conflicts stopped installation. A separate pool, encrypted provider and ESP survived the successful ZFS install. Both mirrored disks received loaders. | Selecting an idle disk still authorizes its erasure. |
| Desktop | Plasma LTS on X11 accepted a password through SDDM. Breeze Dark, PipeWire OSS nodes, the VM widget, D-Bus, graphical authorization and sudo worked. | The KDE authorization agent crashed on logout. |
| Current Plasma | The Intel and NVIDIA package paths installed Plasma 6.8.4. The driver modules loaded in single-user mode. | No physical GPU was assigned. NVIDIA 620.85.02 triggered a duplicate `os.rwlock_sx` warning at `nvidia_os.c:862`. |
| Networking and Bluetooth | The UFS installation loaded offline Intel firmware packages. Simulated radios exercised WPA2, SAE H2E, OWE, protected management frames, enterprise certificate rejection and roaming. ATT tests passed. | Firmware presence and protocol tests do not establish RF performance or interoperability. |
| Nested virtualization | A 7.3.9-1-cachyos kernel passed SMP, memory, VirtIO disk, multiqueue TAP, ICMP, balloon inflation and deflation, and guest poweroff. | This was a minimal kernel fixture. See the [installed guest measurements](../../../usr.sbin/bsdinstall/desktop/PERFORMANCE.md#installed-cachyos-wayland-guest) for a separate test. |

## Changes after R11

These changes are in the source checkout. They do not modify the R11 ISO.

- [USB image preparation](../../../usr.sbin/bsdinstall/desktop/README.md#preparing-a-usb-image)
  moved the backup GPT to the final LBA of a 16 GiB image. The image booted
  from emulated USB under UEFI with automatic discovery and an explicit
  boot index. FreeBSD reported a clean partition table in both cases.
  A byte-for-byte R11 copy on the same oversized medium reported `[CORRUPT]`.
  Use the [USB boot regression](README.md#removable-usb-boot) to repeat both modes.
- QEMU 11.1.4 and edk2-ovmf 202611-1 intermittently reported `Not Found`
  on xHCI before the loader. The same failure occurred with only an EFI
  marker program on a separate FAT volume. Slowing the port did not
  reliably help. An EHCI control completed 20 of 20 standalone boots.
  Confining the disposable xHCI VM to one host CPU completed 100 of 100
  standalone boots in two batches, then 10 of 10 in the new regression
  runner. The prepared 16 GiB image passed six full xHCI boots under this
  scheduling policy, three per selection mode. This is a test workaround.
  Unrestricted scheduling, physical firmware and bhyve performance are
  separate questions. Moving the backup GPT fixes a different issue.
- Automatic graphics selection skips display devices bound to `ppt` and
  distinguishes a controller's PCI vendor from its subsystem vendor.
  A same-vendor host and guest still require explicit PCI ownership.
- A fresh ZFS install used the R11 boot media and packages with the updated
  desktop scripts mounted over the live installer's assets. Automatic
  graphics selection chose the generic framebuffer path. The installer
  preserved the unrelated pool, GELI provider and EFI partition. The new
  system passed Plasma LTS login, desktop portals, audio, sudo, VM D-Bus
  and logout. A second boot with that installed disk as the backing file
  passed the same session checks. A rebuilt ISO still needs archive
  verification and an installation without the overlay.
- The [login test](README.md#full-offline-desktop-installation) now exercises
  desktop portals and logout. It reproduced the original agent failure
  even when QEMU powered off normally. The runner also accepts a shell
  prompt split by a CD-ROM attach message.
- The [Plasma LTS workaround](../../../usr.sbin/bsdinstall/desktop/README.md#plasma-lts-logout-on-r11)
  was tested on separate copies of the installed R11 ZFS disk under KVM.
  The unmodified control logged a KDE Polkit agent signal 10. Patched X11
  sessions with a clean home and a returning user both reached SDDM after
  logout without that signal. A separate run authenticated through the
  graphical agent and `pkexec --disable-internal-agent /usr/bin/id -u`
  returned 0. The tested LTS agent was version 6.6.7. Wayland and other
  versions remain unverified.
- R11's portal frontend 1.22.1_2 logged signal 10 during a previous
  login and signal 11 in a second control run with the new Polkit hook.
  [Version 1.22.2](https://github.com/flatpak/xdg-desktop-portal/releases/tag/1.22.2)
  fixes a caller-disconnect crash. The old log does not establish that
  exact cause. A native FreeBSD build of the 1.22.2 frontend replaced
  only that executable in disposable disk overlays. Two Plasma LTS X11
  runs of five and six login/logout cycles passed. The latter checked
  both Polkit and portal bus owners, FileChooser, Settings, OpenURI and
  return to SDDM each time. The package database still reported 1.22.1_2.
  An earlier accelerated logout test recorded `plasmashell` signals 11 and
  6 in the third session. Four later `--early-logout` cycles passed. Keep
  the prior failure open. The regular test waits for the splash to
  close and the desktop to settle.
- The original NVIDIA 620.85.02 package produced a duplicate
  `os.rwlock_sx` diagnostic on load and leaked 16 bytes on each unload.
  A separate unpatched build with GENERIC assertions panicked when
  destroying an idle mutex. The [local patch generator](../../tools/nvidia-witness/README.md)
  produced a module that passed startup, 50 reloads and final unload
  with matching modeset and NVIDIA DRM modules. The test checked
  `debug.witness.watch=1` and the observed 8 → 11 and 8 → 9 lock-order
  edges. The VM had no NVIDIA PCI device. This leaves actual rendering,
  GPU resets, driver packaging and hardware-specific lock paths open.
- The package portion of `verify-desktop-iso.py --qualification` identified
  both affected components in the archived R11 package set. The matching
  installer warnings also ran inside a FreeBSD test disk overlay. The
  module and frontend used in the successful experiments are absent
  from the signed R11 packages.

## Core and Adamantium Control on December 22

The [Core regression](README.md#headless-core-and-zfs-recovery) installed
offline to an empty 48 GiB ZFS disk under QEMU/KVM. It used the R11
archives and a development overlay for the installer and host tools.
QEMU received SIGTERM after the installer synced the disk, during first
boot. The disk passed `qemu-img check` and the remaining checks resumed
on a copy-on-write child using `--installed-disk`.

- A normal multi-user login verified the sudo policy, loaded vmm,
  initialized vm-bhyve and checked for unexpected Qt, Plasma, SDDM and
  Xorg packages. The local CLI returned hardware inventory, a placement
  preview and a VM list.
- The broker admitted a 768 MiB guest with two vCPUs, separate host and
  I/O cores and a shared L3 cache. The nested CachyOS kernel passed
  the VirtIO multiqueue and Linux boot probes. This exercised a smoke
  image. Installed games and PCI devices require separate tests.
- An unreachable repository left an unmounted environment that the CLI
  refused to trial. A locally signed repository upgraded one disposable
  package from version 1 to 2 on a separate clone. The running root
  stayed on version 1. Five boots verified the trial (2), unconfirmed
  fallback (1), second trial and confirmation (2), persistent default
  and rollback (2), then the restored default (1). The CLI also cancelled
  a pending trial and accepted a new trial request before reboot.
- The Workstation collector identified KVM and refused to count it as
  physical evidence. The Plasma controls ran offscreen. Installed Plasma
  authorization, real workstation updates and the physical matrix remain
  open. Repeat the Core test on rebuilt media without `--source-overlay`.

## Adamantium identity and P0.01

The [source inventory and 56-task reconciliation](../../adamantium/ROADMAP.md)
uses development commit `37ab2a8195d324a99e8feb8831129d4251417ed6`
as its pre-rename baseline. The product name, CLI, installer, Plasma
and artwork now use Adamantium. Prior command names and persisted ZFS
references have explicit compatibility handling.

- Regenerated both logo and loader ZIPs from the corrected source.
  All internal and top-level SHA-256 checks matched. A repeat generation
  with the same host tools produced identical files. Inspected the
  ten-letter vector wordmark and 80×25 welcome and options frames.
- Ran the loader harness against the local releng/15.2 Lua modules
  at `188a89823921121b43c933fdee8060a1775d8dab` with a host Lua 5.4.8
  built from that revision, and against the current development
  modules with the system Lua 5.5.1 interpreter. Fresh install, exact
  old hook upgrade, repeated install, custom-hook rejection, linked-hook
  rejection and removal passed on disposable directories.
- Passed 14 inventory/artwork tests, 136 desktop tests, 47 installer
  tests and the companion vm-bhyve test suite.
- Repeated a full offline Core installation using the R11 ISO and
  current development overlay. Both CLI names addressed the same
  executable. ZFS published matching old and new receipt properties.
  After removing the new local property in the test environment, the
  prior property still selected the validated trial. All five
  confirmation/fallback/rollback boots passed with fixture versions
  2, 1, 2, 2, 1, respectively.
- Ran the [actual EFI regression](README.md#adamantium-efi-theme)
  on a copy-on-write child of that installed Core disk. The welcome
  and boot-options video frames contained the complete corrected
  banner. Space, boot options, Backspace, loader escape and a serial-only
  three-second timeout were exercised. The installed host reached
  authenticated multi-user login. Disabling the theme and then removing
  the matching files restored the native FreeBSD display and login.

These checks use development source and R11's FreeBSD kernel. The
selected release-base build, physical host qualification, full guest
matrix and independent P0.01 review remain open.

## Before wider testing

1. Verify the new full image with `--qualification`, then run the
   [installer regressions](README.md) on that exact image. Keep
   the two serial logs, screenshots, image hash, kernel revision and manager
   revision. Check cold boot without the installation media.
2. Use a spare physical machine to repeat wireless association, reconnect,
   Bluetooth pairing, stereo playback and duplex capture across sleep.
   Record the hardware IDs, firmware versions, negotiated mode and band.
3. Test repeated authorization and logout on X11 and Wayland. Record the
   original kernel messages for any process signal, panic or WITNESS report.
4. Validate FreeBSD PCI assignment using `ppt`. Keep a host
   display and input path. Exercise resets after guest crashes, then test
   native versus guest latency with the [same devices and workload](../../../usr.sbin/bsdinstall/desktop/PERFORMANCE.md#measurement-protocol).
5. Track hardware wake, hibernation, 6 GHz, MLO, HaLow, LE Audio, Venus
   and installed guest compatibility separately. A successful synthetic
   check is evidence only for the code path it exercised.
