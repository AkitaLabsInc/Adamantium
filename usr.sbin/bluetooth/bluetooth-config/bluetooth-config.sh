#!/bin/sh
#-
# ----------------------------------------------------------------------------
# "THE BEER-WARE LICENSE" (Revision 42):
# <erdgeist@erdgeist.org> wrote this file. As long as you retain this notice you
# can do whatever you want with this stuff. If we meet some day, and you think
# this stuff is worth it, you can buy me a beer in return Poul-Henning Kamp
# ----------------------------------------------------------------------------
#
#

# define our bail out shortcut
set -f
exerr () { echo -e "Error: $*" >&2 ; exit 1; }
print_syntax () { echo -e "Syntax: $0 scan [-d device] [-n node]"; exit 1; }

main() {
unset node device started bdaddresses retry

# Only one command at the moment is scan (+ add)
[ "$1" = "scan" ] || print_syntax
shift

# Get command line options
while getopts :d:n: arg; do
	case ${arg} in
		d) device="$OPTARG";;
		n) node="$OPTARG";;
		?) print_syntax;;
	esac
done
shift "$((OPTIND-1))"

# If there's leftover parameters, print usage
[ "$#" -eq 0 ] || print_syntax
if [ -n "$device" ]; then
	printf '%s\n' "$device" | grep -Eq '^([[:xdigit:]]{2}:){5}[[:xdigit:]]{2}$' ||
	    exerr "Invalid Bluetooth address $device"
	device=$(printf '%s' "$device" | tr '[:upper:]' '[:lower:]')
fi
case "$node" in
*[!a-zA-Z0-9_.-]*|-*) exerr "Invalid controller name $node" ;;
esac


# No use running without super user rights
if [ $( id -u ) -ne 0 ]; then
	exerr "$0 must modify files that belong to root.  Re-run as root."
fi
umask 077
exec 9> /var/run/bluetooth-config.lock
lockf -t 0 9 || exerr 'Another Bluetooth configuration is in progress'

known_nodes=$( /usr/sbin/hccontrol read_node_list 2>/dev/null |\
	/usr/bin/awk 'NR > 1 { print $1 }' )

# A requested controller may need its stack set up even if another adapter
# is already in use.
if [ -n "$node" ] && ! printf '%s\n' "$known_nodes" | grep -Fxq "$node"; then
	requested=${node%hci}
	if ! printf '%s\n' "$known_nodes" | grep -Fxq "${requested}hci"; then
		ng_nodes=$(/usr/sbin/ngctl list 2>/dev/null |
		    awk '$1 == "Name:" && $3 == "Type:" && $4 == "ubt" { print $2 }')
		printf '%s\n' "$ng_nodes" | grep -Fxq "$requested" ||
		    exerr "Unknown Bluetooth controller $node"
		/usr/sbin/service bluetooth start "$requested" 9>&- || exit 1
		known_nodes=$(/usr/sbin/hccontrol read_node_list 2>/dev/null |
		    awk 'NR > 1 { print $1 }')
	fi
	node=${requested}hci
	printf '%s\n' "$known_nodes" | grep -Fxq "$node" ||
	    exerr "Failed to set up Bluetooth controller $node"
fi

# Check if netgraph knows about any HCI nodes
if [ -z "$known_nodes" ]; then
	ng_nodes=$( /usr/sbin/ngctl list 2>/dev/null | \
		awk '$1 == "Name:" && $3 == "Type:" && $4 == "ubt" { print $2 }' )

	[ "${ng_nodes}" ] || exerr "No Bluetooth host controllers found."

	printf "No usable Bluetooth host controllers were found.\n"
	printf "These host controllers exist in the system:\n"
	printf "  %s\n" ${ng_nodes}
	set -- $ng_nodes
	prompt="Choose a host controller to set up: [$1]"
	read -r -p "$prompt" node || exit 1
	: ${node:="$1"}
	printf '%s\n' "$ng_nodes" | grep -Fxq "$node" ||
	    exerr "Unknown Bluetooth controller $node"
	/usr/sbin/service bluetooth start "$node" 9>&- || exit 1
	node=${node}hci

	# Re-read known nodes
	known_nodes=$(/usr/sbin/hccontrol read_node_list 2>/dev/null |
		/usr/bin/awk 'NR > 1 { print $1 }' )

	# check if we succeeded in bringing it up
	printf '%s\n' "$known_nodes" | grep -Fxq "$node" ||
	    exerr "Failed to set up Bluetooth stack"
