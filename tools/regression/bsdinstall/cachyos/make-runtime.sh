#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-2-Clause
# Build private offline test media. Do not include a Steam home or credentials.
set -euo pipefail
umask 077
if [[ $# != 4 || $EUID == 0 || -e $4 || -L $4 ]]; then
    echo "usage: $0 proton-directory steam-client-executable frames.exe new.iso" >&2
    exit 1
fi
[[ -x "$1/files/bin/wine" && -x "$2" && -s "$3" ]]
paths=()
for file in version proton filelock.py; do
    [[ -f "$1/$file" && ! -L "$1/$file" ]]
    paths+=("proton/$file=$1/$file")
done
xorriso -as mkisofs -quiet -r -V RUNTIME -o "$4" -graft-points \
    "proton/files=$1/files" "steam=$2" "frames.exe=$3" "${paths[@]}"
