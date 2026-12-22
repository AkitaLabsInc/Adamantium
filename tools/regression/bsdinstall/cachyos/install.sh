#!/usr/bin/bash
# SPDX-License-Identifier: BSD-2-Clause
# PID 1 in the offline builder. No host disks or host package hooks.
set -eu -o pipefail
export PATH=/usr/bin LC_ALL=C.UTF-8
mount -t proc proc /proc
mount -t sysfs sys /sys
mount -t devtmpfs dev /dev
mkdir -p /dev/pts
mount -t devpts devpts /dev/pts
ln -s /proc/self/fd /dev/fd
ln -s /proc/self/fd/0 /dev/stdin
ln -s /proc/self/fd/1 /dev/stdout
ln -s /proc/self/fd/2 /dev/stderr
mount -t tmpfs tmpfs /run
exec </dev/null >/dev/ttyS0 2>&1
finish() {
    rc=$?
    if (( rc )); then echo "CACHY_INSTALL_FAILURE status=$rc"; fi
    sync
    echo o >/proc/sysrq-trigger
    # Poweroff runs on a kernel work queue. PID 1 must not exit first.
    sleep 30
}
trap finish EXIT
test "$(cat /sys/block/vda/serial)" = cachy-bootstrap
test "$(cat /sys/block/vdb/serial)" = cachy-empty
test "$(cat /sys/block/vdb/size)" = 12582912
test "$(cat /sys/block/vdb/vdb2/start)" = 1050624
mount --make-rprivate /
depmod -a
modprobe vfat
modprobe nls_iso8859-1
mkfs.ext4 -q -L CACHYROOT /dev/vdb2
mount /dev/vdb2 /mnt
mkdir -p /mnt/{boot,dev,proc,sys,run,var/lib/pacman}
mount /dev/vdb1 /mnt/boot
for dir in dev proc sys run; do
    mount --rbind /$dir /mnt/$dir
done
cp -r /sync /mnt/var/lib/pacman/sync
# Create a fresh trust database here. Never copy host private keys to a VM.
pacman-key --init
pacman-key --populate archlinux cachyos
mapfile -t packages </packages
pacman -S --config /offline.conf --root /mnt --cachedir /cache \
    --gpgdir /etc/pacman.d/gnupg --noconfirm "${packages[@]}" 2>&1 | tee /run/install.log
if grep -q '^error:' /run/install.log; then exit 1; fi
install -m 0644 /cachyos-release /mnt/etc/os-release
echo cachyos-bhyve > /mnt/etc/hostname
sed -i '/^\[core\]/i [cachyos]\nInclude = /etc/pacman.d/cachyos-mirrorlist\n' /mnt/etc/pacman.conf
if grep -qx steam /packages; then
    printf '\n[multilib]\nInclude = /etc/pacman.d/mirrorlist\n' >>/mnt/etc/pacman.conf
    chroot /mnt pacman -Q steam lib32-glibc lib32-vulkan-swrast
fi
chroot /mnt pacman-key --init
chroot /mnt pacman-key --populate archlinux cachyos
chroot /mnt gpgconf --homedir /etc/pacman.d/gnupg --kill all
cat >/mnt/etc/fstab <<'FSTAB'
LABEL=CACHYROOT / ext4 defaults 0 1
LABEL=CACHYBOOT /boot vfat umask=0077 0 0
FSTAB
cd /mnt/boot
mkdir -p EFI/BOOT loader/entries
install -m 0644 /mnt/usr/lib/systemd/boot/efi/systemd-bootx64.efi EFI/BOOT/BOOTX64.EFI
test -s vmlinuz-linux-cachyos
test -s initramfs-linux-cachyos.img
printf 'default cachyos.conf\ntimeout 0\n' >loader/loader.conf
cat >loader/entries/cachyos.conf <<'ENTRY'
title CachyOS bhyve test
linux /vmlinuz-linux-cachyos
initrd /initramfs-linux-cachyos.img
options root=LABEL=CACHYROOT rw console=tty0 console=ttyS0,115200n8 loglevel=4 systemd.show_status=error
ENTRY
cd /
# This image is only for the fixed regression workload, with no remote login.
install -Dm755 /accept.sh /mnt/usr/local/libexec/cachyos-accept
install -Dm755 /surface /mnt/usr/local/libexec/cachyos-surface
install -Dm644 /accept.service /mnt/etc/systemd/system/cachyos-accept.service
systemctl --root=/mnt enable cachyos-accept.service
systemctl --root=/mnt mask serial-getty@ttyS0.service
chroot /mnt pacman -Q base linux-cachyos cachyos-settings weston qemu-guest-agent
for attempt in {1..10}; do
    if umount -R /mnt; then break; fi
    sleep 1
done
if mountpoint -q /mnt; then exit 1; fi
printf '\nCACHY_INSTALL_OK\n'
