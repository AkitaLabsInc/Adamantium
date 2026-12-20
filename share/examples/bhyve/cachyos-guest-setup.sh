#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Run inside the CachyOS gaming VM after installing its GPU driver.
set -eu
[ "$(uname -s)" = Linux ] && [ -r /etc/os-release ] &&
    grep -q '^ID=cachyos$' /etc/os-release ||
    { echo 'Run this in the installed CachyOS guest.' >&2; exit 1; }
[ "$(id -u)" -eq 0 ] || { echo 'Run as root in the guest.' >&2; exit 1; }
pacman -Syu --needed cachyos-gaming-meta cachyos-gaming-applications \
    vulkan-tools pciutils usbutils fio iperf3
printf '\nGuest graphics and PCI devices\n'
lspci -nnk
if command -v nvidia-smi >/dev/null 2>&1; then
	nvidia-smi
fi
printf '\nCPU topology\n'
lscpu
printf '\nRun vulkaninfo --summary and MangoHud inside the guest desktop session.\n'
