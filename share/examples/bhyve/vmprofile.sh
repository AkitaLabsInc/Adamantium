#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Run a prepared bhyve VM with temporary ownership of host PCI devices.

PATH=/sbin:/bin:/usr/sbin:/usr/bin:/usr/local/sbin:/usr/local/bin
export PATH
umask 077
set -f

# FreeBSD sh accepts only single-digit redirection descriptors. Reserve 6
# for lock probes, 7 for the runner, 8 for the guest and 9 for the registry.
runtime=/var/run/bhyve-profile
shared_active=$runtime/active
active=$shared_active
vmmdev=/dev/vmm
view_root=/var/run/bhyve-view
guest_dir=
runner_token=
journal_ready=0
staging=

say()
{
	printf '%s\n' "$*" >&2
}

die()
{
	say "vmprofile: $*"
	exit 1
}

usage()
{
	say "usage: vmprofile.sh check|run profile-file"
	say "       vmprofile.sh status"
	say "       vmprofile.sh recover [vm-name]"
	say "       vmprofile.sh stop profile-file|vm-name [graceful|force]"
	say "       vmprofile.sh resources expanded-bhyve-config"
	say "       vmprofile.sh ppt-recover vm-bhyve-guest"
	say "       vmprofile.sh usb-claim vm-bhyve-guest expanded-bhyve-config"
	say "       vmprofile.sh usb-release vm-bhyve-guest"
	exit 1
}

valid_name()
{
	case "$1" in
	''|.|..|-*|*[!a-zA-Z0-9_.-]*) return 1 ;;
	*) return 0 ;;
	esac
}

valid_bdf()
{
	printf '%s\n' "$1" | awk -F: '
	    NF == 4 && $1 == "pci0" && $2 ~ /^(0|[1-9][0-9]*)$/ &&
	    $2 <= 255 && $3 ~ /^(0|[1-9][0-9]*)$/ && $3 <= 31 &&
	    $4 ~ /^[0-7]$/ { valid = 1 }
	    END { exit !valid }'
}

read_profile()
{
	vm_name= config= devices= resets= snapshots= jails= prepare= restore= host_cores=
	cache_warm= irq_cpus= wc_bars= latency_sensitive=no
	console=off agent=off shared_view=off shared_source=auto stream_host= stream_app=Desktop
	while IFS= read -r line || [ -n "$line" ]; do
		value=${line#*=}
		case "$line" in
		''|\#*) continue ;;
		vm=*) vm_name=$value ;;
		config=*) config=$value ;;
		console=*)
			case "$value" in managed|off) console=$value ;;
			*) die "invalid console mode: $value" ;; esac
			;;
		shared_view=*)
			case "$value" in managed|off) shared_view=$value ;;
			*) die "invalid shared view mode: $value" ;; esac
			;;
		shared_source=*)
			case "$value" in auto|gpu|ivshmem) shared_source=$value ;;
			*) die "invalid shared display source: $value" ;; esac
			;;
		agent=*)
			case "$value" in managed|off) agent=$value ;;
			*) die "invalid agent mode: $value" ;; esac
			;;
		stream_host=*)
			case "$value" in
			''|-*|*[!a-zA-Z0-9.:_%-]*)
				die "invalid stream host: $value" ;;
			esac
			stream_host=$value
			;;
		stream_app=*)
			case "$value" in ''|-*|*[[:cntrl:]]*) die "invalid stream application" ;; esac
			[ "${#value}" -le 128 ] || die "stream application name is too long"
			stream_app=$value
			;;
		cache_warm=*)
			printf '%s\n' "$value" | grep -Eq '^[0-9]+[KMGTPE]?$' ||
			    die "invalid cache_warm size: $value"
			cache_warm=$value
			;;
		latency_sensitive=*)
			case "$value" in
			yes|no) latency_sensitive=$value ;;
			*) die "invalid latency_sensitive mode: $value" ;;
			esac
			;;
		irq_cpu=*)
			set -- $value
			[ "$#" -eq 2 ] && valid_bdf "$1" ||
			    die "invalid irq_cpu entry: $value"
			case "$2" in
			-1|0) ;;
			''|0*|*[!0-9]*) die "invalid interrupt CPU: $2" ;;
			esac
			case " $irq_cpus " in
			*" $1="*) die "duplicate irq_cpu for $1" ;;
			esac
			irq_cpus="$irq_cpus $1=$2"
			;;
		wc_bars=*)
			set -- $value
			[ "$#" -eq 2 ] && valid_bdf "$1" ||
			    die "invalid wc_bars entry: $value"
			case "$2" in
			0) ;;
			''|0*|*[!0-9]*) die "invalid GPU BAR mask: $2" ;;
			esac
			[ "${#2}" -le 2 ] && [ "$2" -le 63 ] ||
			    die "invalid GPU BAR mask: $2"
			case " $wc_bars " in
			*" $1="*) die "duplicate wc_bars for $1" ;;
			esac
			wc_bars="$wc_bars $1=$2"
			;;
		host_cores=*)
			case "$value" in
			''|0|0*|*[!0-9]*) die "invalid host_cores: $value" ;;
			esac
			host_cores=$value
			;;
		device=*)
			set -- $value
			[ "$#" -eq 2 ] && valid_bdf "$1" && valid_name "$2" ||
			    die "invalid device entry: $value"
			case " $devices " in
			*" $1="*) die "duplicate device $1" ;;
			esac
			devices="$devices $1=$2"
			;;
		reset=*)
			valid_bdf "$value" || die "invalid reset device: $value"
			resets="$resets $value"
			;;
		snapshot=*)
			case "$value" in
			''|-*|*[@\#[:space:]]*) die "invalid dataset: $value" ;;
			esac
			snapshots="$snapshots $value"
			;;
		jail=*)
			valid_name "$value" || die "invalid jail name: $value"
			jails="$jails $value"
			;;
		prepare=*) prepare=$value ;;
		restore=*) restore=$value ;;
		*) die "unknown profile setting: $line" ;;
		esac
	done < "$1"

	valid_name "$vm_name" || die "missing or invalid VM name"
	case "$config" in
	/*) [ -r "$config" ] || die "cannot read $config" ;;
	*) die "config must be an absolute bhyve configuration path" ;;
	esac
	for hook in "$prepare" "$restore"; do
		case "$hook" in
		'') ;;
		/*) [ -x "$hook" ] || die "cannot execute $hook" ;;
		*) die "hook paths must be absolute" ;;
		esac
	done
	for entry in $irq_cpus; do
		case " $devices " in
		*" ${entry%=*}="*) ;;
		*) die "interrupt CPU specified for a device outside the profile" ;;
		esac
	done
	for entry in $wc_bars; do
		case " $devices " in
		*" ${entry%=*}="*) ;;
		*) die "GPU BAR mask specified for a device outside the profile" ;;
		esac
	done
}

device_unit()
{
	pciconf -l | awk -v dev="$1:" '
	    { split($1, a, "@"); if (a[2] == dev) print a[1] }'
}

is_endpoint()
{
	pciconf -l | awk -v dev="$1:" '
	    { split($1, a, "@"); if (a[2] != dev) next;
	      for (i = 2; i <= NF; i++)
	          if ($i == "hdr=0x00" || $i == "hdr=0x80") valid = 1;
	    } END { exit !valid }'
}

driver_is()
{
	local unit suffix
	unit=$(device_unit "$1")
	suffix=${unit#"$2"}
	[ "$suffix" != "$unit" ] || return 1
	case "$suffix" in
	''|*[!0-9]*) return 1 ;;
	esac
	pciconf -a "$1" >/dev/null 2>&1
}

ppt_idle()
{
	local unit owner
	unit=$(device_unit "$1")
	owner=$(sysctl -n "dev.ppt.${unit#ppt}.vm" 2>/dev/null) || {
		say "Cannot check PPT ownership of $1"
		return 1
	}
	if [ -n "$owner" ]; then
		say "Device $1 is owned by VM $owner"
		return 1
	fi
}

ppt_available()
{
	local unit available
	unit=$(device_unit "$1") || return 1
	available=$(sysctl -n "dev.ppt.${unit#ppt}.available") || return 1
	[ "$available" = 1 ]
}

# An empty owner alone does not imply the device is safe for DMA.  Leave
# reset and recovery paths free to repair an idle but unavailable function.
ppt_ready()
{
	driver_is "$1" ppt && ppt_idle "$1" && ppt_available "$1"
}

# pciconf pads a short row of config registers with a space before the
# newline. Strip that separator before validation or journal comparison.
device_id()
{
	local value
	value=$(pciconf -r "$1" 0) || return 1
	printf '%s\n' "${value% }"
}

# After a guest crash a function may stop responding to configuration
# requests.  For link recovery, compare the PCI bus's cached device ID too.
identity_matches()
{
	local device="$1" expected="$2" action="$3" id cached
	id=$(device_id "$device" 2>/dev/null)
	[ "$id" = "$expected" ] && return 0
	[ "$action" = reset ] || return 1
	case "$id" in
	''|ffffffff|00000000|ffff0001) ;;
	*) return 1 ;;
	esac
	cached=$(pciconf -l | awk -v dev="$device:" '
	    { split($1, a, "@"); if (a[2] != dev) next;
	      for (i = 2; i <= NF; i++) {
	          if ($i ~ /^vendor=0x/) vendor = substr($i, 10);
	          if ($i ~ /^device=0x/) product = substr($i, 10);
	      }
	      if (length(vendor) == 4 && length(product) == 4) print product vendor;
	    }')
	[ "$cached" = "$expected" ]
}

record_for()
{
	printf '%s\n' "$records" | awk -v dev="$1" '
	    $1 == dev { print $2, $3; found = 1 } END { exit !found }'
}

# A PCIe link reset affects every function on the downstream bus.
link_members()
{
	local prefix=${1%:*} inventory
	prefix=${prefix%:*}:
	# A failed enumeration may have already printed some functions.
	inventory=$(pciconf -l) || return 1
	printf '%s\n' "$inventory" | awk -v prefix="$prefix" '
	    { split($1, a, "@"); sub(/:$/, "", a[2]);
	      if (index(a[2], prefix) == 1) print a[2] }' | sort
}

check_link_members()
{
	local members="$1" action="$2" member record
	for member in $members; do
		record=$(record_for "$member") || {
			say "Refusing link reset: $member is outside the profile"
			return 1
		}
		set -- $record
		if [ "$action" = check ]; then
			identity_matches "$member" "$2" check || return 1
		else
			identity_matches "$member" "$2" reset &&
			    driver_is "$member" ppt && ppt_idle "$member" || return 1
		fi
	done
}

# Automatically select a dedicated NVIDIA card's downstream PCIe bridge.
# Every function on the bus must already be reserved by this profile.
auto_nvidia_links()
{
	local inventory device driver id prefix path bus bridge members member complete selected
	[ -n "$records" ] || return 0
	inventory=$(pciconf -l) || return 1
	while read -r device driver id; do
		case "$id" in *10de) ;; *) continue ;; esac
		printf '%s\n' "$inventory" | awk -v dev="$device:" '
		    { split($1, a, "@"); if (a[2] == dev && $2 ~ /^class=0x03/) found=1 }
		    END { exit !found }' || continue
		prefix=${device%:*}; prefix=${prefix%:*}:
		selected=
		for member in $resets; do
			case "$member" in "$prefix"*) selected=1 ;; esac
		done
		[ -z "$selected" ] || continue
		path=$(devinfo -p "$device") || continue
		set -- $path
		bus=${2:-}; bridge=${3:-}
		case "$bus:$bridge" in pci[0-9]*:pcib[0-9]*) ;; *) continue ;; esac
		# An ACPI root bus is not a conventional downstream PCIe bridge.
		printf '%s\n' "$inventory" | awk -v bridge="$bridge" '
		    { split($1,a,"@"); if (a[1] == bridge && $2 ~ /^class=0x0604/) found=1 }
		    END { exit !found }' || continue
		members=$(link_members "$device") || continue
		[ -n "$members" ] || continue
		complete=1
		for member in $members; do
			record_for "$member" >/dev/null || complete=0
		done
		[ "$complete" -eq 1 ] || continue
		resets="$resets $device"
		say "Selected dedicated NVIDIA PCIe link $bus for recovery"
	done <<EOF
$records
EOF
	return 0
}

reset_link()
{
	local device="$1" action="$2" members path bus member record prefix expected
	local attempt round rounds ready current
	path=$(devinfo -p "$device") || return 1
	set -- $path
	bus=${2:-}
	case "$bus" in
	pci[0-9]*) ;;
	*) say "Cannot identify the upstream PCI bus of $device"; return 1 ;;
	esac
	members=$(link_members "$device") || return 1
	[ -n "$members" ] && record_for "$device" >/dev/null || return 1
	check_link_members "$members" "$action" || return 1
	# Also check the reverse direction. A missing sibling may still be
	# recorded in the recovery journal even if it vanished from pciconf.
	prefix=${device%:*}
	expected=$(printf '%s\n' "$records" | awk -v prefix="${prefix%:*}:" '
	    index($1, prefix) == 1 { print $1 }' | sort) || return 1
	[ "$members" = "$expected" ] || {
		say "PCIe functions missing from $bus"
		return 1
	}
	[ "$action" = reset ] || return 0

	rounds=1
	for member in $members; do
		record=$(record_for "$member") || return 1
		set -- $record
		case "$2" in *10de) rounds=3 ;; esac
	done
	round=1
	while [ "$round" -le "$rounds" ]; do
		current=$(link_members "$device") || return 1
		[ "$current" = "$members" ] || {
			say "PCIe topology changed during reset of $bus"
			return 1
		}
		check_link_members "$members" reset || return 1
		say "Resetting PCIe link on $bus, attempt $round/$rounds ($members)"
		# All devices remain attached to ppt and DMA-isolated during retries.
		if devctl reset "$bus"; then
			attempt=0
			while [ "$attempt" -lt 50 ]; do
				current=$(link_members "$device") || return 1
				[ "$current" = "$members" ] || {
					say "PCIe topology changed during reset of $bus"
					return 1
				}
				ready=1
				for member in $members; do
					record=$(record_for "$member") || return 1
					set -- $record
					identity_matches "$member" "$2" check &&
					    driver_is "$member" ppt && ppt_available "$member" || ready=0
				done
				[ "$ready" -eq 0 ] || return 0
				attempt=$((attempt + 1))
				sleep 0.1
			done
		fi
		round=$((round + 1))
		[ "$round" -gt "$rounds" ] || sleep 0.25
	done
	say "PCIe functions on $bus did not recover; ownership journal retained"
	return 1
}

reset_links()
{
	local device action="$1" prefix seen=
	for device in $resets; do
		prefix=${device%:*}
		prefix=${prefix%:*}:
		case " $seen " in *" $prefix "*) continue ;; esac
		reset_link "$device" "$action" || return 1
		seen="$seen $prefix"
	done
}

# The vm-bhyve manager calls this while holding the shared registry lock.
# Its reservation records provide the same PCI identity and complete link
# ownership guarantees as the native profile journal above.
recover_manager_ppt()
{
	local guest="$1" file key device id member needed pending=
	valid_name "$guest" || return 1
	[ ! -e "$vmmdev/$guest" ] || return 1
	records= resets=
	set +f
	for file in /var/run/vm-bhyve/owners/*; do
		[ -f "$file" ] && [ ! -L "$file" ] || continue
		[ "$(head -n 1 "$file")" = "$guest" ] || continue
		key=${file##*/}
		printf '%s\n' "$key" | grep -Eq '^[0-9]+-[0-9]+-[0-7]$' || return 1
		device="pci0:$(printf '%s' "$key" | tr '-' ':')"
		id=$(sed -n 's/^id=//p' "$file")
		printf '%s\n' "$id" | grep -Eq '^[0-9a-fA-F]{8}$' || return 1
		id=$(printf '%s' "$id" | tr 'A-F' 'a-f')
		identity_matches "$device" "$id" reset && driver_is "$device" ppt &&
		    ppt_idle "$device" || return 1
		records="${records}${device} ppt ${id}
