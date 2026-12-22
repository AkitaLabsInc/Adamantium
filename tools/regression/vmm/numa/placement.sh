#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# For workstation_iso.py --numa's otherwise idle, disposable FreeBSD host.
# Domain 0 has CPUs 0-3 and 1536 MiB. Domain 1 has CPUs 4-7 and 2560 MiB.
set -eu
rom=/mnt/BHYVE_UEFI.fd
profile=/usr/share/examples/bhyve/vmprofile.sh
tmp=$(mktemp -d)
vm=numa-test-$$
pid=
stop_guest()
{
	if [ -n "$pid" ]; then
		kill "$pid" 2>/dev/null || :
		wait "$pid" || :
		pid=
		bhyvectl --vm="$vm" --destroy
	fi
}
trap 'stop_guest; rm -rf "$tmp"' EXIT
trap 'exit 1' INT TERM HUP
[ "$(sysctl -n vm.ndomains)" = 2 ]
[ "$(sysctl -n vm.stats.vm.v_page_size)" = 4096 ]
tar -C "$tmp" -xf /usr/share/bsdinstall/desktop/vm-bhyve-source.tar.gz lib/vm-perf
. "$tmp/lib/vm-perf"
groups=$(perf::topology)
check_manager()
{
	local domains plan
	domains=$(perf::domains)
	plan=$(perf::allocate "$groups" "" "guest 2 536870912" 1 0 "$domains" yes)
	printf '%s\n%s\n' "$domains" "$plan"
	[ "$plan" = "$(printf '@host 0,1\nguest %s' "$1")" ]
}
check_manager 4,6
printf 'vm=%s\nconfig=%s/boot\nhost_cores=1\n' "$vm" "$tmp" > "$tmp/profile"
printf 'bootrom=%s\ncpus=2\nmemory.size=512M\n' "$rom" > "$tmp/boot"

check_profile()
{
	sh "$profile" check "$tmp/profile" > "$tmp/check" 2>&1 ||
	    { cat "$tmp/check"; exit 1; }
	cat "$tmp/check"
}
check_profile
grep -Fxq io.cpuset=0,1 "$tmp/check"
grep -Fxq memory.numa_local=true "$tmp/check"
grep -Fxq vcpu.0.cpuset=4 "$tmp/check"
grep -Fxq vcpu.1.cpuset=6 "$tmp/check"
echo memory.numa_local=false >> "$tmp/boot"
check_profile
grep -Fxq vcpu.0.cpuset=2 "$tmp/check"
grep -Fxq vcpu.1.cpuset=4 "$tmp/check"
printf 'bootrom=%s\ncpus=3\nmemory.size=512M\n' "$rom" > "$tmp/boot"
check_profile
if grep -q '^memory\.numa_local=' "$tmp/check"; then exit 1; fi
grep -Fxq vcpu.2.cpuset=6 "$tmp/check"
printf 'bootrom=%s\nsockets=1\ncores=2\nthreads=2\nio.cpuset=2,3\n' "$rom" > "$tmp/boot"
check_profile
if grep -q '^io\.cpuset=' "$tmp/check"; then exit 1; fi
grep -Fxq memory.numa_local=true "$tmp/check"
grep -Fxq vcpu.1.cpuset=5 "$tmp/check"
grep -Fxq vcpu.3.cpuset=7 "$tmp/check"

dump()
{
	local expected rc
	expected=$1; shift
	rc=0
	"$@" -m 512M -c 2 -o memory.numa_local=true -o config.dump=true \
	    -o config.validate=true "$vm" > "$tmp/config" || rc=$?
	[ "$rc" -eq 1 ]
	[ "$(sed -n 's/^domains\.0\.domain_policy=//p' "$tmp/config")" = "$expected" ] ||
	    { cat "$tmp/config"; exit 1; }
}
dump prefer:1 bhyve -p 0:4,5 -p 1:6
dump '' bhyve -p 0:4
dump '' bhyve -p 0:2 -p 1:6
dump '' cpuset -n interleave:0,1 bhyve -p 0:4 -p 1:6
dump '' cpuset -n first-touch:0 bhyve -p 0:4 -p 1:6
dump '' cpuset -l 0-3 bhyve -p 0:4 -p 1:6
dump prefer:0 bhyve -p 0:4 -p 1:6 -o domains.0.domain_policy=prefer:0 \
    -o domains.0.size=512M -o domains.0.cpus=0-1

# Verify wired page placement with I/O workers on the opposite domain.
# Allow 12.5% slack for unrelated host activity.
free_pages()
{
	sysctl -n "vm.domain.$1.stats.free_count"
}
check_wiring()
{
	local domain before other used remote i size pages
	domain=$1; size=$2; shift 2
	pages=$((size * 256))
	before=$(free_pages "$domain")
	other=$(free_pages "$((1 - domain))")
	bhyve -AHP -S -m "${size}M" -c 2 -o memory.numa_local=true "$@" \
	    -s 0,hostbridge -s 1,lpc -l bootrom,"$rom" "$vm" \
	    </dev/null > "$tmp/log" 2>&1 &
	pid=$!
	i=0
	while [ "$i" -lt 15 ]; do
		sleep 1
		kill -0 "$pid" 2>/dev/null || { cat "$tmp/log"; exit 1; }
		used=$((before - $(free_pages "$domain")))
		remote=$((other - $(free_pages "$((1 - domain))")))
		if [ "$used" -ge "$((pages * 7 / 8))" ]; then break; fi
		i=$((i + 1))
	done
	echo "Wired guest domain $domain consumed $used pages, other domain $remote"
	[ "$used" -ge "$((pages * 7 / 8))" ] && [ "$remote" -le "$((pages / 8))" ] || exit 1
	if [ "$domain" = 1 ]; then
		# The larger domain now has less headroom. Keep both candidate
		# CPU masks unchanged so the result must depend on live counters.
		check_manager 2,3
	fi
	stop_guest
}
check_wiring 1 1280 -p 0:4 -p 1:6 -o io.cpuset=0,1
check_manager 4,6
check_wiring 0 512 -p 0:0 -p 1:2 -o io.cpuset=4,5
echo "NUMA placement passed"
