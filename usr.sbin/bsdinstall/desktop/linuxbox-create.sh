#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Create an isolated Debian userland and a persistent (on-demand) Linux jail.
set -eu
set -f
PATH=/sbin:/bin:/usr/sbin:/usr/bin:/usr/local/sbin:/usr/local/bin
export PATH
umask 022

fail()
{
	echo "linuxbox-create: $*" >&2
	exit 1
}
[ "$(id -u)" -eq 0 ] && [ "$(uname -s)" = FreeBSD ] || fail 'requires root on Adamantium'
[ "$#" -eq 4 ] || [ "$#" -eq 7 ] ||
    fail 'usage: linuxbox-create name user uid debian-suite [bridge address gateway]'
name=$1
user=$2
uid=$3
suite=$4
case "$name" in ''|[-_]*|*[!a-zA-Z0-9_-]*) fail 'invalid jail name' ;; esac
[ "${#name}" -le 63 ] || fail 'jail name too long'
case "$name" in *[!0-9]*) ;; *) fail 'jail name must contain a non-digit' ;; esac
case "$user" in ''|[-.]*|root|*[!a-zA-Z0-9_-]*) fail 'invalid guest user' ;; esac
case "$uid" in ''|0|0*|*[!0-9]*) fail 'invalid guest uid' ;; esac
case "$suite" in ''|[-.]*|*[!a-zA-Z0-9_-]*) fail 'invalid Debian suite' ;; esac
[ "$uid" -ge 1000 ] && [ "$uid" -lt 65534 ] || fail 'guest uid must be a normal user id'
network='ip4 = inherit;
    ip6 = disable;'
if [ "$#" -eq 7 ]; then
	net=/usr/local/libexec/freebsd-desktop/linuxbox-net
	"$net" check "$name" "$5" "$6" "$7"
	network="vnet;
    exec.created = \"$net up $name $5 $6 $7\";
    exec.release = \"$net down $name\";"
fi
base=/var/db/linuxbox/jails
root="$base/$name"
conf="/etc/jail.conf.d/$name.conf"
install -d -m 0755 "$base" /etc/jail.conf.d
# Serialize creation of the same jail, including the final config publication.
exec 9> "$base/$name.lock"
lockf -t 0 9 || fail 'another creation is in progress'
[ ! -e "$root" ] && [ ! -L "$root" ] && [ ! -e "$conf" ] && [ ! -L "$conf" ] ||
    fail 'jail or userland already exists'
if jls -j "$name" jid >/dev/null 2>&1; then
	fail 'jail already running'
fi
# The Ports debootstrap package may lack the Debian archive keys. Never
# silently fall back to an unsigned bootstrap. Use the signed distribution's
# keyring package, pinned here independently of the chosen mirror.
mirror=${LINUXBOX_MIRROR:-https://deb.debian.org/debian}
case "$mirror" in http://*|https://*) ;; *) fail 'expected an HTTP(S) mirror' ;; esac
case "$mirror" in *[!a-zA-Z0-9:./_-]*) fail 'invalid mirror URL' ;; esac
work=$(mktemp -d "$base/.keys.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
keyring=/usr/local/share/keyrings/debian-archive-keyring.pgp
if [ ! -s "$keyring" ]; then
	keyring=$work/debian.pgp
	keypkg=pool/main/d/debian-archive-keyring/debian-archive-keyring_2025.1_all.deb
	fetch -qo "$work/keys.deb" "$mirror/$keypkg" 9>&- ||
	    fail 'could not fetch the Debian archive keyring'
	[ "$(sha256 -q "$work/keys.deb")" = 9ea7778e443144ca490668737a8ab22dd3e748bb99e805e22ec055abeb3c7fac ] ||
	    fail 'unexpected Debian keyring package'
	tar -xOf "$work/keys.deb" data.tar.xz > "$work/keys.txz"
	tar -xOf "$work/keys.txz" ./usr/share/keyrings/debian-archive-keyring.pgp > "$keyring"
	[ -s "$keyring" ] || fail 'missing Debian keyring'
fi
# debootstrap 1.0.144 checks for gpgv2 when parsing --keyring but calls
# gpgv to verify the Release file. The FreeBSD package installs gpgv.
if ! command -v gpgv2 >/dev/null; then
	ln -s "$(command -v gpgv)" "$work/gpgv2"
fi
# WITHOUT_TOOLCHAIN systems have bsdtar but no ar. Only the two
# read-only operations used by the FreeBSD debootstrap extractor are needed.
if ! command -v ar >/dev/null; then
	cat > "$work/ar" <<'AR'
#!/bin/sh
case "$1:$#" in
-t:2) exec /usr/bin/tar -tf "$2" ;;
-p:3) exec /usr/bin/tar -xOf "$2" "$3" ;;
*) exit 64 ;;
esac
AR
	chmod 0500 "$work/ar"
fi
PATH="$work:$PATH"
sysrc linux_enable=YES >/dev/null
service linux onestart 9>&-
stage=$(mktemp -d "$base/$name.incomplete.XXXXXX")
chmod 0755 "$stage"
# Debootstrap verifies the Debian repository signatures and package hashes.
# Preserve an interrupted bootstrap for inspection and safe recovery.
printf 'Bootstrapping Debian %s in %s\n' "$suite" "$stage"
/usr/local/sbin/debootstrap --force-check-sig --keyring="$keyring" \
    --variant=minbase "$suite" "$stage" "$mirror" 9>&- ||
    fail "bootstrap incomplete at $stage"
mkdir -p "$stage/dev" "$stage/proc" "$stage/sys"
# An isolated VNET can use a numeric mirror without a host resolver.
rm -f "$stage/etc/resolv.conf"
if [ -r /etc/resolv.conf ]; then
	install -m 0644 /etc/resolv.conf "$stage/etc/resolv.conf"
else
	install -m 0644 /dev/null "$stage/etc/resolv.conf"
fi
# Create the guest account using the Linux ABI. No host home directories are shared.
chroot "$stage" /usr/sbin/useradd -m -u "$uid" -s /bin/bash "$user" 9>&-
config=$(mktemp "/etc/jail.conf.d/$name.XXXXXX")
cat > "$config" <<JAIL
$name {
    path = "$root";
    host.hostname = "$name";
    persist;
    $network
    devfs_ruleset = 4;
    mount += "devfs $root/dev devfs rw,ruleset=4 0 0";
    mount += "fdescfs $root/dev/fd fdescfs rw,linrdlnk 0 0";
    mount += "tmpfs $root/dev/shm tmpfs rw,mode=1777,size=1g 0 0";
    mount += "linprocfs $root/proc linprocfs rw 0 0";
    mount += "linsysfs $root/sys linsysfs rw 0 0";
    exec.start = "/bin/true";
    exec.stop = "/bin/true";
}
JAIL
chmod 0644 "$config"
if ! mv "$stage" "$root"; then
	rm -f "$config"
	fail "could not publish userland at $root"
fi
if ! mv "$config" "$conf"; then
	mv "$root" "$stage" || fail "userland is at $root. Publish $config manually"
	rm -f "$config"
	fail "could not publish jail configuration. Userland is at $stage"
fi