"
		ppt_available "$device" || pending="$pending $device"
	done
	set -f
	[ -n "$pending" ] || return 0
	auto_nvidia_links || return 1
	for device in $resets; do
		needed=0
		for member in $(link_members "$device"); do
			case " $pending " in *" $member "*) needed=1 ;; esac
		done
		[ "$needed" -eq 0 ] || reset_link "$device" reset || return 1
	done
	for device in $pending; do
		ppt_available "$device" || return 1
	done
}

# A snapshot for ranking only. The VM subsystem can reclaim inactive pages
# or fall back to another domain. Leave the free page target for the host.
numa_domains()
{
	local count dom mask available
	count=$(sysctl -n vm.ndomains 2>/dev/null) || return 1
	case "$count" in ''|*[!0-9]*) return 1 ;; esac
	[ "$count" -gt 1 ] && [ "$count" -le 256 ] || return 1
	dom=0
	while [ "$dom" -lt "$count" ]; do
		mask=$(cpuset -g -d "$dom" 2>/dev/null | awk '/ mask: / {
		    sub(/^.* mask: /, ""); gsub(/[[:space:]]/, ""); print; exit }')
		[ -n "$mask" ] || return 1
		available=$(sysctl -n "vm.domain.$dom.stats.free_count" \
		    "vm.domain.$dom.stats.inactive" "vm.domain.$dom.stats.free_target" \
		    2>/dev/null | awk '
		    !/^[0-9]+$/ { bad = 1 }
		    { pages += (NR == 3 ? -$1 : $1) }
		    END {
		        if (bad || NR != 3) exit 1;
		        printf "%.0f", (pages > 0 ? pages : 0);
		    }') || return 1
		printf 'domain %s %s %s\n' "$dom" "$mask" "$available"
		dom=$((dom + 1))
	done
}

