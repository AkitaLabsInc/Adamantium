#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Additional, per-interface networks loaded by rc.d/wpa_supplicant with -I.
set -efu
umask 077
PATH=/sbin:/bin:/usr/sbin:/usr/bin
LC_ALL=C
export PATH LC_ALL
. /usr/libexec/bsdinstall/wlanconfig.subr

fail()
{
	printf '%s\n' "$*" >&2
	exit 1
}

cli()
{
	timeout 5 wpa_cli -i "$iface" "$@" 2>/dev/null
}

reload()
{
	[ "$(cli reconfigure)" = OK ] && [ "$(cli reassociate)" = OK ]
}

cleanup()
{
	trap - EXIT HUP INT TERM
	if [ "$trial" = yes ] && cmp -s "$work/new" "$live"; then
		if ! install -S -m 0600 "$work/original" "$live" || ! reload; then
			echo "Restart wpa_supplicant on $iface to reload the saved networks." >&2
		fi
	fi
	rm -f "$work/original" "$work/new" "$work/selected" "$work/networks" "$work/ca.der"
	rmdir "$work"
}

[ "$(id -u)" = 0 ] && [ "$#" -eq 2 ] || fail 'Select an interface as administrator.'
action=$1
iface=$2
case "$iface" in
wlan[0-9]*) case "${iface#wlan}" in *[!0-9]*) exit 1 ;; esac ;;
*) exit 1 ;;
esac
ifconfig -g wlan | grep -Fxq "$iface" || fail 'Select a current wireless interface.'
saved="/etc/desktop-wifi/$iface.conf"
live="/var/run/desktop-wifi/$iface.conf"
[ -d /etc/desktop-wifi ] || fail 'Run desktop setup to enable Wi-Fi profiles.'
install -d -m 0700 /var/run/desktop-wifi
exec 9> "/var/run/desktop-wifi/$iface.lock"
lockf -t 0 9 || fail "A Wi-Fi operation is running on $iface."

case "$action" in
saved)
	if [ -f "$saved" ]; then
		awk '$1 == "#" && $2 == "desktop" { print $3, $4 }' "$saved"
	fi
	exit 0 ;;
nearby|join|connect|forget) ;;
*) exit 1 ;;
esac

# Avoid taking over an AP or a supplicant started outside the rc service.
ifconfig "$iface" | grep -Eq '(^|[[:space:]])(hostap|adhoc|monitor|mesh)([[:space:]]|$)' &&
    fail 'Choose a station interface.'
if [ "$(cli ping || :)" != PONG ]; then
	# A background supplicant must not inherit the transaction lock.
	service wpa_supplicant start "$iface" 9>&- >/dev/null ||
	    fail "Could not start wpa_supplicant on $iface."
elif [ ! -f "$live" ]; then
	service wpa_supplicant onestatus "$iface" >/dev/null 2>&1 ||
	    fail "Another supplicant manages $iface."
	service wpa_supplicant restart "$iface" 9>&- >/dev/null ||
	    fail "Could not enable desktop profiles on $iface."
fi
[ -f "$live" ] || fail 'The wireless service needs desktop profile support.'
if [ "$action" = nearby ]; then
	[ "$(timeout 45 wpa_cli -i "$iface" scan_wait 30)" = OK ] ||
	    fail "Scan did not finish on $iface."
	results=$(cli scan_results) || fail "Could not read the scan on $iface."
	printf '%s\n' "$results" | wlan_scan_entries |
	while IFS="$(printf '\t')" read -r bssid freq signal flags label; do
		hex=$(wlan_ssid_hex "$label") || continue
		mode=$(wlan_security "$flags" "$freq")
		printf '%s %s %s %s\n' "$hex" "$mode" "$freq" "$signal"
	done
	exit 0
fi

# The GUI passes credentials on stdin. Never expose them in process arguments.
IFS=' ' read -r ssid mode hidden || fail 'Missing network selection.'
wlan_valid_ssid "$ssid" || fail 'Invalid network identifier.'
ssid=$(printf '%s' "$ssid" | tr A-F a-f)
work=$(mktemp -d /var/run/desktop-wifi/trial.XXXXXXXX)
trial=no
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
cp "$live" "$work/original"
if [ -e "$saved" ]; then
	cmp -s "$saved" "$live" || fail 'The live profiles changed. Restart the wireless service.'
elif [ -s "$live" ]; then
	fail 'Restart the wireless service to discard an interrupted trial.'
fi

