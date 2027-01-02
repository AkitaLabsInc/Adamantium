#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Build a disposable EFI image from an installed Linux kernel.
set -eu

if [ "$#" -lt 1 ] || [ "$#" -gt 2 ] || [ "$(uname -s)" != Linux ]; then
	echo "usage: $0 new-output-directory [kernel-release] (Linux)" >&2
	exit 1
fi
out=$1
release=${2:-$(uname -r)}
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
kernel=${KERNEL:-/usr/lib/modules/$release/vmlinuz}
if [ ! -r "$kernel" ]; then
	kernel=/boot/vmlinuz-$release
fi
efi=${BOOT_EFI:-/usr/lib/systemd/boot/efi/systemd-bootx64.efi}
test -r "$kernel" && test -r "$efi"
mkdir -- "$out"
out=$(CDPATH='' cd -- "$out" && pwd)
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$work/root/dev" "$work/root/proc" "$work/root/sys" "$work/root/modules"
${CC:-cc} -static -O2 -Wall -Wextra -o "$work/root/init" "$here/init.c"

# Keep dependency order for modular VirtIO drivers.
drivers="virtio_pci virtio_blk virtio_net"
extra=
if [ "${BHYVE_MIGRATION:-0}" = 1 ]; then
	${CC:-cc} -static -O2 -Wall -Wextra -o "$work/root/migration" "$here/migration.c"
	extra=" bhyve_migration=1"
else
	if [ "${BHYVE_BALLOON:-0}" = 1 ]; then
		drivers="$drivers virtio_balloon"
		extra=" bhyve_balloon=1"
	fi
	if [ "${BHYVE_WAKEUP:-0}" = 1 ]; then
		${CC:-cc} -static -std=c11 -O2 -Wall -Wextra -o "$work/root/vmwake" \
		    "$here/../../../../share/examples/bhyve/vmwake.c"
		extra="$extra bhyve_wakeup=1"
	fi
fi
for driver in $drivers; do
	modprobe --set-version "$release" --show-depends "$driver"
done > "$work/dependencies"
awk '$1 == "insmod" && !seen[$2]++ { print $2 }' "$work/dependencies" > "$work/module-paths"
: > "$work/root/modules/modules.list"
while IFS= read -r module; do
	name=$(basename -- "$module")
	case "$name" in
	*.zst) name=${name%.zst}; zstd -dc "$module" > "$work/root/modules/$name" ;;
	*.xz) name=${name%.xz}; xz -dc "$module" > "$work/root/modules/$name" ;;
	*.gz) name=${name%.gz}; gzip -dc "$module" > "$work/root/modules/$name" ;;
	*) cp -- "$module" "$work/root/modules/$name" ;;
	esac
	printf '%s\n' "$name" >> "$work/root/modules/modules.list"
done < "$work/module-paths"
(cd "$work/root" && find . -print0 | cpio --null -o -H newc --quiet) > "$work/initramfs"
gzip -1 "$work/initramfs"

truncate -s 64M "$work/esp.fat"
mkfs.vfat -F 32 "$work/esp.fat" >/dev/null
mmd -i "$work/esp.fat" ::/EFI ::/EFI/BOOT ::/loader ::/loader/entries
mcopy -i "$work/esp.fat" "$efi" ::/EFI/BOOT/BOOTX64.EFI
mcopy -i "$work/esp.fat" "$kernel" ::/vmlinuz
mcopy -i "$work/esp.fat" "$work/initramfs.gz" ::/initramfs.gz
printf 'default smoke.conf\ntimeout 0\n' > "$work/loader.conf"
printf 'title bhyve Linux smoke\nlinux /vmlinuz\ninitrd /initramfs.gz\noptions console=ttyS0,115200 rdinit=/init panic=1 loglevel=4%s\n' "$extra" > "$work/smoke.conf"
mcopy -i "$work/esp.fat" "$work/loader.conf" ::/loader/loader.conf
mcopy -i "$work/esp.fat" "$work/smoke.conf" ::/loader/entries/smoke.conf
truncate -s 68M "$out/linux-boot.raw"
printf 'label: gpt\nstart=2048,size=131072,type=U\n' | sfdisk "$out/linux-boot.raw" >/dev/null
dd if="$work/esp.fat" of="$out/linux-boot.raw" bs=1M seek=1 conv=notrunc status=none
echo "Built $out/linux-boot.raw with Linux $release"