# Use the kernel's scheduling topology to keep SMT siblings together.
# Refuse incomplete or inconsistent topology information and manual pins.
plan_cpus()
{
	local guest topology allowed physical logical pins pinned journal domains
	[ -n "$host_cores" ] || return 0
	guest=$(printf '%s\n' "$config_dump" | awk -F= '
	    /^vcpu\.[0-9]+\.cpuset=/ { manual = 1 }
	    /^(cpus|sockets|cores|threads)=/ { cfg[$1] = $2 }
	    END {
	        for (key in cfg)
	            if (cfg[key] !~ /^[1-9][0-9]*$/ || cfg[key] > 65535) exit 1;
	        cores = cfg["cores"] ? cfg["cores"] : 1;
	        threads = cfg["threads"] ? cfg["threads"] : 1;
	        sockets = cfg["sockets"] ? cfg["sockets"] : (cfg["cpus"] ? cfg["cpus"] : 1);
	        cpus = cores * sockets * threads;
	        if (manual || cpus > 65535 || (cfg["cpus"] && cfg["cpus"] != cpus)) exit 1;
	        print cpus, threads;
	    }') || die "host_cores requires a valid topology with no manual vCPU pins"
	set -- $guest
	topology=$(sysctl -n kern.sched.topology_spec) || die "cannot read CPU topology"
	physical=$(sysctl -n kern.smp.cores) || die "cannot read physical core count"
	logical=$(sysctl -n kern.smp.cpus) || die "cannot read logical CPU count"
	allowed=$(cpuset -g -p $$ | awk '/ mask: / {
	    sub(/^.* mask: /, ""); gsub(/[[:space:]]/, ""); print; exit }')
	set +f
	pinned=$(for journal in "$shared_active" "$runtime"/guests/*/active; do
		[ -r "$journal/config" ] || continue
		awk -F= '/^vcpu\.[0-9]+\.cpuset=[0-9]+$/ { print $2 }' "$journal/config"
	done
	for journal in /var/run/vm-bhyve/affinity/*; do
		[ -f "$journal" ] || continue
		sed -n 's/^cpus=//p' "$journal" | tr ',' '\n'
	done)
	pinned=$(printf '%s\n' "$pinned" | awk '
	    NF { if ($0 !~ /^[0-9]+$/) exit 1; print }
	') || die "invalid vm-bhyve CPU reservation"
	pinned=$(printf '%s\n' "$pinned" | sort -nu | paste -sd, -)
	set -f
	domains=
	if ! printf '%s\n' "$config_dump" | grep -Eiq '^(domains\.|memory\.numa_local=(false|no|off|0)$)' &&
	    bhyve -o help 2>/dev/null | grep -Fxq memory.numa_local; then
		domains=$(numa_domains) || domains=
	fi
	pins=$(printf '%s\n' "$domains" "$topology" | awk -v allowed="$allowed" \
	    -v physical="$physical" -v logical="$logical" -v reserve="$host_cores" \
	    -v cpus="$1" -v threads="$2" -v pinned="$pinned" '
	    function addcore(list,    n, i, ids, complete) {
	        n = split(list, ids, ","); complete = 1;
	        for (i = 1; i <= n; i++) {
	            if (ids[i] !~ /^(0|[1-9][0-9]*)$/ || seen[ids[i]]++) bad = 1;
	            if (!(ids[i] in allowed_cpu) || (ids[i] in pinned_cpu)) complete = 0;
	            if (!(ids[i] in node) || node[ids[i]] != node[ids[1]]) invalid_nodes = 1;
	            found_cpus++;
	        }
	        found_cores++;
	        if (complete) {
	            groups[++eligible] = list; widths[eligible] = n;
	            locality[eligible] = node[ids[1]];
	        }
	    }
	    BEGIN {
	        n = split(allowed, ids, ",");
	        for (i = 1; i <= n; i++) allowed_cpu[ids[i]] = 1;
	        n = split(pinned, ids, ",");
	        for (i = 1; i <= n; i++) pinned_cpu[ids[i]] = 1;
	    }
	    /^domain / {
	        if (NF != 4 || $2 != nd + 0) invalid_nodes = 1;
	        available[nd++] = $4 + 0;
	        n = split($3, ids, ",");
	        for (i = 1; i <= n; i++) {
	            if (ids[i] !~ /^[0-9]+$/ || ids[i] in node) invalid_nodes = 1;
	            node[ids[i]] = $2;
	        }
	        next;
	    }
	    /<group[[:space:]]/ {
	        if (depth) children[depth] = 1;
	        depth++; children[depth] = smt[depth] = 0; masks[depth] = "";
	    }
	    /<cpu count=/ {
	        line = $0; sub(/^.*<cpu[^>]*>/, "", line);
	        sub(/<\/cpu>.*/, "", line); gsub(/[[:space:]]/, "", line);
	        masks[depth] = line;
	    }
	    /<flag name="(HTT|SMT|THREAD)"/ { smt[depth] = 1 }
	    /<\/group>/ {
	        if (!children[depth]) {
	            if (smt[depth]) addcore(masks[depth]);
	            else {
	                n = split(masks[depth], ids, ",");
	                for (i = 1; i <= n; i++) addcore(ids[i]);
	            }
	        }
	        depth--;
	    }
	    END {
	        if (bad || depth != 0 || found_cores != physical || found_cpus != logical ||
	            eligible < reserve + cpus / threads) exit 1;
	        printf "io.cpuset=";
	        for (g = 1; g <= reserve; g++)
	            printf "%s%s", (g == 1 ? "" : ","), groups[g];
	        printf "\n";
	        selected = -1;
	        if (!invalid_nodes && nd > 1) {
	            for (g = reserve + 1; g <= eligible; g++)
	                if (widths[g] >= threads) capacity[locality[g]] += threads;
	            for (d = 0; d < nd; d++)
	                if (capacity[d] >= cpus &&
	                    (selected < 0 || available[d] > available[selected])) selected = d;
	            if (selected >= 0) print "memory.numa_local=true";
	        }
	        vcpu = 0;
	        for (g = reserve + 1; g <= eligible && vcpu < cpus; g++) {
	            if (selected >= 0 && locality[g] != selected) continue;
	            if (widths[g] < threads) continue;
	            split(groups[g], ids, ",");
	            for (i = 1; i <= threads; i++) print "vcpu." vcpu++ ".cpuset=" ids[i];
	        }
	        if (vcpu != cpus) exit 1;
	    }') || die "cannot reserve $host_cores host cores and map $1 vCPUs; use manual pins"
	# A manually configured I/O affinity takes precedence over the default.
	if printf '%s\n' "$config_dump" | grep -q '^io\.cpuset='; then
		pins=$(printf '%s\n' "$pins" | sed '/^io\.cpuset=/d')
	fi
	if printf '%s\n' "$config_dump" | grep -q '^memory\.numa_local='; then
		pins=$(printf '%s\n' "$pins" | sed '/^memory\.numa_local=/d')
	fi
	config_dump="$config_dump
$pins"
	say "CPU placement (leaving $host_cores physical cores for host work):"
	say "$pins"
}

