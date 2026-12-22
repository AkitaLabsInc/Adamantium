#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-2-Clause
# Executed inside the private, disposable CachyOS regression guest.
set -eu
export PATH=/usr/bin:/usr/sbin
test "$(systemd-detect-virt)" = bhyve
test -d /run/desktop
test "$(cat /sys/class/block/vdb/ro)" = 1
mkdir /run/runtime
mount -t iso9660 -o ro,nosuid,nodev /dev/vdb /run/runtime
home=$(mktemp -d /var/tmp/runtime.XXXXXXXX)
chown 65534:65534 "$home"
cd /run/runtime
# Keep the launcher, updater and crash reporter away from all interfaces,
# including the private host TAP. Only the test account executes binaries.
exec unshare --net -- setpriv --reuid=65534 --regid=65534 --clear-groups --no-new-privs \
    env -i HOME="$home" USER=nobody PATH=/usr/bin XDG_RUNTIME_DIR="$home" \
    /usr/bin/bash -eu <<'PROBE'
test "$(id -u)" = 65534
pacman -Q steam lib32-glibc lib32-vulkan-icd-loader lib32-vulkan-swrast vulkan-swrast
# Check the client ELF against guest multilib before the graphics test.
sha256sum steam
/lib/ld-linux.so.2 --verify ./steam
/lib/ld-linux.so.2 --list ./steam
echo STEAM_ELF32_LOADED
export STEAM_COMPAT_CLIENT_INSTALL_PATH="$HOME/client"
export STEAM_COMPAT_DATA_PATH="$HOME/data"
mkdir -p "$HOME/proton" "$HOME/client/ubuntu12_32" "$HOME/data"
ln -s "$PWD/steam" "$HOME/client/ubuntu12_32/steam"
# The local Steam installation already contains an expanded Proton tree.
# Leave its files read-only. Logs, locks and new prefixes stay in the guest.
cp proton/{proton,version,filelock.py} "$HOME/proton/"
ln -s "$PWD/proton/files" "$HOME/proton/files"
cat proton/version
./proton/files/bin/wine --version
export WINEDEBUG=-all,err+all
timeout 160 xvfb-run -a -s '-screen 0 1280x720x24 -nolisten tcp' \
    python3 "$HOME/proton/proton" run cmd.exe /c \
    'Z:\run\runtime\frames.exe > C:\frames.log 2>&1' >"$HOME/launcher" 2>&1 ||
    { echo "Proton exit status $?"; tail -30 "$HOME/launcher"; exit 1; }
results="$STEAM_COMPAT_DATA_PATH/pfx/drive_c/frames.log"
test -s "$results" || { tail -30 "$HOME/launcher"; exit 1; }
cat "$results"
grep -q '^VULKAN_FRAMES 32 640x360 ' "$results"
echo PROTON_VULKAN_PASSED
# The client can request an update even on a version query. Keep this
# offline, bounded and separate from the Vulkan pass condition.
if routes=$(ip -4 route show default && ip -6 route show default) && [[ -z "$routes" ]]; then
    export HOME="$HOME/offline"
    client="$HOME/.local/share/Steam"
    mkdir -p "$HOME/.steam" "$client"
    tar -xJf /usr/lib/steam/bootstraplinux_ubuntu12_32.tar.xz -C "$client"
    cp ./steam "$client/ubuntu12_32/steam"
    ln -s "$client" "$HOME/.steam/steam"
    ln -s "$client" "$HOME/.steam/root"
    cd "$client"
    rc=0
    timeout -k 3 15 xvfb-run -a -s '-screen 0 1280x720x24 -nolisten tcp' \
        ./ubuntu12_32/steam -version >startup.log 2>&1 || rc=$?
    # Keep exit diagnostics separate from the verified PE output.
    grep -aE 'Startup - (updater|Steam Client)|Fatal error|Error: Steam needs' startup.log |
        head -c 900 || :
    echo
    echo "STEAM_OFFLINE_EXIT $rc"
fi
PROBE
