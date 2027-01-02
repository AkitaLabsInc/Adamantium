#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Run only in the disposable QEMU VM described in README.md.
set -eu

fail()
{
	echo "ppt-intx: $*" >&2
	exit 1
}

[ "$#" -eq 1 ] && [ "$1" = --run ] || fail 'requires --run'
[ "$(uname -s)" = FreeBSD ] && [ "$(uname -m)" = amd64 ] ||
	fail 'requires FreeBSD/amd64'
[ "$(id -u)" = 0 ] || fail 'requires root'
[ "$(sysctl -n kern.vm_guest)" = kvm ] &&
    [ "$(kenv smbios.system.product)" = 'Standard PC (Q35 + ICH9, 2009)' ] &&
    mount | grep -q '^/dev/cd0 on / (cd9660, .*read-only)' ||
	fail 'requires the read-only Q35/KVM lab CD'
[ "$(kenv pptdevs)" = '0/6/0' ] &&
    [ "$(sysctl -n hw.vmm.ppt.devices)" = 1 ] &&
    pciconf -l pci0:0:6:0 | grep -Eq \
    '^ppt0@pci0:0:6:0:.*vendor=0x8086 device=0x10d3 subvendor=0x1af4 subdevice=0xadc1$' ||
	fail 'expected only the lab e1000e on ppt0'
[ "$(sysctl -n dev.ppt.0.available)" = 1 ] &&
    [ -z "$(sysctl -n dev.ppt.0.vm)" ] &&
    [ "$(sysctl -n dev.ppt.0.intx_interrupts)" = 0 ] &&
    [ "$(sysctl -n dev.ppt.0.intx_rearms)" = 0 ] ||
	fail 'requires a freshly booted lab with an idle device'

name=ppt-intx-lab
[ ! -e "/dev/vmm/$name" ] || fail 'VM already exists'
[ "$(wc -c < /lab/rom.bin)" -eq 65536 ] || fail 'unexpected reset ROM size'
export LD_LIBRARY_PATH=/lab

cleanup()
{
	kill "$pid" 2>/dev/null || :
	wait "$pid" 2>/dev/null || :
	if [ -c "/dev/vmm/$name" ]; then
		/lab/bhyvectl --vm="$name" --destroy
	fi
}

/lab/bhyve -HPS -c 1 -m 64M -s 0,hostbridge -s 31,lpc \
    -s 6,passthru,0/6/0,intx=on -l bootrom,/lab/rom.bin "$name" &
pid=$!
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
sleep 2
kill -0 "$pid" || fail 'bhyve exited early'
[ "$(sysctl -n hw.vmm.iommu.initialized)" = 1 ] &&
    [ "$(sysctl -n dev.ppt.0.vm)" = "$name" ] ||
	fail 'IOMMU or assignment failed'
regs=$(/lab/bhyvectl --vm="$name" --get-rip --get-rax --get-rbx --get-rcx --get-rdi)
echo "$regs"
echo "$regs" | awk '
	$1 == "rbx[0]" && $2 ~ /^0x0*3$/ { handled = 1 }
	$1 == "rdi[0]" && $2 ~ /^0x0*3$/ { raised = 1 }
	$1 == "rcx[0]" && $2 ~ /^0x0*600d$/ { done = 1 }
	END { exit !(raised && handled && done) }
' || fail 'guest did not handle all three forced causes'
sysctl dev.ppt.0.intx_interrupts dev.ppt.0.intx_rearms
[ "$(sysctl -n dev.ppt.0.intx_interrupts)" = 3 ] &&
    [ "$(sysctl -n dev.ppt.0.intx_rearms)" = 3 ] ||
	fail 'unexpected assertion or rearm count'
trap - EXIT
cleanup
[ "$(sysctl -n dev.ppt.0.available)" = 1 ] &&
    [ -z "$(sysctl -n dev.ppt.0.vm)" ] ||
	fail 'PPT device was not released'
echo 'ppt-intx: PASS (3 assertions, 3 handlers, 3 rearms, device released)'