# Managed view sockets are in a group-readable, administrator-owned directory.
# Keep the expanded private bhyve configuration in the recovery journal.
configure_view()
{
	view_dir="$view_root/$vm_name"
	view_enabled=
	shared_size=0
	shared_device=ivshmem
	if [ "$console" = off ] && [ "$agent" = off ] &&
	    [ "$shared_view" = off ] && [ -z "$stream_host" ]; then
		return 0
	fi
	view_enabled=1
	[ "${#view_dir}" -le 89 ] || die "VM name is too long for managed sockets"
	[ ! -e "$view_dir" ] && [ ! -L "$view_dir" ] ||
	    die "managed view directory already exists: $view_dir"

	config_dump=$(printf '%s\n' "$config_dump" | awk -F= \
	    -v dir="$view_dir" -v console="$console" -v agent="$agent" \
	    -v shared="$shared_view" -v source="$shared_source" '
		function setting(k) { return k in cfg ? cfg[k] : ""; }
		index($0, "=") > 0 && $0 !~ /^#/ {
		    key = $1; value = substr($0, index($0,"=")+1);
		    if (!(key in cfg)) keys[++n] = key;
		    cfg[key] = value;
		    if (key ~ /^pci\.[0-9]+\.[0-9]+\.[0-9]+\./) {
		        split(key, a, ".");
		        prefix = a[1] "." a[2] "." a[3] "." a[4];
		        slots[prefix] = 1;
		        if (a[2] == 0) occupied[a[3]] = 1;
		    }
		}
		END {
		    for (key in slots) {
		        if (setting(key ".device") == "fbuf") {
		            fb = key; frames++;
		        }
		        if (setting(key ".device") == "ivshmem") {
		            ivshmem = key; regions++;
		        }
		        if (setting(key ".device") == "virtio-gpu") {
		            gpu = key; gpus++;
		        }
		        if (setting(key ".device") == "virtio-console")
		            for (i = 0; i < 16; i++)
		                if (setting(key ".port." i ".name") == "org.qemu.guest_agent.0") {
		                    qga = key ".port." i; agents++;
		                }
		    }
		    if (shared == "managed") {
		        if (source == "gpu" || (source == "auto" && gpus > 0)) {
		            if (gpus != 1) exit 1;
		            region = gpu;
		        } else {
		            if (regions != 1) exit 1;
		            region = ivshmem;
		        }
		        size = toupper(setting(region ".size"));
		        if (size == "") size = "64M";
		        sub(/B$/, "", size);
		        if (size ~ /^[0-9]+M$/)
		            size = substr(size, 1, length(size)-1) * 1048576;
		        else if (size ~ /^[0-9]+K$/)
		            size = substr(size, 1, length(size)-1) * 1024;
		        else if (size !~ /^[0-9]+$/) exit 1;
		        for (nbytes = 1048576; nbytes < size && nbytes < 536870912; nbytes *= 2) {}
		        if (nbytes != size) exit 1;
		        cfg[region ".size"] = sprintf("%.0f", nbytes);
		        cfg[region ".viewer"] = "true";
		    }
		    if (console == "managed") {
		        if (frames != 1 || ((fb ".password") in cfg)) exit 1;
		        cfg[fb ".rfb"] = "unix:" dir "/console.sock";
		        cfg[fb ".rfb_mode"] = "0660";
		        delete cfg[fb ".tcp"];
		        if (!((fb ".fps") in cfg)) cfg[fb ".fps"] = "60";
		        if (cfg[fb ".fps"] !~ /^[0-9]+$/ ||
		            cfg[fb ".fps"] + 0 < 10 || cfg[fb ".fps"] + 0 > 120) exit 1;
		    }
		    if (agent == "managed") {
		        if (agents > 1) exit 1;
		        if (agents == 0) {
		            for (i = 8; i <= 28 && (i in occupied); i++) {}
		            if (i > 28) exit 1;
		            dev = "pci.0." i ".0";
		            cfg[dev ".device"] = "virtio-console";
		            cfg[dev ".modern"] = "true";
		            qga = dev ".port.1";
		            cfg[qga ".name"] = "org.qemu.guest_agent.0";
		        }
		        cfg[qga ".path"] = dir "/agent.sock";
		        cfg[qga ".mode"] = "0600";
		    }
		    # Preserve the ordering of existing settings, then append new keys.
		    for (i = 1; i <= n; i++) {
		        key = keys[i];
		        if (key in cfg) { print key "=" cfg[key]; delete cfg[key]; }
		    }
		    for (key in cfg) print key "=" cfg[key];
		}') || die "invalid managed display or agent configuration (check fbuf, virtio-gpu, ivshmem and virtio-console settings)"
	if [ "$shared_view" = managed ]; then
		if [ "$shared_source" = gpu ] || { [ "$shared_source" = auto ] &&
		    printf '%s\n' "$config_dump" | awk -F= '
		        $1 ~ /\.device$/ && $2 == "virtio-gpu" { found = 1 }
		        END { exit !found }'; }; then
			shared_device=gpu
		fi
		shared_size=$(printf '%s\n' "$config_dump" | awk -F= -v source="$shared_device" '
		    $1 ~ /\.device$/ && $2 == (source == "gpu" ? "virtio-gpu" : "ivshmem") {
		        region = $1; sub(/\.device$/, "", region);
		    }
		    { cfg[$1] = $2 }
		    END { print cfg[region ".size"] }')
	fi
}

publish_view()
{
	local phase="$1" temp dir
	[ -f "$active/view" ] || return 0
	dir="$view_root/$vm_name"
	[ -d "$dir" ] && [ ! -L "$dir" ] || return 1
	temp=$(mktemp "$dir/state.XXXXXX") || return 1
	if ! { cat "$active/view" && printf 'phase=%s\n' "$phase"; } > "$temp" ||
	    ! chgrp wheel "$temp" || ! chmod 0640 "$temp" ||
	    ! mv -f "$temp" "$dir/state"; then
		rm -f "$temp"
		return 1
	fi
}

create_view()
{
	[ -n "$view_enabled" ] || return 0
	[ ! -L "$view_root" ] || die "invalid managed view root"
	install -d -o root -g wheel -m 0750 "$view_root" ||
	    die "cannot create managed view root"
	mkdir -m 0750 "$view_dir" || die "cannot create managed view directory"
	chgrp wheel "$view_dir" && chmod 2750 "$view_dir" ||
	    die "cannot set managed view permissions"
	publish_view starting || die "cannot publish managed view state"
}

remove_view()
{
	local dir="$view_root/$vm_name" endpoint
	[ -f "$active/view" ] && [ -e "$dir" ] || return 0
	[ -d "$dir" ] && [ ! -L "$dir" ] || return 1
	for endpoint in "$dir/console.sock" "$dir/agent.sock"; do
		[ -e "$endpoint" ] || [ -L "$endpoint" ] || continue
		[ -S "$endpoint" ] && [ ! -L "$endpoint" ] || return 1
		rm -f "$endpoint" || return 1
	done
	rm -f "$dir/state" "$dir/agent.lock" || return 1
	find "$dir" -maxdepth 1 -type f -name 'state.*' -delete || return 1
	rmdir "$dir"
}

# Protect profile-managed storage and endpoints in addition to PCI functions.
# A shared read-only disk may be used by multiple profiles. Record both the
# canonical pathname and inode so symlinks and hard links cannot evade this.
profile_resources()
(
	local dump="$1" entries line kind access path canonical parent identity tab
	tab=$(printf '\t')
	entries=$(printf '%s\n' "$dump" | awk -F= '
	    function add(kind, mode, value) {
	        if (value == "") return;
	        if (value ~ /[[:cntrl:]]/) exit 1;
	        printf "%s\t%s\t%s\n", kind, mode, value;
	    }
	    {
	        key = $1; cfg[key] = substr($0, index($0,"=")+1);
	        if (key ~ /^pci\.[0-9]+\.[0-9]+\.[0-9]+\.device$/) {
	            sub(/\.device$/, "", key); devices[key] = 1;
	        }
	        if (key ~ /^pci\.[0-9]+\.[0-9]+\.[0-9]+\.slot\.[0-9]+\.device$/ &&
	            cfg[key] == "hostusb") {
	            sub(/\.device$/, "", key); usb[key] = 1;
	        }
	    }
	    END {
	        add("file", "w", cfg["bootvars"]);
	        for (dev in usb) {
	            bus = cfg[dev ".bus"]; addr = cfg[dev ".address"];
	            if (bus !~ /^(0|[1-9][0-9]*)$/ || bus+0 > 255 ||
	                addr !~ /^[1-9][0-9]*$/ || addr+0 > 127) exit 1;
	            add("usb", "w", (bus+0) "." (addr+0));
	        }
	        for (dev in devices) {
	            type = cfg[dev ".device"];
	            if (type == "virtio-blk" || type == "nvme") {
	                add("file", tolower(cfg[dev ".ro"]) ~ /^(true|yes|on|1)$/ ? "r" : "w", cfg[dev ".path"]);
	                add("new", "w", cfg[dev ".cache_profile"]);
	            } else if (type == "ahci" || type == "ahci-hd" || type == "ahci-cd") {
	                for (i = 0; i < 32; i++) {
	                    port = dev ".port." i;
	                    readonly = cfg[port ".type"] == "cd" || type == "ahci-cd" ||
	                        tolower(cfg[port ".ro"]) ~ /^(true|yes|on|1)$/;
	                    add("file", readonly ? "r" : "w", cfg[port ".path"]);
	                    add("new", "w", cfg[port ".cache_profile"]);
	                }
	            } else if (type == "virtio-input") {
	                add("file", "w", cfg[dev ".path"]);
	            } else if (type == "virtio-net" || type == "e1000") {
	                backend = cfg[dev ".backend"];
	                kind = cfg[dev ".type"];
	                # Slirp has its own stack and netgraph uses named hooks.
	                if (kind ~ /^netgraph/ || backend ~ /^netgraph/) {
	                    if (cfg[dev ".path"] != "" && cfg[dev ".peerhook"] != "")
	                        add("net", "w", cfg[dev ".path"] ":" cfg[dev ".peerhook"]);
	                    add("netgraph-socket", "w", cfg[dev ".socket"]);
	                } else if (kind !~ /^slirp/ && backend !~ /^slirp/)
	                    add("net", "w", backend);
	            } else if (type == "virtio-console") {
	                for (i = 0; i < 16; i++)
	                    add("new", "w", cfg[dev ".port." i ".path"]);
	            } else if (type == "fbuf") {
	                rfb = cfg[dev ".rfb"];
	                if (rfb == "") rfb = cfg[dev ".tcp"];
	                if (rfb ~ /^unix:/) add("new", "w", substr(rfb,6));
	                else add("rfb", "w", rfb == "" ? "127.0.0.1:5900" : rfb);
	            }
	        }
	    }') || exit 1
	while IFS= read -r line; do
		[ -n "$line" ] || continue
		kind=${line%%"$tab"*}
		line=${line#*"$tab"}
		access=${line%%"$tab"*}
		path=${line#*"$tab"}
		case "$kind" in
		net|rfb|netgraph-socket|usb)
			printf '%s\t%s:%s\n' "$access" "$kind" "$path"
			continue
			;;
		esac
		# Managed endpoints are already exclusive by VM name.
		if [ "$kind" = new ]; then
			case "$path" in
			"$view_root"/*/console.sock|"$view_root"/*/agent.sock) continue ;;
			esac
		fi
		if [ -e "$path" ]; then
			canonical=$(realpath "$path") || exit 1
			identity=$(stat -L -f '%d:%i' "$canonical") || exit 1
			printf '%s\tinode:%s\n' "$access" "$identity"
		else
			parent=$(realpath "$(dirname -- "$path")") || exit 1
			canonical="$parent/$(basename -- "$path")"
		fi
		printf '%s\tpath:%s\n' "$access" "$canonical"
	done <<EOF
$entries
EOF
)

# vmusb checks the physical plug generation in the same open handle used
# to detach or reattach host drivers. Record intent before either operation.
prepare_usb()
{
	local existing="${1:-}" slots slot entry bus address vendor product serial record key generation
	usb_records= usb_identity= usb_overrides=
	slots=$(printf '%s\n' "$config_dump" | awk -F= '
	    /^pci\.[0-9]+\.[0-9]+\.[0-9]+\.slot\.[0-9]+\.device=hostusb$/ {
	        sub(/\.device$/, "", $1); print $1
	    }')
	[ -n "$slots" ] || return 0
	command -v vmusb >/dev/null 2>&1 || die "hostusb requires vmusb"
	for slot in $slots; do
		entry=$(printf '%s\n' "$config_dump" | awk -F= -v slot="$slot" '
		    index($1, slot ".") == 1 {
		        cfg[substr($1, length(slot)+2)] = substr($0, index($0,"=")+1)
		    }
		    END {
		        if (cfg["bus"] == "" || cfg["address"] == "" ||
		            cfg["vendor"] == "" || cfg["product"] == "") exit 1;
		        print cfg["bus"], cfg["address"], cfg["vendor"], cfg["product"];
		    }') || die "hostusb requires bus, address, vendor and product"
		set -- $entry
		[ "$#" -eq 4 ] || die "invalid hostusb selector"
		bus=$1 address=$2 vendor=$3 product=$4
		serial=$(printf '%s\n' "$config_dump" |
		    awk -F= -v key="$slot.serial" '$1 == key { print substr($0,index($0,"=")+1) }')
		if [ "$address" = auto ]; then
			[ -n "$serial" ] || die "automatic USB addressing needs a serial for $slot"
			address=$(vmusb resolve "$bus" "$vendor" "$product" "$serial") ||
			    die "cannot uniquely identify USB device for $slot"
			say "$slot.address=$address"
		fi
		if [ -n "$existing" ]; then
			generation=$(awk -v slot="$slot" -v bus="$bus" -v addr="$address" '
			    $1==slot && $2==bus && $3==addr {print $6; found++}
			    END {if (found!=1) exit 1}' "$existing/identity") ||
			    die "USB assignment changed for $slot"
			vmusb verify "$bus" "$address" "$vendor" "$product" "$generation" "$serial" ||
			    die "USB claim is no longer valid for $slot"
			record=$(awk -v bus="$bus" -v addr="$address" '$1==bus && $2==addr {print; found++}
			    END {if (found!=1) exit 1}' "$existing/usb") ||
			    die "USB recovery record missing for $slot"
		else
			record=$(vmusb plan "$bus" "$address" "$vendor" "$product" "$serial") ||
			    die "cannot plan hostusb ownership for $slot"
		fi
		set -- $record
		[ "$#" -eq 7 ] || [ "$#" -eq 8 ] || die "invalid vmusb ownership record"
		for key in "$1" "$2" "$3" "$4" "$5" "$6" "$7"; do
			case "$key" in ''|*[!0-9]*) die "invalid vmusb identity" ;; esac
		done
		if [ "$#" -eq 8 ]; then
			case "$8" in ''|*[!0-9a-fA-F]*) die "invalid USB alternate settings" ;; esac
			[ "${#8}" -le 64 ] && [ "$(( ${#8} % 2 ))" -eq 0 ] ||
			    die "invalid USB alternate settings"
		fi
		# Normalize selectors for cross-profile conflicts and give bhyve
		# the exact generation verified before detaching any driver.
		config_dump=$(printf '%s\n' "$config_dump" | awk -F= -v slot="$slot" \
		    -v bus="$1" -v addr="$2" -v plugtime="$5" '
		    $1 == slot ".bus" { print $1 "=" bus; next }
		    $1 == slot ".address" { print $1 "=" addr; next }
		    $1 == slot ".plugtime" { next }
		    { print }
		    END { print slot ".plugtime=" plugtime }')
		usb_records="${usb_records}${record}
"
		usb_identity="${usb_identity}${slot} $1 $2 $3 $4 $5
"
		usb_overrides="${usb_overrides}${slot}.plugtime=$5
"
	done
}

claim_usb()
{
	local record
	while IFS= read -r record; do
		[ -n "$record" ] || continue
		set -- $record
		touch "$active/usb-$1.$2" || die "cannot record USB ownership"
		vmusb detach "$@" || die "cannot detach host USB drivers on ugen$1.$2"
	done < "$active/usb"
}

return_usb()
{
	local record status failed=0
	[ -f "$active/usb" ] || return 0
	while IFS= read -r record; do
		[ -n "$record" ] || continue
		set -- $record
		[ -f "$active/usb-$1.$2" ] || continue
		status=0
		vmusb restore "$@" || status=$?
		case "$status" in
		0|69)	# Success or the original plug generation no longer exists.
			rm -f "$active/usb-$1.$2" || failed=1 ;;
		*) say "Cannot restore USB drivers on ugen$1.$2"; failed=1 ;;
		esac
	done < "$active/usb"
	return "$failed"
}

# The companion manager holds the common host registry lock while preparing
# and returning USB assignments. Preserve the original configuration across
# guest reboots, and verify that the same physical plug generation is present.
manager_usb_journal()
{
	local guest="$1"
	valid_name "$guest" || return 1
	[ -f "$runtime/vm-bhyve/$guest" ] &&
	    grep -Fxq "manager=vm-bhyve" "$runtime/vm-bhyve/$guest" &&
	    grep -Fxq "vm=$guest" "$runtime/vm-bhyve/$guest" || return 1
	active="$runtime/vm-bhyve-usb/$guest"
	[ ! -L "$active" ] && [ ! -L "${active%/*}" ]
}

manager_usb_claim()
{
	local guest="$1" expanded="$2" staging previous
	manager_usb_journal "$guest" || return 1
	config_dump=$(cat -- "$expanded") || return 1
	printf '%s\n' "$config_dump" | grep -Fxq "name=$guest" || return 1
	if [ -d "$active" ]; then
		[ -f "$active/ready" ] && [ "$(cat "$active/vm")" = "$guest" ] || return 1
		prepare_usb "$active"
		previous=$(cat "$active/identity") || return 1
		[ "$previous" = "$(printf '%s' "$usb_identity")" ] ||
		    die "USB assignment changed while $guest still owns the devices"
		return 0
	fi
	prepare_usb
	[ -n "$usb_records" ] || return 0
	[ ! -e "$vmmdev/$guest" ] || return 1
	mkdir -p "${active%/*}" || return 1
	staging=$(mktemp -d "${active%/*}/.usb.XXXXXX") || return 1
	if ! printf '%s\n' "$guest" > "$staging/vm" ||
	    ! printf '%s' "$usb_records" > "$staging/usb" ||
	    ! printf '%s' "$usb_identity" > "$staging/identity" ||
	    ! printf '%s' "$usb_overrides" > "$staging/overrides" ||
	    ! mv "$staging" "$active"; then
		rm -f "$staging/vm" "$staging/usb" "$staging/identity" "$staging/overrides"
		rmdir "$staging"
		return 1
	fi
	claim_usb
	touch "$active/ready"
}

manager_usb_release()
{
	local guest="$1" completed
	manager_usb_journal "$guest" || return 1
	[ -d "$active" ] || return 0
	[ ! -e "$vmmdev/$guest" ] || return 1
	[ "$(cat "$active/vm")" = "$guest" ] || return 1
	return_usb || return 1
	completed=$(mktemp -d "${active%/*}/.completed.XXXXXX") || return 1
	mv "$active" "$completed/active" || { rmdir "$completed"; return 1; }
	rm -f "$completed/active/vm" "$completed/active/usb" \
	    "$completed/active/identity" "$completed/active/overrides" "$completed/active/ready"
	rmdir "$completed/active" "$completed"
}

prepare_resources()
{
	resources=$(profile_resources "$config_dump") ||
	    die "cannot identify configured VM storage or endpoints"
	duplicate=$(printf '%s\n' "$resources" | awk -F '\t' '
	    NF == 2 {
	        if ($2 in seen && ($1 == "w" || seen[$2] == "w")) {
	            print $2; exit
	        }
	        seen[$2] = $1;
	    }')
	[ -z "$duplicate" ] || die "profile repeats exclusive resource $duplicate"
}

preflight()
{
	local entry device driver id selected expected firmware prefix
	[ ! -e "$vmmdev/$vm_name" ] || die "VM $vm_name already exists"
	# Use the same expanded config for validation and every guest boot.
	config_dump=$(bhyve -k "$config" -M $wire -o monitor.no_reboot=true \
	    -o config.dump=true -o config.validate=true "$vm_name" 7>&-)
	[ "$?" -eq 1 ] && [ -n "$config_dump" ] ||
	    die "could not dump bhyve configuration"
	printf '%s\n' "$config_dump" | grep -Fxq "name=$vm_name" ||
	    die "bhyve configuration has no matching VM name"
	firmware=$(printf '%s\n' "$config_dump" | sed -n 's/^bootrom=//p')
	[ -n "$firmware" ] && [ -r "$firmware" ] ||
	    die "a readable UEFI boot ROM is required for monitor mode"
	configure_view
	plan_cpus
	prepare_usb
	prepare_resources
	selected=$(printf '%s\n' "$config_dump" | awk -F= '
	    $1 ~ /^pci\.[0-9]+\.[0-9]+\.[0-9]+\.(device|bus|slot|func|pptdev)$/ {
	        split($1, a, "."); key = a[2] "." a[3] "." a[4];
	        setting[key, a[5]] = $2; slots[key] = 1
	    }
	    END {
	        for (key in slots) {
	            if (setting[key, "device"] != "passthru") continue
	            b = setting[key, "bus"]; s = setting[key, "slot"];
	            f = setting[key, "func"];
	            if (setting[key, "pptdev"] != "" ||
	                b !~ /^(0|[1-9][0-9]*)$/ || b > 255 ||
	                s !~ /^(0|[1-9][0-9]*)$/ || s > 31 || f !~ /^[0-7]$/)
	                exit 1
	            printf "pci0:%d:%d:%d\n", b, s, f
	        }
	    }') || die "passthrough requires explicit bus, slot and func settings"
	selected=$(printf '%s\n' "$selected" | sort)
	expected=$(for entry in $devices; do
		printf '%s\n' "${entry%=*}"
	done | sort)
	[ "$selected" = "$expected" ] ||
	    die "profile devices differ from the bhyve passthrough configuration"

	records=
	for entry in $devices; do
		device=${entry%=*}
		driver=${entry#*=}
		is_endpoint "$device" || die "$device is not a PCI endpoint"
		driver_is "$device" "$driver" ||
		    die "$device is not attached to the expected driver $driver"
		if [ "$driver" = ppt ]; then
			ppt_idle "$device" || die "$device is not available"
		fi
		id=$(device_id "$device") || die "cannot read $device"
		case "$id" in
		ffffffff|00000000|ffff0001|''|*[!0-9a-fA-F]*) die "unavailable device $device" ;;
		esac
		records="${records}${device} ${driver} ${id}
"
	done
	auto_nvidia_links || die "cannot inspect NVIDIA PCIe reset topology"
	reset_links check || die "PCIe reset preflight failed"
	# An idle PPT function can still be awaiting recovery. Fail before
	# running hooks or detaching other devices unless this bus is reset.
	for entry in $devices; do
		[ "${entry#*=}" = ppt ] || continue
		device=${entry%=*}
		prefix=${device%:*}
		case " $resets" in
		*" ${prefix%:*}:"*) continue ;;
		esac
		ppt_available "$device" || die "$device is not ready for passthrough"
	done
	for dataset in $snapshots; do
		zfs list -H -o name "$dataset" >/dev/null ||
		    die "snapshot dataset $dataset does not exist"
	done
}

take_snapshots()
{
	local dataset tag
	set --
	tag=profile-$(date -u +%Y%m%dT%H%M%SZ)-$$
	for dataset in $snapshots; do
		set -- "$@" "$dataset@$tag"
	done
	if [ "$#" -ne 0 ]; then
		zfs snapshot "$@" || die "snapshot failed"
		say "Created ZFS snapshots $*"
	fi
}

claim_devices()
{
	local device driver id
	while read -r device driver id; do
		[ -n "$device" ] || continue
		identity_matches "$device" "$id" check &&
		    driver_is "$device" "$driver" || die "$device changed during setup"
		if [ "$driver" = ppt ]; then
			ppt_idle "$device" || die "$device is no longer idle"
			continue
		fi
		# Record the intent before devctl, which can fail after detaching.
		touch "$active/claim-$device" ||
		    die "cannot record device ownership"
		devctl set driver -f "$device" ppt && driver_is "$device" ppt ||
		    die "cannot bind $device to ppt"
	done < "$active/devices"
}

verify_device_claims()
{
	local device driver id
	while read -r device driver id; do
		[ -n "$device" ] || continue
		identity_matches "$device" "$id" check && ppt_ready "$device" ||
		    die "$device changed or is not ready for passthrough"
	done < "$active/devices" || die "cannot read device claims"
}

configure_ppt_setting()
{
	local setting="$1" journal="$2" entries="$3" entry device value unit previous
	for entry in $entries; do
		device=${entry%=*}
		value=${entry#*=}
		driver_is "$device" ppt && ppt_idle "$device" ||
		    die "cannot configure $setting for busy or detached $device"
		unit=$(device_unit "$device")
		previous=$(sysctl -n "dev.ppt.${unit#ppt}.$setting") ||
		    die "cannot read $setting for $device"
		printf '%s\n' "$previous" > "$active/$journal-$device" ||
		    die "cannot record $setting for $device"
		sysctl "dev.ppt.${unit#ppt}.$setting=$value" ||
		    die "cannot configure $setting for $device"
	done
}

return_ppt_setting()
{
	local setting="$1" journal="$2" device driver id unit previous
	while read -r device driver id; do
		[ -f "$active/$journal-$device" ] || continue
		identity_matches "$device" "$id" check &&
		    driver_is "$device" ppt && ppt_idle "$device" || return 1
		unit=$(device_unit "$device")
		read -r previous < "$active/$journal-$device" || return 1
		sysctl "dev.ppt.${unit#ppt}.$setting=$previous" || return 1
		rm -f "$active/$journal-$device" || return 1
	done < "$active/devices"
}

return_devices()
{
	local device driver id reverse failed=0
	# Restore in reverse acquisition order.
	reverse=$(awk '{ line[NR] = $0 }
	    END { for (i = NR; i > 0; i--) print line[i] }' "$active/devices") ||
	    return 1
	while read -r device driver id; do
		[ -n "$device" ] || continue
		[ -f "$active/claim-$device" ] || continue
		if ! identity_matches "$device" "$id" check; then
			say "Device $device is unavailable or has changed"
			failed=1
			continue
		fi
		if driver_is "$device" "$driver"; then
			rm -f "$active/claim-$device" || failed=1
			continue
		fi
		if pciconf -a "$device" >/dev/null 2>&1 && ! ppt_ready "$device"; then
			say "Device $device is not ready to return to $driver"
			failed=1
			continue
		fi
		if ! devctl set driver -f "$device" "$driver" ||
		    ! driver_is "$device" "$driver"; then
			say "Cannot return $device to $driver"
			failed=1
		else
			rm -f "$active/claim-$device" || failed=1
		fi
	done <<EOF
$reverse
EOF
	return "$failed"
}

start_jails()
{
	local name
	for name in $jails; do
		jls -j "$name" jid >/dev/null 2>&1 && continue
		touch "$active/jail-$name" || die "cannot record jail"
		service jail onestart "$name" 8>&- 9>&- 7>&- ||
		    die "cannot start jail $name"
		jls -j "$name" jid >/dev/null 2>&1 || die "jail $name did not start"
		if [ -e /etc/bhyve/workloads.json ]; then
			/usr/local/libexec/freebsd-desktop/hostbroker.py bind \
			    "$name" 7>&- || die "cannot bind jail $name"
		fi
	done
}

stop_jails()
{
	local name reverse failed=0
	reverse=$(awk '{ line[NR] = $0 }
	    END { for (i = NR; i > 0; i--) print line[i] }' "$active/jails") ||
	    return 1
	for name in $reverse; do
		[ -f "$active/jail-$name" ] || continue
		if jls -j "$name" jid >/dev/null 2>&1; then
			if ! service jail onestop "$name" 8>&- 9>&- 7>&- ||
			    jls -j "$name" jid >/dev/null 2>&1; then
				failed=1
				continue
			fi
		fi
		rm -f "$active/jail-$name" || failed=1
	done
	return "$failed"
}

recover_session()
{
	local failed=0 hook completed
	[ -d "$active" ] || return 0
	read -r vm_name < "$active/vm" || return 1
	valid_name "$vm_name" || return 1
	if [ -e "$vmmdev/$vm_name" ]; then
		say "VM $vm_name is still present; shut it down before recovery"
		return 1
	fi
	publish_view recovering || :
	stop_jails || failed=1
	return_usb || failed=1
	if [ -f "$active/needs-reset" ]; then
		records=$(cat "$active/devices") || return 1
		resets=$(cat "$active/resets") || return 1
		reset_links reset || return 1
		rm -f "$active/needs-reset" || return 1
	fi
	return_ppt_setting wc_bars wc && return_ppt_setting irq_cpu irq &&
	    return_devices || return 1
	if [ -f "$active/needs-restore" ]; then
		IFS= read -r hook < "$active/restore" || return 1
		"$hook" 8>&- 9>&- 7>&- || return 1
		rm -f "$active/needs-restore" || return 1
	fi
	[ "$failed" -eq 0 ] || return 1
	remove_view || return 1
	# Retire the entire journal atomically after all recovery actions succeed.
	completed=$(mktemp -d "$runtime/completed.XXXXXX") || return 1
	mv "$active" "$completed/active" || return 1
	rm -f "$completed/active/vm" "$completed/active/config" \
	    "$completed/active/devices" "$completed/active/resets" \
	    "$completed/active/jails" "$completed/active/restore" \
	    "$completed/active/hooks" "$completed/active/view" \
	    "$completed/active/resources" "$completed/active/profile-path" \
	    "$completed/active/usb" "$completed/active/latency-sensitive"
	rmdir "$completed/active" "$completed"
}

on_exit()
{
	local status=$?

	trap - EXIT
	trap '' HUP INT TERM
	if [ "${journal_ready:-0}" -eq 1 ]; then
		if ! recover_session; then
			runner_cleanup
			cleanup_staging
			say "Recovery incomplete. Run vmprofile.sh recover $vm_name"
			exit 1
		fi
	fi
	runner_cleanup
	cleanup_staging
	exit "$status"
}

valid_runner_token()
{
	case "$1" in
	runner.id|'') return 1 ;;
	runner.*) ;;
	*) return 1 ;;
	esac
	case "${1#runner.}" in
	''|*[!a-zA-Z0-9_.-]*) return 1 ;;
	esac
	[ "${#1}" -gt 7 ] && [ "${#1}" -le 64 ]
}

lock_held()
{
	local file="$1"

	if [ ! -e "$file" ] && [ ! -L "$file" ]; then
		return 1
	fi
	[ -f "$file" ] && [ ! -L "$file" ] || return 2
	(
		exec 6>> "$file" || exit 2
		lockf -s -t 0 6 >/dev/null 2>&1
		exit $?
	) 2>/dev/null
	case $? in
	0) return 1 ;;
	75) return 0 ;;
	*) return 2 ;;
	esac
}

runner_current()
{
	local file="$guest_dir/runner.id" token=

	[ -f "$file" ] && [ ! -L "$file" ] || return 1
	IFS= read -r token < "$file" || [ -n "$token" ] || return 1
	valid_runner_token "$token" || return 1
	printf '%s\n' "$token"
}

runner_alive()
{
	local token="$1" file

	valid_runner_token "$token" || return 1
	file="$guest_dir/$token"
	[ -f "$file" ] && [ ! -L "$file" ] || return 1
	lock_held "$file" || return 1
}

cleanup_runner_files()
{
	local file

	set +f
	for file in "$guest_dir"/runner.* "$guest_dir"/pointer.* "$guest_dir"/stop.*; do
		[ -e "$file" ] || [ -L "$file" ] || continue
		[ -f "$file" ] && [ ! -L "$file" ] || continue
		rm -f "$file"
	done
	set -f
}

cleanup_staging()
{
	local dir="$staging" file

	[ -n "$dir" ] || return 0
	staging=
	case "${dir##*/}" in
	session.*) ;;
	*) return 0 ;;
	esac
	[ "${dir%/*}" = "$runtime" ] || return 0
	[ -d "$dir" ] && [ ! -L "$dir" ] || return 0
	set +f
	for file in "$dir"/* "$dir"/.[!.]* "$dir"/..?*; do
		[ -e "$file" ] || [ -L "$file" ] || continue
		[ -f "$file" ] && [ ! -L "$file" ] || continue
		rm -f "$file"
	done
	set -f
	rmdir "$dir" 2>/dev/null || :
}

runner_cleanup()
{
	if [ -n "${runner_token:-}" ]; then
		exec 7>&-
	fi
	runner_token=
	cleanup_runner_files
}

runner_reset()
{
	runner_token=
	cleanup_runner_files
}

runner_begin()
{
	local path pointer token

	runner_token=
	cleanup_runner_files
	path=$(mktemp "$guest_dir/runner.XXXXXX") ||
	    die "cannot create runner token"
	token=${path##*/}
	valid_runner_token "$token" ||
	    { rm -f "$path"; die "invalid runner token"; }
	runner_token=$token
	exec 7>> "$path" ||
	    { runner_token=; rm -f "$path"; die "cannot open runner token"; }
	if ! lockf -s -t 0 7 >/dev/null 2>&1; then
		exec 7>&-
		runner_token=
		rm -f "$path"
		die "VM profile $vm_name is already running"
	fi
	pointer=$(mktemp "$guest_dir/pointer.XXXXXX") || {
		runner_cleanup
		die "cannot create runner pointer"
	}
	if ! printf '%s\n' "$token" > "$pointer" ||
	    ! mv -f "$pointer" "$guest_dir/runner.id"; then
		rm -f "$pointer"
		runner_cleanup
		die "cannot publish runner pointer"
	fi
}

