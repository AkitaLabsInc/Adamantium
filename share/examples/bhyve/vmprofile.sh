#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Run a prepared bhyve VM with temporary ownership of host PCI devices.

PATH=/sbin:/bin:/usr/sbin:/usr/bin:/usr/local/sbin:/usr/local/bin
export PATH
umask 077
set -f

runtime=/var/run/bhyve-profile
shared_active=$runtime/active
active=$shared_active
vmmdev=/dev/vmm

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
	cache_warm= irq_cpus=
	while IFS= read -r line || [ -n "$line" ]; do
		value=${line#*=}
		case "$line" in
		''|\#*) continue ;;
		vm=*) vm_name=$value ;;
		config=*) config=$value ;;
		cache_warm=*)
			printf '%s\n' "$value" | grep -Eq '^[0-9]+[KMGTPE]?$' ||
			    die "invalid cache_warm size: $value"
			cache_warm=$value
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
	local unit
	unit=$(device_unit "$1")
	[ "$(sysctl -n "dev.ppt.${unit#ppt}.available")" = 1 ]
}

# After a guest crash a function may stop responding to configuration
# requests.  For link recovery, compare the PCI bus's cached device ID too.
identity_matches()
{
	local device="$1" expected="$2" action="$3" id cached
	id=$(pciconf -r "$device" 0 2>/dev/null)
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

# A PCIe link reset affects every function on the downstream bus.  Require
# all of them to be present in this profile and, when resetting, bound to ppt.
reset_link()
{
	local device="$1" action="$2" prefix members path bus member record
	prefix=${device%:*}
	prefix=${prefix%:*}:
	path=$(devinfo -p "$device") || return 1
	set -- $path
	bus=${2:-}
	case "$bus" in
	pci[0-9]*) ;;
	*) say "Cannot identify the upstream PCI bus of $device"; return 1 ;;
	esac
	members=$(pciconf -l | awk -v prefix="$prefix" '
	    { split($1, a, "@"); sub(/:$/, "", a[2]);
	      if (index(a[2], prefix) == 1) print a[2] }')
	[ -n "$members" ] || return 1
	for member in $members; do
		record=$(record_for "$member") || {
			say "Refusing link reset of $bus: $member is outside the profile"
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
	[ "$action" = reset ] || return 0

	say "Resetting PCIe link on $bus ($members)"
	# Keep the devices attached to ppt and DMA-isolated through the link reset.
	devctl reset "$bus" || return 1
	for member in $members; do
		record=$(record_for "$member") || return 1
		set -- $record
		[ "$(pciconf -r "$member" 0)" = "$2" ] &&
		    driver_is "$member" ppt && ppt_available "$member" || return 1
	done
}

reset_links()
{
	local device action="$1"
	for device in $resets; do
		reset_link "$device" "$action" || return 1
	done
}

# Use the kernel's scheduling topology to keep SMT siblings together.
# Refuse incomplete or inconsistent topology information and manual pins.
plan_cpus()
{
	local guest topology allowed physical logical pins pinned journal
	[ -n "$host_cores" ] || return 0
	guest=$(printf '%s\n' "$config_dump" | awk -F= '
	    /^vcpu\.[0-9]+\.cpuset=/ { manual = 1 }
	    /^(cpus|sockets|cores|threads)=/ { cfg[$1] = $2 }
	    END {
	        for (key in cfg)
	            if (cfg[key] !~ /^[1-9][0-9]*$/ || cfg[key] > 65535) exit 1;
	        cores = cfg["cores"] ? cfg["cores"] : 1;
	        threads = cfg["threads"] ? cfg["threads"] : 1;
	        sockets = cfg["sockets"] ? cfg["sockets"] :
	            (cfg["cpus"] ? cfg["cpus"] : 1);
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
	done | sort -nu | paste -sd, -)
	set -f
	pins=$(printf '%s\n' "$topology" | awk -v allowed="$allowed" \
	    -v physical="$physical" -v logical="$logical" -v reserve="$host_cores" \
	    -v cpus="$1" -v threads="$2" -v pinned="$pinned" '
	    function addcore(list,    n, i, ids, complete) {
	        n = split(list, ids, ","); complete = 1;
	        for (i = 1; i <= n; i++) {
	            if (ids[i] !~ /^(0|[1-9][0-9]*)$/ || seen[ids[i]]++) bad = 1;
	            if (!(ids[i] in allowed_cpu) || (ids[i] in pinned_cpu)) complete = 0;
	            found_cpus++;
	        }
	        found_cores++;
	        if (complete) { groups[++eligible] = list; widths[eligible] = n; }
	    }
	    BEGIN {
	        n = split(allowed, ids, ",");
	        for (i = 1; i <= n; i++) allowed_cpu[ids[i]] = 1;
	        n = split(pinned, ids, ",");
	        for (i = 1; i <= n; i++) pinned_cpu[ids[i]] = 1;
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
	            printf "%s%s", g == 1 ? "" : ",", groups[g];
	        printf "\n";
	        vcpu = 0;
	        for (g = reserve + 1; g <= eligible && vcpu < cpus; g++) {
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
	config_dump="$config_dump
$pins"
	say "CPU placement (leaving $host_cores physical cores for host work):"
	say "$pins"
}

preflight()
{
	local entry device driver id selected expected firmware
	[ ! -e "$vmmdev/$vm_name" ] || die "VM $vm_name already exists"
	# Use the same expanded config for validation and every guest boot.
	config_dump=$(bhyve -k "$config" -M $wire -o monitor.no_reboot=true \
	    -o config.dump=true -o config.validate=true "$vm_name")
	[ "$?" -eq 1 ] && [ -n "$config_dump" ] ||
	    die "could not dump bhyve configuration"
	printf '%s\n' "$config_dump" | grep -Fxq "name=$vm_name" ||
	    die "bhyve configuration has no matching VM name"
	firmware=$(printf '%s\n' "$config_dump" | sed -n 's/^bootrom=//p')
	[ -n "$firmware" ] && [ -r "$firmware" ] ||
	    die "a readable UEFI boot ROM is required for monitor mode"
	plan_cpus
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
		id=$(pciconf -r "$device" 0) || die "cannot read $device"
		case "$id" in
		ffffffff|00000000|''|*[!0-9a-fA-F]*) die "unavailable device $device" ;;
		esac
		records="${records}${device} ${driver} ${id}
"
	done
	reset_links check || die "PCIe reset preflight failed"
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
		[ "$driver" != ppt ] || continue
		[ "$(pciconf -r "$device" 0)" = "$id" ] &&
		    driver_is "$device" "$driver" || die "$device changed during setup"
		# Record the intent before devctl, which can fail after detaching.
		touch "$active/claim-$device" ||
		    die "cannot record device ownership"
		devctl set driver -f "$device" ppt && driver_is "$device" ppt ||
		    die "cannot bind $device to ppt"
	done < "$active/devices"
}

configure_irqs()
{
	local entry device cpu unit previous
	for entry in $irq_cpus; do
		device=${entry%=*}
		cpu=${entry#*=}
		unit=$(device_unit "$device")
		previous=$(sysctl -n "dev.ppt.${unit#ppt}.irq_cpu") ||
		    die "cannot read interrupt affinity for $device"
		printf '%s\n' "$previous" > "$active/irq-$device" ||
		    die "cannot record interrupt affinity for $device"
		sysctl "dev.ppt.${unit#ppt}.irq_cpu=$cpu" ||
		    die "cannot bind interrupts for $device"
	done
}

return_irqs()
{
	local device driver id unit previous
	while read -r device driver id; do
		[ -f "$active/irq-$device" ] || continue
		identity_matches "$device" "$id" check &&
		    driver_is "$device" ppt && ppt_idle "$device" || return 1
		unit=$(device_unit "$device")
		read -r previous < "$active/irq-$device" || return 1
		sysctl "dev.ppt.${unit#ppt}.irq_cpu=$previous" || return 1
		rm -f "$active/irq-$device" || return 1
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
		if [ "$(pciconf -r "$device" 0)" != "$id" ]; then
			say "Device $device is unavailable or has changed"
			failed=1
			continue
		fi
		if driver_is "$device" "$driver"; then
			rm -f "$active/claim-$device" || failed=1
			continue
		fi
		if pciconf -a "$device" >/dev/null 2>&1 && ! driver_is "$device" ppt; then
			say "Device $device has an unexpected active driver"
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
		service jail onestart "$name" 8>&- 9>&- || die "cannot start jail $name"
		jls -j "$name" jid >/dev/null 2>&1 || die "jail $name did not start"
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
			if ! service jail onestop "$name" 8>&- 9>&- ||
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
	stop_jails || failed=1
	if [ -f "$active/needs-reset" ]; then
		records=$(cat "$active/devices") || return 1
		resets=$(cat "$active/resets") || return 1
		reset_links reset || return 1
		rm -f "$active/needs-reset" || return 1
	fi
	return_irqs && return_devices || return 1
	if [ -f "$active/needs-restore" ]; then
		IFS= read -r hook < "$active/restore" || return 1
		"$hook" 8>&- 9>&- || return 1
		rm -f "$active/needs-restore" || return 1
	fi
	[ "$failed" -eq 0 ] || return 1
	# Retire the entire journal atomically after all recovery actions succeed.
	completed=$(mktemp -d "$runtime/completed.XXXXXX") || return 1
	mv "$active" "$completed/active" || return 1
	rm -f "$completed/active/vm" "$completed/active/config" \
	    "$completed/active/devices" "$completed/active/resets" \
	    "$completed/active/jails" "$completed/active/restore" \
	    "$completed/active/hooks"
	rmdir "$completed/active" "$completed"
}

on_exit()
{
	local status=$?
	trap - EXIT
	trap '' HUP INT TERM
	if ! recover_session; then
		say "Recovery incomplete. Run vmprofile.sh recover $vm_name"
		exit 1
	fi
	exit "$status"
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
	local journal entry device name other
	[ -n "$devices$resets$jails$prepare$restore" ] || return 0
	set +f
	for journal in "$shared_active" "$runtime"/guests/*/active; do
		[ -d "$journal" ] || continue
		other=$(cat "$journal/vm") || die "unreadable VM ownership journal"
		if [ "$journal" = "$shared_active" ] ||
		    [ -f "$journal/hooks" ] ||
		    { [ -n "$prepare$restore" ] &&
		      { grep -q '[^[:space:]]' "$journal/devices" ||
		        grep -q '[^[:space:]]' "$journal/jails"; }; }; then
			die "profile $other owns shared host resources"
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
[ "$(uname -s)" = FreeBSD ] && [ "$(uname -m)" = amd64 ] ||
    die "PCI passthrough profiles require an amd64 FreeBSD host"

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
*) usage ;;
esac

mkdir -p "$runtime" || die "cannot create $runtime"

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
		exec 9>&-
	else
		vm_name=$2
		lock_vm
		if [ "$vm_name" = "$(shared_vm)" ]; then
			lock_shared
		else
			active="$guest_dir/active"
		fi
	fi
	recover_session || die "recovery incomplete"
	exit 0
fi
[ -c /dev/vmmctl ] || die "load the vmm kernel module first"
action=$1
read_profile "$2"

lock_vm
lock_shared
[ ! -d "$guest_dir/active" ] && [ "$vm_name" != "$(shared_vm)" ] ||
    die "previous VM profile requires recovery"
active="$guest_dir/active"
check_conflicts
wire=
[ -z "$devices" ] || wire=-S
preflight
say "Profile $vm_name passed preflight"
[ "$action" = run ] || exit 0

# Publish complete recovery information before touching any host resource.
staging=$(mktemp -d "$runtime/session.XXXXXX") || die "cannot create session state"
printf '%s\n' "$vm_name" > "$staging/vm" &&
    printf '%s\n' "$config_dump" > "$staging/config" &&
    printf '%s' "$records" > "$staging/devices" &&
    printf '%s\n' "$resets" > "$staging/resets" &&
    printf '%s\n' $jails > "$staging/jails" &&
    printf '%s\n' "$restore" > "$staging/restore" ||
    die "cannot record session"
if [ -n "$prepare$restore" ]; then
	touch "$staging/hooks" || die "cannot record host hooks"
fi
mv "$staging" "$active" || die "cannot publish session"
exec 9>&-
trap on_exit EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

take_snapshots
if [ -n "$cache_warm" ]; then
	if command -v vmcache >/dev/null 2>&1; then
		vmcache warm "$active/config" --budget "$cache_warm" 8>&- 9>&- ||
		    say "VM cache warming unavailable"
	else
		say "Install vmcache.py to enable cache warming"
	fi
fi
if [ -n "$restore" ]; then
	touch "$active/needs-restore" || die "cannot record restore hook"
fi
[ -z "$prepare" ] || "$prepare" 8>&- 9>&- || die "prepare hook failed"
claim_devices
configure_irqs
start_jails

# Use monitor mode for automatic destruction on exit, including on crashes.
# Handle reboots here so explicitly selected PCIe links are reset each time.
while :; do
	if [ -n "$resets" ]; then
		reset_links ready || die "PCIe devices are unavailable for reset"
		touch "$active/needs-reset" || die "cannot record reset intent"
		reset_links reset || die "PCIe link reset failed"
	fi
	bhyve -k "$active/config" -M $wire -o monitor.no_reboot=true \
	    -o config.dump=false "$vm_name"
	status=$?
	[ ! -e "$vmmdev/$vm_name" ] || die "VM context still exists"
	case "$status" in
	0) continue ;;
	1|2) exit 0 ;;
	*) die "bhyve exited with status $status" ;;
	esac
done
