<p align="center">
  <img src="logos/Adamantium-Architectural-A-Hypervisor-Logo.png" alt="Adamantium" width="480">
</p>

# Adamantium

Adamantium is a FreeBSD-derived bhyve host with a headless Core profile
and an optional integrated Workstation desktop.

Run Plasma, ZFS, jails and daily applications on Adamantium. Use bhyve for
guests that need their own kernel or hardware drivers. For gaming, run
CachyOS, the NVIDIA driver, Steam and Proton **inside the Linux guest**.
Keep a working display, keyboard and network connection on the host.

The [Adamantium roadmap](ADAMANTIUM.md) covers Workstation, headless
[Core](usr.sbin/bsdinstall/desktop/README.md#headless-core) and a future
Edge profile. Current source includes [Adamantium Control](usr.sbin/bsdinstall/desktop/README.md#adamantium-control)
for host inventory, placement previews, guest management and staged
ZFS package updates. These additions postdate R11. The
[performance targets](usr.sbin/bsdinstall/desktop/PERFORMANCE.md#proposed-adamantium-targets)
define how to evaluate the design. The current development tree remains
FreeBSD 16.0-CURRENT.

The [engineering phase reconciliation](tools/adamantium/ROADMAP.md)
tracks the proposed Core-first release gates against this checkout.
The [FreeBSD 15.2 candidate baseline](tools/adamantium/RELEASE_BASE.md)
records authenticated release inputs, a tested Core installation and a
native VMM module backport that resolves the nested CachyOS startup fault.
Integrating the full development delta and qualifying physical hardware
remain release gates.
The [logo and loader kits](logos/README.md) use the corrected product identity.

**Testing status · December 22, 2026.** R11 is an amd64 test image for
disposable machines. **Do not install R9 or the R10 draft.** R9 can erase
an unrelated imported ZFS pool. R10 broke desktop D-Bus activation.
The [validation record](tools/regression/bsdinstall/VALIDATION.md) separates
the test image, subsequent source changes and physical tests still due.
Existing installations can use the [Plasma LTS logout workaround](usr.sbin/bsdinstall/desktop/README.md#plasma-lts-logout-on-r11)
and [portal upgrade instructions](usr.sbin/bsdinstall/desktop/README.md#desktop-portal-updates).
The [experimental NVIDIA module work](tools/tools/nvidia-witness/README.md)
applies to host displays. Reserve a dedicated guest GPU for `ppt`.

## Getting started

1. [Build or check the workstation media](usr.sbin/bsdinstall/desktop/README.md#workstation-test-installation-media).
   Use the matching source revisions for verification. Disconnect unrelated
   drives and confirm the target before erasing it.
2. [Install the desktop](usr.sbin/bsdinstall/desktop/README.md#installation).
   Select the **host** graphics adapter. Use Plasma LTS with X11 for a
   generic virtual display. Create a non-root user and remove the installer
   before first boot.
3. [Check the first login](usr.sbin/bsdinstall/desktop/README.md#first-boot).
   Verify audio, network connectivity, authorization and the VM controls
   before changing device ownership.
4. [Prepare a guest](share/examples/bhyve/README.profile). Start with virtual
   devices. Verify guest shutdown and basic networking before assigning a
   separate GPU or USB controller.

## Workstation guide

| Task | Start here |
| --- | --- |
| Set up a headless host or try a ZFS upgrade | [Core installation](usr.sbin/bsdinstall/desktop/README.md#headless-core) and [boot environment recovery](usr.sbin/bsdinstall/desktop/README.md#transactional-ports-updates) |
| Manage guests from Plasma | [VM Center and the viewer](usr.sbin/bsdinstall/desktop/README.md#vm-center-and-guest-display) and the [companion vm-bhyve manager](https://github.com/sh4un-dot-com/vm-bhyve) |
| Plan CPU placement, wired memory and ZFS caching | [Resource placement](usr.sbin/bsdinstall/desktop/README.md#high-performance-guests-and-resource-placement) and [guest memory policy](usr.sbin/bsdinstall/desktop/README.md#automatic-guest-memory-management) |
| Configure Wi-Fi, Bluetooth and radio gateways | [Wireless guide](usr.sbin/bsdinstall/desktop/README.md#wireless-and-mesh-communications) |
| Run Linux applications and services | [LinuxBox and jails](usr.sbin/bsdinstall/desktop/README.md#linuxbox) |
| Test sleep, storage and recovery | [Power and disks](usr.sbin/bsdinstall/desktop/README.md#power-networking-and-disks) |
| Reproduce installer and guest tests | [Regression guide](tools/regression/bsdinstall/README.md) and [Linux kernel smoke test](tools/regression/vmm/linux-smoke/README.md) |
| Compare performance and track gaps | [Measurements](usr.sbin/bsdinstall/desktop/PERFORMANCE.md) and [engineering checklist](usr.sbin/bsdinstall/desktop/TODO.md) |

## What the tests establish

The R11 installer booted with BIOS and UEFI under QEMU/KVM. Separate
installations exercised GPT/UFS and ZFS, offline package installation,
Plasma LTS login, PipeWire, sudo and the VM manager. The installed FreeBSD
VMM booted a minimal CachyOS kernel and exercised storage, TAP multiqueue,
NUMA placement and memory reclamation.

A VM boot cannot establish native gaming latency. Physical GPU reset and
passthrough, VR, accelerated Venus scanout, wireless interoperability and
repeatable hardware sleep and recovery still need testing. The source tree
includes experimental features. Check the running host with
`vm desktop features -T` when the companion manager is installed.

## Source tree

This is the top level of the Adamantium source tree. The kernel, userland,
package ABI and `uname` remain FreeBSD so ports, packages and existing
hosts keep working. Copyright notices and upstream licence text stay
with their authors.

For copyright information, please see [the file COPYRIGHT](COPYRIGHT) in this directory.
Additional copyright information also exists for some sources in this tree - please see the specific source directories for more information.

The Makefile in this directory supports a number of targets for building components (or all) of the source tree.
See build(7), config(8), the [FreeBSD handbook on building userland](https://docs.freebsd.org/en/books/handbook/cutting-edge/#makeworld), and the [handbook for kernels](https://docs.freebsd.org/en/books/handbook/kernelconfig/) for more information, including setting make(1) variables.

For the CPU architectures and platforms supported by the FreeBSD base, see the [FreeBSD Platforms page](https://www.freebsd.org/platforms/).

Adamantium installation media is built from this tree. Upstream FreeBSD images remain at the [FreeBSD release page](https://download.freebsd.org/ftp/releases/ISO-IMAGES/).

## Source roadmap
| Directory | Description |
| --------- | ----------- |
| bin | System/user commands. |
| cddl | Source code for third-party software under the Common Development and Distribution License. |
| contrib | Source code for third-party software. |
| crypto | Source code for cryptographic libraries and commands (see [crypto/README](crypto/README)). |
| etc | Template files for /etc. |
| include | System include files. |
| kerberos5 | Build system for Kerberos 5 (Heimdal). |
| krb5 | Build system for Kerberos 5 (MIT). |
| lib | System libraries. |
| libexec | System commands intended to be executed by other commands or daemons. |
| packages | Base system packages. |
| release | Makefiles and scripts used for building releases and VM images. |
| rescue | Build system for statically linked /rescue commands. |
| sbin | System commands. |
| secure | Build system for cryptographic libraries and commands (excluding Kerberos). |
| share | Shared resources. |
| stand | Boot loader sources. |
| sys | Kernel sources (see [sys/README.md](sys/README.md)). |
| targets | Support for experimental `DIRDEPS_BUILD` |
| tests | Tests which can be run by Kyua.  See [tests/README](tests/README) for additional information. |
| tools | Ancillary utilities and tests (not included in the build). |
| usr.bin | User commands. |
| usr.sbin | System administration commands. |

For information on synchronizing this tree with upstream FreeBSD development branches, see the [FreeBSD Handbook](https://docs.freebsd.org/en/books/handbook/cutting-edge/#current-stable).