runner_stop_requested()
{
	local file="$guest_dir/stop.request" line=

	[ -n "${runner_token:-}" ] || return 1
	[ -f "$file" ] && [ ! -L "$file" ] || return 1
	IFS= read -r line < "$file" || [ -n "$line" ] || return 1
	[ "$line" = "id=$runner_token" ]
}

clear_stop_request()
{
	local token="$1" file="$guest_dir/stop.request" line=

	[ -n "$token" ] || return 1
	[ -f "$file" ] && [ ! -L "$file" ] || return 0
	IFS= read -r line < "$file" || [ -n "$line" ] || return 0
	[ "$line" = "id=$token" ] || return 0
	rm -f "$file"
}

write_stop_request()
{
	local token="$1" mode="$2" temp

	valid_runner_token "$token" || return 1
	case "$mode" in graceful|force) ;; *) return 1 ;; esac
	temp=$(mktemp "$guest_dir/stop.XXXXXX") || return 1
	if ! printf 'id=%s\nmode=%s\n' "$token" "$mode" > "$temp" ||
	    ! mv -f "$temp" "$guest_dir/stop.request"; then
		rm -f "$temp"
		return 1
	fi
}

stop_if_requested()
{
	runner_stop_requested || return 0
	say "Stop requested for VM $vm_name"
	exit 0
}

