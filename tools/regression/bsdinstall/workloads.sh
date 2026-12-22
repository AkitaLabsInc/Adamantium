#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Run only inside the disposable six-vCPU workstation snapshot.
set -eu
test -f /root/workstation-iso-test
test "$(sysctl -n kern.smp.cpus)" = 6
test ! -e /etc/bhyve/workloads.json
test ! -e /etc/jail.conf.d/probe.conf
if [ -f /mnt/pkg000.pkg ]; then pkg add -q /mnt/pkg*.pkg; fi
kldload -n vmm
lib=/usr/local/libexec/freebsd-desktop
root=/var/run/bhyve-profile
mkdir -p "$root/vm-bhyve" /etc/bhyve /etc/jail.conf.d /tmp/probe "$lib" "$root/vm-bhyve-resources"
install -m 0555 /mnt/hostbroker.py /mnt/vmpressure.py "$lib/"
install -m 0555 /mnt/desktopctl.sh /usr/local/sbin/desktopctl
ctl=/usr/local/sbin/desktopctl
cat >/etc/bhyve/workloads.json <<'POLICY'
{"host_mib":512, "desktop_cpus":[0], "io_cpus":{"foreground":[1],"background":[2]},
 "domains":{"0":128,"1":128},
 "guests":{"one":{"memory_mib":512,"domain":1,"cpus":[3],"io":"foreground"},
           "two":{"memory_mib":512,"domain":1,"cpus":[3],"io":"foreground"},
           "batch":{"memory_mib":512,"domain":1,"cpus":[4],"io":"background"}},
 "jails":{"probe":{"memory_mib":128,"domain":1,"cpus":[5]}}}
POLICY
echo 'probe { path="/tmp/probe"; persist; }' >/etc/jail.conf.d/probe.conf
"$ctl" workloads
"$ctl" jail start probe
jid=$(jls -j probe jid)
test "$("$ctl" jail start probe)" = "$jid"
cpuset -g -j "$jid" | grep 'mask: 5$'
for name in one two batch; do
    rc=0
    cpu=3 io=1
    if [ "$name" = batch ]; then cpu=4 io=2; fi
    bhyve -m 512M -c 1 -p 0:"$cpu" -o io.cpuset="$io" -o memory.numa_local=true \
        -s 0,hostbridge -s 1,lpc -l bootrom,/mnt/BHYVE_UEFI.fd -o config.dump=true \
        -o config.validate=true "$name" >"/tmp/$name" || rc=$?
    test "$rc" = 1
    grep -E '^(memory.size|vcpu.*cpuset|io.cpuset|cpus|name)=' "/tmp/$name"
done
printf 'vm=one\nconfig=/tmp/boot\n' > /tmp/profile
printf 'bootrom=/mnt/BHYVE_UEFI.fd\ncpus=1\nmemory.size=512M\nvcpu.0.cpuset=3\nio.cpuset=1\n' >/tmp/boot
sh /mnt/vmprofile.sh check /tmp/profile
sed -i '' 's/"1":128/"1":8192/' /etc/bhyve/workloads.json
if sh /mnt/vmprofile.sh check /tmp/profile >/tmp/negative 2>&1; then exit 1; fi
grep 'insufficient memory on domain 1' /tmp/negative
sed -i '' 's/"1":8192/"1":128/' /etc/bhyve/workloads.json
# Launch two contenders for the same core through the shared host lock.
for name in one two; do
    (
        set +u
        . /mnt/vm-util
        . /mnt/vm-device
        . /mnt/vm-native
        _name=$name
        echo "pid=$$" >"$root/vm-bhyve/$name"
        device::locked native::reserve_launch_locked "" "/tmp/$name" /mnt/vmprofile.sh 2>"/tmp/reason-$name" || :
    ) &
done
wait
grep 'physical core conflict on CPU 3 between guests/one and guests/two' /tmp/reason-*
set -- "$root"/vm-bhyve-resources/*
test "$#" = 1
test -f "$1"
"$ctl" workloads | tee /tmp/status
grep -q '"reserved_mib": 640' /tmp/status
grep -q '"pending_mib": 512' /tmp/status
# A separate I/O class can start concurrently on a different core.
winner=${1##*/}
(
    set +u
    . /mnt/vm-util
    . /mnt/vm-device
    . /mnt/vm-native
    _name=batch
    echo "pid=$$" >"$root/vm-bhyve/batch"
    device::locked native::reserve_launch_locked "" /tmp/batch /mnt/vmprofile.sh
)
"$ctl" workloads | grep '"pending_mib": 1024'
pids=
for name in "$winner" batch; do
    bhyve -k "/tmp/$name" -o config.dump=false -o config.validate=false "$name" >"/tmp/$name.log" 2>&1 &
    pids="$pids $!"
done
for n in $(jot 50); do
    if test -c "/dev/vmm/$winner" && test -c /dev/vmm/batch; then break; fi
    sleep 0.1
done
cat "/tmp/$winner.log" /tmp/batch.log
"$ctl" workloads | tee /tmp/live
grep -q '"pending_mib": 0' /tmp/live
grep -q '"reserved_mib": 1152' /tmp/live
# Simulate failed workers. Their persistent journals still reserve both cores.
kill -KILL $pids
for pid in $pids; do wait "$pid" || :; done
for name in "$winner" batch; do bhyvectl --vm="$name" --destroy; done
"$ctl" workloads | grep '"pending_mib": 1024'
rm "$1" "$root/vm-bhyve-resources/batch"
"$ctl" jail stop probe "$jid"
"$ctl" workloads | grep '"reserved_mib": 0'
echo 'Workload admission, concurrent CPU ownership, jail binding and release passed'
