#!/usr/bin/bash
# SPDX-License-Identifier: BSD-2-Clause
# Installed on a disposable regression image, never on a user workstation.
set -eu -o pipefail
trap 'echo "CACHY_FAILURE line=$LINENO"; tail -n 35 /run/desktop/{seat,weston,client}.log 2>/dev/null || :' ERR
test "$(systemd-detect-virt)" = bhyve
grep -qx 'ID=cachyos' /etc/os-release
test "$(findmnt -no FSTYPE /)" = ext4
test "$(findmnt -no FSTYPE /boot)" = vfat
pacman -Q base linux-cachyos cachyos-settings weston qemu-guest-agent
test "$(getconf _NPROCESSORS_ONLN)" = 2
printf '\nCACHY_KERNEL %s %s\n' "$(uname -r)" "$(findmnt -no SOURCE /)"
modprobe virtio_gpu
modprobe virtio_net
udevadm settle --timeout=30
systemctl start qemu-guest-agent
for usb in /sys/bus/usb/devices/*; do
    [[ -f $usb/idVendor && -f $usb/idProduct ]] || continue
    if [[ $(cat "$usb/idVendor") == fb5d && $(cat "$usb/idProduct") == 0001 ]]; then
        endpoint="$usb:1.0/ep_81"
        break
    fi
done
test "$(cat "${endpoint:?}/bInterval")" = 04
test "$(cat "$endpoint/interval")" = 1ms
echo "CACHY_TABLET $(cat "$endpoint/interval")"
for path in /sys/class/net/*; do
    case $(cat "$path/address") in
        02:00:00:00:02:02) nic=${path##*/}; subnet=192.0.2 ;;
        02:00:00:00:03:03) nic=${path##*/}; subnet=192.0.3 ;;
    esac
done
ip address add "$subnet.2/24" dev "${nic:?}"
ip link set "$nic" up
ping -I "$nic" -n -w 10 -c 3 "$subnet.1"
install -dm700 /run/desktop
export XDG_RUNTIME_DIR=/run/desktop LIBSEAT_BACKEND=seatd SEATD_VTBOUND=0
cd "$XDG_RUNTIME_DIR"
if [[ ! -d /var/lib/cachy-probe ]]; then
    install -dm700 /var/lib/cachy-probe
    dd if=/dev/urandom of=/var/lib/cachy-probe/content bs=1M count=8 conv=fsync status=none
    sha256sum /var/lib/cachy-probe/content >/var/lib/cachy-probe/digest
    cat /proc/sys/kernel/random/boot_id >/var/lib/cachy-probe/boot
    sync -f /var/lib/cachy-probe
    echo CACHY_STORAGE_FIRST
    modes=(800x600 1280x720)
else
    test "$(cat /var/lib/cachy-probe/boot)" != "$(cat /proc/sys/kernel/random/boot_id)"
    sha256sum -c /var/lib/cachy-probe/digest
    echo CACHY_STORAGE_REBOOT
    modes=(1280x720)
fi
echo CACHY_VULKAN_START
vulkaninfo --summary >vulkan.log
grep -E 'deviceName|apiVersion' vulkan.log
ls -l /sys/class/drm
# The DRM device may belong to the virtio bus or its PCI parent.
for path in /sys/class/drm/card[0-9]*; do
    [[ -c /dev/dri/${path##*/} ]] || continue
    cat "$path/device/uevent"
    if grep -Eq '^(DRIVER=virtio_gpu|PCI_ID=1AF4:1050)$' "$path/device/uevent"; then
        card=${path##*/}
        break
    fi
done
test -n "${card:-}"
for status in /sys/class/drm/"$card"-*/status; do
    if grep -qx connected "$status"; then
        connector=${status%/status}
        break
    fi
done
echo "CACHY_DRM $card ${connector:?}"
cat "$connector/modes"
seatd >seat.log 2>&1 &
seat_pid=$!
trap 'kill "$seat_pid" 2>/dev/null || :' EXIT
# A local pipe carries progress without adding serial traffic to timed
# input. Hold both ends open across the two Wayland sessions.
mkfifo -m 600 progress
exec 4<>progress
rm progress
for mode in "${modes[@]}"; do
    grep -qx "$mode" "$connector/modes"
    cat >weston.ini <<INI
[core]
idle-time=0
shell=kiosk-shell.so
[output]
name=${connector##*/$card-}
mode=$mode
INI
    weston --backend=drm --renderer=pixman --drm-device="$card" \
        --config="$PWD/weston.ini" --socket=wayland-test >weston.log 2>&1 &
    server=$!
    for tick in {1..100}; do
        kill -0 "$server"
        if [[ -S wayland-test ]]; then break; fi
        sleep 0.1
    done
    export WAYLAND_DISPLAY=wayland-test
    wayland-info >wayland.log
    grep -q 'wl_keyboard\|keyboard' wayland.log
    grep -q 'pointer' wayland.log
    # Keep the test serial stream available for one post-run timing report.
    CACHY_TIMING=1 /usr/local/libexec/cachyos-surface 3>&1 >client.log 2>&1 &
    client=$!
    for phase in 0 1 2; do
        for tick in {1..400}; do
            kill -0 "$client" "$server"
            if grep -q "^CACHY_SURFACE $mode phase=$phase" client.log; then break; fi
            sleep 0.1
        done
        grep "^CACHY_SURFACE $mode phase=$phase" client.log
        if (( phase == 0 )); then echo "CACHY_READY $mode"; fi
    done
    grep '^CACHY_BUTTON' client.log
    grep '^CACHY_KEY' client.log
    sleep 2
    if [[ $mode != 1280x720 ]]; then
        kill "$client" "$server"
        wait "$client" || :
        wait "$server" || :
    fi
done
echo CACHY_COMPLETE
# CACHY_COMPLETE covers the interaction checks. The host can still be
# timing up to 1024 keys. Completed paints and the final timing report
# renew the idle watchdog.
# The systemd service independently limits the whole run to 540 seconds.
idle=90
if [[ -b /dev/vdb ]]; then idle=240; fi  # Proton prefix and PE workload
while IFS= read -r -t "$idle" -u 4 -n 1 event; do
    test "$event" = .
done
echo "CACHY_WATCHDOG idle=$idle"
false