vmm_pid()
{
	local name="$1" pid

	pid=$(bhyvectl --get-vm-pid --vm="$name" 2>/dev/null |
	    awk '$1 == "vm" && $2 == "pid:" { print $3; exit }') || return 1
	case "$pid" in
	''|*[!0-9]*) return 1 ;;
	esac
	[ "$pid" -gt 1 ] || return 1
	ps -ww -p "$pid" -o args= 2>/dev/null |
	    awk -v want="bhyve: $name" '
		$0 == want || index($0, want " ") == 1 { found = 1 }
		END { exit !found }' || return 1
	printf '%s\n' "$pid"
}

vm_has_journal()
{
	local name="$1" file

	if [ -d "$guest_dir/active" ] && [ ! -L "$guest_dir/active" ]; then
		return 0
	fi
	[ -d "$shared_active" ] && [ ! -L "$shared_active" ] || return 1
	file="$shared_active/vm"
	[ -f "$file" ] && [ ! -L "$file" ] || return 1
	[ "$(cat "$file" 2>/dev/null)" = "$name" ]
}

force_vmm_off()
{
	local name="$1" tries=50

	bhyvectl --force-poweroff --vm="$name" >/dev/null 2>&1 || :
	while [ -e "$vmmdev/$name" ] && [ "$tries" -gt 0 ]; do
		sleep 0.1
		tries=$((tries - 1))
	done
	if [ -e "$vmmdev/$name" ]; then
		bhyvectl --destroy --vm="$name" >/dev/null 2>&1 || :
		tries=50
		while [ -e "$vmmdev/$name" ] && [ "$tries" -gt 0 ]; do
			sleep 0.1
			tries=$((tries - 1))
		done
	fi
	[ ! -e "$vmmdev/$name" ]
}

