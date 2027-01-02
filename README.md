<p align="center">
  <img src="logos/Adamantium-Architectural-A-Hypervisor-Logo.png" alt="Adamantium" width="300">
</p>

# Adamantium

Adamantium is a FreeBSD-based operating system from
[Akita Labs Inc.](#about-akita-labs-inc). **Workstation** is the flagship
edition and the default installation. It runs KDE Plasma on your hardware.
Open a bhyve virtual machine in a window, run a service in a jail or
use ZFS to return to a previous boot environment.
Choose [Core](#workstation-and-core) for a headless host.

[Project website](https://akitalabsinc.github.io/Adamantium/) ·
[Desktop tour](docs/README.md) ·
[Live migration and snapshots](#live-migration-and-snapshots) ·
[Engineering decisions](docs/ENGINEERING.md) ·
[Workstation and Core guide](usr.sbin/bsdinstall/desktop/README.md) ·
[Offline help](usr.sbin/bsdinstall/desktop/HELP.md) ·
[Validation results](tools/regression/bsdinstall/VALIDATION.md#r42-private-workstation-preview)

**R42 · 0.1.0-dev.42 · amd64 · Private preview**

The [source](#source) is public. The [test ISO](#download-and-install)
is for isolated use on the test host. There is no public R42 download.

R42 fixes a CPU spike when reconnecting to a bhyve serial console,
improves Intel Bluetooth firmware loading and keeps large IPFW tables
matching IPv4 and IPv6 traffic after they grow. It also corrects the
allocation counts in new ZFS images created with `makefs`.

[![Original with the Veil wallpaper, top bar and floating dock](docs/images/desktop.png)](docs/images/desktop.png)

## Live migration and snapshots

**20 live bhyve migrations. All 20 TCP sessions stayed connected.**
In four five-run series, a Linux service moved between nested FreeBSD
hosts while its client kept writing over the same connection. After
shutdown, independent disk checks confirmed **all 1,216 writes**.

| Test series | Sessions kept open | Writes verified | Median longest reply gap | Runs under 1 second |
| --- | ---: | ---: | ---: | ---: |
| [First series](docs/VIRTUALIZATION.md#five-trials-with-a-strict-one-second-limit) | 5/5 | 276 | 838 ms | 3/5 |
| [Receiver timing enabled](docs/VIRTUALIZATION.md#timing-the-receiver) | 5/5 | 278 | 1,252 ms | 0/5 |
| [Default RAM copy](docs/VIRTUALIZATION.md#bulk-ram-restore) | 5/5 | 312 | 1,429 ms | 2/5 |
| [Bulk RAM copy](docs/VIRTUALIZATION.md#bulk-ram-restore) | 5/5 | 350 | 1,473 ms | 0/5 |

In the last two series, bulk copying cut median minor page faults during
RAM restore from 37,477 to 2,078. The client still waited slightly longer
for replies, so bulk copying stays off by default.
[Compare individual runs](https://akitalabsinc.github.io/Adamantium/#migration).

These are **experimental amd64 source builds**. R42 remains a private
desktop preview. Consistent subsecond recovery and testing on separate
physical hosts are still ahead. Guests with PCI passthrough are excluded.

- **[Move less data](docs/VIRTUALIZATION.md#repetition-and-guest-progress-on-a-limited-link).**
  On a 20 Mbit/s link with 40 ms of added round-trip time, Zstandard
  long-distance matching cut traffic by 37.4% in one repeated-data test.
  With unique data it increased traffic slightly.
- **[Capture a running VM](docs/VIRTUALIZATION.md#capture-a-running-guest-locally).**
  The manager checkpoints RAM and devices alongside the disks on ZFS,
  then resumes the original VM once. Tests recovered both disks byte
  for byte into a separate, stopped guest. Independent recovery is disk-only.

[Reproduce the tests](https://github.com/sh4un-dot-com/vm-bhyve/tree/master/tests/migration-lab) ·
[Check guest compatibility](docs/VIRTUALIZATION.md#hardware-compatibility-and-troubleshooting)

## First look

Sign in through [Eclipse](docs/images/login.png). New accounts start with
**Original**, the Veil wallpaper, graphite and copper colors and Studio icons.
Open the [Adamantium menu](docs/images/workstation.png) at the top left or
press **Meta + Space** to find **Workstation Settings**. Press **F1** on
any page for the [offline guide](usr.sbin/bsdinstall/desktop/HELP.md).

- **Check the build.** Open [Workstation Settings → System](docs/images/workstation-settings.png)
  or run `adam version`. Both show the Adamantium version and build number.
- **[Customize the dock](docs/README.md#customize-the-dock).** Right-click a
  running app to pin or unpin it. Drag icons to rearrange them. Falkon sits
  beside the file manager on the default dock. Search, Workstation Settings
  and System Monitor stay in the top bar.
- **Browse the web.** Open [Falkon](usr.sbin/bsdinstall/desktop/README.md#web-browser)
  from the Adamantium menu. [Adamantium Start](docs/images/falkon-start-preview.png)
  defaults to DuckDuckGo.
  Choose Brave Search, Google, Bing or Startpage beside the search field.
  Open [Apps](docs/images/falkon-apps.png) for local tools and Discover,
  [Handbook](docs/images/falkon-handbook.png) for offline help or Bitwarden
  for the web vault. [Falkon over Tor](usr.sbin/bsdinstall/desktop/README.md#falkon-over-tor)
  opens a separate network-isolated window. In the next build, local
  administrators can click **Tor** on Adamantium Start to [start browsing](docs/images/falkon-tor-preview.png)
  in one step. Standard accounts need administrator approval. Use Tor Browser
  for anonymity.
- **Personalize the desktop.** Preview [ten themes](docs/images/appearance.png)
  and [five icon styles](docs/images/icons.png) under **Appearance**.
  Try [Onyx](docs/images/onyx.png) for black and silver. Previewing a
  theme leaves the desktop unchanged until you choose **Apply theme**.
  The next build adds [100 app icons per style](docs/README.md#app-icon-preview)
  with a [side-by-side browser](docs/images/app-icons.png).
- **Try the bundled apps.** The installer leaves all five
  [Akita Labs apps](usr.sbin/bsdinstall/desktop/README.md#akita-labs-applications)
  unchecked. Open [Akita Labs](docs/images/akita-labs.png) to install
  individual apps offline, even after ejecting the ISO. Review the
  [evaluation terms](usr.sbin/bsdinstall/desktop/AKITA-EVALUATION.txt)
  under **Licenses**. The [setup and user manuals](usr.sbin/bsdinstall/desktop/manuals/README.md)
  cover all five apps. The next build includes them in Workstation Settings.

## Everyday controls

| Task | Open in Workstation Settings |
| --- | --- |
| Compare application activity and memory over time | System → [System Monitor](docs/images/system-monitor.png) → [History](docs/images/system-monitor-history.png) |
| Start a guest or manage a jail | System → [Virtual Machines or Jails](docs/images/vm-center.png) |
| Check link speed, transfer rates, Wi-Fi, Bluetooth or BLE | [Network & Bluetooth](docs/images/network.png) |
| Check your output, microphone or PipeWire buffer | [Sound](docs/images/sound.png) |
| Preview guest placement, review ZFS pools or try an app update | [Adamantium Control](docs/images/adamantium-control.png) |
| Check graphics, firmware, USB devices and Linux support | [Hardware](docs/images/hardware.png) |

Use **Ctrl+F** to find controls, **F5** to refresh and **Alt+Left** to go
back. The [Control Center](docs/images/control-center.png) beside the
clock offers quick access to sound, displays and shortcuts. In a terminal,
`adam --help` covers system and app management. `desktopctl help` lists
device, audio and guest commands.

## A window for each guest

Press **Meta + Space** and search for
[Quick Launch](usr.sbin/bsdinstall/desktop/README.md#quick-launch-and-workspaces).
Open a recent VM or Linux app, pin it to the dock, or create a fresh
cloud guest with **Open a Clean Copy**. Choose **Tile Running VMs** to
bring running displays together. Use **••• → Save Workspace** in a
guest window to remember the arrangement. Closing a display leaves the
guest running. Restoring the workspace opens only guests already running.

[![Atlas and Boreal running CachyOS side by side on Adamantium](docs/images/virtual-machines.png)](docs/images/virtual-machines.png)

The guest windows and [Quick Launch](docs/images/quick-launch.png)
screenshots show an earlier demonstration.

[See the current desktop](docs/README.md) ·
[Set up guest displays](usr.sbin/bsdinstall/desktop/README.md#using-several-displays) ·
[Read the measurements](usr.sbin/bsdinstall/desktop/PERFORMANCE.md#two-tiled-displays)

## Linux apps in Plasma

Choose **Quick Launch → Add Linux App** to add a trusted x86-64 Type 2
AppImage or select a Flatpak installed in a Linux VM. Both appear in
search, Continue Working and Pin to Dock.
[Set up Linux apps](usr.sbin/bsdinstall/desktop/README.md#appimages-and-flatpaks)
before opening a file.

[![Ember running through the Linux ABI and Tide forwarded from a Debian VM](docs/images/linux-apps.png)](docs/images/linux-apps.png)

This earlier demonstration shows two test applications side by side. Ember runs
locally as the desktop user. Tide keeps its Flatpak sandbox inside Debian.

## Applications and updates

### System releases

Open [Workstation Settings → System](docs/images/workstation-settings.png)
to see your edition, version, build and [release channel](tools/adamantium/RELEASING.md#system-release-notices).
Choose **Adamantium Updates** to check for a release.
[About This System](docs/images/about.png) also shows the Plasma and kernel versions.

At a terminal, both Workstation and Core accept `adam` and its long form
`adamantium`. Run `adam update` to check for official releases matching
your edition, architecture and channel (Preview, Candidate or Stable).
Run `adam upgrade` to see the upgrade instructions.
Both commands leave the system unchanged. Follow the release instructions
and use verified Adamantium media to upgrade.

[![Discover on R38 with separate controls for release checks, app updates and the catalog](docs/images/discover.png)](docs/images/discover.png)

If Discover cannot reach the release service, the status is unknown.
Reconnect and select **Check again**. A successful check with no newer
release applies only to the edition, architecture and channel shown.
The application catalog refreshes separately.

### Installing catalog apps

Open [Discover](usr.sbin/bsdinstall/desktop/README.md#discover-and-adamantium-updates)
and choose **Install…** for the app you want. On either edition, you can
also run `sudo adam apps install APP` with its package name. The installer
checks files and dependencies, then registers only the app you selected.
Run `adam apps list` to see registered apps. Both editions disable the
general FreeBSD package repositories by default. Apps come from an
isolated, signed Ports catalog. Core also supports a signed local catalog.

### Updating catalog apps

Choose **Review app updates** in Workstation Settings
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

## Notable features

- [VM Center](usr.sbin/bsdinstall/desktop/README.md#vm-center-and-guest-display)
  opens individual guest displays in Plasma. The [guest installer](usr.sbin/bsdinstall/desktop/README.md#installing-linux-guests)
  includes Alpine Linux, Fedora Silverblue, Nobara and experimental SteamOS recovery.
- [System Settings](usr.sbin/bsdinstall/desktop/README.md#devices-and-connections-in-system-settings)
  opens Adamantium controls for networking, printing, cameras and removable
  storage. [VPN & DNS](usr.sbin/bsdinstall/desktop/README.md#vpn-and-encrypted-dns)
  manages WireGuard, certificate-based OpenVPN and encrypted DNS.
  The same network controls are available through `adam network`.
- [Wireless controls](usr.sbin/bsdinstall/desktop/README.md#wireless-and-mesh-communications)
  cover enterprise Wi-Fi authentication, Bluetooth and BLE discovery.
  Device and firmware support varies. See the [hardware checklist](usr.sbin/bsdinstall/desktop/TODO.md).

## Workstation and Core

**Workstation** includes Plasma 6 and
[Adamantium Control](usr.sbin/bsdinstall/desktop/README.md#adamantium-control)
for hardware inventory, placement and guest launch. Use Wayland on
supported graphics hardware or Plasma LTS on X11 for a generic framebuffer.

**Core** runs without a display manager. Manage a headless server from
the console using the same guest definitions and `adamantiumctl` commands
as Workstation. Both editions support ZFS boot environments for recovery.

Both editions install from the same media. The kernel reports FreeBSD
and uses the FreeBSD package ABI. Adamantium provides its own loader,
installer, sign-in screen and host tools. The proposed Edge profile
still needs a reference board.

## How the machine is split

Jails run FreeBSD services. LinuxBox runs Linux programs that can live
in a userland. A full guest is for a different kernel, a GPU driver, or
a game runtime.

Adamantium Control considers physical cores, IRQ masks, cache groups,
NUMA memory, PCI locality and space for the ZFS ARC when placing a guest.
Plasma and `adamantiumctl` use the same local commands. VirtIO networking
and disks support opt-in multiqueue.

For Steam and Proton, a CachyOS guest can use a dedicated NVIDIA GPU
and USB controller. Confirm that the host has an independent display,
keyboard and network connection before assigning either device.

## Download and install

**R42 is an internal preview for isolated tests.** The local build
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
| Moving a guest, restoring a snapshot or testing a GPU | [Virtualization guide and hardware matrix](docs/VIRTUALIZATION.md) |
| Where the CPUs and the RAM go | [Placement](usr.sbin/bsdinstall/desktop/README.md#high-performance-guests-and-resource-placement) and [guest memory](usr.sbin/bsdinstall/desktop/README.md#automatic-guest-memory-management) |
| Wi-Fi, Bluetooth and radios | [Wireless](usr.sbin/bsdinstall/desktop/README.md#wireless-and-mesh-communications) |
| Linux programs on the host | [LinuxBox and jails](usr.sbin/bsdinstall/desktop/README.md#linuxbox) |
| Sleep, disks and recovery | [Power and disks](usr.sbin/bsdinstall/desktop/README.md#power-networking-and-disks) |
| Rebuild the installer and guest tests | [Regression guide](tools/regression/bsdinstall/README.md) and the [Linux kernel smoke test](tools/regression/vmm/linux-smoke/README.md) |
| Numbers, and the open engineering list | [Performance](usr.sbin/bsdinstall/desktop/PERFORMANCE.md) and the [checklist](usr.sbin/bsdinstall/desktop/TODO.md) |
| The product plan | [Adamantium](ADAMANTIUM.md) |
| The boot screen and the logos | [Artwork](logos/README.md) |

## About Akita Labs Inc.

<img src="logos/Akita-Logo.png" width="112" height="112" alt="Akita Labs logo">

Akita Labs Inc. publishes Adamantium from Niagara Falls, Ontario, Canada.
**Shaun Ollivierre**, CEO of Akita Labs Inc., leads Adamantium development.
The [engineering notes](docs/ENGINEERING.md) trace his work on bhyve
networking, guest memory management and one-boot ZFS trials. The
[migration report](docs/VIRTUALIZATION.md#transfer-designs-considered-for-live-migration)
covers the team's work on service continuity and transfer efficiency.

For workstation or pilot inquiries, email [info@akitalabs.ca](mailto:info@akitalabs.ca)
or visit the [project page](https://akitalabsinc.github.io/Adamantium/#about).
The optional applications have their own
[evaluation terms and notices](usr.sbin/bsdinstall/desktop/AKITA-EVALUATION.txt).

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
