# Nested PCI INTx test with an emulated e1000e

Run this opt-in lab on Linux with Intel KVM and nested VMX. QEMU boots a
disposable FreeBSD/amd64 system from a read-only CD. The only endpoint
reserved for PPT is a QEMU e1000e with a lab-specific subsystem ID and no
network backend. FreeBSD assigns it to a one-vCPU bhyve guest.

**Use only this virtual machine.** Never boot the test CD on physical
hardware, pass a host device through QEMU, attach writable disks, or
install these loader settings on a normal FreeBSD system. The loader
reserves 0/6/0 before the test script can check the device. The script
requires a fresh Q35/KVM boot, read-only CD root, exactly one idle PPT
function with the test IDs, and explicit `--run`.

## Prepare the CD

From this directory, set `BASE` to a staged FreeBSD/amd64 bootable root
tree with `boot/cdboot`, a kernel, modules and base utilities. Set
`BUILD` to a directory containing matching `vmm.ko`, `bhyve`, `bhyvectl`
and `libvmmapi.so.7` built with the INTx changes. Use a clean staging tree
with no prior lab files or local loader overrides. The Linux commands use
GNU binutils, xorriso and QEMU. All writes go to a private directory.

```sh
set -eu
work=$(mktemp -d)
cdroot="$work/cd"
cp -a "${BASE:?}/." "$cdroot"
mkdir "$cdroot/lab"
install -m 555 "${BUILD:?}/vmm.ko" "$cdroot/boot/kernel/vmm.ko"
install -m 555 "$BUILD"/bhyve "$BUILD"/bhyvectl "$BUILD"/libvmmapi.so.7 \
    check.sh "$cdroot/lab/"
as --32 -o "$work/rom.o" rom.s
ld --build-id=none -m elf_i386 -Ttext=0 -e 0 -o "$work/rom.elf" "$work/rom.o"
objcopy -O binary -j .text "$work/rom.elf" "$cdroot/lab/rom.bin"

cat > "$work/loader.conf" <<'EOF'
console="comconsole"
comconsole_speed="115200"
autoboot_delay="0"
beastie_disable="YES"
vfs.root.mountfrom="cd9660:/dev/cd0"
vfs.mountroot.timeout="10"
pptdevs="0/6/0"
vmm_load="YES"
hw.dmar.enable="0"
EOF
install -m 444 "$work/loader.conf" "$cdroot/boot/loader.conf"
cat > "$work/rc" <<'EOF'
#!/bin/sh
export PATH=/bin:/sbin:/usr/bin:/usr/sbin
[ "$(sysctl -n kern.vm_guest)" = kvm ] || exit 1
mount -t tmpfs tmpfs /tmp
mount -t tmpfs tmpfs /var
mkdir -p /var/run/bhyve /var/log /var/db /var/tmp
cd /tmp
timeout 15 sh /lab/check.sh --run
echo "ppt-intx: exit=$?"
halt -p
EOF
install -m 555 "$work/rc" "$cdroot/etc/rc"
xorriso -as mkisofs -R -uid 0 -gid 0 -V PPTTEST -b boot/cdboot \
    -no-emul-boot -o "$work/lab.iso" "$cdroot"
```

The loader leaves the emulated VT-d unit to vmm. The script checks
`hw.vmm.iommu.initialized` after assigning the device.

## Boot and check

Use the same shell. QEMU's warning that the e1000e has no peer is expected.

```sh
timeout 60 qemu-system-x86_64 -nodefaults -no-reboot -display none \
    -serial stdio -monitor none -machine q35,accel=kvm,kernel-irqchip=split \
    -cpu host,vmx-apicv-vid=off,vmx-apicv-register=off,vmx-apicv-x2apic=off,vmx-posted-intr=off \
    -m 3072 -smp 2 -nic none -boot d -device VGA \
    -drive file="$work/lab.iso",format=raw,media=cdrom,readonly=on \
    -device intel-iommu,intremap=off \
    -device e1000e,addr=06.0,subsys_ven=0x1af4,subsys=0xadc1,romfile= \
    > "$work/serial.log" 2>&1
grep '^ppt-intx:' "$work/serial.log"
grep -q '^ppt-intx: PASS ' "$work/serial.log"
grep -q '^ppt-intx: exit=0' "$work/serial.log"
```

The ROM checks PCI Command INTx Disable readback in both states. It routes
GSI 19 as a level interrupt, forces three link-status causes through the
e1000e ICS register, reads ICR and issues local APIC EOIs. Success requires
three guest handlers, three PPT assertions, three rearms, and release of
the device after VM destruction. For a negative check, change only the
QEMU subsystem ID to `0xadc2`. The lab must reject the device before
starting bhyve.

This exercises the nested interrupt path with a software device. Physical
PCIe routing, shared host lines, GPU resets and Windows drivers still need
hardware tests.