stop_outcome()
{
	local token="$1" current tries=50 rc

	while [ "$tries" -gt 0 ]; do
		current=$(runner_current 2>/dev/null) || current=
		if [ -n "$current" ] && runner_alive "$current"; then
			if [ "$current" != "$token" ]; then
				[ -z "$token" ] ||
				    clear_stop_request "$token" >/dev/null 2>&1 || :
				say "VM $vm_name changed state; try again"
				return 1
			fi
		else
			if [ -e "$vmmdev/$vm_name" ]; then
				[ -z "$token" ] ||
				    clear_stop_request "$token" >/dev/null 2>&1 || :
				say "VM $vm_name is still present"
				return 1
			fi
			lock_held "$guest_dir/lock"
			rc=$?
			if [ "$rc" -eq 0 ]; then
				sleep 0.1
				tries=$((tries - 1))
				continue
			fi
			[ -z "$token" ] ||
			    clear_stop_request "$token" >/dev/null 2>&1 || :
			if [ "$rc" -eq 2 ]; then
				say "Cannot inspect VM $vm_name state; check the service manually"
				return 1
			fi
			if vm_has_journal "$vm_name"; then
				say "VM $vm_name stopped; recovery is required"
				return 1
			fi
			say "VM $vm_name stopped"
			return 0
		fi
		sleep 0.1
		tries=$((tries - 1))
	done
	[ -z "$token" ] ||
	    clear_stop_request "$token" >/dev/null 2>&1 || :
	current=$(runner_current 2>/dev/null) || current=
	if [ -n "$current" ] && runner_alive "$current" && [ "$current" = "$token" ]; then
		say "VM $vm_name is still stopping; try again"
	else
		say "VM $vm_name changed state; try again"
	fi
	return 1
}

stop_dead_runner()
{
	local token="$1" mode="$2" rc

	if [ -e "$vmmdev/$vm_name" ]; then
		stop_orphan_vmm "$vm_name" "$mode"
		rc=$?
		clear_stop_request "$token" >/dev/null 2>&1 || :
		return "$rc"
	fi
	stop_outcome "$token"
}

stop_orphan_vmm()
{
	local name="$1" mode="$2" pid

	if [ "$mode" = graceful ]; then
		pid=$(vmm_pid "$name") || {
			say "Cannot locate the running bhyve process for VM $name; use Force stop"
			return 1
		}
		if ! kill -TERM "$pid" 2>/dev/null; then
			if [ ! -e "$vmmdev/$name" ]; then
				if vm_has_journal "$name"; then
					say "VM $name stopped; recovery is required"
					return 1
				fi
				say "VM $name stopped"
				return 0
			fi
			say "Cannot signal bhyve process $pid for VM $name"
			return 1
		fi
		say "Shutdown requested for VM $name"
		return 0
	fi
	force_vmm_off "$name" || {
		say "VM $name did not stop"
		return 1
	}
	if vm_has_journal "$name"; then
		say "VM $name stopped; recovery is required"
		return 1
	fi
	say "VM $name stopped"
	return 0
}

stop_vm()
{
	local target="$1" mode="$2" token= current= tries rc accepted= pid=

	case "$mode" in
	graceful|force) ;;
	*) die "invalid stop mode: $mode" ;;
	esac
	if [ -f "$target" ] && [ -r "$target" ]; then
		vm_name=$(awk -F= '$1 == "vm" { value = $2 }
		    END { print value }' "$target") ||
		    die "cannot read profile $target"
		[ -n "$vm_name" ] || vm_name=$target
	else
		vm_name=$target
	fi
	valid_name "$vm_name" || die "invalid VM name"
	guest_dir="$runtime/guests/$vm_name"

	tries=50
	while [ "$tries" -gt 0 ]; do
		current=$(runner_current 2>/dev/null) || current=
		if [ -n "$current" ] && runner_alive "$current"; then
			token=$current
			break
		fi
		lock_held "$guest_dir/lock"
		rc=$?
		if [ "$rc" -eq 2 ]; then
			say "Cannot inspect VM $vm_name state; check the service manually"
			return 1
		fi
		if [ "$rc" -eq 1 ]; then
			if [ -e "$vmmdev/$vm_name" ]; then
				stop_orphan_vmm "$vm_name" "$mode"
				return $?
			fi
			if vm_has_journal "$vm_name"; then
				say "VM $vm_name requires recovery; run vmprofile.sh recover $vm_name"
				return 1
			fi
			say "VM $vm_name is not running"
			return 1
		fi
		if [ -e "$vmmdev/$vm_name" ]; then
			stop_orphan_vmm "$vm_name" "$mode"
			return $?
		fi
		sleep 0.1
		tries=$((tries - 1))
	done
	if [ -z "$token" ]; then
		say "VM $vm_name is busy; try again"
		return 1
	fi

	tries=10
	accepted=0
	while [ "$tries" -gt 0 ]; do
		if ! runner_alive "$token"; then
			stop_dead_runner "$token" "$mode"
			return $?
		fi
		current=$(runner_current 2>/dev/null) || current=
		if [ "$current" != "$token" ]; then
			say "VM $vm_name changed state; try again"
			return 1
		fi
		if write_stop_request "$token" "$mode"; then
			current=$(runner_current 2>/dev/null) || current=
			if [ "$current" = "$token" ] && runner_alive "$token"; then
				accepted=1
				break
			fi
			clear_stop_request "$token" >/dev/null 2>&1 || :
		fi
		sleep 0.05
		tries=$((tries - 1))
	done
	if [ "$accepted" -ne 1 ]; then
		if ! runner_alive "$token"; then
			stop_dead_runner "$token" "$mode"
			return $?
		fi
		say "Cannot request stop for VM $vm_name; try again"
		return 1
	fi

	if [ "$mode" = graceful ]; then
		tries=50
		while [ "$tries" -gt 0 ]; do
			if ! runner_alive "$token"; then
				stop_dead_runner "$token" "$mode"
				return $?
			fi
			if [ -e "$vmmdev/$vm_name" ]; then
				pid=$(vmm_pid "$vm_name") || pid=
				if [ -n "$pid" ]; then
					if kill -TERM "$pid" 2>/dev/null; then
						say "Shutdown requested for VM $vm_name"
						return 0
					fi
					if [ ! -e "$vmmdev/$vm_name" ]; then
						say "Stop requested for VM $vm_name"
						return 0
					fi
					clear_stop_request "$token" >/dev/null 2>&1 || :
					say "Cannot signal bhyve process $pid for VM $vm_name"
					return 1
				fi
			fi
			sleep 0.1
			tries=$((tries - 1))
		done
		if [ -e "$vmmdev/$vm_name" ]; then
			clear_stop_request "$token" >/dev/null 2>&1 || :
			say "Could not locate the running VM process for VM $vm_name; use Force stop"
			return 1
		fi
		if runner_alive "$token"; then
			say "Stop requested for VM $vm_name"
			return 0
		fi
		stop_outcome "$token"
		return $?
	fi

	tries=50
	while [ "$tries" -gt 0 ]; do
		if ! runner_alive "$token"; then
			stop_dead_runner "$token" force
			return $?
		fi
		if [ -e "$vmmdev/$vm_name" ]; then
			if force_vmm_off "$vm_name"; then
				break
			fi
			clear_stop_request "$token" >/dev/null 2>&1 || :
			say "VM $vm_name did not stop"
			return 1
		fi
		sleep 0.1
		tries=$((tries - 1))
	done
	if [ -e "$vmmdev/$vm_name" ]; then
		clear_stop_request "$token" >/dev/null 2>&1 || :
		say "VM $vm_name did not stop"
		return 1
	fi
	tries=50
	while [ "$tries" -gt 0 ] && runner_alive "$token"; do
		sleep 0.1
		tries=$((tries - 1))
	done
	if ! runner_alive "$token"; then
		if [ -e "$vmmdev/$vm_name" ]; then
			say "VM $vm_name did not stop"
			return 1
		fi
		stop_outcome "$token"
		return $?
	fi
	if [ -e "$vmmdev/$vm_name" ]; then
		say "VM $vm_name did not stop"
		return 1
	fi
	say "Stop requested for VM $vm_name; cleanup is still finishing"
	return 0
}

lock_shared()
{
	exec 9> "$runtime/lock"
	lockf -t 15 9 || die "profile registry is busy"
}

