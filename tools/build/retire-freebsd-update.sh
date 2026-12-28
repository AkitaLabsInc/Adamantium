#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Remove only the unmodified updater shipped by previous Adamantium images.
set -eu
[ "$#" -eq 2 ] && [ -n "$1" ] || exit 1
root=${1%/}
updater="$root/usr/sbin/freebsd-update"
if [ ! -e "$updater" ] && [ ! -L "$updater" ]; then
	exit 0
fi
if [ -L "$root/usr" ] || [ -L "$root/usr/sbin" ] || [ -L "$updater" ] ||
    [ ! -f "$updater" ] || ! cmp -s "$2" "$updater"; then
	echo "Preserved unexpected $updater. Review it and move it aside before installing Adamantium." >&2
	exit 1
fi
rm "$updater"
