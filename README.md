# FreeBSD workstation and virtualization host

This fork develops FreeBSD as a bare-metal workstation and low-latency bhyve
host. The native desktop, jails, ZFS and system services provide the daily
working environment. Dedicated Linux guests provide the complete Linux kernel,
GPU drivers, Steam, Proton, development tooling, and radio stacks. CachyOS is
the gaming target, with Fedora, Debian, Windows and OpenBSD also supported by
the prepared-guest profile workflow.

## Modernization

| Area | Implementation |
| --- | --- |
| GPU and devices | Journalled PCI ownership, selected PCIe link resets, Resizable BAR reporting, IOMMU large pages, interrupt placement and dedicated USB-controller assignment |
| Guest performance | Modern VirtIO block, input, network and console, parallel storage queues, direct TAP reception, bounded netmap TX batching, physical-core placement and wired memory admission |
| Guest display | Native VM Center with local RFB console, guest lifecycle controls, fullscreen input, hardware-stream settings for Moonlight/Sunshine, jail inventory and host metrics |
| Shared memory | Optional IVSHMEM-compatible BAR backed by private VMM memory, allocated within host memory admission |
| Storage | ZFS snapshots and boot environments, read working-set learning and ARC warming, file-backed disk and firmware-variable locks, profile storage and network reservations |
| Desktop | Plasma, dark interface, sudo, PipeWire, WirePlumber, Vulkan, GEOM Disk Manager, Wi-Fi recovery and Bluetooth LE discovery |
| Linux applications | LinuxBox with Linux ABI, Debian Linux jails, on-demand SSH/VM application launch and package-manager integration |
| Communications | Independently assignable wireless and USB radio profiles, Wireshark, MeshCore, Meshtastic, Reticulum and Linux radio gateway integration |

## Getting started

- [Desktop installation and workstation guide](usr.sbin/bsdinstall/desktop/README.md)
- [Bhyve profiles, GPU streaming, shared memory and performance measurement](share/examples/bhyve/README.profile)
- [Implementation and hardware acceptance checklist](usr.sbin/bsdinstall/desktop/TODO.md)

The source-built base and VMM are developed together. AMD64 cross-builds and
synthetic protocol, queue and recovery tests cover the new implementation.
Production acceptance for the target NVIDIA GPU, USB controllers, specific
Wi-Fi/Bluetooth hardware, guest drivers, streaming, and suspend/resume requires
the physical FreeBSD workstation and comparison against native Linux performance.
The checklist records that validation separately.

FreeBSD Source:
---------------
This is the top level of the FreeBSD source directory.

FreeBSD is an operating system used to power modern servers, desktops, and embedded platforms.
A large community has continually developed it for more than thirty years.
Its advanced networking, security, and storage features have made FreeBSD the platform of choice for many of the busiest web sites and most pervasive embedded networking and storage devices.

For copyright information, please see [the file COPYRIGHT](COPYRIGHT) in this directory.
Additional copyright information also exists for some sources in this tree - please see the specific source directories for more information.

The Makefile in this directory supports a number of targets for building components (or all) of the FreeBSD source tree.
See build(7), config(8), [FreeBSD handbook on building userland](https://docs.freebsd.org/en/books/handbook/cutting-edge/#makeworld), and [Handbook for kernels](https://docs.freebsd.org/en/books/handbook/kernelconfig/) for more information, including setting make(1) variables.

For information on the CPU architectures and platforms supported by FreeBSD, see the [FreeBSD
website's Platforms page](https://www.freebsd.org/platforms/).

For official FreeBSD bootable images, see the [release page](https://download.freebsd.org/ftp/releases/ISO-IMAGES/).

Source Roadmap:
---------------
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

For information on synchronizing your source tree with one or more of the FreeBSD Project's development branches, please see [FreeBSD Handbook](https://docs.freebsd.org/en/books/handbook/cutting-edge/#current-stable).