# The registry lock is held only to inspect and publish journals.  Journals
# retain ownership until recovery has finished, even after a process crash.
check_conflicts()
{
	local journal entry device name other other_resources conflict owner key
	[ ! -e "$runtime/vm-bhyve/$vm_name" ] ||
	    die "VM $vm_name is reserved by vm-bhyve"
	# vm-bhyve reserves resources while holding this same registry lock.
	for entry in $devices; do
		device=${entry%=*}
		key=$(printf '%s' "${device#pci0:}" | tr ':' '-')
		owner="/var/run/vm-bhyve/owners/$key"
		if [ -f "$owner" ] || [ -f "/var/run/vm-bhyve/handoff/$key" ]; then
			die "$device is reserved by vm-bhyve"
		fi
	done
	if [ -n "$resources" ]; then
		set +f
		for journal in "$runtime"/vm-bhyve-resources/*; do
			[ -f "$journal" ] || continue
			other_resources=$(cat "$journal") || die "cannot read vm-bhyve resource reservation"
			conflict=$(printf '%s\n---\n%s\n' "$resources" "$other_resources" |
			    awk -F '\t' '
			    $0 == "---" { second = 1; next }
			    NF != 2 { next }
			    !second { if (seen[$2] != "w") seen[$2] = $1; next }
			    $2 in seen && ($1 == "w" || seen[$2] == "w") {
			        print $2; exit
			    }')
			[ -z "$conflict" ] || die "$conflict is reserved by vm-bhyve guest ${journal##*/}"
		done
		set -f
	fi
	[ -n "$devices$resets$jails$prepare$restore$resources" ] || return 0
	set +f
	for journal in "$shared_active" "$runtime"/guests/*/active; do
		[ -d "$journal" ] || continue
		other=$(cat "$journal/vm") || die "unreadable VM ownership journal"
		if [ -n "$devices$resets$jails$prepare$restore" ] &&
		    { [ "$journal" = "$shared_active" ] ||
		      [ -f "$journal/hooks" ] ||
		      { [ -n "$prepare$restore" ] &&
		        { grep -q '[^[:space:]]' "$journal/devices" ||
		          grep -q '[^[:space:]]' "$journal/jails"; }; }; }; then
			die "profile $other owns shared host resources"
		fi
		if [ -n "$resources" ]; then
			if [ -r "$journal/resources" ]; then
				other_resources=$(cat "$journal/resources") ||
				    die "cannot read resources reserved by $other"
			elif [ -r "$journal/config" ]; then
				other_resources=$(profile_resources "$(cat "$journal/config")") ||
				    die "cannot identify resources reserved by $other"
			else
				other_resources=
			fi
			conflict=$(printf '%s\n---\n%s\n' "$resources" "$other_resources" |
			    awk -F '\t' '
			    $0 == "---" { second = 1; next }
			    NF != 2 { next }
			    !second { if (seen[$2] != "w") seen[$2] = $1; next }
			    $2 in seen && ($1 == "w" || seen[$2] == "w") {
			        print $2; exit
			    }')
			[ -z "$conflict" ] || die "$conflict is reserved by profile $other"
		fi
		for entry in $devices; do
			device=${entry%=*}
			if awk -v dev="$device" '$1 == dev { found=1 } END { exit !found }' \
			    "$journal/devices"; then
				die "$device is reserved by profile $other"
			fi
		done
		for name in $jails; do
			if grep -Fxq "$name" "$journal/jails"; then
				die "jail $name is reserved by profile $other"
			fi
		done
	done
	set -f
}

lock_vm()
{
	valid_name "$vm_name" || die "invalid VM name"
	guest_dir="$runtime/guests/$vm_name"
	mkdir -p "$guest_dir" || die "cannot create VM state directory"
	exec 8> "$guest_dir/lock"
	lockf -t 0 8 || die "VM profile $vm_name is already running"
}

shared_vm()
{
	cat "$shared_active/vm" 2>/dev/null
}

[ "$(id -u)" -eq 0 ] || die "run as root"
[ "$(uname -s)" = FreeBSD ] || die "run on FreeBSD"
# The resource parser is useful to other bhyve managers on every supported
# architecture and requires neither access to VMM nor a hardware claim.
if [ "${1:-}" = resources ]; then
	[ "$#" -eq 2 ] && [ -r "$2" ] || usage
	profile_resources "$(cat -- "$2")"
	exit $?
fi
case "${1:-}" in
usb-claim)
	[ "$#" -eq 3 ] && [ -r "$3" ] || usage
	manager_usb_claim "$2" "$3" || die "vm-bhyve USB claim incomplete"
	exit 0 ;;
usb-release)
	[ "$#" -eq 2 ] || usage
	manager_usb_release "$2" || die "vm-bhyve USB recovery incomplete"
	exit 0 ;;
esac
[ "$(uname -m)" = amd64 ] ||
    die "PCI passthrough profiles require an amd64 FreeBSD host"

if [ "${1:-}" = ppt-recover ]; then
	[ "$#" -eq 2 ] || usage
	recover_manager_ppt "$2" || die "vm-bhyve PPT link recovery incomplete"
	exit 0
fi

case "${1:-}" in
status)
	[ "$#" -eq 1 ] || usage
	found=
	# The per-VM directories contain administrator-validated names.
	set +f
	for journal in "$shared_active" "$runtime"/guests/*/active; do
		[ -f "$journal/vm" ] || continue
		read -r vm_name < "$journal/vm" || continue
		valid_name "$vm_name" || continue
		found=1
		if [ -e "$vmmdev/$vm_name" ]; then
			say "$vm_name: VM present"
		else
			say "$vm_name: setup or recovery pending"
		fi
	done
	[ -n "$found" ] || say "No active VM profile"
	exit 0
	;;
check|run) [ "$#" -eq 2 ] && [ -r "$2" ] || usage ;;
recover) [ "$#" -le 2 ] || usage ;;
stop) [ "$#" -ge 2 ] && [ "$#" -le 3 ] || usage ;;
*) usage ;;
esac

mkdir -p "$runtime" || die "cannot create $runtime"

if [ "$1" = stop ]; then
	stop_vm "$2" "${3:-graceful}"
	exit $?
fi

if [ "$1" = recover ]; then
	if [ "$#" -eq 1 ]; then
		lock_shared
		set +f
		vm_name=
		for journal in "$shared_active" "$runtime"/guests/*/active; do
			[ -f "$journal/vm" ] || continue
			[ -z "$vm_name" ] || die "specify the VM name to recover"
			vm_name=$(cat "$journal/vm") || die "cannot read VM recovery journal"
			active=$journal
		done
		set -f
		[ -n "$vm_name" ] || exit 0
		lock_vm
		runner_reset
		exec 9>&-
	else
		vm_name=$2
		lock_vm
		if [ "$vm_name" = "$(shared_vm)" ]; then
			lock_shared
		else
			active="$guest_dir/active"
		fi
		runner_reset
	fi
	recover_session || die "recovery incomplete"
	exit 0
fi
action=$1
case "$action" in
check|run) [ -c /dev/vmmctl ] || die "load the vmm kernel module first" ;;
esac
read_profile "$2"
profile_path=$(realpath "$2") || die "cannot resolve profile path"

lock_vm
lock_shared
if [ "$action" = run ] && [ -e "$runtime/sleep.guard" ]; then
	die "host sleep transaction is active; run desktopctl sleep-status"
fi
[ ! -d "$guest_dir/active" ] && [ "$vm_name" != "$(shared_vm)" ] ||
    die "previous VM profile requires recovery"
active="$guest_dir/active"
wire=
[ -z "$devices" ] || wire=-S
if [ "$action" = run ]; then
	trap on_exit EXIT
	trap 'exit 129' HUP
	trap 'exit 130' INT
	trap 'exit 143' TERM
	runner_begin
	stop_if_requested
fi
preflight
stop_if_requested
check_conflicts
stop_if_requested
if [ -e /etc/bhyve/workloads.json ]; then
	printf '%s\n' "$config_dump" |
	    /usr/local/libexec/freebsd-desktop/hostbroker.py guest \
	    "$vm_name" $jails 7>&- || die "workload admission failed"
fi
stop_if_requested
say "Profile $vm_name passed preflight"
[ "$action" = run ] || exit 0

# Publish complete recovery information before touching any host resource.
staging=$(mktemp -d "$runtime/session.XXXXXX") || die "cannot create session state"
printf '%s\n' "$vm_name" > "$staging/vm" &&
    printf '%s\n' "$config_dump" > "$staging/config" &&
    printf '%s' "$records" > "$staging/devices" &&
    printf '%s\n' "$resets" > "$staging/resets" &&
    printf '%s\n' $jails > "$staging/jails" &&
    printf '%s\n' "$restore" > "$staging/restore" &&
    printf '%s\n' "$profile_path" > "$staging/profile-path" &&
    printf '%s' "$usb_records" > "$staging/usb" &&
    printf '%s\n' "$resources" > "$staging/resources" ||
    die "cannot record session"
if [ -n "$prepare$restore" ]; then
	touch "$staging/hooks" || die "cannot record host hooks"
fi
if [ -n "$view_enabled" ]; then
	profile_name=${2##*/}
	profile_name=${profile_name%.profile}
	valid_name "$profile_name" || profile_name="$vm_name"
	printf 'vm=%s\nprofile=%s\nconsole=%s\nagent=%s\nshared_view=%s\nshared_size=%s\nshared_device=%s\nstream_host=%s\nstream_app=%s\n' \
	    "$vm_name" "$profile_name" "$console" "$agent" "$shared_view" "$shared_size" "$shared_device" "$stream_host" "$stream_app" \
	    > "$staging/view" || die "cannot record managed view settings"
fi
stop_if_requested
journal_ready=1
mv "$staging" "$active" || die "cannot publish session"
staging=
exec 9>&-
stop_if_requested

create_view
stop_if_requested
take_snapshots
stop_if_requested
if [ -n "$cache_warm" ]; then
	if command -v vmcache >/dev/null 2>&1; then
		vmcache warm "$active/config" --budget "$cache_warm" \
		    8>&- 9>&- 7>&- || say "VM cache warming unavailable"
	else
		say "Install vmcache.py to enable cache warming"
	fi
fi
stop_if_requested
if [ "$latency_sensitive" = yes ]; then
	touch "$active/latency-sensitive" || die "cannot mark latency-sensitive VM"
fi
if [ -n "$restore" ]; then
	touch "$active/needs-restore" || die "cannot record restore hook"
fi
stop_if_requested
[ -z "$prepare" ] || "$prepare" 8>&- 9>&- 7>&- ||
    die "prepare hook failed"
stop_if_requested
claim_devices
stop_if_requested
claim_usb
stop_if_requested
configure_ppt_setting irq_cpu irq "$irq_cpus"
stop_if_requested
configure_ppt_setting wc_bars wc "$wc_bars"
stop_if_requested
start_jails
stop_if_requested

# Use monitor mode for automatic destruction on exit, including on crashes.
# Handle reboots here so explicitly selected PCIe links are reset each time.
while :; do
	stop_if_requested
	if [ -n "$resets" ]; then
		reset_links ready || die "PCIe devices are unavailable for reset"
		stop_if_requested
		touch "$active/needs-reset" || die "cannot record reset intent"
		reset_links reset || die "PCIe link reset failed"
		stop_if_requested
	fi
	# Hooks, resets and a previous guest boot can each change readiness.
	verify_device_claims
	stop_if_requested
	publish_view running || die "cannot publish managed view state"
	stop_if_requested
	bhyve -k "$active/config" -M $wire -o monitor.no_reboot=true \
	    -o config.dump=false "$vm_name" 7>&-
	status=$?
	if runner_stop_requested; then
		if [ -e "$vmmdev/$vm_name" ]; then
			bhyvectl --destroy --vm="$vm_name" >/dev/null 2>&1 || :
			tries=50
			while [ -e "$vmmdev/$vm_name" ] && [ "$tries" -gt 0 ]; do
				sleep 0.1
				tries=$((tries - 1))
			done
		fi
		[ ! -e "$vmmdev/$vm_name" ] ||
		    die "VM $vm_name still exists after stop request"
		say "VM $vm_name stopped"
		exit 0
	fi
	[ ! -e "$vmmdev/$vm_name" ] || die "VM context still exists"
	case "$status" in
	0) continue ;;
	1|2) exit 0 ;;
	*) die "bhyve exited with status $status" ;;
	esac
done