fi

scan_nodes=${node:-$known_nodes}

while ! [ "${bdaddresses}" ]; do
	retry=X${retry}
	printf "Scanning for new Bluetooth devices (Attempt %d of 5) ... " \
		${#retry}
	scan_results=$(for adapter in $scan_nodes; do
		/usr/sbin/hccontrol -N -n "$adapter" inquiry 2>/dev/null |
		    awk -v adapter="$adapter" '/BD_ADDR:/ && $2 ~ /^([[:xdigit:]]{2}:){5}[[:xdigit:]]{2}$/ {
		        print tolower($2), adapter
		    }'
	done | awk '!seen[$1]++')
	bdaddresses=$(printf '%s\n' "$scan_results" | awk '{ print $1 }')

	# Count entries and, if a device was requested on command line,
	# try to find it
	unset found count
	for bdaddress in ${bdaddresses}; do
		count=X${count}
		if [ "${bdaddress}" = "${device}" ]; then
			found=YES
			bdaddresses="${device}"
			count=X
			break
		fi
	done

	# If device was requested on command line but is not found,
	# or no devices found at all, rescan until retry is exhausted
	if ! [ "${found}" -o "${count}" -a -z "${device}" ]; then
		printf "failed.\n"
		if [ "${#retry}" -eq 5 ]; then
			[ "${device}" ] && exerr "Device ${device} not found"
			exerr "No new Bluetooth devices found"
		fi
		unset bdaddresses
		sleep 2
		continue
	fi

	[ ${#count} -gt 1 ] && plural=s || plural=''
	printf "done.\nFound %d new bluetooth device%s " ${#count} ${plural}
	printf "(now scanning for names):\n"

	# Looping again for the faster feedback
	unset count
	for bdaddress in ${bdaddresses}; do
		count=X${count}
		bdname=$( /usr/bin/bthost -b "${bdaddress}" 2>/dev/null )
		adapter=$(printf '%s\n' "$scan_results" | awk -v addr="$bdaddress" '$1 == addr { print $2; exit }')
		# A remote device's name may contain terminal or config syntax.
		friendlyname=$( /usr/sbin/hccontrol -N -n "$adapter" Remote_Name_Request \
			"${bdaddress}" 2> /dev/null |
			/usr/bin/grep -o "Name: .*" | /usr/bin/cut -d ' ' -f 2- | \
			LC_ALL=C tr -c '[:alnum:] ._-' '_' )
		friendlyname=${friendlyname%_}
		: ${friendlyname:="$bdaddress"}

		# sdpcontrol should be able to pull vendor + product id via sdp
		printf "[%2d] %s\t\"%s\" (%s)\n" ${#count} "${bdaddress}" \
			"${friendlyname}" "${bdname}"

		eval bdaddress_${#count}=\${bdaddress}
		eval bdname_${#count}=\${bdname}
		eval friendlyname_${#count}=\${friendlyname}
	done

	# If a device was pre-selected, do not query the user
	[ "${device}" ] && topair=1 || unset topair

	# Even if only one device was found, user may chose 0 to rescan
	while ! [ "${topair}" ]; do
		prompt="Select device to pair with [1"
		[ ${#count} -gt 1 ] && prompt="${prompt}-${#count}"
		read -r -p "${prompt}, or 0 to rescan]: " topair || exit 1
		case "$topair" in
		0) ;;
		''|0*|*[!0-9]*) unset topair; continue ;;
		esac
		if ! [ "${topair}" -ge 0 -a "${topair}" -le "${#count}" ] \
			2>/dev/null ; then
			printf "Value out of range: %s.\n" "$topair"
			unset topair
		fi
	done

	[ "${topair}" -eq "0" ] && unset bdaddresses retry
done

eval bdaddress=\${bdaddress_${topair}}
eval bdname=\${bdname_${topair}}
eval friendlyname=\${friendlyname_${topair}}

# Do we need to add an entry to /etc/bluetooth/hosts?
if ! [ "${bdname}" ]; then
	printf "\nAdding device ${bdaddress} to /etc/bluetooth/hosts.\n"

	while ! [ "${bdname}" ]; do
		read -r -p "Enter friendly name. [${friendlyname}]: " _r || exit 1
		: ${_r:="${friendlyname}"}

		if [ "${_r}" ]; then
			# Remove white space and non-friendly characters
			bdname=$( printf "%s" "${_r}" | LC_ALL=C tr -c '[:alnum:]_.-' _ )
			if [ "${_r}" != "${bdname}" ]; then
				printf "Notice: Using sanitized name"
				printf "\"%s\" in /etc/bluetooth/hosts.\n" \
					"${bdname}"
			fi
		fi
	done

	printf "%s\t%s\n" "${bdaddress}" "${bdname}" >> /etc/bluetooth/hosts
fi

# If scanning for the name did not succeed, resort to bdname
: ${friendlyname:="${bdname}"}

# now over to hcsecd

# Since hcsecd does not allow querying for known devices, we need to
# check for bdaddr entries manually.
#
# Also we cannot really modify the PIN in an existing entry. So we
# need to prompt the user to manually do it and restart this script
if ! /usr/sbin/service hcsecd enabled; then
	printf "\nWarning: hcsecd is not enabled.\n"
	printf "This daemon manages pairing requests.\n"
	read -r -p "Enable hcsecd? [yes]: " _r || exit 1
	case "${_r}" in
		no|n|NO|N|No|nO) ;;
		*) /usr/sbin/service hcsecd enable 9>&-;;
	esac
fi

secd_config=$(realpath "$(/usr/sbin/sysrc -n hcsecd_config)") || exit 1
secd_entries=$(awk -v addr="$bdaddress" '$1 == "bdaddr" {
    sub(/;$/, "", $2); if (tolower($2) == addr) print $2
}' "$secd_config")

if [ "${secd_entries}" ]; then
	printf "\nWarning: An entry for device %s is already present in %s.\n" \
		${secd_entries} ${secd_config}
	printf "To modify pairing information, edit this file and run\n"
	printf "  service hcsecd restart\n"
	read -r -p "Continue? [yes]: " _r || exit 1
	case "${_r}" in no|n|NO|N|No|nO) exit;; esac
else
	printf "\nWriting pairing information description block to %s.\n" \
		${secd_config}
	printf "(To get PIN, put device in pairing mode first.)\n"
	while :; do
		read -r -p "Enter PIN [nopin]: " pin || exit 1
		case "$pin" in
		*\"*|*[![:print:]]*) printf 'Enter a printable PIN without quotation marks.\n'; continue ;;
		esac
		if [ "$(printf '%s' "$pin" | wc -c)" -le 16 ]; then
			break
		fi
		printf 'A Bluetooth PIN can have at most 16 bytes.\n'
	done
	[ "${pin}" ] && pin=\""${pin}"\" || pin="nopin"

	# Publish a complete new configuration and restore it if hcsecd fails.
	backup=$(mktemp "$secd_config.old.XXXXXX") || exit 1
	candidate=$(mktemp "$secd_config.new.XXXXXX") || { rm -f "$backup"; exit 1; }
	if ! cat "$secd_config" > "$backup" || ! cat "$backup" > "$candidate" ||
	    ! printf '\ndevice {\n\tbdaddr\t%s;\n\tname\t"%s";\n\tkey\tnokey;\n\tpin\t%s;\n}\n' \
	    "$bdaddress" "$friendlyname" "$pin" >> "$candidate" ||
	    ! mv -f "$candidate" "$secd_config"; then
		rm -f "$candidate" "$backup"
		exerr 'Could not write pairing configuration'
	fi
	if ! /usr/sbin/service hcsecd onerestart 9>&-; then
		mv -f "$backup" "$secd_config" || exerr "Restore $backup manually"
		/usr/sbin/service hcsecd onerestart 9>&-
		exerr 'Could not restart hcsecd with the new configuration'
	fi
	rm -f "$backup"

	# TODO: we should check if hcsecd succeeded pairing and revert to an
	# old version of hcsecd.conf so we can undo adding the block above and
	# retry with a new PIN
	# also, if there's a way to force devices to re-pair, try this
fi

# now check for specific services to be provided by the device
# first up: HID

/usr/sbin/sdpcontrol -a "${bdaddress}" search HID | \
	/usr/bin/grep -q "^Record Handle: " || exit 0

printf "\nThis device provides human interface device services.\n"
read -r -p "Set it up? [yes]: " _r || exit 1
case "${_r}" in
	no|n|NO|N|No|nO) exit 0;;
	*);;
esac

# Here we have found an HID and were asked to set it up
# NOTE: look out for the two exit 0 above if you extend this script

if ! /usr/sbin/service bthidd enabled; then
	printf "\nWarning: bthidd is not enabled."
	printf "\nThis daemon manages Bluetooth HID devices.\n"
	read -r -p "Enable bthidd? [yes]: " _r || exit 1
	case "${_r}" in
		no|n|NO|N|No|nO) ;;
		 *) /usr/sbin/service bthidd enable 9>&-;;
	esac
