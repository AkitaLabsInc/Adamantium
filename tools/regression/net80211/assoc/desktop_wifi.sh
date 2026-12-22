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
rounds=${ROAM_ROUND_TRIPS:-1}
case "$rounds" in 0*|*[!0-9]*) exit 1 ;; esac
[ "$rounds" -le 100 ] || exit 1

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
	if [ -s "$work/ap2.pid" ]; then
		kill "$(cat "$work/ap2.pid")"
	fi
	if [ -s "$work/ap.pid" ]; then
		kill "$(cat "$work/ap.pid")"
		sleep 1
	fi
	ifconfig wlan2 destroy 2>/dev/null || :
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
	rm -f "$work/ap2.pid" "$work/ap2.conf"
	rm -f "$work/ap.pid" "$work/ap.conf" "$work/rekey.log" "$work/primary" "$work/known"
	rm -f "$work/ca.key" "$work/ca.pem" "$work/ap.key" "$work/ap.csr" \
	    "$work/ap.pem" "$work/extensions" "$work/users"
	rmdir "$work"
}
wifi()
{
	sh "$profiles" "$1" "${2:-wlan1}"
}

# A first scan can overlap the AP's initial beacon or a change of mode.
expect_network()
{
	local mode=$1 attempt

	for attempt in 1 2 3; do
		if wifi nearby | grep -q "^$ssid $mode 2412 "; then
			return 0
		fi
	done
	echo "Missing $mode on channel 1" >&2
	return 1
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
expect_network psk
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

service wpa_supplicant onestop wlan2
# Reuse the second radio as another BSS of the same protected network.
ifconfig wlan2 destroy
vis_map a 1 2
vis_map a 2 1
ifconfig wlan2 create wlandev wtap2 wlanmode hostap
ifconfig wlan2 ssid beta-assoc channel 1 up
sed 's/^interface=wlan0$/interface=wlan2/' "$work/ap.conf" > "$work/ap2.conf"
hostapd -B -P "$work/ap2.pid" "$work/ap2.conf"
first=$(ifconfig wlan0 | awk '/ether / { print $2;exit }')
second=$(ifconfig wlan2 | awk '/ether / { print $2;exit }')
wifi access-points | grep "^$ssid $first $second 2412 "
if [ "$(wpa_cli -i wlan1 roam "from=$second" "$first")" != FAIL ]; then
	echo 'Supplicant accepted a stale source BSSID' >&2
	exit 1
fi
if printf '%s %s %s\n' "$ssid" "$second" "$first" | wifi roam; then
	echo 'Accepted a stale access point selection' >&2
	exit 1
fi
# Hide an AP while it is still cached. Do not leave the working link for
# a stale entry returned from a previous scan.
vis_map d 2 1
vis_map d 1 2
sleep 1
if printf '%s %s %s\n' "$ssid" "$first" "$second" | wifi roam; then
	echo 'Accepted an unreachable cached access point' >&2
	exit 1
fi
wpa_cli -i wlan1 status | grep -Fxq "bssid=$first"
wlan_connection_matches "$ssid" psk "$(wpa_cli -i wlan1 status)"
vis_map a 2 1
vis_map a 1 2
switch_ap()
{
	printf '%s %s %s\n' "$ssid" "$1" "$2" | wifi roam
	wpa_cli -i wlan1 status | grep -Fxq "bssid=$2"
	wlan_connection_matches "$ssid" psk "$(wpa_cli -i wlan1 status)"
	cmp "$saved" "$work/known"
	cmp "$live" "$work/known"
}
for cycle in $(jot "$rounds"); do
	switch_ap "$first" "$second"
	switch_ap "$second" "$first"
	echo "Wi-Fi round trip $cycle passed"
done
switch_ap "$first" "$second"
kill "$(cat "$work/ap2.pid")"
sleep 1
rm -f "$work/ap2.pid"
ifconfig wlan2 destroy
for attempt in $(jot 45); do
	wpa_cli -i wlan1 status | grep -Fxq "bssid=$first" &&
	    wlan_connection_matches "$ssid" psk "$(wpa_cli -i wlan1 status)" && break
	sleep 1
done
wpa_cli -i wlan1 status | grep -Fxq "bssid=$first"
wlan_connection_matches "$ssid" psk "$(wpa_cli -i wlan1 status)"
echo 'Directed Wi-Fi roaming and automatic reconnection passed'

echo "$ssid" | wifi forget
[ ! -s "$saved" ] && [ ! -s "$live" ] || exit 1
cmp "$primary" "$work/primary"
echo 'Desktop wireless profiles passed'

# Restart the AP on the same simulated radios with enterprise authentication.
service wpa_supplicant onestop wlan1
kill "$(cat "$work/ap.pid")"
sleep 1
rm -f "$work/ap.pid"
ifconfig wlan0 destroy
ifconfig wlan0 create wlandev wtap0 wlanmode hostap
ifconfig wlan0 ssid beta-assoc channel 1 up
# Run the AP's built-in EAP server with a one-use test CA.
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=wtap-ca \
    -addext basicConstraints=critical,CA:TRUE -keyout "$work/ca.key" \
    -out "$work/ca.pem" 2>/dev/null
openssl req -new -newkey rsa:2048 -nodes -subj /CN=radius.wtap.test \
    -keyout "$work/ap.key" -out "$work/ap.csr" 2>/dev/null
printf 'subjectAltName=DNS:radius.wtap.test\nextendedKeyUsage=serverAuth\n' > "$work/extensions"
openssl x509 -req -in "$work/ap.csr" -CA "$work/ca.pem" -CAkey "$work/ca.key" \
    -set_serial 10 -days 1 -extfile "$work/extensions" -out "$work/ap.pem"
certificate=$(openssl x509 -in "$work/ca.pem" -outform DER | openssl base64 -A)
cat > "$work/users" <<EOF
*	TTLS,PEAP
"tester"	TTLS-PAP,MSCHAPV2	"testpass123"	[2]
EOF
cat > "$work/ap.conf" <<EOF
interface=wlan0
driver=bsd
ssid=beta-assoc
wpa=2
wpa_key_mgmt=WPA-EAP
rsn_pairwise=CCMP
ieee8021x=1
eap_server=1
eap_user_file=$work/users
ca_cert=$work/ca.pem
server_cert=$work/ap.pem
private_key=$work/ap.key
EOF
hostapd -B -P "$work/ap.pid" "$work/ap.conf"
ifconfig wlan1 up
expect_network enterprise
enterprise_join()
{
	printf '%s enterprise 0\ntestpass123\ntester\n%s\n%s\n%s\n' "$ssid" "$1" "$2" "$certificate" | wifi join
}
enterprise_join TTLS wtap.test
wpa_cli -i wlan1 status | grep -qx 'freq=2412'
wpa_cli -i wlan1 status | grep -q 'selectedMethod=.*EAP-TTLS'
[ "$(wifi saved)" = "$ssid enterprise" ]
grep -q "^blob-base64-desktop_ca_${ssid}={" "$saved"
cp "$saved" "$work/known"
if enterprise_join TTLS wrong.test; then
	echo 'Accepted a certificate for the wrong authentication server' >&2
	exit 1
fi
cmp "$saved" "$work/known"
cmp "$live" "$work/known"
enterprise_join PEAP radius.wtap.test
wpa_cli -i wlan1 status | grep -q 'selectedMethod=.*EAP-PEAP'
service wpa_supplicant restart wlan1
for attempt in $(jot 30); do
	wlan_connection_matches "$ssid" enterprise "$(wpa_cli -i wlan1 status)" && break
	sleep 1
done
wlan_connection_matches "$ssid" enterprise "$(wpa_cli -i wlan1 status)"
wpa_cli -i wlan1 status | grep -qx 'freq=2412'
echo "$ssid" | wifi forget
[ ! -s "$saved" ] && [ ! -s "$live" ] || exit 1
cmp "$primary" "$work/primary"
echo 'Enterprise TTLS, certificate rejection, PEAP and reconnect passed'

# Require PMF on the AP, including during group rekey and station restart.
# Recreate both interfaces so an old BSS or PMKSA cannot satisfy a new mode.
protected_join()
{
	local mode=$1 secret= status attempt
	service wpa_supplicant onestop wlan1
	kill "$(cat "$work/ap.pid")"
	sleep 1
	rm -f "$work/ap.pid" "$work/rekey.log"
	ifconfig wlan1 destroy
	ifconfig wlan0 destroy
	ifconfig wlan0 create wlandev wtap0 wlanmode hostap
	ifconfig wlan0 ssid beta-assoc channel 1 up
	ifconfig wlan1 create wlandev wtap1 wlanmode sta
	cat > "$work/ap.conf" <<EOF
interface=wlan0
driver=bsd
ssid=beta-assoc
wpa=2
rsn_pairwise=CCMP
ieee80211w=2
wpa_group_rekey=4
EOF
	case "$mode" in
	psk)
		secret=testpass123
		printf 'wpa_key_mgmt=WPA-PSK\nwpa_passphrase=%s\n' "$secret" >> "$work/ap.conf" ;;
	sae)
		secret=testpass123
		printf 'wpa_key_mgmt=SAE\nsae_password=%s\nsae_pwe=1\n' "$secret" >> "$work/ap.conf" ;;
	owe)
		echo wpa_key_mgmt=OWE >> "$work/ap.conf" ;;
	esac
	hostapd -d -B -f "$work/rekey.log" -P "$work/ap.pid" "$work/ap.conf"
	ifconfig wlan1 up
	expect_network "$mode"
	printf '%s %s 0\n%s\n' "$ssid" "$mode" "$secret" | wifi join
	[ "$(wifi saved)" = "$ssid $mode" ]
	status=$(wpa_cli -i wlan1 status)
	wlan_connection_matches "$ssid" "$mode" "$status"
	echo "$status" | grep -qx 'pmf=2'
	echo "$status" | grep -qx 'pairwise_cipher=CCMP'
	if [ "$mode" = sae ]; then
		echo "$status" | grep -qx 'sae_h2e=1'
	fi
	for attempt in $(jot 15); do
		grep -q 'group key handshake completed (RSN)' "$work/rekey.log" && break
		sleep 1
	done
	grep -q 'group key handshake completed (RSN)' "$work/rekey.log"
	service wpa_supplicant restart wlan1
	for attempt in $(jot 30); do
		status=$(wpa_cli -i wlan1 status || :)
		wlan_connection_matches "$ssid" "$mode" "$status" && break
		sleep 1
	done
	wlan_connection_matches "$ssid" "$mode" "$status"
	echo "$status" | grep -qx 'pmf=2'
	cmp "$saved" "$live"
	echo "$ssid" | wifi forget
	[ ! -s "$saved" ] && [ ! -s "$live" ] || exit 1
	cmp "$primary" "$work/primary"
	echo "Protected $mode association, group rekey and reconnect passed"
}
protected_join psk
protected_join sae
protected_join owe
