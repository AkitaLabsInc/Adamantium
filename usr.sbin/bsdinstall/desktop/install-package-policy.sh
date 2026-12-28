#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Configure an installed Adamantium system after package installation.
set -eu
umask 022

fail()
{
	echo "Adamantium package policy: $*" >&2
	exit 1
}

[ "$#" -ge 1 ] && [ "$#" -le 2 ] || fail 'usage: install-package-policy.sh /target/root [workstation|core]'
profile=${2-workstation}
case "$profile" in workstation|core) ;; *) fail 'unknown edition' ;; esac
case "$1" in
/*) target=${1%/} ;;
*) fail 'target must be an absolute path' ;;
esac
assets=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
stamp="$target/usr/share/misc/adamantium-release"
[ -r "$stamp" ] && read -r version channel build base osreldate arch ports branch commit extra < "$stamp" &&
    [ -n "$commit" ] && [ -z "$extra" ] || fail 'missing or invalid Adamantium release stamp'
case "$branch" in
latest|quarterly) ;;
*) fail 'unsupported Ports package branch' ;;
esac

etc="$target/usr/local/etc"
edition=adamantium/edition
override=pkg/repos/zz-Adamantium.conf
catalog=adamantium/ports/FreeBSD.conf
rule=polkit-1/rules.d/10-adamantium-packages.rules
tmp=$(mktemp -d "${TMPDIR:-/tmp}/adamantium-packages.XXXXXXXX")
trap 'rm -rf "$tmp"' EXIT
trap 'exit 1' HUP INT TERM

# Keep the vendor file and the administrator's other repositories intact.
cat > "$tmp/${override##*/}" <<'EOF'
# Adamantium supplies the base system and matching kernel modules.
FreeBSD-ports: { enabled: no }
FreeBSD-base: { enabled: no }
FreeBSD-ports-kmods: { enabled: no }
EOF

printf '%s\n' "$profile" > "$tmp/edition"

# Use pkg -R with this directory to isolate app transactions from
# other repositories configured for the administrator's command line.
cat > "$tmp/${catalog##*/}" <<EOF
FreeBSD-ports: {
  url: "pkg+https://pkg.FreeBSD.org/\${ABI}/$branch",
  mirror_type: "srv",
  signature_type: "fingerprints",
  fingerprints: "/usr/share/keys/pkg",
  enabled: yes
}
EOF
install -m 0644 "$assets/adamantium-packages.rules" "$tmp/${rule##*/}"

# Check every destination before writing. Never replace a local policy or
# install through a redirected configuration directory in a staged root.
for dir in "$target/usr" "$target/usr/local" "$etc" "$etc/pkg" "$etc/pkg/repos" \
    "$etc/adamantium" "$etc/adamantium/ports" "$etc/polkit-1" "$etc/polkit-1/rules.d"; do
	[ ! -L "$dir" ] || fail "refusing symbolic link $dir"
done
for file in "$etc/adamantium/ports/"*.conf; do
	[ "$file" = "$etc/$catalog" ] || { [ ! -e "$file" ] && [ ! -L "$file" ]; } ||
	    fail "unexpected repository configuration in the Workstation directory at $file"
done
# Only migrate known R22/R23 defaults. Preserve administrator edits.
previous=222b061c9031ef9a7353965fa176799bb2b48e43a8dd9dfcbbae4f627b34f9d7
sed '/^FreeBSD-ports:/d' "$tmp/${override##*/}" > "$tmp/old-override"
for path in "$edition" "$override" "$catalog" "$rule"; do
	file="$etc/$path"
	[ ! -L "$file" ] || fail "refusing symbolic link $file"
	if [ -e "$file" ]; then
		if [ -f "$file" ] && {
		    { [ "$path" = "$rule" ] && [ "$(sha256sum < "$file" | awk '{print $1}')" = "$previous" ]; } ||
		    { [ "$path" = "$override" ] && cmp -s "$tmp/old-override" "$file"; }
		}; then
			: > "$tmp/migrate-${path##*/}"
			continue
		fi
		[ -f "$file" ] && cmp -s "$tmp/${path##*/}" "$file" ||
		    fail "preserved local configuration at $file, review it before reinstalling"
	fi
done
for path in "$edition" "$override" "$catalog" "$rule"; do
	mkdir -p "$etc/${path%/*}"
	if [ -f "$tmp/migrate-${path##*/}" ]; then
		new=$(mktemp "$etc/${path%/*}/.adamantium.XXXXXXXX")
		install -m 0644 "$tmp/${path##*/}" "$new"
		mv -f "$new" "$etc/$path"
	elif [ ! -e "$etc/$path" ]; then
		install -m 0644 "$tmp/${path##*/}" "$etc/$path"
	fi
done
