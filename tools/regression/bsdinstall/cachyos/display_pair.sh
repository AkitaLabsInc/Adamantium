#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Only for desktop_profile.py's isolated Adamantium test installation.
set -eu
test -f /root/workstation-iso-test
root=/var/run/bhyve-view

# The test disk can be reused for another login or as a snapshot base.
# Keep completed logs outside discovery. Never replace a live, failed or
# unrelated display, even on a test installation.
retire_guest()
{
    previous=$root/$1
    test ! -L "$previous"
    if [ ! -e "$previous" ]; then return; fi
    test ! -e "/dev/vmm/$1"
    # cleanvar removes the files and sockets on reboot, leaving the directory.
    if rmdir "$previous" 2>/dev/null; then return; fi
    test "$(cat "$previous/exit")" = 1
    grep -qx "vm=$1" "$previous/state"
    grep -aq '^CACHY_COMPLETE' "$previous/serial.log"
    if grep -aq '^CACHY_FAILURE' "$previous/serial.log"; then return 1; fi
    archive=$(mktemp -d /var/run/bhyve-pair.XXXXXX)
    mv "$previous" "$archive/$1"
}

start_guest()
{
    name=$1
    disk=$2
    subnet=$((disk + 1))
    port=$((3030 + disk))
    damage=
    if [ "$name" = Atlas ] && [ -f /mnt/display-damage ]; then
        damage=,damage=true
    fi
    tap=tap$disk
    dir=$root/$name
    mkdir -m 0750 "$dir"
    cd "$dir"
    printf 'vm=%s\nphase=running\nagent=managed\nconsole=managed\n' "$name" >state
    printf 'shared_view=managed\nshared_device=gpu\nshared_size=33554432\n' >>state
    chmod 0640 state
    ifconfig "$tap" create
    ifconfig "$tap" inet "192.0.$subnet.1/24" up
    (
        rc=0
        set --
        if [ -f /mnt/display-pin-vcpus ]; then
            set -- -p "0:$((disk * 2))" -p "1:$((disk * 2 + 1))"
        fi
        bhyve -c 2 -m 2048M -AHP "$@" -s 0,hostbridge -s 1,lpc \
            -s 2,virtio-blk,/dev/vtbd"$disk",modern=true,num_queues=2 \
            -s 3,virtio-gpu,size=32M,width=1280,height=720,resource_memory=64M,viewer=true"$damage" \
            -s 4,xhci,tablet \
            -s 5,virtio-net,"$tap",modern=true,mac=02:00:00:00:0"$subnet":0"$subnet",queues=2,rx_direct=true,adaptive_batch=true \
            -o pci.0.6.0.device=virtio-console -o pci.0.6.0.modern=true \
            -o pci.0.6.0.port.1.name=org.qemu.guest_agent.0 \
            -o pci.0.6.0.port.1.path="$dir/agent.sock" -o pci.0.6.0.port.1.mode=0600 \
            -s 8,fbuf,rfb=unix:"$dir/console.sock",rfb_mode=0660,w=1024,h=768,wait \
            -l com1,tcp=127.0.0.1:"$port" -l bootrom,/mnt/BHYVE_UEFI.fd \
            "$name" || rc=$?
        echo "$rc" >exit
    ) </dev/null >bhyve.log 2>&1 &
    (
        for tick in $(jot 100); do
            nc -d 127.0.0.1 "$port" && exit 0
            sleep .2
        done
    ) </dev/null >serial.log 2>&1 &
    for tick in $(jot 100); do
        if [ -e exit ]; then cat bhyve.log; exit 1; fi
        if [ -S console.sock ] && [ -e "/dev/vmm/$name" ]; then return; fi
        sleep .2
    done
    cat bhyve.log
    exit 1
}

case "$1" in
start)
    kldload -n vmm
    sysctl net.link.tap.up_on_open=1
    mkdir -p "$root"
    retire_guest Atlas
    retire_guest Boreal
    start_guest Atlas 1
    start_guest Boreal 2
    ;;
status)
    for guest in Atlas Boreal; do
        cd "$root/$guest"
        tail -c 800 bhyve.log
        tail -c 1800 serial.log
    done
    ;;
stop)
    # Finish input on both displays before asking either guest to stop.
    # The host runner has one deadline for the pair.
    for tick in $(jot 30); do
        if grep -aq '^CACHY_COMPLETE' "$root/Atlas/serial.log" &&
            grep -aq '^CACHY_COMPLETE' "$root/Boreal/serial.log"; then break; fi
        sleep 1
    done
    for guest in Atlas Boreal; do
        cd "$root/$guest"
        grep -a '^CACHY_' serial.log | sed "s/^CACHY_PAINT_US /PAIR_PAINT_US $guest /"
        grep -aq '^CACHY_COMPLETE' serial.log
        test ! -e exit
    done
    # An agent can disconnect during poweroff. Preserve both results and
    # ask the other guest to shut down even if the first request failed.
    failed=0
    for guest in Atlas Boreal; do
        agent_rc=0
        /usr/local/libexec/freebsd-desktop/vmagent.py "$guest" shutdown || agent_rc=$?
        echo "GUEST_SHUTDOWN_AGENT_RC $guest $agent_rc"
        if [ "$agent_rc" -ne 0 ]; then failed=1; fi
    done
    for tick in $(jot 90); do
        if [ -s "$root/Atlas/exit" ] && [ -s "$root/Boreal/exit" ]; then break; fi
        if [ "$tick" -eq 15 ] || [ "$tick" -eq 60 ]; then
            for guest in Atlas Boreal; do
                if [ ! -s "$root/$guest/exit" ]; then
                    echo "GUEST_SHUTDOWN_WAIT $guest $tick"
                fi
            done
        fi
        sleep 1
    done
    for guest in Atlas Boreal; do
        cd "$root/$guest"
        result=missing
        if [ -s exit ]; then result=$(cat exit); fi
        echo "GUEST_SHUTDOWN_EXIT $guest $result"
        if [ "$result" != 1 ]; then failed=1; fi
        # The guest watchdog can fire after CACHY_COMPLETE, including
        # just before a late poweroff with the expected bhyve exit code.
        if grep -aq '^CACHY_FAILURE' serial.log; then
            echo "GUEST_SHUTDOWN_FAILURE $guest"
            failed=1
        fi
    done
    test "$failed" = 0
    for guest in Atlas Boreal; do
        bhyvectl --vm="$guest" --destroy
        test ! -e "/dev/vmm/$guest"
        cd /
        retire_guest "$guest"
    done
    ifconfig tap1 destroy
    ifconfig tap2 destroy
    echo DISPLAY_PAIR_STOPPED
    ;;
*) exit 1 ;;
esac
