#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-2-Clause
# Build a disposable, persistent GPT guest in a private directory on CachyOS.
set -eu -o pipefail
export LC_ALL=C
if [[ $# != 1 || $EUID == 0 || $1 == *,* ]] || ! grep -qx 'ID=cachyos' /etc/os-release; then
    echo "usage: $0 new-output-directory (normal user on CachyOS)" >&2
    exit 1
fi
here=$(cd -- "$(dirname -- "$0")" && pwd)
mkdir -m700 -- "$1"
cd -- "$1"
[[ $PWD != *,* ]]
mkdir -p db/sync empty cache keyring stage
chmod 700 keyring
cp /etc/pacman.d/gnupg/{pubring.kbx,trustdb.gpg} keyring/
repos=(cachyos core extra)
if [[ ${CACHYOS_GAMING:-0} == 1 ]]; then repos+=(multilib); fi
for repo in "${repos[@]}"; do
    cp "/var/lib/pacman/sync/$repo.db" db/sync/
    if [[ -f /var/lib/pacman/sync/$repo.db.sig ]]; then
        cp "/var/lib/pacman/sync/$repo.db.sig" db/sync/
    fi
done
# Match bhyve's CPUID rather than inheriting the build host's v3/v4 ABI.
cat >pacman.conf <<'CONF'
[options]
Architecture = x86_64
SigLevel = Required DatabaseOptional
ParallelDownloads = 6
[cachyos]
Include = /etc/pacman.d/cachyos-mirrorlist
[core]
Include = /etc/pacman.d/mirrorlist
[extra]
Include = /etc/pacman.d/mirrorlist
CONF
packages=(base linux-cachyos cachyos-settings cachyos-keyring cachyos-mirrorlist
    mkinitcpio qemu-guest-agent weston mesa-utils vulkan-tools vulkan-swrast
    mesa libdrm iproute2 iputils ethtool wayland-utils libinput evtest seatd)
if [[ ${CACHYOS_GAMING:-0} == 1 ]]; then
    printf '[multilib]\nInclude = /etc/pacman.d/mirrorlist\n' >>pacman.conf
    packages+=(xorg-server-xvfb xorg-xauth xorg-xkbcomp libxext libxrandr libxcomposite
        libxcursor libxi libxinerama libxrender lib32-glibc lib32-vulkan-icd-loader
        lib32-vulkan-swrast steam)
fi
printf '%s\n' "${packages[@]}" >stage/packages
pac=(pacman --config "$PWD/pacman.conf" --root "$PWD/empty" --dbpath "$PWD/db"
    --gpgdir "$PWD/keyring" --cachedir "$PWD/cache" --logfile "$PWD/pacman.log" --noconfirm)
"${pac[@]}" -Sp --print-format '%f %h' "${packages[@]}" >plan
# Reuse local downloads only when they match the sync database. Pacman
# performs its normal signature checks even when the cache is complete.
while read -r file digest; do
    [[ $file != */* && $file == *.pkg.tar.zst && $digest =~ ^[a-f0-9]{64}$ ]]
    source=${CACHYOS_CACHE:-/var/cache/pacman/pkg}/$file
    if [[ -f $source && $(sha256sum "$source" | cut -d' ' -f1) == "$digest" ]]; then
        cp --reflink=auto "$source" "cache/$file"
        if [[ -f $source.sig ]]; then
            cp --reflink=auto "$source.sig" "cache/$file.sig"
        fi
    fi
done <plan
fakeroot "${pac[@]}" -Sw "${packages[@]}"
while read -r file digest; do
    echo "$digest  cache/$file" | sha256sum --check --status
    bsdtar --no-same-owner -xf "cache/$file" -C stage \
        --exclude .PKGINFO --exclude .MTREE --exclude .INSTALL --exclude .BUILDINFO
done <plan
cp -r db/sync stage/sync
cp -r --reflink=auto cache stage/cache
sed 's|^Include = .*|Server = file:///cache|' pacman.conf >stage/offline.conf
cp -L /etc/os-release stage/cachyos-release
install -m755 "$here/install.sh" stage/install.sh
cp "$here"/accept.{service,sh} stage/
xml=$(pkg-config --variable=pkgdatadir wayland-protocols)/stable/xdg-shell/xdg-shell.xml
wayland-scanner client-header "$xml" xdg-shell.h
wayland-scanner private-code "$xml" xdg-shell.c
[[ ${CACHYOS_REUSE_BUFFERS:-0} =~ ^[01]$ ]]
cc -I. -O2 -Wall -Wextra -Wno-unused-parameter -o stage/surface \
    -DCACHYOS_REUSE_BUFFERS="${CACHYOS_REUSE_BUFFERS:-0}" \
    "$here/surface.c" xdg-shell.c $(pkg-config --cflags --libs wayland-client)
kernel=(stage/usr/lib/modules/*/vmlinuz)
[[ ${#kernel[@]} == 1 && -s ${kernel[0]} ]]
mkdir -p stage/{proc,run,dev,sys,tmp,mnt}
# The unprivileged image writer needs to read even execute-only helpers.
# The final guest is installed from the original signed packages.
find stage -type f ! -readable -exec chmod u+r {} +
if [[ ${CACHYOS_GAMING:-0} == 1 ]]; then
    truncate -s 5G bootstrap.raw
else
    truncate -s 3G bootstrap.raw
fi
mkfs.ext4 -q -F -d stage bootstrap.raw
truncate -s 6G guest.raw
printf 'label: gpt\nstart=2048,size=1048576,type=U\nstart=1050624,type=L\n' |
    sfdisk guest.raw >/dev/null
mformat -i guest.raw@@1048576 -T 1048576 -F -v CACHYBOOT ::
timeout 480 qemu-system-x86_64 -machine q35,accel=kvm -cpu host -m 4096 -smp 4 \
    -no-reboot -nic none -nographic -monitor none -serial stdio \
    -kernel "${kernel[0]}" -append 'root=/dev/vda rw init=/install.sh console=ttyS0 panic=1' \
    -drive file=bootstrap.raw,format=raw,if=none,id=bootstrap,snapshot=on \
    -device virtio-blk-pci,drive=bootstrap,serial=cachy-bootstrap \
    -drive file=guest.raw,format=raw,if=none,id=guest \
    -device virtio-blk-pci,drive=guest,serial=cachy-empty | tee serial.log
if ! grep -aq '^CACHY_INSTALL_OK' serial.log ||
    grep -aqE 'CACHY_INSTALL_FAILURE|Kernel panic' serial.log; then
    echo 'Offline installation failed. Inspect serial.log.' >&2
    exit 1
fi
mv guest.raw cachyos.raw
echo "Installed disposable test guest in $PWD/cachyos.raw"
