#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Run as root in a disposable FreeBSD installation before desktop setup.
# Build tools/tools/wtap and put wtap and vis_map on PATH.
set -eu
umask 077

profiles=/usr/share/bsdinstall/desktop/wifi-profiles.sh
saved=/etc/desktop-wifi/wlan1.conf
live=/var/run/desktop-wifi/wlan1.conf
primary=/etc/wpa_supplicant.conf
ssid=626574612d6173736f63

if [ "$(id -u)" != 0 ] || [ "$(uname -s)" != FreeBSD ] ||
    [ ! -r "$profiles" ] || [ -e "$primary" ] || [ -L "$primary" ] ||
    [ -e /etc/desktop-wifi ] || [ -e /var/run/desktop-wifi ] ||
    [ -n "$(sysctl -n net.wlan.devices)" ] || kldstat -q -m wtap; then
	echo 'Use an unconfigured FreeBSD test VM without wireless devices.' >&2
	exit 1
fi
command -v wtap >/dev/null
command -v vis_map >/dev/null
. /usr/libexec/bsdinstall/wlanconfig.subr
work=$(mktemp -d)
cleanup()
{
	trap - EXIT HUP INT TERM
	set +e
	service wpa_supplicant onestop wlan2 >/dev/null 2>&1
	service wpa_supplicant onestop wlan1 >/dev/null 2>&1
	if [ -s "$work/ap.pid" ]; then
		kill "$(cat "$work/ap.pid")"
		sleep 1
	fi
	ifconfig wlan2 destroy
	ifconfig wlan1 destroy
	ifconfig wlan0 destroy
	vis_map c
	wtap d 2
	wtap d 1
	wtap d 0
	cmp -s "$primary" "$work/primary" && rm -f "$primary"
	rm -f "$saved" "$live" /var/run/desktop-wifi/wlan1.lock
	rm -f /etc/desktop-wifi/wlan2.conf /var/run/desktop-wifi/wlan2.conf \
	    /var/run/desktop-wifi/wlan2.lock
	rmdir /etc/desktop-wifi /var/run/desktop-wifi
	rm -f "$work/ap.pid" "$work/ap.conf" "$work/primary" "$work/known"
	rmdir "$work"
}
wifi()
{
	sh "$profiles" "$1" "${2:-wlan1}"
}

kldload -n wlan_xauth
kldload wtap
install -d -m 0700 /etc/desktop-wifi
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
mkdir -p /var/run/wpa_supplicant
wlan_config_header > "$work/primary"
install -m 0600 "$work/primary" "$primary"
wtap c 0
wtap c 1
wtap c 2
vis_map a 0 1
vis_map a 1 0
vis_map a 0 2
vis_map a 2 0
vis_map o
ifconfig wlan0 create wlandev wtap0 wlanmode hostap
ifconfig wlan0 ssid beta-assoc channel 1 up
ifconfig wlan1 create wlandev wtap1 wlanmode sta
ifconfig wlan2 create wlandev wtap2 wlanmode sta
cat > "$work/ap.conf" <<EOF
interface=wlan0
driver=bsd
ssid=beta-assoc
wpa=2
wpa_key_mgmt=WPA-PSK
rsn_pairwise=CCMP
wpa_passphrase=testpass123
EOF
hostapd -B -P "$work/ap.pid" "$work/ap.conf"
ifconfig wlan1 up
wifi nearby | grep -q "^$ssid psk 2412 "
printf '%s psk 0\ntestpass123\n' "$ssid" | wifi join
[ "$(wifi saved)" = "$ssid psk" ]
[ "$(stat -f %Lp "$saved")" = 600 ]
cp "$saved" "$work/known"
# The same SSID on another radio must have an independent lifetime.
[ -z "$(wifi saved wlan2)" ]
ifconfig wlan2 up
printf '%s psk 1\ntestpass123\n' "$ssid" | wifi join wlan2
grep -q 'scan_ssid=1' /etc/desktop-wifi/wlan2.conf
echo "$ssid" | wifi forget wlan2
[ -z "$(wifi saved wlan2)" ]
cmp "$saved" "$work/known"
cmp "$live" "$work/known"
wlan_connection_matches "$ssid" psk "$(wpa_cli -i wlan1 status)"
echo 'Per-interface profile isolation passed'
service wpa_supplicant restart wlan1
for attempt in $(jot 30); do
	wlan_connection_matches "$ssid" psk "$(wpa_cli -i wlan1 status)" && break
	sleep 1
done
wlan_connection_matches "$ssid" psk "$(wpa_cli -i wlan1 status)"
if printf '%s psk 0\nwrongpassword\n' "$ssid" | wifi join; then
	echo 'Accepted a bad password' >&2
	exit 1
fi
cmp "$saved" "$work/known"
cmp "$live" "$work/known"
echo "$ssid" | wifi connect
echo "$ssid" | wifi forget
[ ! -s "$saved" ] && [ ! -s "$live" ] || exit 1
cmp "$primary" "$work/primary"
echo 'Desktop wireless profiles passed'
