# Workstation test procedures

Add `--display-damage` to an isolated `desktop_profile.py --display-pair`
run to exercise the experimental 2D path on Atlas. Boreal keeps full
frame publication. R19 also saves and restores the displays over D-Bus
and exercises a pinned guest request. Add `--display-launcher` to exercise
System Health, check the three cloud commands, export a Linux launcher,
pin it and Atlas twice and capture `quick-launch.png`. This modifies the
test account's dock. Use disposable guests and accounts.
For nested Debian failures, `guest_console.py --vcpus 1` selects a
single guest CPU and `--disk-queues 1` selects one VirtIO block queue.
Change one option at a time. Both defaults are two. Save the serial log
from each run even if a later boot succeeds. The host reports the requested
queue count. The cloud guest reports `GUEST_BLOCK_QUEUES vda N` from
`/sys/block/vda/mq` when available. If a failure precedes cloud-init,
look for the kernel's `virtio_blk` queue message. On failure the runner
preserves the first fault and udev timeout, then samples live vCPU counters
and register state twice if the VM is still present.

Start with the [validation record](VALIDATION.md) for image identifiers,
known issues and the test boundaries. Keep the R40 preview local and use disposable disks.
The procedures here describe the current checkout.

| Test | Prerequisite |
| --- | --- |
| [Removable USB](#removable-usb-boot) | Prepared USB image file, KVM, QEMU and OVMF |
| [NVIDIA lifecycle](../../tools/nvidia-witness/README.md#verify-before-deployment) | Matching driver stack and a test kernel with WITNESS enabled |
| [Full desktop](#full-offline-desktop-installation) | Signed offline package set, base compiler, lib32 and the bundled manager |
| [Headless Core and recovery](#headless-core-and-zfs-recovery) | Same full media, KVM, OVMF, xorriso and a new private output directory |
| [Nested Linux](#booting-a-linux-kernel-under-the-installed-bhyve) | Nested virtualization and a disposable EFI Linux image |
| [Memory](#concurrent-guest-memory-pressure) and [storage](#guest-disks-and-console) | Previously installed guest disks and overlay space |
| [CachyOS desktop](#installed-cachyos-wayland-guest) and [graphics](#controller-identity-vulkan-and-proton) | Installed Linux userspace and matching guest tools |
| [Sign-in and audio](#sign-in-and-audio) and [sleep](#repeating-sleep-and-hibernation-on-the-installed-uefi-disk) | Isolated session or disposable VM with matching firmware |

## Local checks

Run the source tests from the checkout root. These commands do not partition
drives or start a physical host installation.

```sh
python3 -B -m unittest discover -s tools/regression/bsdinstall
QT_QPA_PLATFORM=offscreen python3 -B -m unittest discover -s usr.sbin/bsdinstall/desktop
make -C ../vm-bhyve test
```

The first suite also checks the local workstation guides for broken file
links, missing headings, invalid JSON and shell syntax errors. It parses
the command examples without running them. The manager suite requires the
adjacent companion checkout.

## Removable USB boot

Prepare a [USB image file](../../../usr.sbin/bsdinstall/desktop/README.md#preparing-a-usb-image)
from verified full amd64 media. Use a new output directory. The runner
creates two temporary qcow2 overlays, each with fresh OVMF variables, and
attaches one at a time to an emulated USB controller.

```sh
python3 -B tools/regression/bsdinstall/usb_boot.py workstation.img new-usb-boot
```

The first run uses firmware discovery. The second sets `bootindex=1`.
Both runs require a live installer shell, a clean GPT on `da0`, boot and
EFI partitions, the distribution manifest, desktop bundle and modern Wi-Fi
setting. Inspect `discovery/serial.log` and `priority/serial.log`.

The xHCI test uses Linux `taskset` to keep all threads of that QEMU process
on one allowed CPU. This reduced intermittent failures before the loader.
It applies only to these disposable boots. The runner records the setting
in `affinity.txt`. Select `--boot-cpu N` for a specific allowed CPU,
or `--boot-cpu unrestricted` to measure the unmodified scheduling behavior.
EHCI defaults to unrestricted. For repeated cold boots use `--rounds N`.
Each round starts both modes with fresh firmware state. The first failure
stops the run and preserves its log.

```sh
python3 -B tools/regression/bsdinstall/usb_boot.py workstation.img new-ehci --controller ehci
python3 -B tools/regression/bsdinstall/usb_boot.py workstation.img new-baseline --boot-cpu unrestricted
python3 -B tools/regression/bsdinstall/usb_boot.py --efi-probe new-control --rounds 5
```

The standalone control requires Clang, lld-link, dosfstools and mtools.
It builds a 64 MiB FAT volume containing only an x86-64 EFI application.
The program emits a marker to a QEMU debug port before returning. Require
that exact marker for each boot. A missing marker isolates the failure
to a path that requires neither FreeBSD nor GPT. Retain `marker.log` and
`serial.log` with QEMU, OVMF, controller and affinity details. Test physical
media and motherboard boot menus separately. Never reuse the boot test's
CPU setting for hypervisor performance measurements.

## Firmware and chipset boot checks

On an amd64 KVM host with QEMU and OVMF, run the ISO without a target disk
or network. Use new output directories. The runner verifies the installer,
boot method, desktop bundle, USB driver and tablet, then powers down.

```sh
python3 -B tools/regression/bsdinstall/firmware_boot.py "$ISO" "$RUN/boot" --cpu "$CPU"
python3 -B tools/regression/bsdinstall/firmware_boot.py "$ISO" "$RUN/control" \
    --cpu "$CPU" --machine pc --firmware UEFI --cdrom ide
```

The first command tests BIOS and UEFI with i440FX and Q35. All four
start with the tablet on xHCI. The default `--cdrom auto` attaches
the ISO to VirtIO SCSI on both OVMF machines. BIOS uses the chipset
drive. The second command tests the i440FX IDE path that can stall
before the loader. Substitute `--machine q35` to test the affected SATA
path. Use `--controller ehci` to change only the USB controller.
Retain the serial logs and record the QEMU and firmware versions.

For an existing i440FX or Q35 UEFI command replace its `-cdrom` or chipset
optical drive with the following arguments. Place any second test CD on
the same SCSI bus with a distinct drive ID. Leave the boot disk alone.

```sh
-drive "if=none,id=iso,file=$ISO,format=raw,media=cdrom,readonly=on" \
-device virtio-scsi-pci,id=scsi -device scsi-cd,bus=scsi.0,drive=iso
```

## Offline UFS installation

Run from the source root on an amd64 Linux host with KVM, Python 3.11 or later,
QEMU, OVMF and xorriso. Build the workstation ISO with its [offline firmware
bundle](../../../usr.sbin/bsdinstall/desktop/README.md#workstation-test-installation-media).
Build `tools/tools/wtap`, `tools/regression/net80211/pmf` and
`tools/regression/bluetooth/att` in the same FreeBSD amd64 build environment.

```sh
python3 -B tools/regression/bsdinstall/workstation_iso.py \
    /path/to/workstation.iso /path/to/amd64.amd64 /path/to/new-test-directory
```

Use `--code` and `--vars` to select a matching pair of OVMF images if they
are outside `/usr/share/OVMF/x64`. The test creates a fresh 16 GiB sparse disk
and a separate CD with the test tools. QEMU has no network adapter. It installs
GPT/UFS, checks the distribution hashes, installs the Intel wireless and
Bluetooth firmware packages, and boots the disk with fresh EFI variables
and the installer CD removed. The second boot checks the desktop assets,
Bluetooth HCI module and ATT regression, PMF, wtap WPA2 personal and
enterprise association, SAE H2E, OWE, failed server-domain verification,
group rekey and reconnection with mandatory PMF, saved networks,
directed roaming between two same-SSID access points and automatic recovery,
VNET restart and GPT restoration on a separate memory disk.
The output directory retains both serial logs and the disk for investigation.
If the manifest includes `lib32.txz`, the installer also selects it and
checks the installed 32-bit ELF interpreter and C++ runtime.

Pass `--shm-tests /path/to/programs` to include `posixshm_test` and
`memfd_test` from `tests/sys/posixshm`. Link the FreeBSD programs with
`libprivateatf-c.a` if the target omits the tests distribution. The runner
requires explicit ATF passes for large-page locking, partial unlock, sealing,
truncation, mappings and descriptor duplication. To exercise the 2 MiB
case in a small KVM instance, append `,pdpe1gb=off` to its `--cpu` option.
Leave larger pages enabled when testing 1 GiB mappings on a suitably
provisioned host.

Use `--roam-round-trips 50` for 100 directed handoffs. Each switch must
finish authentication on the requested BSSID without changing either
profile file. The test then makes one final switch and takes that AP down
to check automatic recovery. Both simulated APs use channel 1. Physical
cross-channel, multi-band and driver-specific handoffs need separate tests.

The resulting disk is a disposable test installation. It has no login
password configured. Keep it isolated. The test does not download Plasma,
pass through a physical radio or exercise monitor hardware.

## Full offline desktop installation

Build a full workstation ISO with the signed package bundle and the native
toolchain. The ISO verifier checks the boot metadata, distribution manifests,
required compiler and runtime files, package digests and bundled manager
sources. Then install and log in using the graphical regression.

```sh
python3 release/tools/verify-desktop-iso.py /path/to/disc1.iso \
    --source /path/to/freebsd-src --manager /path/to/vm-bhyve
python3 -B tools/regression/bsdinstall/desktop_profile.py \
    /path/to/disc1.iso /path/to/new-profile-directory --filesystem zfs
```

On builds with the Quick Launch panel, the session also checks menu entries,
desktop actions, console delegates, installed Plasma modules and public
`adam` help. The test parses Settings and VM arguments without dispatching
the operations. Look for `DESKTOP_LAUNCHERS_PASSED` in the guest log.

On R39 and later, `DESKTOP_BROWSER_PASSED` checks the installed start
page, the default browser and the HTTP, HTTPS, HTML and XHTML handlers
in a fresh session. Launch Falkon, dismiss any KDE Wallet setup in the
disposable account and check **Ctrl+T** and the offline help. Open a
local HTML file and a loopback URL with `xdg-open`. Check the tab titles
and the server request. Use a networked guest for HTTPS and Brave Search.

From R40, check `DESKTOP_EXPLORER_PASSED` and open **Appearance → Tools**.
Check the Adamantium style in Plasma Theme Explorer. In Global Theme
Explorer, check Original and then the Onyx preview without applying it.
Verify that Original remains active. Check the publisher mark in Icon
Explorer under `akita-labs-inc`.

In a fresh Falkon profile, check DuckDuckGo on the start page and in
the toolbar. Switch providers on the page and open another tab to
check the selection. Add Brave Search and Bing from the toolbar and
verify that they remain available after restarting Falkon. Check both
Bitwarden regions up to the sign-in screen without entering credentials.

Add `--check-hardware --isolated-link` to test search, the offline help
topics, PipeWire controls and link counters with an isolated Ethernet
segment. The flag adds no uplink. Check for `SETTINGS_GUIDE_PASSED` and
`LINK_SAMPLE_PASSED` in the guest log.

Use `--default-workstation --check-appearance` on a fresh R40 installation
to select the recommended desktop profile and let the installer choose
the Plasma version and session for the display. The test previews and
applies each Adamantium theme in the disposable account. It checks the
colors, wallpaper, session splash, Undo, panel layout and pinned launchers. From Onyx,
it also changes all five icon styles and exercises icon Undo. On builds
with **Browse app icons**, it checks that the catalog is installed and
renders sample launcher icons in all ten light and dark packages. Inspect
the Onyx desktop, Icons and Pulse screenshots in addition to
`appearance-original.png`, `appearance-ember.png`, `appearance-pearl.png` and `appearance-halo.png`.

Add `--check-hardware --resolution 1920x1080` on builds containing the
Hardware page and Linux X11 runtime. The normal desktop user must see
UEFI, the USB controller and tablet. The test runs both on-demand checks
and captures `hardware.png`. The unaccelerated VGA fixture must report
software rendering and no Linux Vulkan GPU.

The graphical runner also needs Pillow and OpenSSL. Use a new, private
output directory for each run. Allow space for the installer image, the
virtual disk and package staging. A temporary filesystem can reach its
quota even when system memory remains available.

The profile regression boots a new isolated 48 GiB virtual disk, installs
Plasma LTS from the medium with its network adapter disabled, compiles and
runs 64-bit and 32-bit C programs, and checks the ZFS guest datastore. It
creates the temporary wheel user `desktoptest` with the password `password`
and uses the local RFB client to log into SDDM. The root console uses a
separate, randomly generated password. Keep these disposable disks offline.
The regular installer has no preset desktop password.

The session probe checks KDE, its runtime
directory, the dark theme, WirePlumber, the PipeWire PulseAudio server,
Python Qt bindings, VM manager D-Bus and sudo. The test also checks
the D-Bus activation helper's owner, group and mode inside the installed
system, removal of the temporary package repository and ConsoleKit
activation at login. It records the portal package and executable versions,
checks FileChooser, Settings and OpenURI on the session bus and checks for
changes of the portal or Polkit D-Bus owner as the splash exits. It
requests logout through KDE, waits for the shell and Polkit
agent to exit and checks for the returning greeter. The runner includes
new system messages from this login in `installed.log`. A kernel panic,
process crash, WITNESS lock diagnostic or misplaced backup GPT fails the
test even when the guest powers off normally. Keep the serial logs and
screenshots, including those from unsuccessful runs.

To repeat login without reinstalling, use only a disk created by this
runner. The overlay uses the existing disk as a read-only backing file.
The account setup resets passwords inside that disposable overlay.

```sh
python3 -B tools/regression/bsdinstall/desktop_profile.py \
    /path/to/disc1.iso /path/to/new-login-directory --filesystem zfs \
    --installed-disk /path/to/new-profile-directory/disk.qcow2 --login-cycles 5
```

Each cycle uses the same test account and a new SDDM session. Later
screenshots go in `login-02` and subsequent directories. A crash earlier
in the run fails the test even if every later session worked. On R16 and
later, add `--exercise-search` to open search with Meta + Space, capture
`search.png` and test logout with KRunner still loaded. Repeat in
a separate output directory with `--early-logout` to exercise logout
without waiting for splash completion and five seconds of idle time.
Keep those results separate. An overlay tests the packages and scripts
already on its backing disk.
Use a fresh install to qualify newly built media. In a separate interactive
run, test a graphical authorization prompt, cancel once, then authorize
`pkexec --disable-internal-agent /usr/bin/id -u` and check for UID 0.
Sign out and inspect the current boot's messages for a Polkit or portal
crash. Verify another login before declaring the session stable.

The ZFS run first checks that missing media, a duplicate target and an
imported pool name collision fail before the empty test disk receives a
partition table. It keeps a second pool, a GELI provider and a conflicting
`efiboot0` label attached through installation. It checks the original
pool GUID and marker, GELI attachment, unrelated ESP checksum, and both
EFI loaders on the new primary partition. All devices are disposable
and created inside the VM. The verifier also compares the live installation
commands, supporting shell libraries and desktop files with `base.txz`.

## Headless Core and ZFS recovery

Run on a Linux workstation with KVM, QEMU, OVMF, OpenSSL and xorriso.
The runner creates a new 48 GiB sparse disk and uses 8 GiB of VM RAM.
Reserve at least 10 GiB of free working space. The disk, generated
package signing key inside it, temporary login material and logs belong
to a disposable, disconnected test VM. Keep the output directory private.

```sh
python3 -B tools/regression/bsdinstall/core_profile.py \
    /path/to/disc1.iso /path/to/new-core-test
```

The runner selects `BSDINSTALL_DESKTOP_PROFILE=core`, signs in on the serial
console after a normal boot, verifies the edition, managed app list, VM
manager, VMM, ZFS datastore and sudo configuration, and checks for unwanted
graphical packages. Expose hardware virtualization to the VM even without
a Linux guest image so that the VM manager can initialize. The runner tests
inventory and placement and requires the hardware qualification probe to
reject the virtual host. For a nested guest run, build the
[Linux test image](../vmm/linux-smoke/README.md) and add
`--linux-image /path/to/linux-boot.raw`. On the Intel reference host use
the [nested VMX options](../vmm/linux-smoke/README.md#nested-vmx) as the
value of `--cpu`. The guest test uses a four-CPU virtual host with one
shared L3, reserves CPU 0, pins vCPUs to 1 and 2 and places I/O on 3.

The first staging attempt has no registered apps and must leave the boot
environments unchanged. The runner installs a disposable package, registers
it and signs a local repository with its replacement. It temporarily hides
the repository. Staging must fail before cloning and a trial must be refused.
After restoring the repository, the runner upgrades the test app in a new
ZFS clone. It cancels a pending trial and requests another. Verify the package
version and database on the one-shot boot, the unconfirmed fallback, the
second trial, permanent activation and rollback.
The runner checks the VM list after each boot and preserves each serial log.

For development with an older full test image, `--source-overlay` replaces
the selected live installer scripts, host tools and OS identity script with
files from the checkout. On a resumed test it refreshes the update tools
in the child disk. Keep those results separate. Release qualification requires an
unmodified, verified image and a separate physical run.

If a run stops after installation and before the guest checks, keep the
original `disk.qcow2` and `installer.log` together. Stop the original VM.
Use a new output directory, the same media and options, and add
`--installed-disk /path/to/original/disk.qcow2`. The runner checks the
installer log and qcow2 consistency, creates a copy-on-write child and
looks for the test marker inside the guest. Use only this runner's fresh
disposable installation. It changes the test root password, packages
and boot environments on the child. Keep the backing disk unchanged for
the lifetime of the child. Record resumed runs separately from fresh ones.

## Adamantium EFI theme

On the completed disposable Core disk, create another copy-on-write
child for loader tests. Keep its original installer log alongside the
backing disk.

```sh
python3 -B tools/regression/bsdinstall/loader_theme.py \
    /path/to/core-test/disk.qcow2 /path/to/new-theme-test
```

Use the same nested VMX options when needed on the Intel test host.
The runner stages the current source theme after checking the target
and changes the disposable root account's password. It checks the
welcome menu, Space pause, boot options, return to the menu and escape
to the loader prompt. It then selects the serial console and verifies
normal login after the countdown. It checks login again with the theme
disabled and after file-checked removal. Keep both video frames and all
four serial logs. Repeat against the actual pinned Core release image
for P1.02.

## Booting a Linux kernel under the installed bhyve

On a host with nested virtualization, build the [Linux smoke
image](../vmm/linux-smoke/README.md) and include the firmware from the
FreeBSD edk2-bhyve package. The kernel and its modules come from the Linux
workstation. On the CachyOS test host, the following configuration exercised
the installed FreeBSD hypervisor and the Linux VirtIO drivers.

```sh
sh tools/regression/vmm/linux-smoke/make-image.sh /tmp/bhyve-linux-test
python3 -B tools/regression/bsdinstall/workstation_iso.py \
    /path/to/workstation.iso /path/to/amd64.amd64 /path/to/new-nested-directory \
    --linux-image /tmp/bhyve-linux-test/linux-boot.raw \
    --bhyve-uefi /path/to/BHYVE_UEFI.fd \
    --cpu host,vmx-apicv-vid=off,vmx-apicv-register=off,vmx-apicv-x2apic=off,vmx-posted-intr=off
```

The CPU overrides are specific to Intel nested VMX. Omit them on AMD.
If QEMU reports a KVM internal error, the runner stops waiting for the
Linux startup marker. Save the original serial log and CPU settings.
This test requires both Linux success markers and a guest poweroff.
Use `--network vale` to run the same test with two independently scheduled
netmap rings and a TAP peer attached to the virtual switch. The default
uses one TAP descriptor for the two guest queue pairs.

To include the [periodic wake-up test](../vmm/linux-smoke/README.md#periodic-wake-up-test),
set `BHYVE_WAKEUP=1` on the image build command. After the run, use
`python3 -B share/examples/bhyve/vmbench.py wakeup --serial /path/to/new-nested-directory/installed.log`
from the source root. Keep nested timings separate from bare-metal results.

Add `--performance` for the installed kernel and bhyve performance checks.
Build `virtio_pci_test` in `usr.sbin/bhyve/tests`, plus
`tools/regression/vmm/amdvi`, `tools/regression/vmm/tap`,
`tools/regression/net80211/he` and the matching test-only kernel module
in `tools/regression/net80211/sdio`. The test checks page mapping coverage
with lazy and wired guests, the DMA page table implementation, the TAP
prefix ioctl, batching, MLO planning and simulated SDIO firmware staging.
The nested Linux test then uses adaptive batches. Use the default TAP backend
to exercise direct receive with multiple guest queues.

Add `--numa` to expose two unequal memory domains and four SMT core pairs.
The installed-system test exercises vmprofile and the packaged vm-bhyve
planner, verifies explicit memory policy precedence and checks the change in
per-domain free pages for 1280 MiB and 512 MiB wired guests. It checks the
manager's recommendation under pressure and again after release, then boots
the Linux fixture with vCPUs and memory on the larger domain. Run this test
only on the isolated host created by the harness. Per-domain page counts
include unrelated allocations on a busy workstation.

Build `rfb_test` and `usb_tablet_test` in `usr.sbin/bhyve/tests` and add
`--viewer` to run both native FreeBSD regressions on the installed disk.
They cover raw and compressed updates, resize and local input-only mode,
delayed tablet polling, motion coalescing, wheel and button ordering,
overflow, reset and partial USB string descriptor reads. The runner also
checks the bundled vm-bhyve tablet serial setting against the installed
bhyve configuration parser. These tests travel on the test payload CD.

For the live memory regression, build `tools/regression/vmm/reclaim` and
the `virtio_balloon_test` target in `usr.sbin/bhyve/tests` in the same
FreeBSD build environment. Build the Linux image with `BHYVE_BALLOON=1`
and add `--balloon` to the installer command. This runs the parser and VMM
reclamation tests, then requires live guest statistics, a conditional
32 MiB target change, rejection of the reused sample and a return to zero.

### ZFS mirror and ELF core checks

Use a disposable amd64 ZFS Workstation installation with the regression
marker, Python, a C compiler, 32-bit libraries and WITNESS. The common
runner requires the firmware file even for these host-only checks.
Use new output directories and a kernel that matches the installed modules.

```sh
python3 -B tools/regression/bsdinstall/zfs_recovery.py "$INSTALLED" "$RUN/zfs" \
    --bhyve-uefi "$BHYVE_UEFI" --cpu "$CPU" --check-encryption
python3 -B tools/regression/bsdinstall/core_notes.py "$INSTALLED" "$RUN/cores" \
    --bhyve-uefi "$BHYVE_UEFI" --cpu "$CPU" --kernel "$TEST_KERNEL"
```

Both runners open the disk with QEMU snapshots. The ZFS probe creates
two private files in guest tmpfs. It checks rollback, cloning and sparse
file deallocation, exports the mirror, alters one replica, scrubs and
verifies both exported copies. `--check-manager` includes this checkout's
ZFS manager and a second file-backed pool. It requires a failed full
transfer under a 1 MiB quota, a successful retry and an identical retry
that transfers no data. It then truncates an incremental stream, checks
the previous snapshot, retries with the complete stream and recovers both
generations and a volume after exporting the source.
`--check-encryption` includes those checks and
requires a raw encrypted full and incremental backup without loading the
source key. The test loads the key on the restored copy only and verifies
the files before unloading it again. Look for `ZFS_RAW_RESTORE_PASS` and
`ZFS_RECOVERY_CLEANUP_PASS`. All test keys and pool devices are temporary.
The core probe optionally boots the replacement kernel in
the overlay. Omit `--kernel` to check the installed build. Only the two
test helpers should exit on signal 6. Check for `CORE_NOTES_PASS` after
both 40-thread records and WITNESS checks.

## Concurrent guest memory pressure

Use the installed `disk.qcow2` from the offline regression, a Debian 13
generic cloud image and a Fedora 45 Cloud Base image. Convert the two Linux
images to raw disks using `qemu-img convert -f qcow2 -O raw`. Use fresh
images with cloud-init, Python 3, systemd and VirtIO balloon support.
The test boots all three disks with QEMU disposable writes and no external
network interface. It needs nested KVM and at least 6 GiB for QEMU.

For a per-domain policy test, use `--domain-pressure` in place of `--numa`.
The harness assigns the planned domain to each guest. A 64 MiB global
reserve and a 4096 MiB reserve on each 3072 MiB virtual domain trigger
local pressure without deliberately exhausting the host. The test requires
the domain number in the policy log, concurrent reports and return of both
balloons to zero during guest pressure.

With `--numa`, the pressure test uses two 3 GiB host domains and the
installed vm-bhyve planner to generate both sets of vCPU pins. It requires
separate guest domains, checks the effective bhyve memory preferences, and
runs the same balloon and storage checks with host I/O on a reserved core.
The separate backing disks also exercise the outer FreeBSD VirtIO block
driver on cache flushes. A missing request header reported by QEMU fails
the run immediately. Retain the QEMU log if either guest stalls.

Supply matching FreeBSD Python packages from a trusted repository with
`--python-pkg` in dependency order. The example assumes these archives
have been named for their ports. Omit them if the FreeBSD test installation
already has `/usr/local/bin/python3`. Use the same CPU overrides as above
if the outer hypervisor requires them.

```sh
python3 -B tools/regression/bsdinstall/guest_pressure.py \
    /path/to/disk.qcow2 /path/to/debian.raw /path/to/fedora.raw /path/to/new-output \
    --bhyve-uefi /path/to/BHYVE_UEFI.fd \
    --python-pkg indexinfo.pkg --python-pkg expat.pkg --python-pkg libffi.pkg \
    --python-pkg mpdecimal.pkg --python-pkg readline.pkg --python-pkg gettext-runtime.pkg \
    --python-pkg python312.pkg --python-pkg python3.pkg
```

Shaun Ollivierre's [two-guest regression](guest_pressure.py) raises the
host reserve to trigger reclamation without exhausting the FreeBSD VM.
Check each guest separately. A host total can hide a guest that never
gets its memory back. Each balloon must reach 128 MiB and return to zero
under guest pressure. Both guests must complete the disk integrity checks
and shut down.

`pressure.log` records the polling interval number, guest, guest available
bytes, target bytes, actual bytes and cumulative resident bytes reclaimed.

## Guest disks and console

Use the installed workstation test disk and trusted Linux cloud images
with cloud-init and systemd. The outer VM uses temporary disk snapshots
and no external networking. Give each run a new output directory. Use
the same CPU overrides and offline FreeBSD Python packages as above.

The outer Q35 firmware now boots the test CD through VirtIO SCSI.
For a SATA comparison, repeat in a fresh directory with `--cdrom ide`.
If firmware stops before the loader, keep the failed serial log. The host
and guest disk overlays, inner USB configuration and bhyve binary stay
the same. Record both results. A failure before the host loader cannot
establish whether a Linux guest starts successfully.

```sh
python3 -B tools/regression/bsdinstall/guest_storage.py \
    /path/to/disk.qcow2 /path/to/debian.raw /path/to/new-storage-output \
    --bhyve-uefi /path/to/BHYVE_UEFI.fd

python3 -B tools/regression/bsdinstall/guest_console.py \
    /path/to/disk.qcow2 /path/to/fedora.raw /path/to/new-console-output \
    --bhyve-uefi /path/to/BHYVE_UEFI.fd \
    --python-pkg indexinfo.pkg --python-pkg expat.pkg --python-pkg libffi.pkg \
    --python-pkg mpdecimal.pkg --python-pkg readline.pkg --python-pkg gettext-runtime.pkg \
    --python-pkg python312.pkg --python-pkg python3.pkg
```

Add `--zfs` to the storage command to compare an image and a zvol in a
temporary file-backed pool on the disposable test host. Both use two VirtIO
queues. The Linux image also needs Python 3 and fstrim. The log records
`STORAGE_READ` with backend, pass, IOPS and p50/p95/p99 completion times
in nanoseconds. The two direct reads use QD1 and QD8. Two buffered passes
follow without cache invalidation. The test requires successful TRIM if the
guest reports discard support and verifies the pool after guest recovery.

With `--zfs --zfs-peer`, two guests run the tests concurrently, each with
a separate root overlay and two 192 MiB scratch devices. Both must be
writing before the controller cuts guest power. The host logs loopback
RTT percentiles in milliseconds and ARC and pool counters. For a repeat
with constrained ARC, add `--arc-mib 128`. These settings apply only to
the disposable FreeBSD VM. Use a fresh output directory for each trial.
Run `python3 -B tools/regression/bsdinstall/guest_storage_summary.py
run1/serial.log run2/serial.log` with the complete set of logs. It groups
runs by ARC maximum, checks discard and recovery and reports the median
of per-guest p99 values in microseconds. The [two-guest results](../../../usr.sbin/bsdinstall/desktop/PERFORMANCE.md#two-linux-guests-on-one-zfs-pool)
show how to compare the measurements.

Add `--linuxbox` to the console command for a systemd guest with Bash
and coreutils. Cloud guests require Python 3. The cloud-init seed runs
the batch service checks in Fedora using the guest journal. The fixed CachyOS test guest uses its
private guest-agent socket. Use only disposable guest images. Each test
provisions two isolated application state directories, verifies the
unprivileged identity and loopback-only network, and reopens the state
after reboot while checking cross-application access. The tests exercise
the generated systemd command. Normal LinuxBox usage goes through SSH.
Add `--desktop-tools` to the installer regression to check for the new
broker, manager, USB and LinuxBox assets after installation.

Add `--performance` to the console command for adaptive direct multiqueue
TAP, per-vCPU post counts and RAM coverage at both guest ready signals.
Use `--cycles N` for 1 to 25 reboot/shutdown pairs. Every pair starts with
fresh disk snapshots and EFI variables. With multiple pairs the runner
retains a separate `cycle-NN/serial.log` for each pair. It stops on the first
failure. The log includes context from the first observed Linux fault,
panic, emergency initramfs prompt or out-of-memory kill. The guest disks
are temporary, so retain the serial logs for comparison.
The first Linux kernel warning is printed separately on failure. A
warning in `fs/kernfs/` or `mm/` fails the run even after a clean exit.

Add `--pin-vcpus` to bind the two guest vCPUs to FreeBSD CPUs 2 and 3.
This leaves two virtual CPUs for other FreeBSD work. The outer KVM threads
can still migrate on the physical workstation. Keep all other settings
identical when comparing runs.

For a memory comparison, `--wired` keeps the bhyve guest's RAM resident.
On Intel, `--ept-4k` disables EPT superpages before the disposable host
loads VMM. Verify the page-size counters with `--performance`. For a
separate run, `--no-vpid` asks the inner hypervisor to flush translations
across VM transitions. Keep VPID and INVVPID exposed by the outer CPU.
Use `--ept-emulate-ad` separately to test software tracking of accessed
and dirty bits. The Intel tests verify active settings. These options apply only to
the test VM. Use `--vmm /path/to/vmm.ko` for a module built against the
same kernel sources and configuration as the disposable installation.
The test checks the module's mutex calls before replacing the preloaded
copy. A matching lock profile alone cannot prove binary compatibility.

The USB checks run on both cloud-init guests and the CachyOS desktop.

- The guest gets 2048 MiB by default. Use `--memory-mib 1536` to repeat
  the original constrained cloud image run. The performance probe checks
  the sum of all page-size counters against the selected allocation.
- By default cloud images have no xHCI controller and the desktop image
  has one. Use `--single-xhci` for a one-controller cloud test. Check
  `GUEST_XHCI_CONTROLLERS` on both boots for the count bound by Linux.
  Use `--bhyve "$TEST_BHYVE"` to run a candidate binary in the overlay.
- `--dual-xhci` cycles the second virtual xHCI controller three times per
  boot. The test verifies both PCI and USB device IDs before unbinding the
  spare. The first controller's tablet event path must stay present.
  On CachyOS the agent runs the checks with Weston active. The viewer
  must still receive frames and deliver pointer and keyboard input.
- Add `--tablet-serials` to `--dual-xhci` to check the primary and spare USB
  serial numbers in Linux sysfs before the first rebind and after each
  rebind. Both the initial boot and the guest-agent reboot must pass.
- `--tap-latency` requires a cloud-init guest and `--performance`. The first boot uses fixed
  single-queue direct TAP. Add `--fixed-two` for a fixed two-queue baseline.
  The second boot uses adaptive two-queue direct TAP. A Python echo service
  listens only on the isolated TAP. The client times 512 verified round trips
  after 64 warmups per condition. Read `TAP_RTT_NS` as profile, count,
  median, p95 and p99 in nanoseconds. The server CPU figure covers the
  Python process only. For physical tests use the native comparison workflow.

The storage test needs e2fsprogs and fio in Linux. Use `--fio-dir DIR`
to supply a self-contained directory containing the executable `fio` and
its dependencies. Two 192 MiB scratch disks are identified by serial and
size. The guest verifies random writes, unmounts, rebinds the block driver
and checks queue counts and digests. FreeBSD then forces the guest off
during a separate write workload. Boot two checks both filesystems and
the synced control files. Only the guest loses power.

Run the console test with both Debian and Fedora. It starts the guest's
qemu-guest-agent service or uses a self-contained `qemu-ga` executable
and its dependencies under `--agent-dir DIR` if the service is absent.
It checks framebuffer reception before and after a truncated RFB greeting,
socket permissions, guest identity, CPU count and both agent reboot and
shutdown. Save `serial.log` and the exit status for each run.

## Installed CachyOS Wayland guest

On an x86-64 CachyOS build host, use a normal account with KVM access,
current pacman sync databases, public keyring and mirror lists. The builder
needs Bash, fakeroot, bsdtar, QEMU, sfdisk, e2fsprogs, mtools, a C compiler,
pkg-config, Wayland development files and wayland-protocols. Use a new
private output directory on a Linux filesystem with 12 GiB free. Package
downloads require network access on a cache miss. Set `CACHYOS_CACHE` to
reuse a different directory of package archives.

```sh
bash tools/regression/bsdinstall/cachyos/make-image.sh /var/tmp/new-cachyos
python3 -B tools/regression/bsdinstall/guest_console.py \
    /path/to/disk.qcow2 /var/tmp/new-cachyos/cachyos.raw /path/to/new-desktop-output \
    --cachyos-desktop --bhyve-uefi /path/to/BHYVE_UEFI.fd \
    --python-pkg indexinfo.pkg --python-pkg expat.pkg --python-pkg libffi.pkg \
    --python-pkg mpdecimal.pkg --python-pkg readline.pkg --python-pkg gettext-runtime.pkg \
    --python-pkg python312.pkg --python-pkg python3.pkg
```

Use the same outer CPU overrides as the installer regression if needed.
The builder resolves generic x86-64 packages from cachyos, core and extra,
checks hashes and signatures and records package names and digests in
`plan`. It copies the build host's CachyOS release metadata. Installation
and package hooks run inside a networkless QEMU guest using fresh keyrings.
Its only writable installation target is the new 6 GiB test disk. Keep this
disk private. It starts a fixed test service as root and has no interactive
desktop account. The console harness uses temporary writes for both disks.

On the first boot, check for `CACHY_TABLET 1ms`, the selected VirtIO GPU
connector, both Weston modes and input responses. After agent reboot check
for `CACHY_STORAGE_REBOOT`, a second ping exchange, the 128 ordered
`KEY_FRAME_US` measurements in microseconds and `Guest shutdown verified`.
The test uses a private TAP with no route to the outside. The viewer worker
switches back to firmware on the same connection. See the
[measurement boundaries](../../../usr.sbin/bsdinstall/desktop/PERFORMANCE.md#installed-cachyos-wayland-guest).

On disposable FreeBSD with Python 3 and `e2fsprogs-core` installed, run
`sudo python3 -B tools/regression/bsdinstall/disk_manager.py` from a
trusted checkout. It allocates its own 192 MiB memory disk and detaches
it on completion. It accepts no physical disk argument.

## VT-d and USB controller recovery

Use an installed amd64 workstation test disk with the new kernel, VMM,
bhyve and vmprofile, an Intel KVM host with nested VMX, and a new output
directory. The fixture creates a QEMU xHCI controller and virtual USB
tablet on a q35 machine. It checks the test installation marker, PCI
address, device ID and driver before changing ownership inside the VM.

```sh
python3 -B tools/regression/bsdinstall/guest_ppt.py "$INSTALLED" "$RUN" \
    --bhyve-uefi "$BHYVE_UEFI" --cpu "$CPU" --cycles 10
```

Add `--check-inventory` with a ZFS Workstation test disk to compare
the desktop user's `hardware-json` report with each claim, assignment
and final return. The fixture stages the current inventory tools.

Two disposable overlays exercise different emulated Intel IOMMU modes.
With caching mode enabled, the VMM must decline assignment and the host
must recover its tablet. With caching mode disabled, bhyve must own the
device. A second claim and a premature driver return must fail. Each
destruction releases the device, returns the driver, then immediately
allows a new claim while the USB bus may still be attaching. Check
`caching-on/serial.log` and `caching-off/serial.log` for the return count
and `PCI_HOST_RECOVERED`. This test never assigns a physical device.

## Two tiled displays

Use a fresh CachyOS acceptance image from the preceding section, built
with the two test network identities. The outer VM needs nested KVM,
eight vCPUs, 16 GiB RAM and a Plasma X11 installation. The two bhyve
guests use separate temporary overlays of the same raw image. Their TAP
links have distinct MAC addresses and subnets. No external NIC, host
disk or physical USB controller is assigned to either guest.

```sh
python3 -B tools/regression/bsdinstall/desktop_profile.py "$ISO" "$RUN" \
    --installed-disk "$INSTALLED" --resolution 1920x1080 \
    --display-pair "$CACHYOS_RAW" "$BHYVE_UEFI" --cpu "$CPU"
```

Use a new output directory. Omit `--installed-disk` for a full offline
installation. Set `CPU` to the KVM CPU model used in your nested guest
tests. The installation must contain the viewer being tested. Use one
login cycle. The probe signs in through SDDM, opens Atlas and Boreal as
the desktop user and repeats both launcher requests through D-Bus.
It verifies nonoverlapping window frames, minimize and restore,
independent keys and scaled tablet clicks, and the surviving display
after closing its peer. It also requests both shutdowns through the
guest agents, destroys both VM contexts and returns Plasma to SDDM.

Use `--display-bhyve "$TEST_BHYVE"` to stage a candidate for both
guests. With `--installed-disk` add `--test-kernel "$TEST_KERNEL"` to
boot a matching WITNESS kernel in the temporary child disk. Verify the
`GUEST_HYPERVISOR` and `TEST_KERNEL` digests in the private log.
Rebuild the CachyOS image after changing the guest scripts or surface
client. The idle watchdog relies on progress from the matching client.
The default client allocates a new buffer per paint. For a separate
comparison build with `CACHYOS_REUSE_BUFFERS=1` in the environment of
`make-image.sh`. Look for `CACHY_BUFFER_REUSE enabled=1` with nonzero
hits. Keep these results separate from the allocation stress test.

`displays.png` captures two deliberately different test colors.
`installed.log` records `ISOLATED_INPUT` at both resolutions, 64 ordered
`PAIR_KEY_FRAME_US` samples per guest, `DISPLAY_PAIR_PASSED` and
`DISPLAY_PAIR_STOPPED`. The desktop and guest probes both need to pass.
Use `--display-samples 320` for the extended test. The range is 1 to 1024
responses per guest. Each key waits for both windows to display the
expected color before the next key. The guest color counter wraps every
256 responses. A final press after closing Atlas checks the next color.

On viewers with local scanout timestamps, `PAIR_WORST_US` gives the VM,
count of valid timing records and the slowest matched response in
microseconds. The last three numbers split that response into time up
to bhyve starting the scanout copy, time until the reader has the pixels
and time until Qt observes the matching image. Check the count before
comparing components. The log repeats as the runner checks each stage.
Count the first complete set once. The runner saves that batch, nearest-rank
percentiles and the timing breakdown when available in `display-latency.json`.
Review the [measurement limits](../../../usr.sbin/bsdinstall/desktop/PERFORMANCE.md#two-tiled-displays)
before comparing results across machines.

## Controller identity, Vulkan and Proton

Inside the prepared CachyOS guest, run
`adamantium-game check --require-steam --require-gpu --require-proton` before performance
testing. Use `--proton /absolute/runner/directory` to check an alternate
runner. The checks require a GPU reported by Vulkan, including a virtual
GPU, plus `umu-run`, Proton and its bundled Wine. The Steam check looks for
the launcher and resolves dependencies of both Linux Vulkan loaders.
Add `--require-wine` to check standalone Wine separately. Verify both
driver architectures with the frame test below. Start Steam and test a
game on the assigned GPU before reporting gameplay performance.

Use only trusted disposable guest disks, programs and packages. The host
runner requires the workstation test marker. These tests use QGA guest
execution in the private fixture and do not add a command endpoint to VM
Center. All disks use temporary overlays. Use a new private output directory
per run. Keep images containing proprietary test files out of releases.

Build `evdev_source.c` on FreeBSD with `cc -O2 -Wall -Wextra -Werror
evdev_source.c -o evdev_source`. Append `--evdev-source /path/to/evdev_source`
to the console command above. Include `--dual-xhci --tablet-serials`
to test USB recovery alongside the gamepad. On a current installation the bundled vm-bhyve
manager must detect `evdev-serial` and generate both the device path and
the matching PCI option. To test a separate binary on an older base image,
use `--bhyve /path/to/bhyve`. This mode supplies those options directly.
The test creates a new FreeBSD uinput controller, checks
that bhyve rejects the wrong serial and checks 12 complete alternating button
reports on both boots. The cloud fixtures check input during initialization.
CachyOS reads the same stream via the guest agent. The fixture never opens a
workstation controller.

Build `vulkan_frames.c` separately on Linux and FreeBSD with their Vulkan
headers and loaders. Use `-I/usr/local/include -L/usr/local/lib` on FreeBSD.
An argument selects a required substring of the default device name and
rejects CPU devices. Without an argument this test also supports software
renderers. The program compares every pixel of every readback. The timings
only cover submission through fence completion.

```sh
cd tools/regression/bsdinstall
cc -O2 -Wall -Wextra -Werror vulkan_frames.c -lvulkan -o frames-linux
./frames-linux NVIDIA
python3 -B host_vulkan.py disk.qcow2 new-host --bhyve-uefi BHYVE_UEFI.fd \
    --probe /path/to/frames-freebsd --pkg first-dependency.pkg --pkg next.pkg
```

Supply the complete FreeBSD `vulkan-tools`, `vulkan-loader` and `mesa-dri`
dependency set in installation order. Use the matching amd64 `lib32`
distribution for LLVM's runtime dependencies. The host test explicitly
selects the llvmpipe ICD, runs as nobody and checks that a hardware
requirement fails. No Linux or vendor driver is installed in the host.

Add `--vulkan-probe /path/to/frames-linux` to the CachyOS console command.
Both boots must present at least three different textured samples from
`vkcube` through the VM Center shared-frame reader. To include a Windows
Vulkan application, build the optional gaming image and private runtime
ISO. The builder needs the local multilib database and about 16 GiB of
free working space. The PE build uses CachyOS Wine development files,
Clang, LLD and Vulkan headers.

```sh
CACHYOS_GAMING=1 bash cachyos/make-image.sh /var/tmp/cachy-gaming
bash cachyos/make-pe.sh frames.exe
bash cachyos/make-runtime.sh "/path/to/Proton - Experimental" \
    /path/to/ubuntu12_32/steam frames.exe private.iso
```

To also check 32-bit Vulkan, compile `vulkan_frames.c` with `-m32` and
`-lvulkan` on a multilib Linux system and pass the result with
`--vulkan32-probe /path/to/frames-linux32`. This is a separate Linux
workload on the multilib image. Use the new `cachyos.raw`, `--vulkan-probe`
and `--gaming-media private.iso`
together. The guest mounts the extra VirtIO disk read-only. The gaming programs
run in a network namespace with no external interfaces. Its unprivileged
test account loads the Steam client ELF with the guest 32-bit interpreter,
then runs the Windows workload with the Proton launcher in a new prefix and
a private X server. No Steam profile, sign-in, game library or online update
is needed. The ELF test covers library resolution only. When the guest has
no default route, a separate 15-second offline `-version` query records
the native client's startup output and `STEAM_OFFLINE_EXIT`. An exit code
of 124 indicates a timeout. Review the output separately from graphics
results. Pass `--require-steam-exit-zero` to the summary tool to reject a
missing or failed query. Steam can require an online update at first launch.
Test client updates, login and games separately.

Run the following from the regression directory. Use `--multilib` to require
both 32-bit Linux readbacks, independent of Steam client loading. Use the
same physical device and operating conditions for both runs. Choose an
increase limit from repeated baseline measurements. Here 15 percent is
illustrative.

```sh
python3 -B guest_graphics_summary.py new/serial.log --proton --multilib
python3 -B guest_graphics_summary.py new/serial.log --proton --multilib \
    --baseline previous/serial.log --max-p95-increase 15
```

Save the JSON with each package update. Compare the kernel, Vulkan loader,
ICD driver number, device IDs, Steam package and executable digest, Proton
and Wine versions. Use `--hardware` to reject CPU and unknown device types.
A virtual adapter still requires independent proof of its rendering path.

## Workload admission, USB identity and Debian VNET

Use the private test installation and per-run output directories described
above. For `workloads.py` include the same `--python-pkg` options as for
the console regression unless Python is already installed. Use a trusted
vm-bhyve checkout and FreeBSD binaries built from the matching sources.

```sh
python3 -B tools/regression/bsdinstall/workloads.py disk.qcow2 new-broker \
    --bhyve-uefi BHYVE_UEFI.fd --vm-bhyve ../vm-bhyve
python3 -B tools/regression/bsdinstall/usb_identity.py disk.qcow2 new-usb \
    --bhyve-uefi BHYVE_UEFI.fd --vmusb /path/to/freebsd/vmusb
python3 -B tools/regression/bsdinstall/linuxbox_debian.py disk.qcow2 new-jail \
    --bhyve-uefi BHYVE_UEFI.fd --mirror /path/to/trixie-mirror \
    --pkg dependency.pkg --pkg python3.pkg --pkg debootstrap.pkg
```

The first test uses two NUMA domains and checks a real jail and competing
launch reservations. The USB test replaces a virtual tablet via QMP and
verifies a serial cannot select the wrong device. The Debian test needs
the FreeBSD package dependency closure in installation order and a signed
Debian archive subset containing trixie amd64 minbase, `hello` and
`debian-archive-keyring_2025.1_all.deb` with the original archive paths.
It serves the data on a private bridge, requires an apt request from the
jail's own address and checks execution after a jail restart and cleanup.

## Linux application compatibility

Build both static executables on Linux with a multilib-capable compiler.
The same binaries run directly on Linux and in the Debian jail.

```sh
cc -static -pthread -O2 -Wall -Wextra -Werror linux_memfd.c -o memfd-amd64
cc -m32 -static -pthread -O2 -Wall -Wextra -Werror linux_memfd.c -o memfd-i386
./memfd-amd64 && ./memfd-i386
```

Append `--memfd-probe ./memfd-amd64 --memfd-probe ./memfd-i386` to
`linuxbox_debian.py`. For an alternate 64-bit module built for the same
kernel, add `--linux64 /path/to/linux64.ko`. Reads before and after sealing,
offset preservation, EOF, unknown flags, rejected writes and error returns
for directories, pipes and closed descriptors must all match.

The namespace checks expect FreeBSD's Linux ABI. Build these binaries
on Linux and run them as the test user inside the disposable host or jail.

```sh
cc -static -pthread -O2 -Wall -Wextra -Werror linux_namespaces.c -o ns-amd64
cc -m32 -static -pthread -O2 -Wall -Wextra -Werror linux_namespaces.c -o ns-i386
```

Add `--abi-probe ./ns-amd64 --abi-probe ./ns-i386` to the jail test.
`--memfd-probe` remains an alias. For replacement modules, supply
`--linux-common /path/to/linux_common.ko --linux64 /path/to/linux64.ko`
and `--linux32 /path/to/linux.ko` from the same kernel build. The
common module contains the memory advice handlers. With current Linux
headers the probe checks that unsupported guard page advice returns
`EINVAL`. The test requires normal threads and child processes
to work, unsupported namespace flags to fail and `unshare(CLONE_NEWUSER)`
to report `ENOSYS`. Never mix GENERIC and GENERIC-NODEBUG modules.

An optional `--apps /private/lab` takes trusted local copies of
`code-tunnel`, `nvidia-smi` and `msedge/`. The signed Debian mirror must
include the packages listed in `linuxbox_debian.py` and their dependencies.
The runner checks the jail user's identity, LinuxBox capability report and
CLI startup. It separately records browser rendering or the original error
from the sandbox. The version and help tests exercise loading. GPU access
and browser rendering require separate checks. Keep the sandbox enabled
and use a Linux VM where
required features are absent. Protect the private payload ISO and logs.

## Sign-in and audio

Run `python3 -B tools/regression/bsdinstall/audio_graph.py` on a test
machine with PipeWire, WirePlumber and dbus-run-session. It creates a
private runtime, disables hardware monitors and uses a socket pair in place
of a radio. The two cycles verify simultaneous stereo and microphone data,
reconnection and restoration of both explicit and automatic defaults.

For six-channel JACK and concurrent screen capture, use the PipeWire JACK
implementation, Weston with the PipeWire backend, `weston-simple-shm` and
GStreamer with the PipeWire plugin. The screen test captures only the
private test compositor. Supply `--jack-config` for a nonstandard `jack.conf`.

```sh
cc -O2 -o /tmp/jack_graph tools/regression/bsdinstall/jack_graph.c $(pkg-config --cflags --libs jack)
python3 -B tools/regression/bsdinstall/audio_graph.py --jack-probe /tmp/jack_graph --screen
```

Build `usb_pcm.c` for the FreeBSD target and run the following on the
Linux test host. QEMU uses a private WAV sink. The probe checks the USB
parent driver and separately verifies both playback frequencies.

```sh
python3 -B tools/regression/bsdinstall/usb_audio.py disk.qcow2 new-audio \
    --bhyve-uefi BHYVE_UEFI.fd --probe /path/to/freebsd/usb_pcm
```

Run `tools/regression/bsdinstall/portal.py` with Python 3 on the disposable
FreeBSD installation as root. It starts an ephemeral loopback HTTPS server,
uses temporary advertisement files and tests interface selection and TLS
trust. It makes no requests outside the test VM.

## Repeating sleep and hibernation on the installed UEFI disk

Use the GPT/UFS disk from the installer regression and matching amd64
release files. Set `disc` to the staged installation tree and `base` to
the unpacked base distribution. The tests use disposable disk writes,
private copies of the EFI variables and temporary storage devices. Allow
space for a second disk larger than the VM's memory for hibernation.

```sh
disk=/path/to/test-directory/disk.qcow2
disc=/path/to/disc1
base=/path/to/dist/base
code=/usr/share/OVMF/x64/OVMF_CODE.4m.fd
vars=/usr/share/OVMF/x64/OVMF_VARS.4m.fd

python3 -B tools/regression/hibernate/s3/resume_test.py \
    --disk "$disk" --kernel "$disc/boot/kernel/kernel" \
    --firmware "$code" --variables "$vars" --cycles 3 --nvme --log s3-nvme.log

python3 -B tools/regression/hibernate/s4/resume_test.py \
    --disk "$disk" --kernel "$disc/boot/kernel/kernel" \
    --loader "$disc/boot/loader.efi" --zzz "$base/usr/sbin/zzz" \
    --firmware "$code" --variables "$vars" --cycles 3 \
    --storage nvme --sector-size 4096 --log s4-nvme.log
```

For a longer S3 run, build the test-only driver in
`tools/regression/hibernate/s3/veto` using the matching kernel build
directory (`KERNBUILDDIR`). Load it only in this disposable VM. Prepare
a current Linux smoke image using `tools/regression/vmm/linux-smoke/make-image.sh`.

```sh
python3 -B tools/regression/hibernate/s3/resume_test.py \
    --disk "$disk" --kernel "$disc/boot/kernel/kernel" \
    --firmware "$code" --variables "$vars" --cycles 100 --smp 4 --nvme \
    --network --veto /path/to/s3veto.ko --linux-image /path/to/linux-boot.raw \
    --bhyve-uefi /path/to/BHYVE_UEFI.fd --log s3-100.log
```

For S3 workspace checks, supply the same offline Python packages as the
console test, each with `--workspace-python-pkg`. The single-user harness
invokes the installed workspace hooks explicitly. It checks that a live VMM
context blocks preflight, then checks the persistent journal and guard over
each S3 cycle with no guests running. Calling resume twice must leave the
state idle. This test does not restart a running application session.

Use `--cpu` as above for nested virtualization. The test checks rollback
after a driver rejects suspend, then changes virtual link state and pings
the restricted QEMU gateway after every wake. It launches bhyve after
the last wake. Physical firmware and suspend-to-idle need separate tests.

For the VirtIO hibernation test use `--storage virtio --sector-size 512`
and a separate log. S3 verifies the test kernel boot path, checks that
QEMU enters suspend, wakes it over QMP and verifies filesystem I/O.
Choose a fresh S3 log path for each run. Each S4 cycle starts a fresh QEMU process
after poweroff, checks the restored shell PID and in-memory marker and
verifies writes on both mounted filesystems. Repeat on the target hardware
before relying on firmware wake or physical device restoration.

## Eva prerequisites

Run `sh tools/regression/bsdinstall/eva_prerequisites.sh` as root on an
installed Workstation or Core image. It fails unless
`/usr/local/bin/python3.14 -I -c 'import sqlite3, ssl'` succeeds, `uv` is
on the PATH and `/usr/local/bin/python3` still reports Python 3.12. It
also loads the signed Ports catalog through `portsapps.catalog()` and
checks that Eva's documented FreeBSD tools are eligible installable
apps. Refresh the catalog first with `sudo adam apps refresh`. The test
exits 77 on a non-FreeBSD or unprivileged host.

## Testing VNET separately

To run only the VNET regression on a disposable FreeBSD system, leave
192.0.2.0/24 unused, load `if_bridge` and `if_epair`, then run
`sh tools/regression/bsdinstall/linuxbox_vnet.sh` as root. It creates a
temporary bridge and jail, checks the gateway, connectivity and MAC address
across restarts, and checks that the host end of the epair disappears.

## Viewer handoff

Run `python3 -B tools/regression/bsdinstall/viewer_latency.py` from the
checkout with PyQt6 installed. The offscreen Qt test publishes a fixed
1280×720 frame at seeded intervals from a worker, then waits for the
viewer to consume it. Compare the same hardware, frame count and load.
These timings exclude bhyve, guest rendering, decoding and monitor refresh.
Keep the live two-window measurements separate.

Add `--sparse --frames 128` for a 4K RAW console test. Two updates hit
opposite corners and a third replaces the first before the viewer consumes
the batch. The test verifies both corners, excludes the initial Qt image
detach and reports payload bytes, median, p95, p99 and maximum time to
update the canvas. Use the same script with the old and new modules on
`PYTHONPATH` when comparing revisions.

On a disposable Workstation installation with the post-R19 LinuxBox
tools, run `python3 -B appimage_latency.py /path/to/Probe.AppImage` from
this directory as a normal user. Supply a trusted x86-64 Type 2 test
image whose command immediately exits successfully. This repeatedly
executes the program **without a sandbox**. The test uses temporary XDG
directories under the test user's home. It measures the first launch,
then 32 warm invocations each through the CLI and the cached picker path.
For the latter it forks a loaded interpreter, calls the same launch
method as Quick Launch and waits for exit. Run GUI and time-to-first-frame
tests separately.

To build the two small probes on x86-64 Linux, set `RUNTIME` to a trusted
Type 2 x86-64 AppImage runtime, use a compiler compatible with Rocky Linux
9 and install the X11 development files and SquashFS tools. Run from the
repository root with an empty working directory in `PROBES`.

```sh
tests=tools/regression/bsdinstall
mkdir "$PROBES/cli" "$PROBES/window"
cc -O2 -static "$tests/appimage_cli.c" -o "$PROBES/cli/AppRun"
cc -O2 "$tests/appimage_window.c" -o "$PROBES/window/AppRun" -lX11
for probe in cli window; do
    output="$PROBES/$probe.AppImage"
    mksquashfs "$PROBES/$probe" "$output" -noappend -comp gzip \
        -offset "$(stat -c %s "$RUNTIME")"
    dd if="$RUNTIME" of="$output" conv=notrunc status=none
    chmod 755 "$output"
done
python3 -B "$tests/appimage_guest.py" "$INSTALLED" "$RUN/linuxbox" \
    --cpu "$CPU" --bhyve-uefi "$BHYVE_UEFI" --image "$PROBES/cli.AppImage"
python3 -B "$tests/desktop_profile.py" "$ISO" "$RUN/window" \
    --cpu "$CPU" --installed-disk "$INSTALLED" --resolution 1920x1080 \
    --appimage-window "$PROBES/window.AppImage"
```

Use a disposable regression disk with the desktop test account. The first
probe runs this checkout's LinuxBox tools in a temporary overlay. It checks
the Linux ABI, two shortcuts sharing a single import and extraction,
rejection of damaged bytes before extraction and 16 warm samples per path.
Use `--installed` in a separate output directory for the reference build.
The window test uses the installed desktop and requires the Linux X11
libraries. It opens Quick Launch twice and requires the Linux client to
receive a real X11 expose event, process a key from the console and exit
successfully on both launches. The probe uses a new extraction cache
and compares the AppRun inode before and after the second launch.
Only use these options with trusted probes.

For a fresh private NVIDIA installation add `--private-nvidia` to the
`desktop_profile.py` invocation. The test forces the NVIDIA graphics
choice inside a disposable guest and checks the pkg revision, integrity
and module hash before the login test. See the
[private package instructions](../../tools/nvidia-witness/README.md).