fi

# Check configured descriptors, including devices that have not connected yet.
bthidd_config=$(/usr/sbin/sysrc -n bthidd_config) || exit 1
if [ ! -e "$bthidd_config" ] && [ ! -L "$bthidd_config" ]; then
	(umask 077; set -C; : > "$bthidd_config") || exerr 'Could not initialize HID configuration'
fi
bthidd_config=$(realpath "$bthidd_config") || exit 1
if /usr/sbin/bthidcontrol -c "$bthidd_config" -a "$bdaddress" dump >/dev/null 2>&1; then
	printf "Notice: Device %s already known to bthidd.\n" "${bdaddress}"
else
	printf "Writing HID descriptor block to %s ... " "${bthidd_config}"
	descriptor=$(/usr/sbin/bthidcontrol -a "$bdaddress" query) ||
	    exerr 'Could not query the device HID descriptor'
	[ -n "$descriptor" ] || exerr 'Received an empty HID descriptor'
	candidate=$(mktemp "${bthidd_config}.XXXXXX") || exit 1
	if ! cat "$bthidd_config" > "$candidate" ||
	    ! printf '\n%s\n' "$descriptor" >> "$candidate" ||
	    ! /usr/sbin/bthidcontrol -c "$candidate" -a "$bdaddress" dump >/dev/null 2>&1; then
		rm -f "$candidate"
		exerr 'Could not validate the additional HID configuration'
	fi
	chmod 0600 "$candidate" && mv -f "$candidate" "$bthidd_config" || exit 1
	printf "success.\n"
fi

printf "To re-read its configuration, bthidd must be restarted.\n"
printf "A Bluetooth keyboard may briefly disconnect during restart.\n"
read -r -p "Restart bthidd now? [yes]: " _r || exit 1
case "${_r}" in
	no|n|NO|N|No|nO) ;;
	*) /usr/sbin/service bthidd onerestart 9>&- || exit 1;;
esac

}

# After function definitions, main() can use them
main "$@"
exit 0

# TODO
# * If device is a keyboard, offer a text entry test field and if it does
#   not succeed, leave some clues for debugging (i.e. if the node responds
#   to pings, maybe switch keyboard on/off, etc)
# * Same if device is a mouse, i.e. hexdump /dev/sysmouse.
# * If device offers DUN profiles, ask the user if an entry in
#   /etc/ppp/ppp.conf should be created
# * If OPUSH or SPP is offered, refer to the respective man pages to give
#   some clues how to continue
