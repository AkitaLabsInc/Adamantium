#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-2-Clause
# Use the Wine headers and import libraries packaged by CachyOS.
set -euo pipefail
if [[ $# != 1 || -e $1 || -L $1 ]]; then
    echo "usage: $0 new-frames.exe" >&2
    exit 1
fi
here=$(cd -- "$(dirname -- "$0")" && pwd)
# The test starts the PE without arguments. Use a tiny startup stub since
# the Wine SDK does not supply the MinGW CRT initialization sections.
clang --target=x86_64-w64-windows-gnu -fuse-ld=lld -O2 \
    -isystem /usr/include/wine/msvcrt -isystem /usr/include/wine/windows \
    -idirafter /usr/include -L/usr/lib/wine/x86_64-windows -nostdlib \
    "$here/../vulkan_frames.c" -x c - -lvulkan-1 -lucrtbase -lkernel32 -o "$1" <<'START'
#include <stdlib.h>
extern int main(int, char **);
void mainCRTStartup(void)
{
    char *argv[] = {"frames.exe", NULL};
    exit(main(1, argv));
}
START
