# Adamantium Workstation and Core

**Adamantium Workstation is the flagship and the default interactive install.**
It brings Plasma, Discover and Virtual Machines
together on the desktop. Open **Workstation Settings** to manage the host.
Press **F1** for the current page of the [offline guide](HELP.md) from
Akita Labs Inc. For a headless system, choose [Adamantium Core](#headless-core). Both
editions support the same `adam` commands.

Run services in jails, try LinuxBox for compatible userland applications,
and install a full guest for a Linux kernel, GPU driver or gaming runtime.
Reserve a separate host display and input path before assigning hardware
to a guest. The kernel and package ABI remain FreeBSD.

**R42 is a private amd64 preview for isolated testing.** Keep the image
local because it includes a private NVIDIA package. Read the
[validation record](../../../tools/regression/bsdinstall/VALIDATION.md)
for the image revisions, known failures and the scope of the results.
If you are reading the installed copy in `/usr/share/bsdinstall/desktop`,
open `/usr/src/usr.sbin/bsdinstall/desktop/README.md` in the matching
source distribution for links to the build and test tools.

| Goal | Guide |
| --- | --- |
| Explore the desktop | [Desktop tour](../../../docs/README.md) · [Workstation controls](#workstation-controls) · [Appearance](#appearance) · [Offline help](HELP.md) |
| Manage Workstation and Core | [Install apps](#discover-and-adamantium-updates) · [System releases](#system-releases) · [ZFS app updates](#transactional-ports-updates) · [Adamantium Control](#adamantium-control) · [Headless installation](#headless-core) |
| Install and verify the machine | [Media](#workstation-test-installation-media) · [First boot](#first-boot) · [Audio and updates](#audio-graphics-and-updates) |
| Run a guest | [Profiles](#native-and-virtual-desktops) · [VM Center](#vm-center-and-guest-display) · [Monitor switching](#switching-a-physical-monitor) |
| Plan capacity | [Admission](#shared-workload-admission) · [Memory management](#automatic-guest-memory-management) · [Performance](PERFORMANCE.md) |
| Configure services | [LinuxBox](#linuxbox) · [Jails](#private-networking-and-standalone-jails) · [ZFS storage](#zfs-storage) · [Power and disks](#power-networking-and-disks) |
| Protect traffic and keys | [VPN, Tor and Mullvad](#vpn-and-encrypted-dns) · [GnuPG keys](#gnupg-keys) |
| Connect devices | [Wi-Fi, Bluetooth and mesh](#wireless-and-mesh-communications) · [Hardware checklist](TODO.md) |
| Use Akita Labs apps | [Akita Labs applications](#akita-labs-applications) |

## Installation

1. Back up data and disconnect unrelated drives. The selected installation
   disks will be erased. Check the model, capacity and device name before
   confirming a layout. Use a blank virtual disk for the first test.
2. Boot the medium and choose **Install**. On amd64 and aarch64, the
   profile menu defaults to **Adamantium Workstation** with Plasma. Choose
   **Plasma LTS** for X11 on a generic framebuffer. The full amd64 image
   includes both desktop package sets. Other images may require network access. The installer
   also offers **Base system** and, on builds with the manager sources,
   **Adamantium Core** for headless hosts.
3. Choose a disk layout. For ZFS, use a pool name distinct from existing
   pools. Allow about 3.2 GiB of additional working space under
   `/var/tmp` for the temporary package repository.
4. Create a non-root account. Add it to `video` and `audio` for local devices
   and to `wheel` only if it should have administrative access. Choose
   `dialer` for users who need serial devices.
5. For a graphical profile select the host graphics driver. If using an Intel iGPU for
   Plasma and a separate NVIDIA card for CachyOS, choose **Intel**.
   Automatic detection can select more than one driver. Choosing a desktop
   driver does not reserve the guest GPU. Bind guest functions to `ppt`
   separately.
6. Wait for package installation and unmounting to complete. Remove the
   installation media before booting the installed system.

### Headless Core

Core is a profile on the shared installation media. It requires the
vm-bhyve source bundle or an absolute `BSDINSTALL_VM_BHYVE_SOURCE` checkout
and a native compiler. Set `export BSDINSTALL_DESKTOP_PROFILE=core` in
the configuration section of an unattended install, or choose **Core**
from the profile menu. Use a build containing the new installer.

On a fresh installation Core adds Bash, sudo, Python, the manager's `install-core`
components and the shared host tools. On amd64 it installs bhyve firmware
and enables VMM loading. It skips the desktop applications, Linux userland,
graphics drivers and login manager. On a new ZFS system check that
`/var/vm` is a separate dataset. An existing `vm_dir` is preserved.

To add the tools to a base installation without an edition marker, run
`bsdinstall desktop --installed core` as root. An existing Workstation
edition marker prevents a switch to Core. At first boot, sign in locally
as an administrator.

```sh
sysrc vm_dir vm_enable
sudo vm init
sudo vm doctor
sudo adamantiumctl vm list
```

### Adamantium Control

Open **Adamantium Control** from Plasma or run
`desktop-settings --page control`. The page links to the existing manager
and uses the same local commands as Core. Inventory, preview, boot status
and ZFS storage use a fixed list of PolicyKit operations through the typed
desktop helper. Boot environment changes open a terminal for sudo. No
browser listener or remote administration service is enabled.

Use `adam` on Workstation and Core. The longer `adamantium` command
remains supported with the same behavior. Use `adam update` for
[system releases](#system-releases) and `adamantiumctl update status`
for ZFS boot environments. Existing administration scripts can keep
using `adamantiumctl` or the earlier `adamaniumctl` spelling. See the
[identity and migration record](../../../tools/adamantium/NAMING.md).

```sh
sudo adamantiumctl inventory
sudo adamantiumctl --json inventory > host.json
sudo adamantiumctl plan --cores 4 --memory-mib 8192 --reserve-mib 4096
sudo adamantiumctl vm plan gaming
sudo adamantiumctl --json vm list
```

The idle-host planner keeps the first available physical core for FreeBSD
and a separate core for I/O. It selects one vCPU per remaining physical
core, prefers cores outside narrow IRQ masks and a common last-level cache,
and checks memory within one NUMA domain. By default it reserves one eighth
of RAM with a 1 GiB minimum. The global figure includes conservatively
reclaimable ARC. Per-domain admission excludes ARC. Use repeated
`--pci pci0:BUS:SLOT:FUNCTION` arguments for idle `ppt` devices. The preview
checks the reported owner and availability and rejects conflicting known
NUMA domains. Unknown locality and IRQ overlap appear as warnings.

Review the suggested vm-bhyve settings against the guest vCPU count and
existing overrides. The planner leaves the machine unchanged. IRQ masks
describe possible CPUs, and a shared cache group gives no exclusive claim
to cache capacity. Check IOMMU isolation, multifunction devices, host
display and input access and reset behavior independently.

With [workload admission](#shared-workload-admission) enabled, use
`sudo adamantiumctl plan --guest cachyos` for the named budget.
`adamantiumctl vm plan gaming` asks the companion manager to preview the
named workspace. `sudo adamantiumctl vm start cachyos` and
`sudo adamantiumctl vm stop cachyos` delegate to the installed manager.
Use `--json` before `inventory`, `plan`, `vm list`, `vm plan` or `update status`
for a version 1 report. Run `adamantiumctl qualify --manifest acceptance.json`
to evaluate the [physical test evidence](../../../share/examples/bhyve/README.profile).
The evaluation reads existing reports and returns a nonzero exit status
for pending or failed checks.

### Workstation test installation media

Fresh Workstation and Core installs include Bash and sudo. The installer
keeps existing login shells and leaves `/bin/sh` in place for system scripts.

An amd64 release can carry current wireless firmware, the package
bootstrap, and both Plasma package sets for installation without a network
connection. Fetch the package bundle from the matching official FreeBSD
Ports ABI before producing the release. The fetcher resolves the installer
package list, verifies package digests and retains the original signed
Ports catalogues. Native pkg checks the catalogue signatures with the
installed FreeBSD Ports fingerprints when setup opens the read-only
repository. The installation medium also records SHA-256 checksums.

```sh
python3 release/tools/fetch-desktop-firmware.py /path/to/firmware \
    --abi FreeBSD:16:amd64 --branch latest --desktop
make -C release NOPKGBASE=yes NOPKG=yes NOPORTS=yes \
    DESKTOP_FIRMWARE_DIR=/path/to/firmware disc1.iso
python3 release/tools/verify-desktop-iso.py /path/to/disc1.iso \
    --source /path/to/freebsd-src --manager /path/to/vm-bhyve --qualification
```

Run these commands from the FreeBSD source root after building world and
GENERIC with the standard release prerequisites. The verifier compares files
byte for byte. Use the exact source and manager revisions that produced the
image, including any local modifications. The verification output alone
does not establish trust in the origin of the image.

When the Workstation catalogue omits Waypipe, supply a retained signed
`desktop-ports` directory from the same repository and ABI. Start with
a fresh output directory. The builder checks the original signatures,
package origin and exact dependency versions, then stages only Waypipe
with the earlier indexes. The current catalogue supplies its libraries.
The installer checks the executable before it removes the temporary repositories.

```sh
python3 release/tools/fetch-desktop-firmware.py /path/to/fresh-output \
    --abi FreeBSD:16:amd64 --branch latest --desktop \
    --waypipe-source /path/to/previous/desktop-ports
```

Use `--qualification` before distributing a test candidate. It reads the
actual package manifests, checks the portal version and hashes the NVIDIA
module inside its package. It rejects the R11 module and portal releases
older than 1.22.2. Without that option the JSON still lists known issues,
allowing inspection of engineering media. A different module digest still
requires the [module regression](../../../tools/tools/nvidia-witness/README.md#verify-before-deployment).
Keep each signed package set intact. If a complete, cached workstation
bundle has an older portal and the current repository lacks a required
Plasma package, add a separate portal repository before building the ISO.

```sh
python3 release/tools/fetch-desktop-firmware.py /path/to/firmware \
    --abi FreeBSD:16:amd64 --branch latest --portal-update
```

The fetcher checks the ABI and matches the portal's dependency versions
against the cached desktop bundle. The installer verifies each catalogue
with the target's Ports fingerprints. Workstation installs the desktop,
then requests only the portal from the second catalogue and requires
version 1.22.2 or later. Core skips this step. The ISO verifier reports
both portal versions when this update is present.

Include the native compiler and linker, amd64 lib32, manual pages and
tests for full workstation media. Python 3 and libarchive's bsdtar are
required for the optional firmware and desktop package bundle. The test
media uses traditional base and kernel distribution sets together with
the optional source and compatibility sets.

### Preparing a USB image

Verify the ISO against a trusted digest. A raw copy to a larger stick leaves
the backup GPT at the image boundary. GEOM can then mark the installer
`[CORRUPT]` even though the ISO boots. On drives with 512-byte logical
sectors, build an image matching the exact byte capacity first. Check the
device identity, sector size and media size with `diskinfo -v` on FreeBSD
or `lsblk -b -o NAME,MODEL,SERIAL,SIZE,LOG-SEC` on Linux.

This example assumes exactly 16 GiB. Substitute the measured byte count.

```sh
python3 release/tools/desktop-usb-image.py disc1.iso workstation.img --bytes 17179869184
```

The tool reads the amd64 hybrid image and creates a **new regular file**.
It preserves the boot partitions, moves the secondary GPT and checks
both copies. It never opens a drive for writing. Write the entire resulting
image to the verified USB stick with a raw image writer. The output may be
sparse and has a different digest from the ISO. A GPT warning on the
installation **target** requires separate investigation. To test the image
file before writing any stick, run the [USB boot regression](../../../tools/regression/bsdinstall/README.md#removable-usb-boot).

### Offline installation safeguards

The default offline path verifies the selected distribution sets before
partitioning. A conflicting imported ZFS pool name stops the install.
Choose a distinct name and check the device list before proceeding.
The installer records the GUID of each pool it creates and checks it
and the alternate root before export. Redundant EFI partitions belong
to the current installation. Failure to mount one or copy a loader
stops installation.

The offline installer stages the signed repository in a private directory
under the target's `/var/tmp`. Allow about 3.2 GiB of temporary space
in addition to the installed desktop. It runs pkg inside the target
so package scripts and ownership lookups use the installed accounts.
It removes the staging directory and checks D-Bus helper permissions.
This avoids mounting the ISO inside the ZFS target. GENERIC retains WITNESS
for test diagnostics. Physical device validation remains open in the
project checklist.

The live installation environment loads the available firmware and
enables modern Wi-Fi modes. The firmware installation step installs the
detected packages from local archives before attempting a network fetch.
Unattended installations also install the available detected firmware,
pkg and root certificates from the bundle.

During network setup, select the wireless adapter, then choose the SSID
and security mode. The installer waits for the selected network to
associate successfully. WPA3 SAE, WPA2/WPA3 transition mode, OWE and
certificate-validated enterprise Wi-Fi are supported by the configuration
workflow. Hidden networks can be entered manually. Change the regulatory
region if necessary or select compatibility mode for an adapter or access
point that encounters HE/EHT problems. With the full ISO, network
configuration can also be deferred and completed from Plasma after boot.

### Adding Plasma to an installed system

On an installed system built from this tree, run the desktop installer as an
administrator.

```
bsdinstall desktop --installed
```

To install from a mounted Workstation ISO, supply its desktop repository
location. Choose media matching the installed base, architecture and
profile. The installer uses the media repository during setup.

```sh
BSDINSTALL_DESKTOP_REPOSITORY=/mnt/usr/freebsd-desktop bsdinstall desktop --installed
```

On a fresh base, `BSDINSTALL_DESKTOP_REPOSITORY=online` selects the
configured online repositories. With an existing edition marker, setup
reuses installed platform packages and requests matching media for missing
packages. It preserves conflicting local policy files for review.
Scripted installations can select the same profile
with `BSDINSTALL_DESKTOP_PROFILE=desktop` or `desktop-lts` and
`BSDINSTALL_DESKTOP_GRAPHICS` in the installation preamble.

The optional argument `nvidia`, `intel`, `amd`, `radeon` or `none` overrides
automatic graphics-vendor detection. The updated source ignores controllers
already attached to `ppt` and matches the PCI vendor field. R11 predates
that change. Use an explicit selection on multi-GPU hosts. A modern NVIDIA desktop
uses `bsdinstall desktop --installed nvidia`. The installed driver
packages must match the running FreeBSD kernel ABI. On a custom CURRENT
kernel, build the matching driver port when binary modules are unavailable
or incompatible. The installer offers firmware installation using `fwget(8)`.
Installing the desktop on an existing system also runs PCI and USB firmware
discovery. Intel USB Bluetooth controllers supported by `iwmbtfw` now select
`iwmbt-firmware`, including the 8087:0026 controller paired with the AX201.

For a dedicated gaming GPU, bind the intended PCI functions to `ppt`
before loading host graphics drivers. The R11 FreeBSD NVIDIA 620.85.02
module triggers a duplicate WITNESS lock diagnostic and leaks memory on
unload. Keep WITNESS enabled. Avoid live unload on an active desktop.
See the [local build and validation procedure](../../../tools/tools/nvidia-witness/README.md)
for the experimental host driver changes. They have no effect on the
NVIDIA driver running in a Linux guest.

The profile installs sudo and enables password-authenticated administration
for wheel members. Desktop account creation in the installer suggests the
wheel, video, audio and dialer groups. The native OSS sound devices require
membership in the audio group. For an existing account, an administrator can add
only the appropriate membership using `pw groupmod`. Plasma, SDDM, the
Adamantium dark theme, Xwayland, PipeWire, WirePlumber, the OSS audio backend,
Vulkan tools, Wi-Fi manager, VM Center, Moonlight on amd64, the Rocky Linux userland and the included desktop
utilities are installed through pkg. Current Plasma is selected automatically
for hosts with an available or configured DRM driver. New installations using
firmware or generic VGA graphics without DRM select Plasma LTS and X11 when
the matching packages are available. The current Plasma profile includes
Dolphin. The LTS profile includes Krusader because the current Dolphin port
requires the incompatible current Plasma KDE CLI tools. Existing Plasma
installations are detected.
At boot the desktop graphics service selects the firmware framebuffer
driver when DRM and NVIDIA device nodes are absent and no administrator
graphics configuration exists. It removes its own unmodified fallback
when a graphics driver becomes available.
An existing current Plasma installation without DRM can select LTS explicitly.
New Workstation installations use the Adamantium SDDM theme and a valid installed session.
An explicit session selection updates SDDM's remembered session while keeping
the remembered user. The login remains password-authenticated.

### Appearance

[![Adamantium Appearance with all ten themes](../../../docs/images/appearance.png)](../../../docs/images/appearance.png)

New accounts start with **Original**. The sign-in screen uses Eclipse.
As Plasma starts, the Adamantium mark stays in place and Eclipse fades
into the Veil wallpaper. Original pairs Veil with graphite surfaces,
copper accents and Studio icons. The separate **Veil** theme pairs the
same wallpaper with silver accents and Line icons.

Open **Workstation Settings → Appearance** or run
`desktop-settings --page appearance`. Choose a preview to see the desktop
and its palette. **Apply theme** updates your colors, icons, wallpaper and
splash. It keeps the panel layout and shortcuts. **Undo** restores the
previous Adamantium theme while the window is open. It restores the
theme's own wallpaper, so reselect any custom image separately.
Select **Original → Apply theme** any time to return to the default.
Each account keeps its selection across restarts. The system boot
artwork and shared sign-in screen stay the same. The lock screen keeps
Eclipse unless you change its wallpaper in Plasma.

For theme authors, **Appearance → Tools** lists the installed Plasma SDK
utilities. **Plasma Theme Explorer** starts on the shared Adamantium
panel and widget style. Its green dots mark artwork supplied by Adamantium
and red dots mark elements inherited from Plasma. Select a card and open
**Plasma Global Theme Explorer** to inspect that look without applying it.
From the application menu it opens Original. **Icon Explorer** shows the
available icons. Opening a tool leaves your desktop unchanged.

| Dark | Light |
| --- | --- |
| **Original** · Veil with graphite and copper, the default | **Pearl** · porcelain and steel |
| **Ember** · glowing copper | **Bloom** · rose quartz and plum |
| **Veil** · charcoal and silver | **Tide** · glacier blue and ocean |
| **Aurora** · midnight pine and sea glass | **Dune** · warm sand and terracotta |
| **Halo** · indigo and ultraviolet | |
| **Onyx** · carbon black and polished silver | |

The seven new backgrounds render directly at 3840×2160. Veil, Tide and
Eclipse also include 1920×1080, 2560×1440 and 7680×4320 exports. Eclipse
frames sign-in and locking. The splash reveals your selected scene.
Text and the logo render separately at display scale.

Use the inset keys on the left of the title bar to close, minimize and
maximize. The corners point inward to restore the previous size. Each
button responds along the full height of the title bar. Apps that draw
their own title bars may use different controls.

#### Icon styles

[![The five icon styles in Workstation Settings](../../../docs/images/icons.png)](../../../docs/images/icons.png)

Open **Appearance → Icons** or search Settings for **Icons**. Choose a
row to compare the same applications side by side. **Apply icons** leaves
the wallpaper, colors and panels alone. **Undo** switches back to the last
Adamantium icon set. Selecting a full desktop theme loads its matching set.

| Style | Appearance | Included with |
| --- | --- | --- |
| [Studio](../../../docs/images/app-icons-studio.png) | Color gradients and glass | Original, Ember, Pearl, Aurora, Dune, Bloom |
| [Forma](../../../docs/images/app-icons-forma.png) | Round tiles in soft colors | Tide |
| [Pulse](../../../docs/images/app-icons-pulse.png) | Neon outlines on graphite | Halo |
| [Line](../../../docs/images/app-icons-line.png) | Monochrome strokes and silhouettes | Veil |
| [Alloy](../../../docs/images/app-icons-alloy.png) | Titanium and silver | [Onyx](../../../docs/images/onyx.png) |

In builds after R40, [Browse app icons](../../../docs/images/app-icons.png)
compares 100 applications and services across all five styles. Search for
a display name or a launcher name such as `org.kde.falkon`. Filter by
category to see browsers, AI services, creative tools or the five Akita Labs
apps. **Copy icon name** gives you the primary name for a custom launcher.
For example, use `Icon=claude` in a local web shortcut's `.desktop` file.

The [catalog](appearance/app-icons) covers 340 launcher names. It adds
artwork only. Programs with embedded icons, absolute image paths or
browser-generated shortcut names may keep their original artwork. See
the [icon credits](appearance/app-icon-credits) or read
`/usr/local/share/adamantium/app-icon-credits` offline.

The library uses [standard icon names](https://specifications.freedesktop.org/icon-naming/latest/)
and [theme inheritance](https://specifications.freedesktop.org/icon-theme/latest/).
Common app, device and folder designs share a 24-unit grid. The installer
renders the variants locally from the bundled vector paths. Small actions
and tray symbols have separate light and dark colors. Apps can supply
their own icons.

### Akita Labs applications

Akita Labs Inc. publishes Adamantium and grants permission to try the
bundled applications on Adamantium. Open **Workstation Settings → Akita Labs
→ Licenses** to read the [evaluation grant](AKITA-EVALUATION.txt), individual
licenses and WAIS third-party notices before installing. The installer
also includes the grant in `/usr/share/bsdinstall/desktop/AKITA-EVALUATION.txt`.

Open [setup and user manuals for all five apps](manuals/README.md) from
**Manuals** beside each app or **F1 → App manuals** in Workstation
Settings. The reader opens **Setup** before installation and **User
manual** afterward. Both tabs stay available offline. Press **Ctrl+F**
and then **Enter** to find text in the open guide.

In the Workstation installer, press **Space** to select each optional
app. Leave all five unchecked to install none. On the installed desktop,
open [**Workstation Settings → Akita Labs**](../../../docs/images/akita-labs.png)
to add or remove individual apps.
The installer saves the verified packages under
`/usr/local/share/adamantium/akita`. The ISO and an internet connection
are unnecessary after setup. Each app retains its own license.
Core and Base skip this cache.

The **Akita Labs** menu opens native FreeBSD applications or their
settings. MeshToShape requires Linux compatibility and is excluded.

| Application | Menu and icon | Integration |
| --- | --- | --- |
| Akita Labs | **Settings**, Akita logo | Opens **Workstation Settings → Akita Labs**. The Akita logo also appears in the start-menu folder and in the About and Akita Labs pages. |
| WAIS Catalog | **Network**, WAIS logo | Reports the native service and manages enable, disable, start and stop. Open the separate local console at `127.0.0.1:5000`. State under `/var/db/akita-wais` is preserved by uninstall. |
| OspreyVR | **Utility**, OspreyVR logo | Launches the native `ospreyvr` build. Uninstall removes the user or system installation and its autostart entry while preserving `~/.config/ospreyvr`. |
| Akita Supermodem | **Network**, modem logo | Launches the loopback console. Uninstall removes only the dedicated virtual environment; sibling data and keys remain. |
| Akita Decepticon | **Utility** and **Security**, Decepticon logo | Launches the native reader. Authoring requires a licensed build. Uninstall removes a dedicated directory or flat executable and preserves licensing state under `~/.local/state/AreiosDecepticon`. |
| T150 Wheel Driver | **Games**, steering-wheel icon | Configures wheel units, presets, force feedback and tests. Restart after installing or removing the module and its hotplug configuration. |

For a scripted Workstation install, set
`export BSDINSTALL_AKITA_APPS="wais ospreyvr supermodem decepticon t150"`
with only the desired IDs. Omit the variable to skip them all.
WAIS starts with its catalog disabled. Use **Enable service** followed
by **Start service** for the catalog. **Open web console** starts the
local client separately. Supermodem opens its console on port 8080.
Run `akita-supermodem doctor` to check your link setup. Configure the
peer and its shared secret separately. The image contains no pairing secret.
The wheel module is built for the kernel shipped on this ISO.

Use `adam akita list` or `adam --json akita list` to see availability and installation status.
Read `adam akita manual ospreyvr setup` before installing or
`adam akita manual ospreyvr user` to look up the headset controls.
Omit the section to print both guides. Reading requires no administrator
privileges or installed app.
For example, run `sudo adam akita install ospreyvr`, then
`adam akita launch ospreyvr` as your desktop user. Run
`sudo adam akita uninstall ospreyvr` to remove that copy.
The native installations keep user settings and WAIS data on removal.
The menu and `desktop-settings --page akita` also recognize supported
manual installations.

### Eva

[Eva](https://github.com/AkitaLabsInc/eva) is Akita Labs' agent platform.
Both Workstation and Core include `/usr/local/bin/python3.14` with its
`sqlite3` module and `uv` beside the system Python. `/usr/local/bin/python3`
remains the system Python 3.12 that Adamantium's own host tools use.

The general FreeBSD package repositories stay disabled, so install Eva's
remaining build tools as managed applications from the signed Ports
catalog. Install each name separately:

```sh
sudo adam apps refresh
sudo adam apps install git
sudo adam apps install curl
sudo adam apps install rust
sudo adam apps install pkgconf
sudo adam apps install libffi
sudo adam apps install jpeg-turbo
sudo adam apps install libheif
sudo adam apps install ripgrep
sudo adam apps install gmake
sudo adam apps install cmake-core
```

Then install Eva from a checkout:

```sh
git clone https://github.com/AkitaLabsInc/eva
cd eva
for stage in prerequisites venv python-deps config products complete; do
  bash scripts/install.sh --dir "$PWD" --stage "$stage"
done
eva --version
```

Run `sh tools/regression/bsdinstall/eva_prerequisites.sh` as root on the
installed image to check the bundled Python 3.14 with `sqlite3` and SSL,
`uv`, Python 3.12 as the system `python3` and the signed catalog entries
for these tool names.

### Workstation controls

The [default desktop](../../../docs/images/workstation.png) has a top
menu bar and a floating app dock.
Click the Adamantium logo at the top left to browse or search applications,
open Workstation Settings, lock the screen, or find restart and shutdown
under **Power**. Click the screen icon beside the logo for **Window Overview**.
When an app is active, its name replaces the icon and opens the same overview.
Applications that export their menus show them next to their name.

The default dock contains the file manager (Krusader on Plasma LTS or
Dolphin on Plasma), Falkon, Konsole, VM Center and Discover. Shorter or
narrower displays leave Discover in the menu. The top bar includes
shortcuts for Search, Workstation Settings and System Monitor. The gear
opens Workstation Settings. The sliders in the app menu open KDE System
Settings.

* **Add an app.** Open it, right-click its dock icon and choose **Pin to Task Manager**.
* **Reorder pins.** Drag an icon left or right and release it in the new position.
* **Remove a pin.** Right-click it and choose **Unpin from Task Manager**.
  An open window keeps its icon until it closes. The app stays installed.

Plasma saves the pins and their order for your account. A one-time update
adds Falkon and removes System Monitor and Workstation Settings from
previous default dock layouts. It also removes the VM widget from the top
bar. Custom pin lists keep their order.

Click the Trash icon on the top bar to view deleted files. Drop files onto it to move
them to Trash. To recover a file, right-click it and choose **Restore
to Former Location**. The Adamantium icons use Adwaita and hicolor
for applications without a custom icon.

On X11, Plasma can load the wallpaper without attaching the two saved
panels to the only screen. At login, the session checks for the same two
unassigned panels six seconds apart. If both checks match, it asks
Plasma to reload once. It leaves the saved layout in place. The action
is recorded in `~/.local/state/freebsd-desktop/session.log`.

Click the switches next to the clock for [Control Center](../../../docs/images/control-center.png).
Focus silences
notifications for one hour and can be turned off early. The sound slider
follows the current output. Brightness controls appear for displays that
report a controllable backlight. Network opens Workstation Settings,
Displays opens the Plasma display page, and Screenshot launches Spectacle.
The header opens Appearance, Workstation Settings, Plasma System Settings or the lock screen.
Choose **Keyboard shortcuts → Customize Shortcuts** to change Plasma bindings.

In **Workstation Settings**, use **Ctrl+F** to find a setting. Entering
**WiFi** or **Audio** takes you to its controls. **Alt+Left** and
**Alt+Right** revisit sections, and **F5** refreshes host status.
**Network & Bluetooth** shows the selected link's media and average
download and upload rates since the last sample. Switching adapters,
reconnecting or resetting the counters starts a new measurement.
Classic pairing uses the selected controller. With no active controller,
the pairing tool can offer to bring one up. For BLE, choose the controller
before scanning and pairing. **System → Jails** opens VM Center directly.
Use **System → System Monitor** to see applications and performance history.
Under **System → Desktop** you can open Appearance, display settings
and keyboard shortcuts. Disk Manager also accepts **F5** and lists
optical media last for inspection only.

Fresh installations write `/usr/local/etc/xdg/plasmanotifyrc` once and keep
an existing file or symlink. Banners default to the top-right corner, stay
for 6 seconds and accept a timer from 2 to 30 seconds in Control Center.
Low-priority banners stay enabled while low-priority history stays off.
Urgent alerts continue during Focus, sounds stay unmuted, application jobs
and task-manager badges remain visible, and Focus inhibits notifications on
full-screen, shared or mirrored displays. The third Control Center page,
**Notifications**, edits these options, including popup position, banner
timer, Focus exceptions and job controls.

| Shortcut | Action |
| --- | --- |
| Meta | Open Start |
| Meta + Space | Search apps, files and windows or calculate with KRunner |
| Alt + Tab | Switch windows |
| Meta + W | Show the window overview |
| Meta + arrow | Snap a window to an edge |
| Meta + T | Edit the tiling layout |
| Meta + V | Open clipboard history |
| Meta + D | Peek at the desktop |
| Meta + L | Lock the session |
| Ctrl + F in Workstation Settings | Find a page, group or action by name |

Open [Workstation Settings → Hardware](../../../docs/images/hardware.png) or
run `desktop-settings --page hardware`.
The page shows the boot mode, host bridge, graphics adapters, USB devices,
radios, running jail count and PCI devices reserved for bhyve. An assigned
device shows its VM owner. **Manage VMs** opens VM Center, where you can
check recovery before using the device again. **Wireless settings** opens
the Wi-Fi and Bluetooth controls.

**Check Vulkan** lists the adapters reported by the host driver and labels
software rendering. **Check Linux runtime** runs five basic event, terminal
and memory checks inside the native Linux environment. It reports Linux GPU
visibility separately. Use a Linux VM for Flatpak when namespace or
seccomp support is missing. Both checks run on request. Refreshing the
inventory does not load a graphics driver or start a wireless scan.

For the machine-readable reports, run `desktopctl hardware-json`,
`desktopctl vulkan-json` or `linuxbox doctor native --json` as the desktop user.

Meta is the Windows or Command key on most keyboards. Personal bindings
take priority. Choose **System Settings → Keyboard → Shortcuts** to change
them. Workstation Settings uses a section picker when the sidebar would
crowd a small window. Search selects a setting without running the action.

Plasma LTS on X11 can start KWin before the global shortcut daemon.
Install the D-Bus activation entry only when both X11 binaries exist and
there is no service file. On confirmed X11 logout, a Plasma shutdown script
asks the running KRunner instance on this session bus to quit before the
display closes. It skips sessions where search never started.

The managed X11 firmware framebuffer can report
a zero refresh rate. The session selects the software Qt Quick backend
for KWin alone on that path, since GL window thumbnails can crash this
version of KWin. Overview can show icons there. Accelerated displays,
Wayland and explicit window manager or Qt backend choices are unchanged.

The panel and popup theme has solid variants for desktops without compositing.
The sign-in and session splash share their wordmark. Splash progress tracks
Plasma startup. The Eclipse lock wallpaper supplies only the artwork.
Plasma handles unlocking, keyboard layout, accessible controls and power.

On graphical consoles the boot countdown uses the same mark. Press **Space**
to pause at the full menu and boot with diagnostics, or **Enter** to continue.
Set `adamantium_intro="NO"` to start with the full text menu. See the
[loader settings](../../../logos/loader/README.md) for recovery and overrides.
Routine service start messages are reduced on new graphical installations.
Boot warnings, login prompts and diagnostic output may still appear.

The installer leaves existing local KDE, lock-screen and SDDM preferences
in place. Original has a separate package ID so existing Ember and
Pearl selections keep their meaning. Adamantium uses the Fusion widget style and the Adwaita
cursor. Plasma's dependencies still supply their own resources for
compatibility. In **Workstation Settings → System**,
check the edition, product version, channel and build. Select
[**About This System**](../../../docs/images/about.png) to see the Plasma
and kernel versions. The kernel and package ABI continue to identify as
FreeBSD. Core installs no graphical theme.

[![Workstation Settings with Adamantium release details and application controls](../../../docs/images/workstation-settings.png)](../../../docs/images/workstation-settings.png)

For a terminal check, run `adam version`. The [desktop screenshots](../../../docs/README.md)
show the installed Workstation edition in a QEMU/KVM guest. The reported
graphics adapter, display protocol and memory reflect that test machine.

### Web browser

Press **Meta + Space** and type **Falkon**. Both Workstation profiles
include [KDE Falkon](https://apps.kde.org/falkon/) on the ISO. Plasma
uses it for web links and saved HTML and XHTML pages unless you choose
another browser. To switch, open **System Settings → Default Applications
→ Web Browser**. Core stays headless.

New profiles open **Adamantium Start** at launch and on **Ctrl+T**.
The page and help load from disk. DuckDuckGo is the default. Select
**Brave Search**, **Google**, **Bing** or **Startpage** beside the search
field. The page saves only the provider name locally when storage is
available. The search goes to that provider when you submit it.

**Apps** lists a selection of tools found at installation. Open **Adamantium
Discover** for the current signed catalog or **Akita Labs** for optional
offline apps and manuals. **Handbook** opens the local Adamantium guide
generated from [Settings help](HELP.md). The logo opens the project website.

#### Falkon over Tor

Click **Tor** on Adamantium Start or open **Falkon over Tor** from the
desktop menu. When Tor connects, a separate private window opens with the
search box focused. Use a local X11 or XWayland session. Turn off
[transparent routing](#transparent-tor-routing) first.

The Adamantium Start extension handles a click on the local home page
only. Other pages keep Falkon's external protocol prompt. If you see
that prompt on Adamantium Start, cancel it and open **Falkon over Tor**
from the menu. To enable the button, choose **Preferences → Extensions →
Adamantium Start**. The desktop preserves saved extension choices.

Standard accounts need administrator approval for the temporary FreeBSD
VNET jail. The [PolicyKit rule](adamantium-falkon.rules) allows processes
in an active local administrator's session (group `wheel`) to invoke the
fixed `falkon-jail` helper without a second password prompt. This permission
applies only to that action and executable.

Check for **Tor** and **Private Browsing** in the new window title. Use
**Check your connection with the Tor Project** on the purple page to verify the route.
Ordinary windows, applications and the host network keep their existing
settings. The isolated browser has only loopback and a local relay to a
private Unix socket. Loss of the client leaves the jail without an external
route. Close the window and start another session to reconnect.

The profile, including files saved inside its temporary folder, is removed
on normal exit. Files saved elsewhere remain. Tor keeps relay selection
state in `~/.local/state/adamantium/falkon-tor`. One session runs at a time.
This jail isolates networking. It shares the user's files and display.
Falkon can reveal identifying details through fingerprinting, logins and
external applications. For anonymity, use Tor Browser as recommended by the
[Tor Project](https://support.torproject.org/tor-browser/security/using-tor-with-other-browsers/).

#### Search and passwords

**Ctrl+L** focuses the address bar. Falkon manages its own search
settings. With Adamantium Start open, click the search engine icon
in the toolbar and choose **Add Brave Search** or **Add Bing**. Use
**Manage Search Engines** to change the browser default.

**Bitwarden** opens the [US web vault](https://vault.bitwarden.com/).
The [EU vault](https://vault.bitwarden.eu/) is under **Offline help &
shortcuts**. For self-hosted accounts, use your own vault address.
Falkon can open the [web app](https://bitwarden.com/help/getting-started-webvault/).
Bitwarden’s [extension and autofill](https://bitwarden.com/download/)
require a supported browser. KDE Wallet remains available separately.
You can cancel its setup prompt and continue browsing.

In Falkon, open **Preferences → General** to change the home page or
new tab page. To restore either one, enter
`file:///usr/local/share/adamantium/start.html`. Existing home pages,
default applications and custom dock pins keep their settings.

Falkon and Qt WebEngine ship with the system. Check **Adamantium Updates**
for a new build and follow its release instructions. App updates do
not refresh the bundled browser engine.

### Devices and connections in System Settings

In **System Settings**, search for a name in the first column. Plasma
opens the corresponding Workstation Settings page in a separate window.
Administrator actions use the desktop authorization prompt.

| Search for | What you can do |
| --- | --- |
| Wi-Fi & Ethernet | Choose DHCP or manual IPv4, change DNS and open Plasma proxy settings. Advanced settings show link details and IPv6 addresses and let you adjust the MTU. |
| VPN & DNS | Add, edit or import a WireGuard tunnel. Import OpenVPN client certificates, choose encrypted DNS, enable transparent Tor routing and manage optional Mullvad VPN. |
| Encryption & Keys | Create a GnuPG key, import or export public keys, delete a selected public key or key pair and reload the keyring. |
| Printers, Cameras & Storage | Add printers, choose a print queue, preview a webcam, configure digital cameras and change automount preferences. |
| Adamantium Workstation | Check the release, hardware, audio, Bluetooth, power, VM controls, updates and ZFS backups. |

For Wi-Fi, choose **Enable Wi-Fi** when a detected radio has no active station.
Then use **Join network**, **Hidden network** or **Saved networks**.
For [enterprise Wi-Fi](#wireless-and-mesh-communications), have the server domain
and CA information ready. In QEMU the normal network card is Ethernet.
A wireless host connection does not expose the physical radio to the guest.

**Configure IPv4** changes a single host interface. Manual setup takes an
address with a prefix such as `192.168.1.20/24` and a gateway on the same
subnet. Changes can interrupt traffic. Use the local console and check the
connection after applying. VM bridge ports, multiple addresses and custom
configurations require separate administration. **Advanced** shows the
link type, hardware address and assigned addresses. The MTU control saves
the selected packet size for this interface and checks it after applying.

**Printing.** Connect the USB printer or join its network, then choose
**Set up printers → Add Printer**. For a network printer that does not
appear, enter the printer's IPP or IPPS address. Choose its queue and
**Print jobs** to inspect pending work. New installations enable a local
CUPS scheduler and use Avahi for discovery without publishing a print
server. At startup, Avahi may log `Not permitted` for the example SSH and
SFTP advertisements. The default configuration disables service publication
while allowing discovery. Existing custom service configurations take
precedence.

**Cameras.** Connect a compatible webcam and choose **Preview webcam**
to open Kamoso. The camera is only opened on request. USB still cameras
use photo transfer mode and **Digital cameras**. The desktop account needs
the `video` group. Reconnect the camera after changing device permissions.

**SD cards and USB storage.** Choose the volume in **Disks & Devices**
on the panel, then eject it there before removal. Use **Automount settings**
to change what happens when a drive is inserted. Workstation includes
bsdisks and FUSE support for exFAT and NTFS alongside native FAT support.
An SD card reader must first be recognized by the host.

**System Monitor.** At sign-in, Adamantium checks which sensors KSystemStats
provides. Overview and [History](../../../docs/images/system-monitor-history.png)
use available readings. The default memory charts read the FreeBSD page
counters while visible. They subtract free and inactive pages from physical
memory, matching Workstation Settings. VM Center reports free pages alone.
If a custom widget shows all memory in use, compare it with **System**
in Workstation Settings. A widget that still uses the KDE physical memory
sensor can misreport usage. When a ZFS disk reports only activity,
Overview shows reads and writes.

**Applications** groups open windows with their child processes and
shows CPU, memory and process count. Shared memory may appear in more
than one process.
Sessions that withhold window process IDs use a labeled program list.
**Processes** includes background services. The
desktop preserves edited pages and the packaged templates. After adding
hardware, close System Monitor and sign in again, or run
`/usr/local/libexec/freebsd-desktop/systemmonitor` as the desktop user
and reopen it. If the warning appears only on a custom page, edit the
chart and choose a sensor that the machine provides.

[![System Monitor in the Workstation test VM with CPU, memory, disk activity, network and grouped applications](../../../docs/images/system-monitor.png)](../../../docs/images/system-monitor.png)

### VPN and encrypted DNS

On Workstation, open **System Settings → VPN & DNS** or select **VPN & DNS**
from **Wi-Fi & Ethernet**. **New WireGuard** creates a single-peer client.
Choose **Import profile** for multi-peer WireGuard or an OpenVPN client with
an inline CA, certificate and unencrypted private key, a TUN device and server certificate checking.
Script hooks, password prompts and references to external files are excluded.
Use profiles from a trusted operator. A VPN can change routes and DNS.

Profiles are shared across this computer. Administrators can connect one
managed client at a time. Profile files are readable only by root.
**Edit** keeps saved WireGuard keys when the password fields are empty.
For a multi-peer tunnel, disconnect and import the replacement under its
existing name. The interface or client status alone does not confirm
that the peer is reachable. Connections start on demand.

**DNS settings** applies to the whole computer. Choose Automatic, Manual,
DNS over HTTPS (DoH) or DNS over TLS (DoT). Encrypted modes offer Quad9,
Cloudflare and Google Public DNS. The local Blocky service must resolve a
test query before the switch. Afterward the system resolver uses loopback
only. If the provider goes offline, select another provider or choose
Automatic to restore network DNS. Existing custom resolver configurations
are preserved. To use a WireGuard profile with its own DNS servers,
choose Automatic first.

**Mullvad VPN** is optional and is installed with the system package manager.
The **Mullvad VPN** group starts and stops the daemon, logs in with the 16-digit
account number, connects or disconnects and switches lockdown mode and
auto-connect. The account number is requested in a hidden field and passed only
over standard input; it is not shown, logged or accepted as a command argument.
**Software** shows the installed version and, when the configured repository
provides a `mullvad-vpn` or `mullvad` package, whether a newer version is
available. Update it with the system package manager. The daemon controls do
not change whether Mullvad starts at boot.

**Tailscale VPN** is optional and is installed from the signed Ports source with
**Install Tailscale**. Start the daemon, choose **Log in…** and complete sign-in
in the browser window or link opened by Adamantium. After the device is
approved, choose **Connect**. Starting the daemon enables `tailscaled` at boot;
stopping it disables boot startup. Tailscale state and logs stay on this
computer. **Software** shows the installed version and, when the configured
repository provides a newer `tailscale` package, the available update. The
**Device** and **Address** fields show the MagicDNS name and assigned Tailscale
addresses when the client is running. Tailscale conflicts with transparent Tor
routing; disconnect it before enabling Tor, and disable Tor before signing in or
connecting.

The same controls are available from a terminal. These examples are
independent operations. Replace the sample device names and file paths.
`mullvad login` reads the account number from standard input, never as an
argument; protect any file used for redirection.

```sh
adam network status
adam --json network status
sudo adam network mtu vtnet0 1500
sudo adam network ipv4 vtnet0 dhcp
sudo adam network dns doh quad9
sudo adam network dns dot cloudflare
sudo adam network dns automatic
sudo adam network vpn save Office wireguard < office.conf
sudo adam network vpn save Lab openvpn < lab.ovpn
adam network vpn list
sudo adam network vpn connect Office
sudo adam network vpn disconnect Office
sudo adam network vpn replace Office wireguard < updated.conf
sudo adam network vpn remove Office
adam network tor status
adam --json network tor status
sudo adam network tor system on
sudo adam network tor system off
sudo adam network tor vm Office enable
sudo adam network tor vm Office disable
adam network mullvad status
adam --json network mullvad status
sudo adam network mullvad daemon on
sudo adam network mullvad daemon off
sudo adam network mullvad login < mullvad-account.txt
sudo adam network mullvad logout
sudo adam network mullvad connect
sudo adam network mullvad disconnect
sudo adam network mullvad reconnect
sudo adam network mullvad lockdown on
sudo adam network mullvad lockdown off
sudo adam network mullvad auto-connect on
sudo adam network mullvad auto-connect off
adam network tailscale status
adam --json network tailscale status
sudo adam network tailscale install
sudo adam network tailscale daemon on
sudo adam network tailscale daemon off
sudo adam network tailscale login
sudo adam network tailscale logout
sudo adam network tailscale connect
sudo adam network tailscale disconnect
```

### Transparent Tor routing

Transparent Tor is optional. R42 Workstation includes the Tor package and
its `_tor` service user. Open **System Settings → VPN & DNS**. **Enable Tor routing** applies
to the whole computer: outbound IPv4 TCP traffic is redirected through the local
Tor service and DNS queries use Tor's DNSPort. Tor listens on loopback ports
9040 and 9053, and Adamantium owns a reserved range of `ipfw` rules while
routing is active. Enabling requires the IPv4 `ipfw` firewall, no global IPv6
addresses, no encrypted DNS or running Blocky, and no Mullvad or Tailscale
connection or blocking state. It refuses an existing Tor configuration and shows
**Administrator-managed configuration** instead of taking it over. Disabling
removes Adamantium's rules and managed files and stops Tor when no routed VMs
remain.

The installer enables the `adamantium_tor` boot service. At start it reapplies
saved routing after checking prerequisites; at shutdown it removes Adamantium's
rules and stops Tor. If prerequisites no longer hold, routing is not restored.

Per-VM Tor routing is configured in **VM Manager** while the VM is stopped.
The VM's adapters are moved to the isolated `torvms` switch, which uses
`172.31.253.0/24` with no DHCP. Configure a unique static IPv4 address in that
subnet with gateway and DNS server `172.31.253.1` in the guest. Guest DNS and TCP
traffic is forwarded to local Tor, while other inbound traffic and IPv6 on the
bridge are blocked. Only `virtio-net` and `e1000` adapters are supported. SLIRP,
running VMs, subnet collisions, an existing administrator-created `torvms`
switch and more than 16 routed VMs are refused. Disabling restores the VM's
previous switches and MTUs. Removing the last routed VM destroys `torvms`,
restores IPv4 forwarding and stops Tor unless system routing or other routed VMs
remain. Per-VM routing does not redirect the host's own traffic unless system
routing is also enabled. The JSON status includes the recorded address and
gateway for each routed VM; because there is no DHCP, configure the guest
manually.

System and per-VM routing conflict with encrypted DNS, Mullvad VPN and
Tailscale VPN. Tor cannot be enabled while Mullvad is connected or has lockdown
mode or auto-connect enabled; an unreadable Mullvad state is treated as
blocking. Tor also cannot be enabled while Tailscale is connected, starting or
connecting, or when its running state cannot be read. While Tor is active,
Mullvad cannot connect or reconnect or turn on lockdown mode or auto-connect,
and Tailscale cannot sign in or connect. Existing options can be turned off and
disconnect remains available. `adam network tor status` is read-only; changes
require root.

### GnuPG keys

Open **System Settings → Encryption & Keys**, or search for GPG, PGP, GnuPG,
Keys or Encryption. Key management is unprivileged and runs as the desktop
user without an administrator prompt. Keys live in `GNUPGHOME` when set, or
`~/.gnupg`. Adamantium refuses a symlinked keyring directory, checks ownership,
tightens the directory to `0700` before changing keys and creates private
material with umask `077`. Secret keys and passphrases are never displayed or
logged and are not sent to administrator services.

**Create key…** generates an Ed25519 sign/certification key with a Cv25519
encryption subkey and requires GnuPG 2.1 or newer. Supply a user ID and optional
passphrase; passphrase fields are cleared after the dialog. **Import public
key…** accepts ASCII-armored public keys up to 256 KiB and rejects private-key
material. **Export public key…** writes an ASCII-armored file with mode `0600`
without following an existing symlink. **Delete public key…** removes a public
key; for a selected key pair the action becomes **Delete key pair…** and removes
the private key after confirmation. **Reload keys** refreshes the listing,
which shows public and private keys with their fingerprints and user IDs.

### Session selection

```sh
BSDINSTALL_PLASMA_FLAVOR=lts BSDINSTALL_PLASMA_SESSION=x11 bsdinstall desktop --installed
```

Use `BSDINSTALL_PLASMA_FLAVOR=latest` for the current packages, or
`BSDINSTALL_PLASMA_SESSION=wayland` to require a Wayland session. SDDM needs
a DRM device at login to offer the current Plasma Wayland session.

The companion [vm-bhyve](https://github.com/sh4un-dot-com/vm-bhyve) manager
provides guest provisioning, a Plasma application, performance plans and
workspace profiles. Keep the two source checkouts adjacent when building
FreeBSD. The build bundles the matching manager sources when
`../vm-bhyve/lib/vm-native` exists. Use `VM_BHYVE_SRCDIR=/path/to/vm-bhyve`
to select another checkout. On an existing system, set
`BSDINSTALL_VM_BHYVE_SOURCE=/path/to/vm-bhyve` when running
`bsdinstall desktop --installed` as root. Use a trusted checkout because
the installer runs its Makefile as root.
The installer builds and installs the manager, provisions its Python/Qt and
authorization dependencies, and initializes a dedicated ZFS dataset or
directory for new installations. Its existing configuration is reused. The
installer also provides a one-time Plasma shell update script which adds the
**Virtual Machines** widget to the primary panel containing the system tray
when the widget is installed. The widget and the manager tray receive live guest and workspace
updates from the same session D-Bus service. They invoke the manager's
validated guest and workspace actions through its PolicyKit path. Existing
widgets are detected and Plasma records execution of the update script.

Use **Choose profile** in the manager header or **Switch workspace** in
the top panel to review a workspace. Moving between workspaces can
start and stop guests or jails and reassign devices. Review the plan,
then confirm **Apply profile**. The active name replaces **Choose profile**.
Open it to switch again. The active marker lasts until reboot. A
**degraded** profile means its saved rules, guests, jails or devices no
longer match what was applied. Use **Profiles → Preview** to review the
current plan before applying it again.

**Desktop** returns to the normal notification policy. **Work** requests
quiet notifications from Plasma while active. **Clean** releases that
request and stops the guests and services assigned to its stop list.
Clean never deletes files or resets your desktop. Your own Focus timer
and requests from other applications remain independent.

Select a profile and choose **Edit** to see the current guest and jail
inventory. Assign **Start**, **Stop** or **Leave alone** to each resource.
For example, assign a build jail to **Start** in Work and **Stop** in Clean.
Choose whether to snapshot assigned guests on ZFS before switching.
**Save settings** records the rules. **Preview** checks those rules
against the host. **Apply** asks for confirmation and authorization.
Unconfigured stop targets are skipped. Missing start targets are reported.
The manager, tray and panel follow live changes to the profile list.

On a fresh host, **Desktop**, **Work** and **Clean** work without guests.
The example **Dev** and **Gaming** profiles require Fedora and CachyOS
respectively, along with their configured devices. Preview before applying.
In Konsole, use `sudo vm profile list`, `sudo vm profile plan desktop`,
`sudo vm profile apply desktop` and `sudo vm profile status`.

**Workstation Settings** opens native system, network, Bluetooth, audio, power,
hibernation storage and ZFS storage controls. It refreshes host metrics
asynchronously and uses a typed PolicyKit helper for privileged operations
with active local user authorization. The VM tray links to these settings,
and the Plasma power menu uses the FreeBSD desktop sleep workflow through
ConsoleKit. The manager inhibits automatic suspend during active guests
and workspace changes.

```sh
vm-bhyve-plasma --open cachyos
vm-bhyve-plasma --profile gaming
vm-bhyve-plasma --page devices
desktop-settings --page power
```

### Installing Linux guests

In **Virtual Machines → Catalog**, select **alpine**, **fedora-silverblue**
or **nobara**. Use **Show** to inspect the installer, then **Install** to
choose memory, CPU and storage. The manager verifies each downloaded ISO
against its published SHA-256. Review [Nobara's license and requirements](https://nobaraproject.org/download.html)
before downloading its image.

The **steamos** entry is experimental. Use **Fetch** to locate the ISO
store. Obtain [Valve’s recovery image](https://store.steampowered.com/steamos/download/),
verify it and decompress it there as `steamos.img`. Use an unused guest
name and the stock SteamOS template. The manager attaches the GPT
recovery image read-only. Recovery
erases the selected target, so confirm it is the new guest NVMe disk.
Keep physical storage disconnected. Guest graphics and recovery depend
on compatible hardware.

## First boot

Sign in as the user you created. Open the Adamantium menu at the top left
or press **Meta + Space** and search for **Workstation Settings**.
In **System**, compare the version and build with the image you installed.
Press **F1** to open the current help topic offline. Close Help and use
**Ctrl+F** to find a setting or **F5** to refresh.

Open Konsole in that same session so these checks use the desktop audio
and D-Bus sockets. The first command identifies the installed edition.
The last command lists the optional apps without installing them.

```sh
adam version
id
sysrc sddm_enable dbus_enable
wpctl status
pactl info
desktopctl wifi status
desktopctl devices
adam akita list
```

Check that playback and capture appear in WirePlumber. Verify that the
PulseAudio interface identifies PipeWire. Test password authentication
with `sudo -k id -u` only for an administrator. With the companion manager
installed, open **Virtual Machines** and inspect `vm desktop features -T`.
Missing features can reflect a mismatch between installed tools and the
running kernel. Test sign-out, a second login and shutdown before passthrough.

If an authorization dialog fails, check `service dbus status` and
`stat -f '%Su:%Sg:%Mp%Lp' /usr/local/libexec/dbus-daemon-launch-helper`.
The bundled D-Bus package requires `root:messagebus:4750`. Use a matching
package installation to restore ownership. Record any crashes from
`/var/log/messages`, even if the greeter returns.

### Plasma LTS logout on R11

On R11, the KDE Polkit agent can exit on signal 10 during X11 logout.
The current desktop installer includes a workaround. To update an existing
R11 test machine, use a trusted copy of the **updated** source tree. The
copy on the original ISO predates these files. Run from the source root
as an administrator with the desktop user logged out.

```sh
sudo sh usr.sbin/bsdinstall/desktop/install-plasma-x11.sh --installed
```

Log in through SDDM with Plasma X11. Run
`pkexec --disable-internal-agent /usr/bin/id -u` from Konsole
using an account authorized to administer the machine. Check the command
shown in the graphical prompt before approving it. Expect a result of `0`.
Log out, return to SDDM and inspect `/var/log/messages` for process failures.

The hook starts the packaged agent outside X11 session management and
stops it on confirmed logout using its session bus identity. It leaves the
package's autostart file intact. A user override or a changed vendor entry
disables the workaround. To disable it manually, move
`/usr/local/etc/X11/xinit/xinitrc.d/95-freebsd-plasma.sh` out of
`xinitrc.d` before the next login.

### Desktop portal updates

R11 carries `xdg-desktop-portal` 1.22.1_2. The installer now requests the
frontend explicitly for both Plasma profiles and warns about older builds.
[Upstream 1.22.2](https://github.com/flatpak/xdg-desktop-portal/releases/tag/1.22.2)
fixes a crash when a caller disconnects while a method is running. The
cause of each past login crash could not be established from the logs.

For historical R11 images, review the candidate and selected Plasma flavor
on an isolated test system. Check for version 1.22.2 or later. Current
Adamantium source reserves desktop portals for the reviewed platform bundle.

```sh
pkg query '%n-%v' xdg-desktop-portal
sudo pkg update
pkg rquery '%n-%v' xdg-desktop-portal
sudo pkg upgrade -n xdg-desktop-portal
```

Validate a new bundle with the selected frontend. If the ABI repository still
offers the older build, use a matching signed build from
[deskutils/xdg-desktop-portal](https://github.com/freebsd/freebsd-ports/tree/main/deskutils/xdg-desktop-portal)
or keep that image in isolated testing. Start a new session, check
`/usr/local/libexec/xdg-desktop-portal --version` and exercise file selection,
settings and links. Inspect the entire session log even if D-Bus recovered
automatically. See the [validation record](../../../tools/regression/bsdinstall/VALIDATION.md#changes-after-r11)
for the exact scope of the locally rebuilt frontend test.

## Audio, graphics and updates

The session autostart launches PipeWire with the installed WirePlumber
configuration, enables the PipeWire PulseAudio protocol server, and applies
Adamantium Original for new Plasma accounts. It serializes audio startup in the
user's private XDG runtime directory, supervises the processes it launches,
and stops those processes when the runtime directory is removed. The desktop
profile uses `pipewire-spa-oss-ng` for new installations and retains an existing
`pipewire-spa-oss` installation when present. The OSS backend is supplied
by Ports. Linux applications that use PulseAudio can connect through the
PulseAudio-compatible server when their environment grants access to its
socket. Bluetooth audio, professional JACK/low-latency audio workloads and
Wayland screen capture need separate end-to-end validation.

Open **Sound** for the default playback and capture devices. The
session override shows the forced graph quantum, or Automatic when the
override is zero. Smaller buffers increase scheduling pressure. Use
**Audio diagnostics** under load and return to **auto** if sound breaks up.

Run these commands inside the graphical session.

```
desktopctl audio
desktopctl graphics
desktopctl status
```

Before login, `desktopctl audio-devices` shows FreeBSD PCM devices, their
parent drivers, available playback and recording rates, default unit,
latency settings and mixer levels. Look for a `uaudio` parent to confirm
which PCM unit belongs to a connected USB device. This command does not
open an audio stream or change the mixer.

Use `desktopctl audio-latency` to inspect the current PipeWire graph settings.
For a low-latency workload, `desktopctl audio-latency 128` temporarily forces
a 128-frame graph quantum. The command checks the current PipeWire minimum
and maximum and verifies the saved setting. Observe underruns with `pw-top`
and restore adaptive quantum selection using `desktopctl audio-latency auto`.
Use `desktopctl audio-stats` to capture graph timing, quantum, rate and error
counters. Emulated HDA streams accept a per-device `period_frames` and
`buffer_periods` request. The backend reports the effective OSS buffer size,
handles partial I/O, and cancels outstanding I/O when a guest stream stops.
Suitable periods depend on the device and workload.

The installer selects graphics, virtualization and communications packages
for the host ABI. Install the gaming runtime, NVIDIA guest driver, Steam,
Vulkan and Proton inside CachyOS. Linux guests and Steam manage their own
updates.

### System releases

**These instructions apply to installations built from this source.**
Earlier ISOs keep their original commands and update policies. Check your
installed build before using this guide. On Workstation, choose
**Workstation Settings → System → Adamantium Updates**. On Workstation or
Core, run these read-only commands without administrator privileges.

| Command | What it shows |
| --- | --- |
| `adam version` | Installed edition, version, channel and build |
| `adamantiumctl version` | Upstream userland, running kernel, Ports branch and package ABI |
| `adam update` | A newer official release for this edition, architecture and channel, if available |
| `adam upgrade` | The release page and instructions for a manual upgrade when available |

`adam system update` and `adam system upgrade` are the explicit
forms. Use `adam --json update` for automation. A failed check leaves
release availability unknown. If the installed edition or version cannot be
identified, check the [release stamp and edition](../../../tools/adamantium/NAMING.md#installed-identity-and-update-commands).

Preview, Candidate and Stable each follow their own release sequence.
**View release** opens the official release page. Verify the Adamantium
media and follow the instructions for that build. The checker never
downloads an image, runs a package transaction or writes an in-place
system upgrade. See the [publication rules](../../../tools/adamantium/RELEASING.md#system-release-notices).

### Discover and Adamantium Updates

Open **Discover** from the dock or launcher. It checks the Adamantium
system channel and opens the cached application catalog independently.
You can search cached entries even if the release service is unreachable.
**Adamantium Updates** opens the same view. Opening either view requires
no authorization.

[![Discover on R38 showing a successful release check and the option to refresh the catalog](../../../docs/images/discover.png)](../../../docs/images/discover.png)

1. Select **Refresh catalog** to load the signed catalog. Authorize the
   refresh when prompted.
2. Search by package name, description or Ports origin such as `www/firefox`.
   Select **Install…** to add the app and any eligible new dependencies.
3. Select **App updates** to open Workstation Settings. Choose
   **Review app updates** to preview eligible changes. **Plasma add-ons**
   opens KDE Discover for add-ons.

On either edition, use the package name shown in the catalog. For example,
to install the cloud image tools and list your registered apps, run

```sh
sudo adam apps refresh
sudo adam apps install qemu-tools
adam apps list
```

**New installs change the running system.** The helper checks the download
plan, archive file lists and final install plan. It rejects replacements of
existing packages or files, protected paths and redirected directories.
Native files must be under `/usr/local`. Eligible `linux-rl9-*` packages
require an installed `linux_base-rl9` and use `/compat/linux`. Install only
trusted packages. Privileged package scripts can have effects beyond the
archive file list. When you supply several names, each install runs
separately. An earlier successful install remains if a later one fails.

After each successful install, Adamantium registers the requested app's
name and origin in `/usr/local/etc/adamantium/applications.json`. Only that
app enters the registry. Dependencies, bundled packages and applications
from older installations receive no automatic registration.
`adam apps list` reports registry entries. Discover's **Installed**
label also covers unregistered packages.

On stamped Workstation and Core installs, the default pkg override disables
`FreeBSD-ports`, `FreeBSD-base` and `FreeBSD-ports-kmods`. The app helper
uses a separate signed Ports catalog in `/usr/local/etc/adamantium/ports`.
Core can instead use a signed local `Adamantium-apps` repository with no
network fallback. An unexpected repository configuration stops the
operation. Preserve local edits and reconcile them with the release stamp.
PackageKit can refresh metadata. Workstation blocks its install, remove,
repair and upgrade operations. Direct administrator commands and Ports
builds bypass the managed app checks.

### Transactional Ports updates

In [Shaun Ollivierre's update design](../../../docs/ENGINEERING.md#make-an-unsuccessful-update-recoverable-on-reboot),
booting a trial and accepting it are separate decisions. If the trial
boots but Plasma fails to start, restart without confirming. ZFS keeps
the previous boot environment as the default.

In **Workstation Settings → System**, choose **Review app updates**.
On either edition, `sudo adam apps update` shows the same preview.
A registered app must still be marked as explicitly installed, unlocked
and unused by other installed packages. The installed and catalog origins
must match the registry. The [policy](packageguard.py) rejects plans requiring a new
dependency, changes to an unregistered package, removals or reinstalls.
An empty preview covers eligible apps only.

Adamantium releases carry the source-built base, kernel, drivers,
firmware, Wi-Fi stack, bhyve, OpenZFS, Plasma, KDE Frameworks, Qt and
desktop integration. If an app needs a newer platform library, wait for
a [reviewed release](../../../tools/adamantium/RELEASING.md#bring-in-upstream-changes).

UFS supports new installs and previews. Staging requires a source-built
system with a shallow ZFS boot environment. Verify backups and arrange
independent console access first. In Workstation Settings, select
**Update apps…** to stage in a new clone, then **Try once…** under
**Adamantium Control → ZFS boot environments**. On either edition,
`sudo adam apps upgrade` stages the updates with a generated name.
If no apps need updates, the command reports that result and exits
successfully without creating a boot environment. When it stages updates,
use the name printed by the command for the trial. On R38, run
`sudo adam apps status` to see the active, default and trial environments.
Run `sudo adam apps trial NAME` to schedule one boot. Restart and verify
the updated system. Run `sudo adam apps confirm NAME` in the trial to keep
it. Use `sudo adam apps rollback NAME` to cancel the pending trial or
restore the former boot default. Restart to enter that environment.
These commands never restart the computer automatically. The older
`sudo desktopctl updates` and `sudo desktopctl upgrade` commands still
preview and stage app updates.

Alternatively, choose an unused name such as `candidate` and stage it
explicitly. Record the active and default environments before staging.

```sh
sudo adamantiumctl update status
sudo adamantiumctl update stage candidate
sudo adamantiumctl update trial candidate
```

Staging checks the plan before creating a clone. A temporary jail in the
clone rechecks the catalog and final transaction, applies eligible app
upgrades, verifies the package inventory and checks dependencies. The
host compares [protected files](platformfiles.py) before and after the
transaction, including contents, permissions, ownership and symlink targets.

Before scheduling a trial, Adamantium checks the clone against its recorded
digest and compares it to the running platform. If protected files or the
original system's package list changed, or the record predates file verification,
stage a fresh clone. Existing rollback records still work. Resolve a pending
or active trial before installing more applications in Discover.

Restart manually after stopping guests. **Trial lasts one boot.** Check
login, networking, drivers, `sudo vm list` and guest access. Once those
checks pass, choose **Confirm…** in Adamantium Control or run
`sudo adamantiumctl update confirm candidate` from the trial.
Restarting an unconfirmed trial returns to the old default.
If the loader cannot reach the trial, use the boot environment menu to
select the original root.

Choose **Roll back…** or run `sudo adamantiumctl update rollback candidate`
to cancel a pending trial or select the recorded original default when
running the updated system.
Restart manually to return. Rollback requires both original dataset GUIDs.
No command destroys either environment. A failed staging operation can
leave a diagnostic clone. An update jail can take time to release a mount
after network traffic. The updater retries a busy unmount for up to 90
seconds and never forces it. Inspect `bectl list`, `jls -d` and `mount -p` before
removing it. Only a completed, unmounted clone receives an update record.

Use the default shallow boot environment layout. A separate package
database, shared installed software, child datasets under the active
environment, a pending boot change or pkgbase can prevent staging.
The package transaction excludes base upgrades, the EFI partition,
separate guest datasets and ongoing guest state. Changes made to files
in the old root after cloning do not follow the trial.

### Updating a workstation

1. Record `freebsd-version -kru`, `vm version`, `sysrc vm_dir` and
   `vm desktop features -T`. Save host configuration and back up guest
   data separately. A root boot environment can exclude guest datasets,
   separate filesystems and the EFI system partition.
2. Stop guests and release assigned hardware before changing the host kernel
   or drivers. Review [UPDATING](../../../UPDATING) in the source revision
   you plan to install. Keep kernel, modules, userland and bhyve in sync.
3. Follow the release instructions for verified media. If they call for
   `bsdinstall desktop --installed`, use the matching installer and
   profile. Reapplying the profile can change assets and service settings.
   For just the [R11 logout issue](#plasma-lts-logout-on-r11), use the
   narrower procedure above.
4. After reboot, repeat the [first login checks](#first-boot). Confirm
   the datastore and guest list with `sysrc vm_dir` and `sudo vm list`,
   then compare the feature report and test a guest with virtual devices.
   Restore passthrough workloads only after verifying device ownership.

## Native and virtual desktops

The managed passthrough runner and examples are installed with bhyve. Adapt
`/usr/share/examples/bhyve/gaming.profile` and `gaming.conf` for the host's
actual PCI selectors, guest firmware variables, storage and network. Install
the prepared profile as `/etc/bhyve/gaming.profile`, using administrator-owned
files. The desktop profile installs the runner at `/usr/local/sbin/vmprofile`
when the examples are present. See `/usr/share/examples/bhyve/README.profile`.

```
sudo vmprofile check /etc/bhyve/gaming.profile
sudo desktopctl vm gaming
```

Stop a running guest from the command line. `vmprofile stop` accepts a
profile file or a bare VM name and defaults to graceful. `desktopctl vm-stop`
selects `vm desktop stop` for a managed vm-bhyve guest and `vmprofile stop`
for a profile-managed guest; `vm desktop stop` handles vm-bhyve's own guests.

```
sudo vmprofile stop /etc/bhyve/gaming.profile
sudo vmprofile stop gaming graceful
sudo desktopctl vm-stop gaming force
sudo vm desktop stop gaming graceful
```

A graceful stop asks a running profile runner to stop the guest. The runner
stops a running bhyve process with `SIGTERM`, or a managed vm-bhyve guest
with the guest agent first and an ACPI power event otherwise. A forced stop
uses `bhyvectl --force-poweroff` and `--destroy` when a VMM still exists and
falls back to the normal stop when it does not. If the profile runner or the
guest journal is left behind, the command reports that recovery is required;
`sudo vmprofile recover NAME` restores host devices after the guest has
stopped. Both managers serialize stop with the shared lifecycle lock, so a
profile transition or another lifecycle operation reports that it is in
progress instead of overlapping.

The **Gaming VM** application menu item opens the gaming workspace in the
vm-bhyve Plasma manager when installed. Open **Virtual Machines** to use that
manager for provisioning, workspace transitions and performance controls. The
original profile runner remains available through `vmcenter`; the Gaming VM
launcher uses its gaming profile when the companion manager is unavailable. Additional
named profiles in `/etc/bhyve` can launch Fedora, Debian, Windows or OpenBSD.
The included `development.conf` and `development.profile` show independent
Linux guests with their own local consoles, VirtIO GPU 2D displays, storage
and network interfaces.
Profiles reserve their PCI functions, jails, writable disks, firmware
variables, cache hint files and network endpoints in a serialized registry.
Independent profiles run concurrently. Shared read-only installation media
are supported. Each profile has an independent VM lock and recovery journal.
Linux guests use native VirtIO drivers. A dedicated GPU and dedicated USB
controller provide the guest's hardware driver with the physical functions
and endpoints. Device reset and host-driver reattachment are journalled by
vmprofile. For reliable simultaneous host and guest displays, keep a separate
host GPU and host input path. The example uses one virtual socket, four
virtual cores with two virtual threads each, eight modern VirtIO block queues,
and a host memory headroom estimate. Select memory, queue count and CPU
placement for the actual host and backing storage.
Root VM launches with a configured memory reserve serialize admission and
memory setup. The check accounts for wired allocations by earlier guests.

On multi-domain hosts the `host_cores` planner and vm-bhyve prefer a single
NUMA domain with enough eligible CPUs and the most estimated memory
headroom. Run `vm perf audit` to inspect each domain's CPUs and estimated
bytes. For a fully pinned guest, `memory.numa_local=true` lets bhyve verify
the pins and prefer local RAM even with separate host I/O CPUs. Explicit
guest memory domains and existing process memory policies take precedence.
Locality is a preference and the kernel can allocate elsewhere under pressure.

Both managers serialize their ownership records under `/var/run/bhyve-profile`.
They exchange guest names, PCI reservations, file identities and CPU placement
information. vm-bhyve uses the running bhyve configuration schema to enable
modern VirtIO, parallel block workers, direct TAP reception, native memory
admission and optional ARC warming. Its Linux templates select supported
features automatically. The existing FreeBSD reset helper handles unavailable
dedicated NVIDIA links for either manager while preserving PCI identity and
ownership through a failed recovery. Set `passthruN_wc_bars=auto` and
`passthruN_irq_cpu=N` in vm-bhyve to select eligible write-combining BARs and
an interrupt CPU; the previous idle-device settings are restored on release.

For network workloads with concurrent flows, try `network0_queues=2` in
vm-bhyve or `pci.0.4.0.queues=2` on the modern VirtIO NIC in the gaming
example. The manager's `network0_queues=auto` uses up to eight vCPUs when
supported. Existing profiles keep one pair. Linux can program the receive
hash key and queue table. For multiqueue TAP, set `network0_rx_direct=yes`
to let bhyve inspect a frame prefix and read the payload into guest buffers.
Older kernels fall back to buffered steering. Run `vm desktop features`
to check `batch-size` and `adaptive-batch`. Use `network0_adaptive_batch=auto`
to try adaptive batching on supported hosts and `network0_batch_size=64`
to set an optional ceiling. The default remains fixed batching. The
[nested comparisons](PERFORMANCE.md#tap-round-trips) show why measuring
tail latency on the target host matters. On a multiqueue netmap or VALE port,
each host ring has an independent receive worker. Guest-selected queue
counts and RSS mappings can change while the VM is running. The requested
queue count must match the port's RX and TX ring counts. Benchmark both settings against the
same workload. See [nested Linux results](PERFORMANCE.md#nested-linux-guest-results).

Install the QEMU guest agent inside supported guests and enable its service.
For an existing vm-bhyve guest, select **Native display** in the Plasma app
or configure it from the command line.

```
sudo vm desktop features -T
sudo vm desktop configure fedora-dev 2d yes
sudo vm desktop configure cachyos off yes
sudo vm desktop settings -T fedora-dev
sudo vm desktop agent fedora-dev info
sudo vm desktop power sleep
```

Use `console` for the local firmware console, `2d` for a lightweight virtual
desktop, `virgl` for OpenGL or `venus` for experimental Vulkan acceleration on
a supported host render node. Select `ivshmem` for the shared-memory Linux
GPU capture producer described below. The `off` setting retains existing
graphics configuration and supports dedicated physical GPU outputs and
streaming. Native console endpoints use
wheel-only UNIX sockets, the agent uses a root-only socket, and the Plasma
manager opens `vmcenter --view VM` for the integrated local display. The
coordinated sleep hook checks every running guest's agent before shutting any
guest down and restores both managers' guests from the durable workspace
journal after wake.

To assign individual devices in a stopped vm-bhyve guest, configure consecutive
`usb0_bus`, `usb0_address`, `usb0_vendor`, `usb0_product`, and optional
`usb0_serial` settings, or `input0_path=/dev/input/event4` for a native evdev
device. For evdev endpoints with a stable unique identifier, also set
`input0_serial="controller-serial"`. The manager checks for bhyve's
`evdev-serial` feature. bhyve compares `evdev_serial` with `EVIOCGUNIQ`
on the opened descriptor before grabbing it. A missing or mismatched ID
stops startup. Update the path when the controller moves to a new event
number. Interfaces that share an ID still need distinct paths.

Inspect `usbconfig list` and the device descriptors for the actual
IDs. To follow an address change between launches on the same bus, set
`usb0_address="auto"` and supply the serial. The selector refuses an absent
or ambiguous identity. Replugging during a session requires a guest restart.
The manager uses the same USB generation and host-driver recovery helper
as vmprofile. A dedicated PCI USB controller remains available for full guest
driver control and demanding VR devices.

The native display settings also include `balloon_size`. Choose `auto` to
enable free-page reporting on a supported unwired guest, `0` for explicit
reporting with zero inflation, or a size such as `512M` to request guest
balloon inflation. Choose `off` to disable the device. The kernel retains the
guest address space and discards backing only for guest-reported unused
system RAM. It excludes temporarily wired or busy pages, host device memory
and guests with passthrough DMA. Host admission continues to reserve the
configured maximum guest allocation. See the
[VirtIO balloon specification](https://docs.oasis-open.org/virtio/virtio/v1.3/virtio-v1.3.html).

On a running managed guest with a balloon enabled, use the **Live memory
balloon** action in Plasma or the following commands. Live target changes
trigger a guest configuration interrupt. The configured startup size is
used again on a cold restart.

```
sudo vm desktop balloon fedora-dev
sudo vm desktop balloon fedora-dev 512M
sudo vm desktop balloon fedora-dev 0
```

The status includes the requested and guest-reported inflation and cumulative
discarded bytes and resident pages reclaimed by the kernel. Guest response
depends on the driver and workload.

On amd64, run `sudo bhyvectl --vm=NAME --get-page-sizes` to see unmapped
system RAM and bytes mapped through 4 KiB, 2 MiB and 1 GiB CPU pages.
This diagnostic walks mappings and can be expensive on large guests.
For DMA, the experimental loader tunable `hw.vmm.amdvi.large_pages=1`
allows aligned guest DMA runs to use larger leaves following the
[AMD IOMMU specification, section 2.2.3](https://www.amd.com/content/dam/amd/en/documents/processor-tech-docs/specifications/48882_IOMMU.pdf#page=78).
Leave the tunable off for general use pending physical AMD-Vi testing.
Read per-vCPU interrupt post requests with
`sudo bhyvectl --vm=NAME --cpu=0 --get-stats`.

### Shared workload admission

To coordinate vm-bhyve, vmprofile and desktopctl jail starts, create
`/etc/bhyve/workloads.json` while all managed guests and jails are stopped.
Use a root-owned file and directory without group or other write access.
Omitting the file leaves existing launch behavior in place. Adjust these
example CPU IDs to the physical topology first.

```json
{
  "host_mib": 2048,
  "desktop_cpus": [0, 1],
  "io_cpus": {"foreground": [2], "background": [3]},
  "domains": {},
  "guests": {
    "cachyos": {"memory_mib": 16384, "cpus": [4, 5], "io": "foreground"},
    "debian": {"memory_mib": 2048, "cpus": [6], "io": "background"}
  },
  "jails": {"build": {"memory_mib": 1024, "cpus": [7]}}
}
```

In this example set `vcpu.0.cpuset=4`, `vcpu.1.cpuset=5` and
`io.cpuset=2` for a two-vCPU CachyOS VM. In vm-bhyve set the matching
CPU and I/O affinities. Each managed VM needs a budget, explicit vCPU pins
and the complete worker mask for its I/O pool. Sibling threads count as one
physical core. Separate foreground and background pools keep background
I/O workers off foreground cores. The policy leaves disk bandwidth and
OS scheduler priorities unchanged. Desktop cores stay outside managed
allocations. The host can still schedule its own work on other cores.

Optional workload field `"cache_level": 3` requires the workload CPUs
to share a reported L3 cache. For a VM, `"pci": ["pci0:2:0:0", "pci0:2:0:1"]`
requires exactly those explicit passthrough bus, slot and function
settings. An empty array prohibits passthrough. `"exclude_irqs": [24, 25]`
rejects admission if either current IRQ mask includes any thread of a
reserved guest core or cannot be verified. Review IRQ numbers after
hardware or boot changes. The broker checks at launch and leaves interrupt
routing to the existing device controls. Omit these fields to retain
the original checks.

For NUMA admission set, for example, `"domains": {"0": 512, "1": 768}`
and add a numeric `"domain"` to every workload. Use CPUs on that domain.
The broker checks physical capacity and free memory headroom for pending
starts while the shared registry lock is held. Recovery journals retain
claims. Jail starts bind and verify the CPU mask and request the configured
memory domain. The MiB budgets govern admission. Use separate OS limits
if hard enforcement is required. Processes launched outside these tools
can still consume resources.

Run `sudo desktopctl workloads` to inspect active and pending commitments.
Use `vmprofile check` with the intended profile before launching it.
Keep `memory.host_reserve` and any balloon policy consistent with the
host and domain reserves.

### Automatic guest memory management

On a kernel with `hw.vmm.balloon_stats`, `bhyvectl --vm=fedora-dev --get-balloon`
and `vm desktop balloon fedora-dev` also show driver statistics when available.
The Plasma live memory dialog displays available memory, report age, swap
activity, allocation stalls and OOM kills. These counters come from the guest.
FreeBSD supplies the capacity, report identifier and age.

The workstation installer includes a disabled-by-default service for
**unwired guests**. Leave the gaming VM wired for dedicated PCI devices.
To opt in, create `/etc/bhyve/balloon.json` as root. Use a root-owned file
and directory without group or other write access. The example values
are starting points for testing, in MiB.

```json
{
  "reserve_mib": 2048,
  "step_mib": 64,
  "guests": {
    "fedora-dev": {"floor_mib": 768, "limit_mib": 512},
    "debian": {"floor_mib": 384, "limit_mib": 256}
  }
}
```

```sh
sudo desktopctl vm-pressure check
sudo desktopctl vm-pressure preview
sudo service desktop_pressure onestart
sudo service desktop_pressure onestop
```

For pinned guests, optionally add `"domains": {"0": 768, "1": 1024}` at the
top level and `"domain": 1` inside a guest's policy. The values are local
reserves in MiB. Match each assignment to its actual memory placement.
The controller uses local free plus inactive pages above the page daemon's
target, excludes the global ARC from this local estimate and shares a
single change budget across all domains. If a bound domain's counters are
missing, the controller limits that guest to emergency deflation. Unbound
guests retain the host policy.

Preview estimates one change from current readings. Use `sudo desktopctl
vm-pressure run` for a foreground trial, or enable startup with
`sudo sysrc desktop_pressure_enable=YES` and `sudo service desktop_pressure start`.
The service logs changes via syslog. Restart it after editing the policy.

- The service samples every five seconds. Host headroom includes free and
  inactive pages above the page daemon's target and evictable ZFS ARC above
  its minimum. This estimate does not relax VM startup admission.
- Below the host reserve, reclaim at most one step across all guests per
  interval, after two fresh reports with stable pressure counters. Leave
  the guest's available-memory floor plus one step of margin. Inflation is
  capped at the smaller of its limit and half the configured guest RAM.
- Return memory when host surplus reaches two steps. A guest below its floor
  or with changed swap-out, stall or OOM counters takes priority for memory
  return and gets a minute without further inflation.
- The service skips missing and stale reports. The kernel rejects decisions
  based on superseded samples. A change to the expected target detected
  during monitoring pauses automation for that VM until service restart.
  Stopping the service leaves current targets in place. Use the manual
  balloon action above to return them to zero.

For NVMe/ZFS storage, use a dedicated dataset or zvol per guest and keep guest
UEFI variables with that guest. Keep ZFS sync semantics and guest flushes
intact. Compare `primarycache=metadata` against the default for a guest disk
with a large effective filesystem cache.
Use `nocache` when direct I/O is appropriate for the backing file. The new
block backend can dispatch adjacent operations in parallel on SSD storage and
serializes complete flush barriers across request queues. Profile snapshots are made before the guest starts. They capture the guest's
storage at that point. Regular file-backed virtual disks acquire shared read
locks or exclusive write locks by default, and writable firmware variables
have exclusive locks throughout each VM process. The locks also cover manual
bhyve launches using the same files.

## VM Center and guest display

VM Center runs as the desktop user. Start, preflight, stop, shutdown,
reboot, device recovery, guest information and log inspection use the typed
PolicyKit helper with active local user authorization. **Stop** requests a
graceful stop and **Force stop** asks for confirmation, defaulting to No,
because unsaved guest data may be lost. A stopping guest is tracked for up to
two minutes while it releases devices; its controls stay disabled until it
reaches Stopped or the timeout expires. The application displays running
jails, guest profiles and host CPU, memory, wired pages and ZFS ARC size.

### Quick Launch and workspaces

Find **Quick Launch** with Meta + Space or right-click **Virtual Machines**
on the dock. Search for a guest, profile or exported Linux app and press
Enter. Running displays reuse their existing window. Starting a machine
keeps the regular authorization and preflight checks. Profiles with
assigned hardware or jails open for review.

* **Add Linux App** opens a review dialog for
  [AppImages and Flatpaks](#appimages-and-flatpaks). Search by name, VM
  profile, AppImage or Flatpak. Search reads local shortcuts only.
* **Pin to Dock** adds the selected VM or LinuxBox application to Plasma's
  Icons-only Task Manager. For other Linux commands, use `linuxbox export`
  first. A VM shortcut binds the guest to its profile. If either changes,
  pin it again. When automatic pinning is unavailable, use the shortcut in
  Applications. Remove pins through Plasma.
* **Continue Working** puts recent launches first. **••• → Clear recent
  items** clears up to twelve identifiers. Window settings remain in
  `$XDG_STATE_HOME/adamantium/workspace.json` (normally
  `~/.local/state/adamantium/workspace.json`). Application arguments,
  pixels, keys and passwords are excluded.
* Arrange the separate VM displays. Choose **••• → Save Workspace** in a
  display to replace the saved arrangement. It includes visible running
  displays, screen names, relative sizes and fit settings. Each window
  also remembers its last placement when closed. **Restore Workspace**
  or `vmcenter --restore` reopens only matching running displays. Missing
  screens fall back to the primary one. Wayland may choose its own window
  positions. **Restore running displays at login** checks once at login.
  Neither restore path starts guests, assigns devices or closes other windows.
* **Open a Clean Copy** or `vmcenter --clean` deploys a new Debian, Ubuntu
  or FreeBSD cloud guest. If `qemu-img` is missing, choose **Install cloud
  tools**. Review `sudo adam apps install qemu-tools` in Konsole and return to
  the dialog after the install. Choose an unused name and a public SSH key.
  Authorize the deployment and allow time for the first download. The
  manager verifies the image and requests a linked ZFS base with
  `vm os deploy -L`. Incompatible datastores need room for a full disk.
  The VM has a fresh seed and its own disk changes. It does not inherit
  another VM's files or devices. Open Virtual Machines for console or SSH
  access. Shut down the guest and remove it there when finished.
* **System Health** in Quick Launch samples CPU, memory, ARC and guest
  status without opening a console. **Resource Intelligence** temporarily
  paces inactive shared-display copies at up to 30 Hz while another VM
  receives input. Focus restores normal pacing immediately. Optional
  manager polls can wait up to 12 seconds. Guest execution, audio and
  networking continue. Change pacing in a display's menu for open windows
  or in Quick Launch for the next session.

Startup follows authorization, guest state and the first display frame.
**Reconnect** retries only the display connection. **Manage** opens the
manager for log inspection and manual recovery.

### Using several displays

Right-click **Virtual Machines** in the application launcher and choose
**Quick Launch**, or run `vmcenter --quick`. Type part of a VM or profile
name. Use the arrow keys to select a match and press Enter. Running local
displays appear first. Profiles with assigned hardware or jails open for
review before starting. Press Escape to leave everything as it was.

[![Two independent CachyOS desktops in Adamantium guest windows](../../../docs/images/virtual-machines.png)](../../../docs/images/virtual-machines.png)

Choose **Tile Running VMs** from the Plasma launcher menu, click **Tile** in a display, or run
`vmcenter --tile`. This opens running guests with managed local displays.
It does not start a stopped VM or claim a device. The viewer uses the
current screen's available area and leaves room for Plasma panels. KWin
controls final placement. On Wayland, use the compositor's tiling controls
if the requested window positions are ignored.

Use **Display** in the manager or `vmcenter --view NAME` for one guest.
Repeated requests on the Plasma session bus focus the existing window.
The display follows its VM through a restart. Closing it leaves the VM
running. Switching windows releases held keys and buttons. Minimizing
pauses drawing and frame polling while keeping the input connection.
The **•••** menu contains fit, compression, GPU streaming, input release
and Ctrl+Alt+Del. Hover over the resolution for transport statistics.
Use **Auto display** for a managed firmware console and VirtIO GPU together.
Each guest needs its own disk, network identity and exclusive passthrough
devices. [Two-guest results](PERFORMANCE.md#two-tiled-displays) cover
software rendering and virtual tablets.

### Local console

For an ordinary Linux VM, add these settings to its existing profile and
retain its `fbuf` and xHCI tablet configuration in the bhyve config.

```ini
console=managed
agent=managed
```

The profile publishes the console socket and selected status fields under
`/var/run/bhyve-view/<vm>/`. The console is accessible to wheel members and
the agent socket is restricted to root. The console defaults to an adaptive
update limit of 60 Hz (configurable from 10 through 120 Hz). VM Center embeds
the local console with raw or zlib encoding, display resizing, fit and
pixel-size viewing, keyboard/mouse event delivery and automatic reconnection
when a managed guest reboots. Use Ctrl+Shift+F11 for full screen and
Ctrl+Shift+F12 to release console input. The local console is suitable for
firmware, installation and general guest administration.

The emulated xHCI tablet advertises a 1 ms poll interval. It coalesces motion
and buffers button and wheel transitions, keeping the newest 32 reports if
the guest falls behind. The interval describes the USB endpoint. Compositing,
guest scheduling and monitor refresh also contribute to input latency.

When multiple controllers have tablets, give each a distinct USB identity.
The bundled vm-bhyve accepts `xhci_mouse_serial=desktop-primary` for the
tablet added by `xhci_mouse=yes` or the native display. With bhyve directly,
use `-s 4,xhci,tablet=serial=desktop-primary` and
`-s 9,xhci,tablet=serial=desktop-spare` on unused slots. Use 1 to 31 ASCII
letters, digits, underscores or hyphens. Omitting the setting keeps the
original serial number `01`.

The development example includes the modern VirtIO GPU device. For another
Linux development or general desktop guest, configure one at an unused PCI
slot in its bhyve configuration.

```ini
pci.0.12.0.device=virtio-gpu
pci.0.12.0.width=1920
pci.0.12.0.height=1080
pci.0.12.0.size=64M
pci.0.12.0.resource_memory=256M
pci.0.12.0.fps=120
```

Retain the firmware framebuffer and its input devices and add the following
to the managed profile.

```ini
console=managed
shared_view=managed
shared_source=gpu
```

After the Linux `virtio_gpu` driver establishes a scanout, select its display
in the guest compositor. VM Center's Auto display follows the first complete
GPU frame and keeps the firmware console connection for keyboard and tablet
input. If the guest disables or resets its scanout, Auto returns to the
firmware display over the same console connection and switches again when
the next scanout is available. On a local console, VM Center asks bhyve
to skip copying and checksumming hidden firmware pixels. Resize messages
still update the input coordinate space. Older servers can ignore the hint.
The viewer checks for a root-owned scanout with mode `0600` or `0640`
and group wheel. A non-root wheel member can read the latter and cannot
write it. Frames are published asynchronously with a composited cursor. Resolution is
supported up to 3840×2160 with sufficient region and resource memory.
The device implements the VirtIO 2D resource, transfer, flush and fence
protocol. For host-accelerated OpenGL in development guests, install the
virglrenderer package, set `pci.0.12.0.renderer=virgl` and select the host's
DRM render node with `pci.0.12.0.rendernode=/dev/dri/renderD128`. The
unprivileged helper implements VirGL contexts, direct guest-backed resources,
3D transfers and asynchronous completion fences. VM Center uses the same scanout viewer.
Experimental Venus Vulkan mode is available with `renderer=venus`, a
Venus-enabled virglrenderer, plus a compatible host
Vulkan driver. Set `host_visible=4G` and `resource_memory=2G` in the GPU device
configuration for an initial sparse aperture and allocation budget. Shared
DMA-BUF and SHM resources are mapped into guest physical memory. The kernel
also supports mapping Vulkan memory from the isolated renderer's shared address
space through its process descriptor. This handles opaque external allocations
and DMA-BUF exports that require a mapping in the renderer. Guest access is
revoked before the backing is released, and mappings are reinstalled at a new
PCI aperture address after BAR relocation. Check
`sysctl hw.vmm.user_mem_mapping hw.vmm.remote_user_mem` or `vm desktop features`.
Install the guest Mesa Venus ICD and use
`vulkaninfo --summary` to verify driver negotiation. Full physical FreeBSD
guest Vulkan and high-refresh display validation remain pending. The native
renderer regression has executed a real Vulkan memory allocation, GPU buffer
transfer and asynchronous fence on the RTX 3070, and verified the resulting
pixels through the shared scanout. For a linear GPU-only DMA-BUF resource,
the isolated helper imports the buffer into a separate EGL context and reads
the selected scanout region into the shared frame. Full and cropped images
from Vulkan device-local memory that cannot be mapped on the CPU passed on
the RTX 3070. Physical FreeBSD EGL import, opaque GPU-only resource exports
and guest presentation measurements remain open. The dedicated
PCI GPU provides the gaming, VR and GPU-compute path.
[VirtIO GPU specification](https://docs.oasis-open.org/virtio/virtio/v1.3/virtio-v1.3.html),
[Mesa Venus host requirements](https://docs.mesa3d.org/drivers/venus.html),
[QEMU GPU backends](https://www.qemu.org/docs/master/system/devices/virtio-gpu.html).

The guest-agent port is named `org.qemu.guest_agent.0`. Install the guest's
QEMU Guest Agent package. The profile adds a modern VirtIO console device at
an available PCI slot or reuses an existing named port.

```sh
# CachyOS guest
sudo pacman -Syu --needed qemu-guest-agent
sudo systemctl start qemu-guest-agent.service
# Fedora guest
sudo dnf install qemu-guest-agent
sudo systemctl enable --now qemu-guest-agent.service
# Debian guest
sudo apt install qemu-guest-agent
sudo systemctl start qemu-guest-agent.service
```

The host can query this channel before networking is configured. Guest
information includes the operating system, online vCPUs and available guest
addresses. Shutdown and reboot request the guest OS's own lifecycle
mechanism, and VM Center follows the VM's actual state. Windows can use a
compatible VirtIO serial driver and QEMU guest-agent installation. Guest
support is tracked in the hardware acceptance checklist.
[QEMU guest-agent protocol](https://www.qemu.org/docs/master/interop/qemu-ga-ref.html).

For gaming with a physical GPU, the VM's direct monitor output and dedicated
USB controller provide the native hardware path. To view its rendered desktop
in a window or full-screen session, run Sunshine inside the CachyOS guest
and select the **GPU stream** tab in VM Center. A private host/guest Ethernet
path is useful for the stream while the guest has its own physical networking
adapter or Internet gateway. The host uses the FreeBSD `moonlight-qt` package,
which provides its existing hardware video decoding, audio and input
protocols. The **Guest addresses** control can populate the connection
address using the guest agent.

In the CachyOS guest, the supplied setup script installs Sunshine if it is
available from the configured repositories. Follow the upstream installation
instructions to add the official repository if needed. Run Sunshine as the
guest desktop user, configure its account and encoder, then pair in VM Center.

```sh
systemctl --user --now enable sunshine.service
```

The viewer provides resolution, frame rate, bitrate, H.264/HEVC/AV1 selection,
decoder preference, HDR and 4:4:4 requests, audio configuration, V-Sync,
frame pacing and performance statistics. Actual encoder/decoder choices and
HDR require matching guest GPU, host GPU, driver, compositor and display
support. The FreeBSD display path requires its own active display adapter
while the gaming GPU is assigned to bhyve.
[Moonlight FreeBSD port](https://www.freshports.org/games/moonlight-qt/),
[Sunshine installation and setup](https://docs.lizardbyte.dev/projects/sunshine/latest/md_docs_2getting__started.html).

The optional `ivshmem` PCI device exposes a private shared memory region to a
guest and authorized host process. Add `shared_view=managed` and
`shared_source=ivshmem` to the profile and configure one IVSHMEM device.
The native VM Center **Display** tab can
connect to the shared GPU capture or the firmware console, with automatic
reconnection, fullscreen viewing, frame rate and skipped-frame statistics.
When both sources are configured, Auto display starts with the firmware
console and switches when the first complete shared GPU frame is ready.
The guest `vmframe` producer publishes packed BGRA frames from its actual
desktop. `vmframe-capture.py` uses the ScreenCast portal and PipeWire in a
Linux desktop session. The host opens the region read-only and copies only
complete frames. Use direct passthrough HID for input or the GPU stream for
integrated remote input and audio.
[IVSHMEM setup and capture instructions](../../../share/examples/bhyve/README.profile).
[IVSHMEM specification](https://www.qemu.org/docs/master/specs/ivshmem-spec.html).

### Switching a physical monitor

For a monitor with DDC/CI enabled, identify the FreeBSD I²C bus connected to
the host GPU. Run `sudo desktopctl monitor identify iic2` on that display bus
to read the SHA-256 fingerprint of its EDID base block. Create a root-owned
`/etc/bhyve/monitors/cachyos.json` using the VM name, its actual 64-digit
fingerprint and the display's numeric VCP 0x60 input codes. For example,

```json
{"bus":"iic2","edid":"replace-with-the-display-fingerprint","host":15,"guest":17}
```

Keep the file and parent directories writable only by root. Check the active
input with `sudo desktopctl monitor cachyos status`. VM Center shows **Host
input** and **Guest input** for configured guests. The guest button requires
a running VM. The helper verifies the display identity and checks the input
after switching. Some monitors disable the inactive connector's control bus.
Keep the monitor buttons accessible until you verify switching back using
`sudo desktopctl monitor cachyos host`.

## LinuxBox

LinuxBox offers a common application launch and package installation command
for the Linux ABI, Linux jails and Linux guests accessible over SSH. Each
profile stores an isolated guest user and package manager. The host never
shares an entire home directory or all of `/dev` with a guest automatically.

In builds after R40, new shortcuts use the current [icon style](#icon-styles)
in Plasma and Quick Launch when the command name, Flatpak ID or local
AppImage filename matches the catalog. For example, `/usr/bin/code` gets
the Visual Studio Code icon. Unknown apps keep a generic icon or a
monogram. Existing shortcuts stay as you saved them.

### AppImages and Flatpaks

These additions are available in the source after R19. In **Quick Launch**
choose **Add Linux App**. Review the app name, select **Add App** and press
Enter to open the selected shortcut. You can pin it or find it again in
Continue Working after launch.

[![Quick Launch showing a local AppImage and a Flatpak from Studio](../../../docs/images/linux-launcher.png)](../../../docs/images/linux-launcher.png)

**AppImage on this computer.** Browse for a trusted x86-64 Type 2 AppImage,
drag one onto Quick Launch or choose **Open With → Add AppImage to Quick
Launch** in the file manager. Check the publisher and download before use.
The file runs with your desktop user's permissions and **has no sandbox**.
Import checks the format and copies the file without executing its contents.
The SHA-256 name identifies duplicate bytes. It cannot verify a publisher.
Importing identical bytes again checks the stored image and reuses it
without writing another temporary copy. LinuxBox checks
the digest before extracting a cold image. If the stored copy is damaged,
close the app, move the damaged file and its matching extraction aside,
then reimport a known good download. An existing extraction is a user-writable
cache. A warm launch does not recheck every file in it.

New amd64 Workstation installations include the Rocky Linux 9 X11 client
libraries even on machines without NVIDIA graphics. Existing R25 installations
need the matching Adamantium platform packages for this change.

The first launch runs the image's
[`--appimage-extract` command](https://docs.appimage.org/user-guide/run-appimages.html)
and opens `AppRun` without a FUSE mount. Allow space for both the stored
image and its extracted contents. Identical images share one stored copy
in `$XDG_DATA_HOME/linuxbox/images` and one extraction in
`$XDG_CACHE_HOME/linuxbox/appimages`. The defaults are `~/.local/share`
and `~/.cache`. Close the application before clearing its extraction.
The next launch recreates it. Keep the original download for recovery.
Apps with missing Linux libraries, unsupported kernel calls or sandbox
requirements may need a full Linux VM. Leave application sandboxes enabled.

**Flatpak in a Linux VM.** Use an existing Linux VM with Flatpak, an
unprivileged account, working SSH keys and a verified SSH host key. Choose
**Add VM** to save the profile. Select X11 forwarding with X11 and
`xauth` available, or Waypipe with Wayland. Use **Connect only** for
an independently managed VM. To allow startup, select the corresponding
managed guest. **List apps** contacts the VM and may start it. Select
an installed application. **Check Sandbox** opens a restricted Flatpak
sandbox for that app in the VM and checks for readable Flatpak metadata.
It uses the runtime's `/usr/bin/test` and `/bin/sh` to check metadata
and the session bus. It then asks the guest's OpenURI portal for its
version over the app's D-Bus connection. This opens no links and forwards
neither the display nor the SSH agent. A portal warning can mean the
service is unavailable or the runtime lacks both `gdbus` and `dbus-send`.
Open the app to test display forwarding and a real file picker.

Choose **Add App** to save the shortcut. Only the application
window comes back to Plasma. Flatpak and its permissions, updates and
data remain in the VM. Its [Bubblewrap sandbox](https://github.com/containers/bubblewrap#user-namespaces)
uses Linux namespaces, which the [host compatibility layer](https://docs.freebsd.org/en/books/handbook/linuxemu/)
does not fully provide. With the updated Linux compatibility modules,
`clone` and `clone3` reject requests for unsupported new namespaces.
The desktop-only update leaves the installed kernel modules unchanged.
Manage the app in the VM using the
[Flatpak commands](https://docs.flatpak.org/en/latest/using-flatpak.html).

The same operations are available from a terminal. Replace the sample
paths, SSH alias, user and app ID with your own. The install step is
optional and needs a remote already configured for the guest user.

```sh
linuxbox appimage "$HOME/Downloads/Editor.AppImage" --title Editor --launcher editor
linuxbox launch editor
linuxbox add Studio vm studio-host --user developer --manager apt --display x11
linuxbox flatpaks Studio
linuxbox flatpak Studio org.gnome.Calculator --install-from flathub --launcher calc
linuxbox flatpak-check Studio org.gnome.Calculator --require-portal
linuxbox launch calc
```

Omit `--require-portal` to treat a failed portal check as a warning.
Omit `--install-from` to add an installed app. Without `--launcher`,
repeat imports of the same image or VM and app ID reuse the shortcut.
Specify an existing launcher ID only to replace it, for example to update
an AppImage while keeping the same dock pin. If a window fails to open,
run `linuxbox launch ID` in Konsole to see the program's error output.

### Linux jails and compatibility checks

Create a Debian Linux jail using Linuxulator and debootstrap.

```
linuxbox create debian --suite stable
linuxbox install debian htop
linuxbox run debian htop
```

Use `linuxbox doctor debian` after installing Python 3 in the target.
It runs as the application user. A VM profile uses SSH with X11, agent and
port forwarding disabled. Each check reports its own result. Use repeatable
`--require` flags in launch scripts to exit unsuccessfully when a required
feature is missing.

```sh
linuxbox install debian python3
linuxbox doctor debian --json --require memfd_pread --require shm_fd_transfer
linuxbox doctor fedora --require user_namespace --require seccomp_query
linuxbox doctor native --require vulkan_gpu
```

The checks cover `epoll_eventfd`, `pty_ioctl`, `shm_fd_transfer`,
`memfd_pread`, `memfd_seals`, `user_namespace`, `sandbox_namespaces`,
`seccomp_query`, `drm_render_node`, `vulkan_device` and `vulkan_gpu`.
The first Vulkan check accepts a CPU renderer. The second requires an
integrated, discrete or virtual GPU with a graphics queue. Seccomp status and device
enumeration alone cannot confirm sandbox isolation or GPU acceleration.
In a Debian 13 Linux jail the tested VS Code tunnel and NVIDIA command-line
tools started, but Edge could not create its browser sandbox. Use a full
Linux guest for that workload. Leave application sandboxing enabled.

The creator requires a signed Debian Release. If the FreeBSD debootstrap
package lacks Debian keys, the creator verifies the pinned archive keyring
package before use. For a private lab, the root helper also accepts an
HTTP(S) `LINUXBOX_MIRROR` containing the signed archive and keyring package.
Bootstrap uses the host network. Use `--vnet` for a loopback-only jail, or
`--bridge bridge0 --address 192.0.2.2/24` for a private network with a local
mirror. Supply `--gateway` only if routed access is intended.

The generated jail resides under `/var/db/linuxbox/jails`, uses the
administrator-controlled configuration in `/etc/jail.conf.d`, restricted devfs,
Linux proc/sys filesystems, and inherited IPv4 by default on the command line.
Applications share the FreeBSD kernel and run with the Linux userland's
account and supplementary groups. The creator leaves interrupted bootstrap
staging directories available for inspection. The registered profile can retry
starting the jail after a failed initial launch.

Register an existing jail or a prepared Linux VM. In the VM case, configure
OpenSSH access to the guest using its normal account and host key checking.
Enable X11 forwarding in the guest SSH server and install xauth there for
applications that support X11.

```
linuxbox add fedora vm fedora-dev --user developer --manager dnf --display x11 --start-guest fedora-dev
linuxbox add cachyos vm cachyos-dev --user gamer --manager pacman --start-profile cachyos
linuxbox install fedora /absolute/path/to/application.rpm
linuxbox run fedora application --some-option
linuxbox export fedora editor 'Linux Editor' application
```

For a command-line application that should work offline, give it a
storage ID inside its Linux VM. Use a dedicated, trusted guest with
systemd, guest sudo access and an installed program under `/usr/bin`.

```sh
linuxbox isolated fedora renderer /usr/bin/id
linuxbox isolated cachyos converter /usr/bin/pwd
```

SSH carries the program arguments and output with agent and GUI
forwarding disabled. Guest sudo starts a transient service. Its application
gets an unprivileged dynamic UID, a private network namespace and temporary
directory, a read-only system tree, hidden login homes and a persistent
mode-0700 state directory under `/var/lib/linuxbox-ID`. The same ID on the
same guest reopens the same state. Choose different IDs for unrelated
applications. The guest OS, installed libraries and publicly readable system
files are shared. Give separate trust domains their own VM disks and private
networks. Guest administrators can read all application state. An unsupported
service configuration returns an error without falling back to a normal run.
The guest account must already be authorized for administrative operations.
Never grant unrestricted passwordless `systemd-run` access for this feature.

A confined caller such as Fedora cloud-init may lack permission to send its
pipes to the system bus. For a noninteractive job, use `linuxbox isolated
--journal fedora renderer /usr/bin/id` and read `journalctl -b -u
linuxbox-renderer` in the guest. This mode intentionally records output
and errors in the guest log. Keep sensitive data out of those streams.

`linuxbox install` accepts repository package names or local .deb, .rpm,
and Pacman package archives appropriate to the guest package manager. Local
archives are copied to a private temporary guest directory, installed with the
guest package manager and cleaned up. A jail is started on demand if it is
configured. SSH profiles can connect to running guests. An optional
`--start-profile` launches a prepared bhyve profile on demand and waits up to
120 seconds for the configured key-authenticated SSH endpoint. Use
`--start-guest` to start a vm-bhyve guest by name through `vm desktop ensure`.
Classic Linux X11
applications can be exported into the application menu. For GUI applications
in a jail, an administrator can configure the required X11 socket mount and
per-user Xauthority cookie and register the profile with `--display x11
--xauthority /path/in/guest`. X11 access permits the application to interact
with that display as authorized by the cookie. For a full Wayland, GPU,
USB or Linux-kernel-dependent session, choose a VM profile and use its desktop.

For an individual Wayland window, install Waypipe on both systems and run
the command from a Wayland session. Set up key-based SSH and verify the
guest host key first. Waypipe needs permission to forward Unix sockets.
LinuxBox uses software buffers and disables SSH agent forwarding.

```
linuxbox add editor vm debian-dev --user developer --manager apt --display wayland --start-guest debian
linuxbox run editor gedit
linuxbox send editor "$HOME/Documents/notes.txt"
linuxbox receive editor results.txt "$HOME/Downloads/results.txt"
linuxbox clipboard editor to-guest --guest-display wayland-0
linuxbox clipboard editor from-guest --guest-display :0
```

In VM Center, open **Files and clipboard** for a running guest. Only SSH
accounts registered with its `--start-guest` name or `--start-profile`
appear. Each action runs once as your desktop user. A short-lived Python 3
helper runs under the guest SSH account. The root guest-agent channel stays
separate. Use a trusted guest and check the selected account before sending
private information.

Files go through the guest's private `~/LinuxBox` directory. Transfers
accept regular files up to 1 GiB and verify length and SHA-256 before
publishing a new file. Choose a new name on a filesystem supporting hard
links. Existing destinations are refused. Clipboard transfers require
`wl-clipboard` for Wayland or `xclip` for X11 on the corresponding side
and an active graphical session accessible to that account. Select the
guest's own display. Only UTF-8 text up to 1 MiB is supported. Receiving
replaces your current clipboard. There is no automatic synchronization.

The built-in native profile launches Linux ELF executables enabled by
`linux(4)`, using the host Linux libraries under `/compat/linux` when present.
It can install FreeBSD ports packages supplying additional Linux libraries.

```
linuxbox run native /path/to/linux/executable
linuxbox list
```

### Private networking and standalone jails

VM Center's **New jail** defaults to a private network stack with loopback
only. To give a jail network access, select an existing bridge, an unused
static address with prefix and an optional on-link gateway. The host must
already have the necessary routing and DNS service for the jail. A bridged
jail is reachable on that network subject to the network's firewall rules.

```sh
linuxbox create isolated --vnet
linuxbox create dev --vnet --bridge bridge0 --address 192.0.2.2/24 --gateway 192.0.2.1
```

The host creates an epair on startup and removes its own tagged interface
on release. The jail retains its MAC address across restarts. VM Center
lists running jails and standalone configurations in `/etc/jail.conf.d`.
Only standalone entries have Start and Stop controls. A changed jail ID,
a VM reservation or a pending sleep transition blocks the operation.
Run `sh tools/regression/bsdinstall/linuxbox_vnet.sh` as root on a disposable
FreeBSD system with 192.0.2.0/24 unused to exercise network setup and release.

## Power, networking and disks

`sudo desktopctl sleep` requests the configured FreeBSD suspend mode via
`zzz(8)`. For a workspace with running managed guests, use
`sudo desktopctl sleep --guests`. The tool verifies all guest agents, records
restart intent, requests graceful shutdown in reverse launch order, waits for
VM destruction and device restoration, and prevents other managed launches
until host resume. The resume service starts the profiles again in launch
order. Direct power requests are also checked by the suspend hook.
The desktop profile sets `hw.acpi.suspend_require_ack=1` in its loader
configuration. The kernel cancels a sleep request if devd is unavailable
or the userland preparation fails to acknowledge it within 30 seconds.
Cancelled requests notify the recovery hooks so stopped managed guests
can restart. The suspend scripts use a locked PID file to avoid blocking
later requests or signaling unrelated processes after an interruption.
`sudo desktopctl sleep-status` reports the journal and
`sudo desktopctl sleep-recover` retries an interrupted workspace restoration.
The restart intent is synchronized to `/var/db/freebsd-desktop/sleep.json`.
If the system cold-boots during the transaction, an explicit recovery can
restart the saved guest profiles after validating current ownership.

The kernel exposes counts of completed sleep transitions, failures and
diagnostic bounces. `sudo desktopctl wake-report` displays the counters,
the wake history, attached devices still suspended and device inventory changes.
PCI drivers wait for their original configuration IDs to return before
restoring state. `sudo desktopctl wake-recover` retries eligible devices from
the pre-sleep inventory, in parent-first order, and pending Wi-Fi or Bluetooth
recovery. Detailed logs reside in
`/var/log/freebsd-desktop-sleep`. After wake the recovery service checks
previously connected WLAN interfaces with bounded reassociation retries and
reinitializes an unresponsive USB Bluetooth stack when its recorded hardware
identity matches. The desktop includes Workstation Settings, Wi-Fi Manager
and the native `bluetooth-config` pairing utility. The Bluetooth Devices
menu item opens the pairing utility in a terminal.

On the QEMU Q35 virtual chipset, the amd64 wake path restores the saved PCIe
configuration aperture and ACPI PM I/O decode before starting APs. The
rebuilt kernel has passed repeated real S3 transitions with VirtIO storage
I/O and zero remaining suspended devices inside KVM. Three additional cycles
also restored I/O to a mounted NVMe filesystem. Physical firmware and driver
recovery remain part of acceptance testing.

`sudo desktopctl hibernate [--guests]` requests the hibernation sleep type
configured in `kern.power.hibernate` through `zzz -H`. The kernel supports
firmware S4BIOS and the opt-in EFI software S4 transaction on supported KVM
guests. Disk Manager and `gpart` recognize a dedicated
`freebsd-hibernate` GPT partition. `desktopctl hibernate-storage` reports the
enablement flag, required capacity, current storage claim, partition UUID,
storage transport (`virtio-pci` or `nvme-pci`) and polled writer availability.

The validated software S4 configuration uses a Q35 KVM guest booted with EFI,
modern VirtIO PCI block or standard PCI NVMe storage and the matching FreeBSD
kernel and EFI loader. The NVMe transport supports ordinary NVM namespaces with
512-byte or 4 KiB sectors and both the CAM `nda` and legacy `nvd` stack.
Enable the experimental path with `hw.hibernate.enable="1"` in the guest's
loader configuration before booting. The guest must have no exposed DMA
remapping tables or enabled Secure Boot. Use Disk Manager to prepare a
dedicated partition of at least the reported capacity, then pass its device
name to `sudo desktopctl hibernate-storage`. The kernel checks the partition
type, size and sector geometry and excludes conflicting writers.
Workstation Settings enables Hibernate after the configured software path
has a claimed partition with a polled writer.
`sudo desktopctl hibernate-storage off` releases the claim.
For supported modern VirtIO PCI block and PCI NVMe devices with direct coherent
DMA, the kernel registers an independent polled transport. Queues, descriptors,
NVMe PRP lists and bounce buffers reside in reserved pages. The test drains and
resets the normal driver, fences PCI bus mastering, transfers directly with
the polled queues, then fences the isolated queues and restores the normal
driver. NVMe registration records the controller and namespace identity and
validates the LBA format and capacity at transport takeover.

```sh
sudo desktopctl hibernate-test sector
sudo desktopctl hibernate-test image
```

The sector test writes and restores one reserved-prefix block. The image test
requires an empty commit block, temporarily saves the first 128 KiB of the
claimed partition, writes a synthetic ELF image, verifies and loads its payload,
consumes the commit and restores the original bytes. Both diagnostics are
available under Power and Storage in Workstation Settings. The tests passed ten
consecutive cycles on a disposable FreeBSD VirtIO disk, including preservation
of an occupied commit block.

The amd64 kernel also provides a PCI DMA rehearsal in the ACPI suspend-bounce
path. After processes, filesystems and all device drivers are suspended, it
records the PCI endpoint bus-master permissions, clears them, checks pending
transactions and restores the original permissions before driver resume.
On an idle test host, use the existing suspend-bounce control together with
the DMA diagnostic.

```sh
sudo sysctl debug.acpi.suspend_bounce=1 hw.hibernate.dma_test=1
sudo acpiconf -s 3
sysctl hw.hibernate.dma_test_cycles hw.hibernate.dma_test_endpoints
sudo sysctl debug.acpi.suspend_bounce=0 hw.hibernate.dma_test=0
```

Three complete driver-suspend and resume rehearsals checked seven PCI
endpoints in a FreeBSD KVM guest, with resumed disk I/O and zero remaining
suspended devices. Workstation Settings reports the diagnostic counters.

The amd64 image engine reserves low-memory restore pages, excludes those pages
from saved RAM, writes the ELF image and commits a SHA-256 integrity record
after a durable flush. The EFI loader provides `hibernate_check <image-file>`
for read-only validation and `hibernate_resume <disk-unit> <GPT-partition-index>`
for experimental restoration of a deliberately prepared image.
`hibernate_arm <disk-unit> <GPT-partition-index>` verifies a committed image
and records its partition UUID and digest in a one-shot FreeBSD EFI variable.
On the next EFI boot the loader consumes the request, locates the exact
partition and verifies the same image. It rejects duplicate partition UUIDs
and changed images. The restore
path verifies the hardware signature, firmware memory map and CPU paging mode,
loads free pages directly, stages overlapping boot-services pages, consumes
the commit, and restores the saved memory and CPU continuation after exiting EFI
boot services. A synthetic continuation has resumed in OVMF through both explicit and
automatic resume. The kernel now prearms a unique EFI transaction token,
freezes processes and filesystems, stops normal device I/O, fences PCI DMA,
suspends secondary CPUs and captures the live kernel on a reserved writer
stack. The loader discovers the dedicated storage device, verifies the
transaction and original PCI endpoint fingerprint, and stages overlapping
firmware memory including low memory. It reserves individual EFI memory
extents and replans on allocation conflicts. After EFI boot services exit,
it fences endpoint bus mastering and checks pending PCIe transactions before
the trampoline copies staged memory.
After real poweroff it restores the original CPU continuation and resumes
drivers. Two sets of three consecutive cold-restoration cycles and a further
cycle with the standard world-built Lua loader preserved the live shell
PID and memory and completed fresh disk I/O. NVMe also passed real poweroff
and cold restoration with both sector sizes, preserving a live shell and
working filesystems on the root VirtIO disk and the hibernation NVMe disk.
The legacy `nvd` stack completed an initial cold-restoration cycle and two
more cycles on the synced kernel and loader. Four consecutive
NVMe and three VirtIO cycles passed with the revised loader, including
successful replanning after EFI allocation conflicts. Adding a PCI endpoint
between poweroff and cold boot correctly refused the saved image before its
commit was consumed. The native test also verified the original commit marker
on the reserved partition after the cold boot.
Physical storage acceptance, SATA and other transports, IOMMU restoration,
hardware-specific GPU/USB wake, Secure Boot authentication and encrypted
image support remain under development.
[FreeBSD hibernation project status](https://freebsdfoundation.github.io/proj-laptop/quarterly-updates/2026-Q3/).
[NVMe specifications](https://nvmexpress.org/SPECIFICATIONS/).

Disk Manager reads GEOM's XML topology without requiring administrator access.
It shows partition sizes, types and free extents. It supports creating an empty
GPT table, adding aligned partitions, growing an existing partition into
adjacent free space, deleting partitions and removing an empty table. It can
format compatible partitions as UFS, FAT12/16/32 or ext2/3/4 and expand an
existing UFS filesystem. Ext operations require `e2fsprogs-core`. Changes
require a password-authenticated sudo operation and explicit confirmation of
the selected disk. The privileged process revalidates the disk identity and
layout after authentication. Active providers, corrupt tables and pending
GEOM edits are excluded from modification.

**Back up GPT** saves a JSON layout with partition indexes, types, sector
ranges, simple labels and supported boot attributes. **Restore GPT** shows
the proposed layout under Details and runs `gpart restore -l` only on a disk
without a partition table and with matching capacity and sector size. Raw
data can still be lost. Back up files and boot code separately. Restoring
creates new UUIDs, so check boot, mount and hibernation references. Labels
with spaces and custom type GUIDs are unsupported.

**Shrink ext** works on offline Linux data partitions. It checks the
filesystem, shrinks it if needed, then verifies that the result fits before
shortening the GPT partition. If the last step fails the smaller filesystem
can remain inside the original partition. Inspect the layout before retrying.

**Move** requires an idle GPT disk, a spare entry and a separate aligned free
extent large enough for the whole partition. It supports unflagged FreeBSD
UFS, Linux data and Microsoft basic data partitions. Disk Manager stages a
copy, flushes it, compares every byte and verifies the proposed layout before
committing. A pre-commit copy failure triggers `gpart undo`. After a commit
error, inspect both GPT copies before further writes. **Back up the data
first.** The partition index and label are retained, the partition UUID can
change, and old data remains in the vacated space. Update UUID references
before booting or mounting the moved partition.

### ZFS storage

**Workstation Settings → Adamantium Control** includes **ZFS storage** when
the host reports available pools and datasets. The page shows pool health,
capacity, allocation, fragmentation, deduplication, scrub and resilver state,
the root dataset, and details for the selected pool, dataset and snapshot.
If the running root cannot be verified, the page keeps inventory and
scrubs available and disables dataset creation, destruction, rollback,
backup and restore. Refresh the inventory after resolving the mount or
dataset error.

**Open a Clean Copy** can share a verified base image using a ZFS clone.
Each guest stores its own changes. This works with pool-wide deduplication
off. Sparse file disks allocate space as data is written. Discard can
release unused blocks while retaining the virtual disk capacity. Snapshots
and clones can keep old blocks allocated. Monitor free space in the host
pool as well as inside each guest.

A scrub verifies checksums and can repair damaged data when a valid
replica is available. Keep a separate backup in case the pool is lost.
For a consistent VM snapshot, shut the guest down cleanly before taking
the snapshot and keep it stopped during rollback. Rolling back discards
later changes on that dataset. Check which other guests store data there.

The ZFS storage page manages the selected pool and datasets.
It creates and destroys snapshots and datasets, rolls snapshots back, starts
and stops scrubs, and clears pool errors. Host inventory refreshes need no
privilege; each action is sent through the typed PolicyKit helper with
active local user authorization and asks for confirmation first, defaulting
to No. The same operations are available from the command line:

```sh
adamantiumctl zfs status
adamantiumctl --json zfs status
sudo adamantiumctl zfs snapshot-create zroot/data demo-2026
sudo adamantiumctl zfs snapshot-rollback zroot/data@demo-2026
sudo adamantiumctl zfs snapshot-destroy zroot/data@demo-2026
sudo adamantiumctl zfs dataset-create zroot/data/scratch
sudo adamantiumctl zfs dataset-destroy zroot/data/scratch
sudo adamantiumctl zfs scrub-start zroot
sudo adamantiumctl zfs scrub-stop zroot
sudo adamantiumctl zfs clear zroot
```

`status` is read-only. Mutations require root in a host session (not a
jail) on FreeBSD and take an exclusive lock at
`/var/run/adamantium-zfs.lock`; a second concurrent operation reports that
another ZFS operation is in progress. Under the lock, the manager reads
fresh status, validates the request against OpenZFS naming rules, runs the
command and returns refreshed status with a message.

The manager protects boot environments. It refuses to roll a snapshot back
when the snapshot's dataset is the root dataset, an ancestor of the root
dataset or a boot-environment dataset. Dataset destruction is refused for
protected datasets, pool root datasets, mounted datasets, datasets with
children or snapshots, and datasets that are the origin of a dependent
clone. New datasets are refused under boot-environment datasets, inside
volumes and on name conflicts, and must fit OpenZFS component, 50-level
depth and 256-byte full-name limits. A scrub start is refused while a pool is
resilvering or already scrubbing (not paused), and a scrub stop requires an
active scrub. Use `zpool` and `zfs` directly for pool creation and destruction,
device replacement, key management and advanced replication options.

#### Back up a snapshot and restore a copy

The **ZFS storage** page can copy a filesystem or volume snapshot
to a different imported pool. Put that pool on separate physical storage.
A second pool on the same disk shares the risk of losing the disk.
Keep a tested offline copy and store any encryption keys separately.

1. Shut down guests that write to the dataset and quiesce applications.
   Create a snapshot for **each** dataset needed for recovery, including
   VM configuration and any separate disk volumes. The operation excludes
   child datasets. Resume the applications after all snapshots are taken.
2. Select a snapshot and choose **Back up snapshot…**. Enter a new
   destination under an existing filesystem on another pool. The first
   transfer creates a read-only, unmounted backup. Volume devices stay hidden.
3. Keep the last shared snapshot on both sides. For the next backup choose
   a newer source snapshot and the same destination. The manager sends
   only the changes since the destination's latest matching snapshot.
   It identifies the base by snapshot GUID, even after a rename. It skips
   an identical snapshot and refuses a conflicting history.
   If the common base is gone, choose a fresh destination.
4. To test recovery, select the snapshot **on the backup pool**, choose
   **Restore a copy…** and give it a new name. Existing datasets stay
   intact. Restores remain offline until you explicitly activate them.

For example, with pools `zroot` and `vault` already imported, the same
workflow at the command line is

```sh
sudo adam zfs snapshot-create zroot/data daily-01
sudo adam zfs backup zroot/data@daily-01 vault/data
# After the next consistent snapshot
sudo adam zfs snapshot-create zroot/data daily-02
sudo adam zfs backup zroot/data@daily-02 vault/data
adam zfs status
sudo adam zfs restore vault/data@daily-01 zroot/recovered
```

For a recovered filesystem, choose an unused mount point and inspect the
files before returning them to service. For an encrypted copy first load
the original key using `zfs load-key` with the appropriate key location.

```sh
sudo zfs set mountpoint=/mnt/recovered zroot/recovered
sudo zfs mount -o ro zroot/recovered
```

For a recovered **volume**, review the device name and guest configuration
before setting `volmode=dev` on the recovered volume. Do not attach both
copies of a disk with the same identity to a running guest.

Backup and restore use local ZFS send and receive without forced rollback.
Encrypted sources use raw streams and can remain locked. Matching snapshot
GUIDs in the inventory identify copies across imported pools, including
renamed datasets. They do not prove that every block can still be read.
Scrub the backup pool and regularly restore and compare real files.
Transfers are manual. The manager does not schedule backups, prune old
snapshots or copy an entire boot environment tree.

## High-performance guests and resource placement

Bhyve provides modern VirtIO PCI block, network, input and console devices. The
gaming profile pins virtual CPU threads to physical siblings, directs I/O
workers to reserved host cores, wires guest memory, checks memory headroom
including evictable ZFS ARC and learns disk read working sets. It also
supports the GPU's physically allocated Resizable BAR, optional
per-device interrupt affinity and opt-in write-combining for eligible
prefetchable GPU BARs. The Intel VMM loads validated guest PAT state when
hardware permits, allowing the guest's own driver to select compatible
cache attributes. Disjoint passthrough devices can be assigned
to simultaneous guest profiles. The profile recovery journals preserve
ownership and restore device drivers, interrupt affinity and BAR cache
policy when a VM exits. The GPU write-combining mask is selected using
`wc_bars` in the profile after reviewing `dev.ppt.N.wc_supported` for that
device. The default remains uncached, and selected mappings require physical
GPU validation. See the [profile instructions](../../../share/examples/bhyve/README.profile).

Single-device USB profiles claim the physical connection until recovery and
allow the guest to change its configuration and alternate interfaces.
Isochronous audio or video transfers use two bounded asynchronous batches
per endpoint, preserving guest event order and packet completion metadata.
SuperSpeedPlus links report their physical speed and lane count. Exact
physical/virtual frame-clock alignment, bulk streams, device reset and
automatic reattachment need further work. Use a dedicated PCI USB controller
for the VR and high-end HID acceptance tests.

See the bhyve examples for configuration details, cache warming and
benchmark procedures. On the FreeBSD desktop, use:

```
sudo vmprofile stop /etc/bhyve/gaming.profile
sudo vmprofile status
desktopctl vm-cache
desktopctl devices
```

Copy `cachyos-guest-setup.sh` and `cachyos-game.sh` from the bhyve examples
into the installed CachyOS guest. The setup script installs the CachyOS
gaming packages and `adamantium-game` for per-game scaling, Proton runners
and frame-time capture. Obtain the NVIDIA driver matching the guest kernel
through CachyOS. See the [guest setup and benchmarks](../../../share/examples/bhyve/README.profile)
and the [CachyOS gaming guide](https://wiki.cachyos.org/configuration/gaming/).

In the guest, run `adamantium-game check --require-steam --require-gpu --require-proton`.
Add `--require-wine` if you also run Windows programs outside Proton.
The check leaves Steam closed. For [Steam on Linux](https://github.com/ValveSoftware/steam-for-linux),
install matching 32-bit and 64-bit graphics drivers and run the
[rendering tests](../../../tools/regression/bsdinstall/README.md#controller-identity-vulkan-and-proton)
before testing your game. For gaming, use the assigned GPU's display or
an accelerated stream. The VM console is useful for setup and recovery.

The netmap and VALE backends publish deferred VirtIO transmissions at the
end of bounded batches, reclaim slots before dropping a packet and reserve
space for all fragments. TAP keeps its direct receive mode. For guest-native
networking, assign an independent physical NIC through the existing PCI
passthrough profile and retain a separate VirtIO management interface. The
Linux guest can then use its native driver, offloads and firmware.

The design draws on QEMU's separation of virtual CPU and I/O execution,
Xen's CPU placement and device-assignment model, VMware's CPU and memory
reservations for latency-sensitive workloads, and Bottles' isolated
application environments. The FreeBSD implementation combines those
approaches with bhyve, LinuxBox, ZFS ARC, boot environments and jails.
[QEMU I/O threads](https://www.qemu.org/docs/master/devel/multiple-iothreads.html),
[Xen xl](https://xenbits.xenproject.org/docs/4.15-testing/man/xl.1.html),
[VMware latency sensitivity](https://knowledge.broadcom.com/external/article/372084),
[Bottles environments](https://docs.usebottles.com/getting-started/environments),
[OpenZFS caching](https://openzfs.github.io/openzfs-docs/Performance%20and%20Tuning/Workload%20Tuning.html).

## Wireless and mesh communications

Open **Workstation Settings → Network & Bluetooth**, select the station
interface, then choose **Join network** or **Hidden network**. The list
shows the security mode, frequency and signal for the strongest matching
access point. Use **Saved networks** to reconnect or forget a desktop
profile. The dialog supports WPA2 personal, WPA3 SAE, transition mode,
enhanced open, open networks and enterprise authentication.

For enterprise Wi-Fi, choose PEAP with MSCHAPv2 or TTLS with PAP. Use
the identity, authentication server domain and certificate authority
specified by your network administrator. Choose system trust or select
one PEM certificate. The desktop reads the certificate as the signed-in
user and stores it with that network's profile. Forgetting the network
removes the embedded certificate. The system trust store stays unchanged.
The 6 GHz enterprise profile requires SHA-256 key management and PMF.

Desktop setup creates a root-only `/etc/desktop-wifi` directory.
The rc service loads an extra file for each wireless interface unless
an administrator has already supplied `-I`. The desktop passes the
password over standard input to the authorized helper. A trial profile
stays under `/var/run/desktop-wifi` until the supplicant reports the
selected profile, SSID, active frequency and key management method.
The BSD driver reports the station channel on association and reassociation.
The profile checks reject an unknown frequency, missing PMF on protected
modes, and a 6 GHz connection reporting legacy SAE password derivation.
Failure restores the
previous networks. Only interfaces configured for DHCP trigger a lease
restart. Forgetting a desktop network leaves the primary configuration
untouched, so an independently configured entry there can still connect.
Profile transactions retry the supplicant ping and `reconfigure` command a
bounded number of times. `desktopctl wifi reconnect` restarts an
unresponsive supplicant and requests reconnection; `desktopctl wifi recover`
also starts an absent configured interface and skips a connection that is
already complete or making progress.

To repeat the [Wi-Fi regression](../../../tools/regression/net80211/assoc/desktop_wifi.sh),
use a disposable FreeBSD installation before desktop setup, without a
supplicant configuration or wireless devices. Build `tools/tools/wtap`,
put `wtap` and `vis_map` on the root shell's search path, and run
`sh tools/regression/net80211/assoc/desktop_wifi.sh` from the source root.
It starts a WPA2/CCMP access point and two stations, tests independent
profiles, restarts the supplicant, and verifies that an incorrect password
leaves the working credentials intact. It then runs an enterprise AP with
a temporary CA, verifies TTLS and PEAP, rejects a mismatched server domain,
and checks the saved profile and frequency after reconnecting. It recreates
the AP and station with mandatory PMF for each of WPA2 Personal, WPA3 SAE
hash-to-element and Enhanced Open (OWE). Each profile must use CCMP, finish
group rekey, reconnect after a supplicant restart and leave the primary
configuration intact when forgotten.

The installer requests Wireshark, MeshCore CLI, Reticulum, serial tools and
pipx from Ports. The Meshtastic launcher installs the Python CLI in a
private user environment on first use, retaining it for subsequent offline
use. Connect to a serial device through its FreeBSD callout device path
(such as `/dev/cuaU0`) or use a node's TCP address. The dialer group grants
normal desktop accounts access to the serial devices. Configure the radio
region and the Reticulum interfaces according to the actual hardware and
network before transmitting.

```
desktopctl radios
desktopctl wifi status
desktopctl wifi capabilities wlan0
sudo desktopctl wifi nearby wlan0
sudo desktopctl wifi saved wlan0
sudo desktopctl wifi access-points wlan0
sudo desktopctl wifi scan wlan0
sudo desktopctl wifi scan6 wlan0
sudo desktopctl wifi reconnect wlan0
sudo desktopctl wifi recover wlan0
meshcore-cli -s /dev/cuaU0 infos
desktop-meshtastic --port /dev/cuaU1 --info
desktop-meshtastic --update-client
rnstatus
```

Workstation Settings shows the current BSSID and available management frame
protection information. **Check sign-in** uses the selected interface's
[advertised portal](https://www.rfc-editor.org/rfc/rfc8910.html) and the
[captive portal API](https://www.rfc-editor.org/rfc/rfc8908.html).
An inventory refresh makes no portal request. Confirm the API host first,
then check the destination before opening a browser. Conflicting DHCP and
IPv6 advertisements, a route through a different interface, an untrusted
certificate or a redirect will stop the check. The browser uses the normal
desktop network settings.

For a saved protected desktop network, use **Network & Bluetooth → Switch
access point** to choose a specific radio on the same network by BSSID,
frequency and signal level. The connection may pause while the station
authenticates again. The selection is temporary. The command-line
`access-points` action lists the hexadecimal SSID, current BSSID, candidate
BSSID, frequency in MHz and signal in dBm. Pass the first three fields of a
chosen row on standard input to `sudo desktopctl wifi roam wlan0`. The
helper rescans, checks the original connection and requires the supplicant
to confirm a recent observation of the destination. It verifies the new
BSSID, profile, authentication method and management frame protection after
association. It leaves saved profiles and normal automatic roaming intact.

Native wireless scans now decode HE channel maps, 6 GHz operation, EHT
operation and multi-link advertisements, and recognize sub-GHz (HaLow)
capability elements. LinuxKPI channel/frequency helpers now cover the 6 GHz
grid (including channel 2 at 5935 MHz), 60 GHz channels and conventional
4.9 GHz channel numbering. The capabilities command reports the driver's
channels and regulatory settings together with the supplicant's supported
modes and authentication methods. A scanned access point's advertised features
and the host's negotiated mode are distinct measurements. The driver inventory
now includes exact kHz frequencies, HT/VHT/HE/EHT capability flags and 320 MHz
support. EHT/EML wire fields and HE/EHT rate calculations have been corrected.

Experimental HE station association supports 20/40 MHz on 2.4 GHz and
20/40/80/160 MHz on 5 GHz where the driver and access point provide the
corresponding channel and rate capabilities. EHT single-link negotiation
includes width-specific MCS/NSS admission, PPE threshold selection, and
operation puncturing subject to the negotiated channel and driver restrictions.
For an rtw89 test adapter,
configure the following tunables before attaching the driver and enable HE
on the WLAN interface before association.

```sh
# /boot/loader.conf.d/desktop-wifi-he.conf
compat.linuxkpi.rtw89_support_ht="1"
compat.linuxkpi.rtw89_support_vht="1"
compat.linuxkpi.rtw89_support_he="1"
# Optional on EHT-capable rtw89 hardware
compat.linuxkpi.rtw89_support_eht="1"
# After boot, on the test interface
sudo ifconfig wlan0 he
# Enable experimental EHT negotiation where supported
sudo ifconfig wlan0 eht
ifconfig wlan0 list sta
desktopctl wifi capabilities wlan0
```

For Intel AX201/AX1650i (`8086:06f0`), `fwget -n pci` selects the
22000-series iwlwifi firmware. `fwget -n usb` selects Intel Bluetooth firmware
for the matching 8087:0026 controller. Run `sudo fwget pci usb` when preparing
the installed host. The AX201 provides Wi-Fi 6 in 2.4 and 5 GHz. For an
experimental native HE test on Intel hardware, configure
`compat.linuxkpi.iwlwifi_11n_disable="0"`,
`compat.linuxkpi.iwlwifi_disable_11ac="0"` and
`compat.linuxkpi.iwlwifi_disable_11ax="0"` in the loader configuration before
driver attachment, then enable HE on the WLAN interface as shown above.
EHT-capable Intel adapters additionally have the opt-in
`compat.linuxkpi.iwlwifi_disable_11be="0"` tunable. Validate the actual mode
with the station listing after association. Firmware package selection passed
a device-ID fixture test. The radio discovery baseline was exercised on the
available CachyOS host.
[Intel wireless driver](https://man.freebsd.org/cgi/man.cgi?apropos=0&manpath=FreeBSD+15.0-RELEASE&query=iwlwifi&sektion=4),
[Intel Bluetooth firmware package](https://www.freshports.org/comms/iwmbt-firmware/).

The station listing reports HE and EHT after successful negotiation. LinuxKPI
validates channel geometry in kHz, checks constituent channels against driver
regulatory flags, validates 6 GHz channel grids, 80/160/320 MHz EHT puncturing
patterns and advertised 320 MHz capabilities, and handles narrow 1/2/4/8/16 MHz
S1G channel definitions, including a 2 MHz primary sibling lookup and
operation-element resolution against the driver's regional channel table.
On suitable hardware-offload drivers, `ifconfig wlan0 scan6` performs a passive
6 GHz discovery scan using the driver's permitted channels. The station scan
list includes the validated HE 6 GHz operation fields. `ifconfig -v wlan0 list scan`
reports management frame protection (PMF), the group-management cipher and
RSN compatibility with 6 GHz requirements. The station protection path now
verifies BIP-CMAC-128/256 and BIP-GMAC-128/256 integrity and replay counters, keeps separate IGTK
slots, handles protected CCMP/GCMP unicast management frames, and responds
to authenticated SA Query requests. An authorized station initiates a
protected SA Query on an unexpected unprotected unicast disconnect with
reason 6 or 7 from its AP. Retries share a deadline and any matching protected
reply ends the query. Native PMF vectors, replay rejection and SA Query
state tests passed. The BSD supplicant backend uses its native SAE exchange for WPA3
authentication, preserves RSN Extension information, verifies selected AKM
and cipher compatibility and requires hash-to-element for SAE and PMF on
6 GHz. OWE is built into the native supplicant. The BSD backend passes its
Diffie-Hellman association request element and the kernel returns validated
association-response IEs and reject status through routing-socket events. A
native `wtap` access point and station exchanged 520 association-response IE
bytes successfully, including two large vendor elements.

FreeBSD hostapd and net80211 now complete the SAE H2E and OWE exchanges
on wtap. The simulated medium uses software encryption. The AP keeps
transmit integrity keys separate from each station's receive keys and
records the negotiated PMF policy for each peer. The AP passes the station's
full association request elements to hostapd so it can check the RSN
extension against the handshake. For OWE the kernel waits for a matching
hostapd reply before joining the station. A retry, AP reconfiguration or
three-second timeout invalidates the previous request.

These regression results cover channel 1 at 2412 MHz with simulated radios.
Hardware offload, 6 GHz operation and recovery of a stale protected
association after an abrupt client loss still need interoperability tests.
The managed 6 GHz station path requires explicit HE enablement, an LPI AP,
firmware self-managed regulatory permission for every constituent channel
and matching HE 6 GHz capabilities. EHT 320 MHz is selected when the driver,
AP and channel geometry all permit it. On capable interfaces, supplicant
scans combine ordinary scans with passive 6 GHz discovery.

Verbose wireless scans decode Basic Multi-Link common information, MLD
addresses, affiliated link addresses and EML capabilities, including fragmented
elements. The traffic-to-link mapping parser validates TID directions, default
mappings, per-TID link masks and scheduled changes. The versioned native scan
result ABI supplies the beacon TSF and elapsed scan age to ifconfig and the BSD
supplicant backend, while preserving the original ioctl. Verbose scans report
the AP's common advertised link mask and switch countdown, including wrapped
TSF values and stale announcements. LinuxKPI exposes valid, dormant, suspended
and usable links and evaluates active sets against every uplink and downlink
TID and the radio concurrency budget. A native wtap association exercised both
scan result versions. The native MLO association parser verifies requested
secondary link addresses, per-link admission status and change counters,
retains beacon and DTIM timing, and excludes rejected links from the
admitted mask. Verbose scans report the preparation and switch deadlines.
The HaLow driver compatibility layer validates
advertised 1/2/4/8/16 MHz capabilities, fractional channel frequencies and S1G
beacon metadata, and reports the admissible widths and channel access policy.
The native SDIO layer provides serialized host claims, checked CMD52/CMD53
status, checked card-information tuple bounds, block-size setup, function
enablement, bounded bulk and FIFO transfers. The CAM SDIO bus now provides
function interrupt registration, verified CCCR interrupt masks and a sleepable
pending-register poller for hosts without SDIO interrupt delivery. The
`linuxkpi_sdio` module connects Linux-style SDIO drivers to the native bus,
including a shared card/function table, driver matching, CMD52/CMD53 access,
host claims and IRQ callbacks. Load a ported radio driver as a kernel module
with a dependency on `linuxkpi_sdio`. A simulated native two-function card
passed driver attachment, endian-correct register access, bulk and FIFO
transfers, IRQ gating and release, and detach. The transport currently offers
polling and reports unsupported host power-preservation capabilities.
The native Morse Micro SDIO transport supports the separate register and
bulk address windows, checked transfers across 64 KiB boundaries and
hosted ELF32 firmware staging into chip-approved RAM ranges. It recognizes
the vendor's SDIO identifier, invalidates the window cache after transport
failures and accepts only validated loadable segments. A simulated
two-function device passed native firmware staging and recovery tests.
Physical WPA3/OWE association, 320 MHz operation, BIP-GMAC interoperability,
multi-link association, per-link keys, channel contexts and actual scheduled
driver link transitions, regional power policies, HaLow MAC, board
calibration, chip-specific boot and firmware security verification remain
under development.
[GMAC definition](https://csrc.nist.gov/pubs/sp/800/38/d/final),
[Morse Micro HaLow driver](https://github.com/MorseMicro/morse_driver).
[FreeBSD wireless status](https://www.freebsd.org/status/report-2026-07-2026-09/lkpi-wireless/),
[experimental HE station work](https://lists.freebsd.org/archives/freebsd-wireless/2026-November/004526.html),
[integrated HE source revision](https://github.com/denislemire/freebsd-src/tree/d9d1261fa59b697a5ef22600b4774c3b0698e839).

Bluetooth controller reporting recognizes Core versions through 7.0, and
hccontrol supports legacy and extended LE scans with a bounded duration
and optional LE Coded PHY. Replace ubt0hci with the node shown by
`hccontrol read_node_list`.

```
desktopctl ble-status ubt0hci
hccontrol -n ubt0hci read_local_version_information
hccontrol -n ubt0hci le_read_local_supported_features
hccontrol -n ubt0hci le_read_all_local_supported_features
sudo hccontrol -n ubt0hci le_read_all_remote_features 0
hccontrol -n ubt0hci le_read_buffer_size -v 2
hccontrol -n ubt0hci le_read_maximum_data_length
hccontrol -n ubt0hci le_read_maximum_data_length hdt
hccontrol -n ubt0hci le_read_suggested_data_length
sudo desktopctl ble-scan ubt0hci auto
sudo desktopctl ble-scan ubt0hci extended
sudo desktopctl ble-scan ubt0hci auto 32 32 duplicates
```

The all-features query requires a controller supporting the corresponding
Bluetooth 6.0-or-later HCI command. Extended scanning requires an appropriate
controller and its extended command mode. Switch between legacy and extended
command modes after a controller reset during an idle session.
Interval and window are specified in 0.625 ms units. The last example
requests continuous scanning with a 20 ms window and duplicate reports,
which makes report timing observable at the cost of additional traffic.
For connected LE devices, `le_read_phy <handle>` reports the negotiated
transmit and receive PHY, including LE HDT. The Bluetooth 7.0 maximum and
suggested data-length commands accept PHY selectors on supporting controllers
and report payload and packet duration limits. Administrators can use
`sudo hccontrol -n ubt0hci le_set_default_phy 2m` to request 2M for future
connections, `le_set_default_phy auto` to remove the preference, and
`le_write_suggested_data_length` to tune the default packet payload and
duration. The controller and remote device decide the actual link parameters.
Enable LE events with `sudo hccontrol -n ubt0hci le_enable enable` before
requesting connection updates. For a connected device with handle 0, examples
include `le_set_phy 0 2m`, `le_connection_update 0 6 12 0 100` and
`le_set_data_length 0 251 2120`. With Bluetooth 7.0 HDT hardware, select the
`hdt` PHY family in the data-length command. `le_watch_link 0 30` records
negotiated PHY, connection intervals and payload changes. Enhanced connection
complete events preserve the controller-reported identity and timing fields.
On a Core 7.0 HDT-capable controller, `le_set_hdt_defaults 128 auto 0x7`
sets the default 128-bit MIC, automatic packet format and preferred HDT2/3/4
rates for future connections. Use `le_set_phy 0 hdt --hdt-rates 0x7
--hdt-mic 128 --hdt-format auto` for a connected device. The expanded remote
feature command correlates the completion event with the selected connection
and reports only valid feature pages. `desktopctl ble-link ubt0hci 0` reports
the negotiated parameters, PHY, cached data limits and remote features from
the native kernel HCI state, including encryption state and Core 7.0 key
schedule and MIC metadata when reported. The initial low-latency connection preference and
automatic replies to valid remote connection parameter requests are controlled
by `net.bluetooth.hci.le_low_latency` and `net.bluetooth.hci.le_auto_params`.
The native `btgatt` client uses the LE ATT fixed L2CAP channel. It negotiates
the MTU, discovers primary services, characteristics and descriptors, reads long attribute
values, confirms indications, subscribes to notifications and sends acknowledged writes.
The subscription checks the client characteristic configuration descriptor
and restores its previous value when the subscription ends. Select `-r` for
a random device address, `-a` for a local adapter, and `-e` to require an
encrypted connection.

```sh
btgatt 01:23:45:67:89:ab services
btgatt -r 01:23:45:67:89:ab characteristics
btgatt -e 01:23:45:67:89:ab read 0x0025
btgatt -e 01:23:45:67:89:ab descriptors 0x0026 0x0029
btgatt -e 01:23:45:67:89:ab subscribe 0x0025 0x0026 notify 60
```

Native LE Secure Connections pairing uses P-256 ECDH, authenticated Numeric
Comparison by default, and explicit Just Works when required. The local bond
store is administrator-owned and per-adapter/per-peer, with atomic publication
and reuse through controller encryption. The SMP initiator negotiates identity
key distribution and persists a peer's IRK and stable public or static random
identity on the encrypted pairing channel. It resolves the current observed
resolvable private address against saved bonds and retains compatibility with
existing bond records. The native GATT diagnostic server supports discovery, long reads,
transactional writes, notifications and confirmed indications. HID diagnostics
discover Report Maps and Report References, subscribe to multiple input reports
and restore changed subscriptions on normal exit.

```sh
sudo btgatt -n ubt0hci 01:23:45:67:89:ab pair
sudo btgatt -b -n ubt0hci 01:23:45:67:89:ab controller-add
sudo btgatt -b -n ubt0hci 01:23:45:67:89:ab controller-remove
sudo btgatt -b -n ubt0hci 01:23:45:67:89:ab services
sudo btgatt -b -n ubt0hci 01:23:45:67:89:ab hid 30
sudo btgatt -b -n ubt0hci 01:23:45:67:89:ab serve abcd
# Use the currently observed random address for a bonded private-address device.
sudo btgatt -r -b -n ubt0hci 70:81:94:0d:fb:aa hid-input
```

Workstation Settings provides LE pairing, bonded input and LE Audio playback,
microphone and duplex headset launchers.
`btgatt hid-input` creates a privileged virtual HID transport and delivers
validated reports to native FreeBSD HID drivers and evdev input devices.
Two independent reports reached separate native mouse collections in a
FreeBSD guest and detached cleanly on exit.

The connected LE Audio implementation provides native HCI isochronous
framing, independent controller credits, CIS establishment events, directional
data paths and Bluetooth USB bulk serialization support. It incorporates
standard LC3 from [liblc3 v1.1.3](https://github.com/google/liblc3/releases/tag/v1.1.3)
in the base build. `btgatt audio-info` displays PACS and ASE capabilities.
`btgatt audio-session` negotiates codec and QoS configuration over a persistent
encrypted GATT link. It subscribes to ASE state changes, correlates control
point results with the observed endpoint state, handles source-specific
receiver start/stop and releases owned endpoints and subscriptions on exit.
`hccontrol` initializes ISO, allocates CIG/CIS
handles and opens transparent data paths. `btiso` streams signed 16-bit
little-endian PCM, pacing encoded SDUs to the controller and performing
packet-loss concealment on receive. `btiso cigs ubt0hci` lists the configured
controller groups so a new desktop stream can allocate an unused CIG.

```sh
sudo btgatt -b -n ubt0hci 01:23:45:67:89:ab hid-input
sudo hccontrol -n ubt0hci le_iso_enable
sudo btgatt -b -n ubt0hci 01:23:45:67:89:ab audio-info
sudo btgatt -b -n ubt0hci 01:23:45:67:89:ab audio-session
btiso selftest
```

For an already bonded LE Audio peripheral, use the new desktop launcher from
the signed-in Plasma session. It selects a compatible mono or stereo LC3 configuration,
uses the remote PACS available contexts and ASE QoS preferences, creates the
CIG and CIS, and verifies the configured QoS before starting PCM transport.
Duplex uses one CIS with independent transmit and receive codec formats.
Automatic stereo playback selects a single ASE advertising front-left and
front-right locations with both channels available in a codec frame block.

```sh
desktop-leaudio ubt0hci 01:23:45:67:89:ab --direction playback --default
desktop-leaudio ubt0hci 01:23:45:67:89:ab --direction capture --default
desktop-leaudio ubt0hci 01:23:45:67:89:ab --direction duplex --default --reconnect
```

Select playback, capture or duplex as needed. Use `--random` for the current private address
of a bonded random-address device and `--context game` or `--context
conversational` when supported by the endpoint. Explicit `--just-works`
allows reuse of a previously established Just Works bond. With `--reconnect`,
the controller looks up the current advertising address against the original
bond identity and retries connection with a bounded backoff. The authenticated
controller process reserves and releases the native stream resources. A
private local socket carries PCM to the unprivileged PipeWire session, which
publishes a real Audio/Sink or Audio/Source node for WirePlumber and Plasma's
audio controls. `--default` selects the node through `wpctl`, and WirePlumber
automatically links compatible application streams. On disconnect the launcher
restores each prior preference, including automatic selection, if it still
owns that route. A manual change takes precedence on subsequent reconnects
in the same session. Closing the launcher releases the path, CIS, CIG and ASCS endpoint. The local PipeWire and
WirePlumber integration was exercised in both directions with real application
streams and nonzero PCM samples.

For manual diagnostics with an already configured stream, route signed PCM
through `btiso` and the PipeWire client.

```sh
pw-cat --record --raw --target <monitor-source> --rate 48000 --channels 1 --latency 10ms - |
    sudo btiso ubt0hci <cis-handle> tx 48000 10000 80
sudo btiso ubt0hci <cis-handle> rx 48000 10000 80 |
    pw-cat --playback --raw --rate 48000 --channels 1 --latency 10ms -
```

The manual examples assume a negotiated mono 48 kHz, 10 ms, 80-octet LC3 stream.

Workstation Settings and `btgatt controller-add` can load a saved peer identity
key into the adapter's resolving list and enable controller address resolution.
Stop scanning and advertising first. Use `controller-remove` to remove that
entry while retaining the bond. After a controller reset, remove the stale
registration and add the peer again. These commands leave other entries intact.

Physical bonded-device discovery and reconnect, stereo/duplex interoperability
with actual headsets, broadcast audio, physical pairing, hardware address
resolution, peripheral-side advertising and listening, and Bluetooth 7.0
HDT/encryption and USB ISO radio validation remain open. Native regressions
passed the real FreeBSD HCI/Netgraph transport,
PACS/ASCS framing, end-to-end native PCM-to-ISO-to-PCM transport with a lost
SDU, and LC3 encoding, decoding and loss concealment at five sample rates and
both standard durations. A stereo duplex native HCI fixture passed concurrent
PCM transfer, ISO fragmentation and EOF recovery. Desktop negotiation tests
passed the duplex configuration and private-address rediscovery.
The classic HID daemon also accepts an empty initial configuration. The installer
creates it when absent, and the native pairing utility can initialize it before
writing the first device descriptor.
[Bluetooth Core 7.0](https://www.bluetooth.com/wp-content/uploads/Files/Specification/HTML/Core_v7.0/out/en/index-en.html).
[Bluetooth Basic Audio Profile](https://www.bluetooth.com/wp-content/uploads/Files/Specification/HTML/BAP_v1.0/out/en/index-en.html),
[PipeWire stream API](https://docs.pipewire.org/page_streams.html).

The included radio gateway profile binds dedicated PCI or USB hardware to a
Linux guest and joins other guests using an isolated VirtIO Ethernet network.
Use Linux drivers for Wi-Fi 6/6E/7 and HaLow devices, and BlueZ for MeshCore
or Meshtastic BLE connections. Protocol availability depends on the selected
hardware, firmware, guest kernel and regulatory domain.
[MeshCore CLI](https://github.com/meshcore-dev/meshcore-cli),
[Meshtastic CLI](https://meshtastic.org/docs/software/python/cli/),
[Reticulum](https://reticulum.network/),
[Morse Micro HaLow driver](https://github.com/morsemicro/morse-driver).

## Satmux and high-delay networks

Satmux is relevant for remote development, package downloads and web traffic
on lossy, high-RTT satellite connections. It multiplexes TCP streams across
warm connections to a Linux relay and offers local SOCKS/HTTP proxy endpoints.
The propagation delay of the satellite link remains. Use the current Linux
client inside a development guest and configure individual tools to use its
local proxy when needed. For example, with the Satmux client and ground relay
already configured in the Fedora development environment:

```
linuxbox run fedora env ALL_PROXY=socks5h://127.0.0.1:1080 curl -I https://github.com/
```

LinuxBox applies the same idea of avoiding repeated connection setup
locally. When adding a Flatpak shortcut, one SSH session checks the
sandbox and bus and reads the installed app list. No relay is involved.

Gaming and VR traffic use the direct network path. Satmux's Linux relay and
client behavior on the target network require separate measurements, and
the optional ground fetch changes the TLS endpoint to the trusted relay.
[Satmux project](https://github.com/Th0rgal/satmux).

## References

- [FreeBSD Handbook, desktop environments](https://docs.freebsd.org/en/books/handbook/desktop/)
- [Graphics drivers and firmware](https://docs.freebsd.org/en/books/handbook/x11/)
- [Linux binary compatibility](https://docs.freebsd.org/en/books/handbook/linuxemu/)
- [Linux jails](https://docs.freebsd.org/en/books/handbook/jails/#linux-jails)
- [Ports and packages](https://docs.freebsd.org/en/books/handbook/ports/)
- [PipeWire OSS plugin](https://cgit.freebsd.org/ports/tree/audio/pipewire-spa-oss-ng/Makefile)
- [PipeWire runtime settings](https://docs.pipewire.org/page_man_pipewire_1.html)
- [CachyOS gaming packages and Proton](https://wiki.cachyos.org/configuration/gaming/)