# Maintain a single preferred network. Other saved networks are eligible for
# automatic selection, including after a restart or loss of the preferred AP.
awk -v action="$action" -v ssid="$ssid" -v selected="$work/selected" '
    $1 == "#" && $2 == "desktop" { match_ssid = ("x" $3 == "x" ssid) }
    match_ssid { print > selected; next }
    action != "forget" && /^\tpriority=/ { print "\tpriority=9"; next }
    { print }
' "$work/original" > "$work/networks"
case "$action" in
join)
	case "$mode" in psk|sae|transition|owe|open|enterprise|enterprise6) ;; *) fail 'Unsupported security mode.' ;; esac
	IFS= read -r secret || fail 'Missing credential input.'
	identity= method= domain= ca=
	case "$mode" in
	enterprise|enterprise6)
		IFS= read -r identity && IFS= read -r method && IFS= read -r domain &&
		    IFS= read -r trust || fail 'Missing enterprise authentication settings.'
		[ "${#identity}" -le 253 ] && [ "${#secret}" -le 253 ] ||
		    fail 'The enterprise identity or password is too long.'
		case "$trust" in
		system)
			ca=/etc/ssl/cert.pem
			[ -s "$ca" ] || fail 'The system CA bundle is unavailable.' ;;
		''|*[!A-Za-z0-9+/=]*) fail 'Invalid CA certificate encoding.' ;;
		*)
			# The unprivileged desktop reads the file. Never open a
			# caller-selected path as root. Store only the parsed certificate.
			[ "${#trust}" -le 32768 ] || fail 'CA certificate too large.'
			printf '%s' "$trust" | openssl base64 -d -A |
			    openssl x509 -inform DER -outform DER -out "$work/ca.der" 2>/dev/null ||
			    fail 'Invalid CA certificate.'
			ca="blob://desktop_ca_$ssid" ;;
		esac ;;
	esac
	wlan_config_network "$ssid" "$mode" "$hidden" "$secret" "$identity" "$method" "$domain" "$ca" > "$work/new" ||
	    fail 'Check the password and security mode.'
	unset secret identity
	printf '# desktop %s %s\n' "$ssid" "$mode" > "$work/selected"
	awk -v id="desktop_$ssid" '
	    /^network=\{/ { print; print "\tid_str=\"" id "\""; next }
	    { print }
	' "$work/new" >> "$work/selected"
	if [ -s "$work/ca.der" ]; then
		printf 'blob-base64-desktop_ca_%s={\n' "$ssid" >> "$work/selected"
		openssl base64 -in "$work/ca.der" >> "$work/selected"
		printf '}\n' >> "$work/selected"
	fi
	;;
connect|forget)
	[ -s "$work/selected" ] || fail 'The selected network is no longer saved.'
	mode=$(awk 'NR == 1 { print $4 }' "$work/selected")
	;;
esac
if [ "$action" != forget ]; then
	sed 's/^[[:space:]]*priority=.*/	priority=10/' "$work/selected" > "$work/new"
else
	: > "$work/new"
fi
cat "$work/networks" >> "$work/new"
cmp -s "$work/original" "$live" || fail 'The wireless service restarted during this operation.'
trial=yes
install -S -m 0600 "$work/new" "$live"
reload || fail 'The supplicant rejected the network configuration.'
if [ "$action" != forget ]; then
	connected=no
	for attempt in $(jot 30); do
		status=$(cli status || :)
		if printf '%s\n' "$status" | grep -Fxq "id_str=desktop_$ssid" &&
		    wlan_connection_matches "$ssid" "$mode" "$status"; then
			connected=yes
			break
		fi
		sleep 1
	done
	if [ "$connected" != yes ]; then
		case "$mode" in
		enterprise|enterprise6) fail 'Association failed. Check the EAP method, server domain, CA and credentials.' ;;
		*) fail 'Association failed. Check the security mode and password.' ;;
		esac
	fi
fi
cmp -s "$work/new" "$live" || fail 'The wireless service restarted during this operation.'
install -S -m 0600 "$work/new" "$saved"
trial=no
if [ "$action" = forget ]; then
	echo "Removed the saved desktop network on $iface."
else
	echo "Connected and saved on $iface."
	case " $(sysrc -n "ifconfig_$iface" 2>/dev/null || :) " in
	*" DHCP "*|*" SYNCDHCP "*)
		timeout 20 service dhclient restart "$iface" 9>&- ||
		    echo 'Associated, but DHCP has not supplied an address. Check network settings.' >&2
		;;
	esac
fi
