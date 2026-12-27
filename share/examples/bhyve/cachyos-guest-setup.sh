#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Run inside the CachyOS gaming VM after installing its GPU driver.
set -eu
[ "$(uname -s)" = Linux ] && [ -r /etc/os-release ] &&
    grep -q '^ID=cachyos$' /etc/os-release ||
    { echo 'Run this in the installed CachyOS guest.' >&2; exit 1; }
[ "$(id -u)" -eq 0 ] || { echo 'Run as root in the guest.' >&2; exit 1; }
pacman -Syu --needed cachyos-gaming-meta cachyos-gaming-applications \
    vulkan-tools pciutils usbutils fio iperf3 qemu-guest-agent
examples=$(CDPATH= cd "$(dirname "$0")" && pwd)
if [ -r "$examples/cachyos-game.sh" ]; then
    install -D -m 0755 "$examples/cachyos-game.sh" /usr/local/bin/adamantium-game
    printf 'Run adamantium-game check as the guest desktop user.\n'
else
    printf 'Copy cachyos-game.sh beside this script for the optional Adamantium game launcher.\n'
fi
if [ -e /dev/virtio-ports/org.qemu.guest_agent.0 ]; then
	systemctl start qemu-guest-agent.service
else
	printf 'Enable agent=managed in the FreeBSD VM profile and restart the guest.\n'
fi
if pacman -Si sunshine >/dev/null 2>&1; then
	pacman -S --needed sunshine
	printf 'Start Sunshine as the guest desktop user with systemctl --user --now enable sunshine.service.\n'
else
	printf 'For GPU streaming, install Sunshine from the configured distribution or official repository.\n'
	printf 'https://docs.lizardbyte.dev/projects/sunshine/latest/md_docs_2getting__started.html\n'
fi
printf '\nGuest graphics and PCI devices\n'
lspci -nnk
if command -v nvidia-smi >/dev/null 2>&1; then
	nvidia-smi
fi
printf '\nCPU topology\n'
lscpu
printf '\nUse vulkaninfo --summary and MangoHud inside the guest desktop session.\n'
