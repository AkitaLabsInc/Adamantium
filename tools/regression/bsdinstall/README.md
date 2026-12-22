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
VNET restart and GPT restoration on a separate memory disk.
The output directory retains both serial logs and the disk for investigation.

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

## Testing VNET separately

To run only the VNET regression on a disposable FreeBSD system, leave
192.0.2.0/24 unused, load `if_bridge` and `if_epair`, then run
`sh tools/regression/bsdinstall/linuxbox_vnet.sh` as root. It creates a
temporary bridge and jail, checks the gateway, connectivity and MAC address
across restarts, and checks that the host end of the epair disappears.
