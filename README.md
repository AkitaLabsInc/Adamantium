<p align="center">
  <img src="logos/Adamantium-Architectural-A-Hypervisor-Logo.png" alt="Adamantium" width="480">
</p>

# Adamantium

Akita Labs Inc. publishes Adamantium. **Workstation is the flagship
and the default interactive install.**
The current private amd64 preview is **R38** (0.1.0-dev.38).
Open the [offline help guide](usr.sbin/bsdinstall/desktop/HELP.md) or
press **F1** in Workstation Settings for the current topic.

Workstation runs KDE Plasma directly on your hardware. New accounts start with
Adamantium Original and the Veil wallpaper. Choose from [ten desktop
themes and five icon styles](usr.sbin/bsdinstall/desktop/README.md#appearance) in
**Workstation Settings → Appearance**. Try the [optional Akita Labs
apps](usr.sbin/bsdinstall/desktop/README.md#akita-labs-applications) offline
under the [Adamantium evaluation license](usr.sbin/bsdinstall/desktop/AKITA-EVALUATION.txt).
Open VM Center to start a guest in a desktop window. For Steam and Proton,
you can give a CachyOS guest a dedicated NVIDIA GPU and USB controller
while keeping your display and keyboard on the host.

[Adamantium Core](usr.sbin/bsdinstall/desktop/README.md#headless-core)
is the server edition for headless systems. Both editions run guests
under bhyve and keep ZFS, jails and networking on the host.

The kernel reports FreeBSD. Adamantium uses the FreeBSD package ABI and
provides its own loader, installer, login screen and host tools. Both
editions keep application installs separate from system updates. The project page is
[akitalabsinc.github.io/Adamantium](https://akitalabsinc.github.io/Adamantium/).
Source is at [AkitaLabsInc/Adamantium](https://github.com/AkitaLabsInc/Adamantium).

[![Adamantium Workstation with the application launcher open above the floating dock](docs/images/workstation.png)](docs/images/workstation.png)

[Appearance gallery](docs/images/appearance.png) ·
[Onyx desktop](docs/images/onyx.png) ·
[Icon styles](docs/images/icons.png) ·
[Sign-in screen](docs/images/login.png) ·
[Control Center](docs/images/control-center.png) ·
[Hardware and Linux checks](docs/images/hardware.png) (R25 with updated source)

### A window for each guest

Press **Meta + Space** and search for
[Quick Launch](usr.sbin/bsdinstall/desktop/README.md#quick-launch-and-workspaces).
Open a recent VM or Linux app, pin it to the dock, or create a fresh
cloud guest with **Open a Clean Copy**. Choose **Tile Running VMs** to
bring running displays together. Use **••• → Save Workspace** in a
guest window to remember the arrangement. Closing a display leaves the
guest running. Restoring the workspace opens only guests already running.

[![Atlas and Boreal running CachyOS side by side on Adamantium](docs/images/virtual-machines.png)](docs/images/virtual-machines.png)

[See Quick Launch](docs/images/quick-launch.png) ·
[Set up guest displays](usr.sbin/bsdinstall/desktop/README.md#using-several-displays) ·
[Read the measurements](usr.sbin/bsdinstall/desktop/PERFORMANCE.md#two-tiled-displays)

### Linux apps in Plasma

In the development build, choose **Quick Launch → Add Linux App** to
add a trusted x86-64 Type 2 AppImage or select a Flatpak installed in a
Linux VM. Both appear in search, Continue Working and Pin to Dock.
[Set up Linux apps](usr.sbin/bsdinstall/desktop/README.md#appimages-and-flatpaks)
before opening a file.

[![Ember running through the Linux ABI and Tide forwarded from a Debian VM](docs/images/linux-apps.png)](docs/images/linux-apps.png)

Ember and Tide are two test applications running side by side. Ember runs
locally as the desktop user. Tide keeps its Flatpak sandbox inside Debian.

### Applications and updates

**System releases.** Open [Workstation Settings](docs/images/workstation-settings.png)
and choose **System → Adamantium Updates**. The [About this System](docs/images/about.png)
page shows your edition, version, build and [release channel](tools/adamantium/RELEASING.md#system-release-notices).

At a terminal, both Workstation and Core accept `adam` and its long form
`adamantium`. Run `adam update` to check for official releases matching
your edition, architecture and channel (Preview, Candidate or Stable).
Run `adam upgrade` to see the upgrade instructions.
Both commands leave the system unchanged. Follow the release instructions
and use verified Adamantium media to upgrade.

[![Discover showing the Preview channel release check, App updates and the application catalog](docs/images/discover.png)](docs/images/discover.png)

These views come from an R23 Workstation VM running updated source.
The original R23 image predates these changes.

**App installs.** Open [Discover](usr.sbin/bsdinstall/desktop/README.md#discover-and-adamantium-updates)
and choose **Install…** for the app you want. On either edition, you can
also run `sudo adam apps install APP` with its package name. The installer
checks files and dependencies, then registers only the app you selected.
Run `adam apps list` to see registered apps. Both editions disable the
general FreeBSD package repositories by default. Apps come from an
isolated, signed Ports catalog. Core also supports a signed local catalog.

**App updates.** Choose **Review app updates** in Workstation Settings
or run `sudo adam apps update`. Only newly registered, independent
apps qualify. Bundled software, dependencies and older unregistered apps
wait for [reviewed Adamantium releases](tools/adamantium/RELEASING.md#bring-in-upstream-changes)
alongside Plasma, KDE Frameworks, Wi-Fi drivers, bhyve and ZFS.

On supported ZFS installations, choose **Update apps…** or run
`sudo adam apps upgrade` to [stage eligible updates](usr.sbin/bsdinstall/desktop/README.md#transactional-ports-updates)
in a separate boot environment. Try it for one boot and check the desktop,
network and guests before confirming. Restarting an unconfirmed trial
returns to the previous default. Run `sudo adam apps status` to see
the active environment. Use `sudo adam apps trial NAME` to schedule
one boot and `sudo adam apps confirm NAME` from the trial to keep it.
`sudo adam apps rollback NAME` restores the previous boot default.

### Everyday controls

| Task | Open in Workstation Settings |
| --- | --- |
| Inspect apps, processes and performance history | System → System Monitor |
| Start a guest or manage a jail | System → Virtual Machines or System → Jails |
| Check link speed, traffic, Wi-Fi, Bluetooth or BLE | Network & Bluetooth |
| Check the output, microphone or PipeWire buffer | Sound |
| Scrub a pool, snapshot a dataset or try an app update | Adamantium Control |
| Check GPU, firmware and USB ownership | Hardware |

Use **Ctrl+F** to find controls and **F5** to refresh. In a terminal,
`adam --help` covers system and app management. `desktopctl help`
lists device, audio and guest commands.

## Notable features

- **A host-first hybrid architecture.** The host keeps the display,
  keyboard, network and recovery path while a guest takes a qualified GPU
  and USB controller.
- **Hardware-aware guest placement.** Adamantium plans around physical
  cores, IRQ masks, cache groups, NUMA memory, PCI locality and available
  ZFS ARC headroom.
- **One management model.** Plasma and `adamantiumctl` call the same local
  commands, so desktop and console administration stay on the machine.
- **Native, compatible and full workloads.** FreeBSD services run in jails,
  LinuxBox provides compatible Linux userland programs, and bhyve guests
  supply a separate kernel or GPU driver when needed.
- **A modern desktop with a fallback.** Plasma 6 uses Wayland on qualified
  graphics hardware, with Plasma LTS on X11 for generic framebuffers.
  Workstation includes the Adamantium theme gallery and
  [System Settings for networking, printing, cameras and removable storage](usr.sbin/bsdinstall/desktop/README.md#devices-and-connections-in-system-settings).
  [VPN & DNS](usr.sbin/bsdinstall/desktop/README.md#vpn-and-encrypted-dns)
  manages WireGuard, certificate-based OpenVPN and encrypted DNS. The
  same controls are available through `adam network`.
  [System Monitor](docs/images/system-monitor.png) groups windows and
  their child processes and charts [available sensors](docs/images/system-monitor-history.png).
  The [VM installer catalogue](usr.sbin/bsdinstall/desktop/README.md#installing-linux-guests)
  includes Alpine Linux, Fedora Silverblue, Nobara and experimental SteamOS recovery.
- **Updated radios and hardware passthrough.** Modern Wi-Fi modes, enterprise
  authentication, Bluetooth/BLE firmware discovery and audio support are
  integrated. Qualified PCI GPUs and dedicated USB controllers can pass
  through to guests, with host recovery and device ownership preserved.
- **Modernized virtual I/O.** The bhyve virtio network and block devices
  support opt-in multiqueue for workloads that benefit from parallel
  queues.

## Workstation and Core

**Workstation** includes Plasma 6 and
[Adamantium Control](usr.sbin/bsdinstall/desktop/README.md#adamantium-control)
for hardware inventory, placement and guest launch. Use Wayland on
supported graphics hardware or Plasma LTS on X11 for a generic framebuffer.

**Core** runs without a display manager. Manage a headless server from
the console using the same guest definitions and `adamantiumctl` commands
as Workstation. Both editions support ZFS boot environments for recovery.

Both install from the same media. An Edge profile for a named board
waits on a reference device.

## How the machine is split

Jails run FreeBSD services. LinuxBox runs Linux programs that can live
in a userland. A full guest is for a different kernel, a GPU driver, or
a game runtime.

Adamantium Control reads the box before it places a guest: physical
cores, IRQ masks, cache groups, NUMA, which PCI devices sit next to
which CPUs, and how much RAM ZFS is allowed to keep. Plasma and
`adamantiumctl` call the same local commands. Administration stays on
the machine. There is no network service for it.

Give a PCI device to a guest after the host can reach a screen, an
input device and the network without that device.

## Download and install

**R38 is an internal preview for isolated tests.** The local build
includes a private NVIDIA package. Keep it on the test host. R9, R10
and R24 are withdrawn. Use a disposable VM or spare machine with a
blank target disk. Keep a verified backup of anything you need.

Get the source from [AkitaLabsInc/Adamantium](https://github.com/AkitaLabsInc/Adamantium).
Check the [release mapping](tools/adamantium/RELEASING.md) and
`share/misc/adamantium-release` in your checkout before building.

```sh
git clone https://github.com/AkitaLabsInc/Adamantium.git
cd Adamantium
python3 tools/adamantium/product_release.py check
```

1. [Build the media](usr.sbin/bsdinstall/desktop/README.md#workstation-test-installation-media)
   from the matching source revision. Unplug every drive that is not
   the target. Read the disk name back before the installer writes it.
2. [Install](usr.sbin/bsdinstall/desktop/README.md#installation).
   Select the graphics adapter that drives the host. Use an Intel iGPU
   for Plasma and leave a separate NVIDIA card for the guest. Choose
   Plasma LTS when the display is virtual or unaccelerated. An NVIDIA
   card as the only host display is still experimental. Create a normal
   user. Remove the install media before the installed system boots.
3. [Sign in](usr.sbin/bsdinstall/desktop/README.md#first-boot) and
   confirm sound, the network and the authorization prompts. Open the
   VM controls after that. Bind a guest GPU to `ppt` only once the host
   console does not depend on it.
4. [Start a guest on virtual devices](share/examples/bhyve/README.profile).
   Shut it down cleanly and check the network. Passthrough is the step
   after that.

See the [validation record](tools/regression/bsdinstall/VALIDATION.md)
for the scope of each preview. Virtual devices cannot qualify physical
GPU reset, Wi-Fi throughput, Bluetooth range, audio latency or sleep.

## Where to go

| You want | Read |
| --- | --- |
| A headless host, or an app update you can undo | [Core](usr.sbin/bsdinstall/desktop/README.md#headless-core) and [ZFS boot environments](usr.sbin/bsdinstall/desktop/README.md#transactional-ports-updates) |
| Guests from the desktop | [VM Center](usr.sbin/bsdinstall/desktop/README.md#vm-center-and-guest-display) and [vm-bhyve](https://github.com/sh4un-dot-com/vm-bhyve) |
| Where the CPUs and the RAM go | [Placement](usr.sbin/bsdinstall/desktop/README.md#high-performance-guests-and-resource-placement) and [guest memory](usr.sbin/bsdinstall/desktop/README.md#automatic-guest-memory-management) |
| Wi-Fi, Bluetooth and radios | [Wireless](usr.sbin/bsdinstall/desktop/README.md#wireless-and-mesh-communications) |
| Linux programs on the host | [LinuxBox and jails](usr.sbin/bsdinstall/desktop/README.md#linuxbox) |
| Sleep, disks and recovery | [Power and disks](usr.sbin/bsdinstall/desktop/README.md#power-networking-and-disks) |
| Rebuild the installer and guest tests | [Regression guide](tools/regression/bsdinstall/README.md) and the [Linux kernel smoke test](tools/regression/vmm/linux-smoke/README.md) |
| Numbers, and the open engineering list | [Performance](usr.sbin/bsdinstall/desktop/PERFORMANCE.md) and the [checklist](usr.sbin/bsdinstall/desktop/TODO.md) |
| The product plan | [Adamantium](ADAMANTIUM.md) |
| The boot screen and the logos | [Artwork](logos/README.md) |

## Source

This is the Adamantium source tree. Development tracks FreeBSD
16.0-CURRENT. Original Adamantium work is copyright Akita Labs Inc.
under the 2-clause BSD terms in [LICENSE](LICENSE). The FreeBSD
compilation is copyright The FreeBSD Project. The 4.4BSD material is
copyright The Regents of the University of California. Both of those
terms are in [COPYRIGHT](COPYRIGHT). Other directories keep the
licence notices shipped with their files. Contributions are described
in [CONTRIBUTING.md](CONTRIBUTING.md).

The Makefile here builds the world, the kernel, or a part of either.
See build(7), config(8), the
[handbook on building userland](https://docs.freebsd.org/en/books/handbook/cutting-edge/#makeworld)
and the
[handbook on kernels](https://docs.freebsd.org/en/books/handbook/kernelconfig/).
Architectures supported by the FreeBSD base are on the
[FreeBSD Platforms page](https://www.freebsd.org/platforms/).

Adamantium installation media is built from this tree. Upstream FreeBSD
images stay on the
[FreeBSD release page](https://download.freebsd.org/ftp/releases/ISO-IMAGES/).
To take updates from FreeBSD main, follow the handbook section on
[CURRENT and STABLE](https://docs.freebsd.org/en/books/handbook/cutting-edge/#current-stable).

| Directory | Description |
| --- | --- |
| bin | System and user commands. |
| cddl | Third-party software under the Common Development and Distribution License. |
| contrib | Third-party software. |
| crypto | Cryptographic libraries and commands (see [crypto/README](crypto/README)). |
| etc | Template files for /etc. |
| include | System include files. |
| kerberos5 | Build system for Kerberos 5 (Heimdal). |
| krb5 | Build system for Kerberos 5 (MIT). |
| lib | System libraries. |
| libexec | Commands meant to be run by other commands or daemons. |
| packages | Base system packages. |
| release | Makefiles and scripts for releases and VM images. |
| rescue | Build system for the statically linked /rescue commands. |
| sbin | System commands. |
| secure | Build system for cryptographic libraries and commands, excluding Kerberos. |
| share | Shared resources. |
| stand | Boot loader sources. |
| sys | Kernel sources (see [sys/README.md](sys/README.md)). |
| targets | Support for the experimental `DIRDEPS_BUILD`. |
| tests | Tests run by Kyua. See [tests/README](tests/README). |
| tools | Utilities and tests that are not part of the build. |
| usr.bin | User commands. |
| usr.sbin | System administration commands. |
