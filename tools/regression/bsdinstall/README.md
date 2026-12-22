# Workstation installer regression

Run from the source root on an amd64 Linux host with KVM, Python 3.10 or later,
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
enterprise association, failed server-domain verification, saved networks,
directed roaming between two same-SSID access points and automatic recovery,
VNET restart and GPT restoration on a separate memory disk.
The output directory retains both serial logs and the disk for investigation.

Use `--roam-round-trips 50` for 100 directed handoffs. Each switch must
finish authentication on the requested BSSID without changing either
profile file. The test then makes one final switch and takes that AP down
to check automatic recovery. Both simulated APs use channel 1. Physical
cross-channel, multi-band and driver-specific handoffs need separate tests.

The resulting disk is a disposable test installation. It has no login
password configured. Keep it isolated. The test does not download Plasma,
pass through a physical radio or exercise monitor hardware.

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
This test requires both Linux success markers and a guest poweroff.
Use `--network vale` to run the same test with two independently scheduled
netmap rings and a TAP peer attached to the virtual switch. The default
uses one TAP descriptor for the two guest queue pairs.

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
overflow and reset. These binaries travel on the test payload CD.

For the live memory regression, build `tools/regression/vmm/reclaim` and
the `virtio_balloon_test` target in `usr.sbin/bhyve/tests` in the same
FreeBSD build environment. Build the Linux image with `BHYVE_BALLOON=1`
and add `--balloon` to the installer command. This runs the parser and VMM
reclamation tests, then requires live guest statistics, a conditional
32 MiB target change, rejection of the reused sample and a return to zero.

## Concurrent guest memory pressure

Use the installed `disk.qcow2` from the offline regression, a Debian 13
generic cloud image and a Fedora 45 Cloud Base image. Convert the two Linux
images to raw disks using `qemu-img convert -f qcow2 -O raw`. Use fresh
images with cloud-init, Python 3, systemd and VirtIO balloon support.
The test boots all three disks with QEMU disposable writes and no external
network interface. It needs nested KVM and at least 6 GiB for QEMU.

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

The test sets a large reserve inside the disposable FreeBSD VM to force
reclamation. Each guest must reach 128 MiB inflation, return to zero
under guest pressure and complete its disk integrity checks and shutdown.
`pressure.log` records the polling interval number, guest, guest available
bytes, target bytes, actual bytes and cumulative resident bytes reclaimed.

## Guest disks and console

Use the installed workstation test disk and trusted Linux cloud images
with cloud-init and systemd. The outer VM uses temporary disk snapshots
and no external networking. Give each run a new output directory. Use
the same CPU overrides and offline FreeBSD Python packages as above.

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

## Testing VNET separately

To run only the VNET regression on a disposable FreeBSD system, leave
192.0.2.0/24 unused, load `if_bridge` and `if_epair`, then run
`sh tools/regression/bsdinstall/linuxbox_vnet.sh` as root. It creates a
temporary bridge and jail, checks the gateway, connectivity and MAC address
across restarts, and checks that the host end of the epair disappears.
