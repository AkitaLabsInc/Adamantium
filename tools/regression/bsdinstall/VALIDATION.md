# Workstation release validation

**December 30, 2026. Use isolated test systems only.** Use a blank VM
or spare hardware. Disconnect unrelated storage. Keep a tested backup
before installing. The [checklist](../../../usr.sbin/bsdinstall/desktop/TODO.md)
records the remaining release work.

See the [dock and Falkon preview](#post-r42-dock-and-falkon-checks),
[R42 checks](#r42-private-workstation-preview),
[post-R41 backports](#post-r41-backports),
[R41 checks](#r41-private-workstation-preview),
[R40 checks](#r40-private-workstation-preview),
[R39 checks](#r39-private-workstation-preview),
[R38 checks](#r38-private-workstation-preview),
[R37 checks](#r37-private-workstation-preview),
[R36 checks](#r36-private-workstation-preview),
[R35 checks](#r35-private-workstation-preview),
[R34 checks](#r34-private-workstation-preview),
[R33 checks](#r33-private-workstation-preview),
[R32 checks](#r32-private-workstation-preview),
[R31 checks](#r31-private-workstation-preview),
[R30 checks](#r30-private-workstation-preview),
[R29 checks](#r29-private-workstation-preview),
[R28 checks](#r28-private-workstation-preview),
[R27 preview](#r27-private-workstation-preview),
[R26 candidate](#r26-private-workstation-candidate),
[post-R25 stability checks](#post-r25-stability-checks),
[R25 preview](#r25-private-workstation-preview),
[withdrawn R24](#r24-private-workstation-preview),
[release channel checks](#adamantium-release-channels),
[earlier R23 update checks](#r23-workstation-update-checks),
[R20 results](#r20-private-workstation-preview),
[R19 results](#r19-private-workstation-preview) and
[R18 Debian test instructions](#r18-private-workstation-preview).

## Post-R42 dock and Falkon checks

On December 30, 2026, 701 source tests passed. The desktop checks used
disposable copies of the installed R42 ZFS system with the updated files.
The R42 installer and its checksums are unchanged.

* **Layout.** The [new desktop](../../../docs/images/desktop.png) and an
  upgraded six-pin dock both showed seven pins at 1920 × 1080. At
  1024 × 768 the original three pins became six, with Discover in the menu.
  Workstation Settings and System Monitor opened from the dock. Search
  opened KRunner from the top bar. Moving Settings and signing back in
  preserved the new order. The layout tests also covered custom pin lists
  and users who removed both previous additions.
* **Appearance.** All ten themes, five icon styles and Undo passed. The
  Pulse check found all seven slots with Workstation Settings open. The
  session passed the launcher, audio, portal, sudo and logout checks.
* **Falkon.** After dismissing KDE Wallet setup on the first browser launch,
  one click on **Tor** on the local start page opened a [private window](../../../docs/images/falkon-tor-preview.png)
  with the search box focused. An active local administrator saw no
  protocol, app selection or password dialog. On a separate test page,
  the same link still showed Falkon's external protocol prompt.
* **Routing.** The [Tor Project check](https://check.torproject.org/)
  confirmed the Tor route. The VNET jail had only loopback and no default
  route. Stopping the test client and reloading produced a proxy error.
  Closing the private window removed the client and jail and left the
  regular browser open. These routing checks cannot establish anonymity.

## Post-R42 dock checks

On December 30, 2026, all 699 source tests passed. The desktop checks
used disposable copies of the R42 ZFS installation with the new layout
and Plasma update installed locally. The R42 ISO remains unchanged.

* **First login.** At 1920 × 1080, the earlier dock preview
  showed Krusader, Falkon, Konsole, VM Center, System Monitor and Discover.
  Clicking the new pins opened both apps. System Monitor remained in the top bar.
* **Editing.** Dragging System Monitor changed its position. Unpinning a
  running Falkon window kept it visible. Pinning it again and closing the
  window kept the shortcut. The saved order survived logout and login.
* **Upgrade.** Untouched docks grew from four pins to six at 1920 × 1080
  and from three to five at 1024 × 768. A reordered dock kept all four
  pins in the user's order. Removing both new pins after the upgrade
  and signing in again left them removed.
* **Appearance.** Ten themes, five icon styles and Undo preserved the layout.
  The Pulse check found all six pins and the open Settings window. The
  session passed the launcher, audio, portal, sudo and logout checks.

## R42 private Workstation preview

**0.1.0-dev.42** keeps the R41 package catalog, FreeBSD base and desktop
defaults. The three rebuilt programs (`bhyve`, `iwmbtfw` and `makefs`)
and the two modules (`ipfw.ko` and `ng_ubt.ko`) matched the binaries used
in the [backport checks](#post-r41-backports) byte for byte. The ISO
verifier compares their live and installed copies and checks the new
regressions in the test distribution.

On December 30, 2026, all 697 source tests passed. The hybrid amd64 ISO
contains 1,152 desktop archives, 53 firmware archives and five optional
Akita Labs applications. Its SHA-256 is
`687f2f13cf854545167105d2f993fb80b728d2bd75cba5ff55489e4dd3dc7775`.

* **Installation.** The PC and Q35 machines reached the installer and
  detected the USB tablet with BIOS and UEFI. The default Workstation
  installed offline on a blank ZFS disk. The installer left an unrelated
  pool, encrypted provider and EFI partition intact. After ejecting the
  ISO, the five installed files matched the build digests.
* **Installed regressions.** All 17 bhyve tests, 31 ZFS image tests and
  both IPFW table tests passed with the test archive from R42. A nested
  bhyve guest received the bytes in order across a TCP reconnect. The
  event thread showed no measurable CPU use during the 1.5-second wait.
  Both modules reloaded three times. The simulated Intel firmware test
  passed. Physical Intel Bluetooth hardware remains untested.
* **Desktop.** An authenticated 1920 × 1080 Plasma session passed the
  portal, virtual audio, sudo, Falkon defaults, hardware page, search,
  Work-to-Clean profile switch and logout checks. On a separate copy,
  all five optional applications installed and uninstalled without the
  ISO or network access. Both manuals opened for every application.
  The Studio account signed in on a separate disk with VirtIO DHCP,
  a default route and DNS under outbound NAT. SSH was off.
* **Open logout issue.** All ten themes, five icon styles and Undo worked.
  On the first run, `kded6` aborted with signal 6 while Plasma logged out.
  The greeter returned, but the console checker failed the run. Two full
  repeats passed, one with added diagnostics and one without. Three
  consecutive login and logout cycles also passed on a separate boot.
  There was no core dump. The cause remains unconfirmed.
* **Core.** An offline Core install booted a nested Linux guest with two
  vCPUs. VirtIO disk reads, writes and flushes passed, as did network
  traffic with one and two queue pairs. A signed local test package
  exercised staging, trial, automatic fallback, confirmation and rollback
  to the original boot environment.

## Post-R41 backports

On December 30, 2026, five FreeBSD fixes were tested on a disposable,
offline copy of R41. The amd64 build used Adamantium source `d7e824bd1b44`
plus the changes below. The base stayed at `271753df62c4`, OSVERSION
1600033. The existing R41 ISO and installed preview retain their original
binaries.

* **Intel Bluetooth** ([b7e8f277eb26](https://github.com/freebsd/freebsd-src/commit/b7e8f277eb262fdda9618cef1074897c74d55ecc)).
  The rebuilt `ng_ubt` loaded and reloaded. The [iwmbtfw test](../bluetooth/iwmbtfw/)
  checks version fields and complete DDC records. Simulated USB transfers
  matched all 44 DDC and 46 SFI filenames, including aliases, from the
  ISO's `iwmbt-firmware-20251111` package. Short events timed out after two
  seconds. A forced filename allocation failure released the file mapping
  with `munmap` and a retry succeeded. Physical adapter testing remains open.
* **bhyve** ([99e793171465](https://github.com/freebsd/freebsd-src/commit/99e7931714653110b975b6ed70a0e3e52b616f8f)).
  Shaun Ollivierre added a [full UART FIFO regression](../../../usr.sbin/bhyve/tests/uart_backend_test.c)
  for this FreeBSD fix. It checks that the event loop stops polling a
  full receive buffer and delivers the waiting byte when space opens up.
  All 17 tests passed.
  In a nested guest, a TCP client reconnected while the receive buffer was
  full. During a 1.5-second wait the old event thread used 1.50 CPU seconds.
  Three patched runs showed no increase at 0.01-second resolution. The
  guest received the old and new bytes in order each time.
* **IPFW** ([59d5629d8644](https://github.com/freebsd/freebsd-src/commit/59d5629d8644cfb817966bc74b75ec54a4a2f0ef)
  and [fb703c8c2965](https://github.com/freebsd/freebsd-src/commit/fb703c8c2965bf2458f353d5fa95c4f0bfa8151d)).
  The first run exposed lost prefix masks during resize. Preserving those
  fields restored packet matches. Both [table tests](../../../tests/sys/netpfil/ipfw/table.sh)
  passed. The resize test counts real packets in a VNET jail with 65,540
  entries, IPv4 /24 and IPv6 /128, /64 and /73.
* **ZFS image creation** ([7f83b72e7698](https://github.com/freebsd/freebsd-src/commit/7f83b72e76985b0b2436bc34bf6c391c3b8dd727)).
  All 31 [makefs ZFS tests](../../../usr.sbin/makefs/tests/makefs_zfs_tests.sh)
  passed. Before import, `zdb` reported 31 and 32 allocated dnodes in the
  first two blocks of a 73-file image. The old tool reported zero for both.
  This affects newly created images only.

## R41 private Workstation preview

**0.1.0-dev.41** adds Tor 0.4.9.18 from the same signed FreeBSD package
catalog as R40. The previous manifest stays pinned. Core stays at 14
packages. The two Workstation selections resolve to 1,066 and 1,088.

On December 30, disposable QEMU guests with the R41 browser changes
opened the [local apps page](../../../docs/images/falkon-apps.png),
Adamantium Discover and the [offline guide](../../../docs/images/falkon-handbook.png).
The [Tor shortcut](../../../docs/images/falkon-tor.png) requested confirmation
and authorization, then started a private window. The ordinary Falkon
process remained outside the jail. A new tab kept the private start page.

The Tor Project check verified the route. After the test client stopped,
Falkon warned about the loss and a reload failed with a SOCKS error.
The jail had only loopback and no default route. IPv4 and IPv6 TCP
connections and UDP sends to documentation addresses failed with no route.
Closing the window removed the temporary jail and socket. These checks
do not establish anonymity, fingerprint resistance or isolation of files
opened by external applications.

## R40 private Workstation preview

**0.1.0-dev.40** retains the R39 kernel, drivers and package snapshot.
On December 30, 489 desktop tests and 185 installer and release tests
passed. The saved amd64 ISO passed SHA-256 and SHA-512 verification.
PC and Q35 virtual machines reached the installer with both BIOS and
UEFI and detected the USB tablet.

| Area | Verified in the private R40 builds |
| --- | --- |
| Media | The verifier checked the live installer, 1,151 desktop archives, 53 firmware archives and all five optional Akita Labs payloads. Both desktop profiles include Falkon and the Plasma SDK. Core stays headless. |
| Installation | The default offline Workstation install on ZFS selected Plasma LTS on X11. The five optional apps remained available after ejecting the ISO. |
| Desktop | Login, audio, logout, 43 launchers, 84 commands, 11 help topics, ten themes, five icon styles and Undo passed at 1920 × 1080. |
| [Falkon](../../../docs/images/falkon-r40.png) | DuckDuckGo appeared in a fresh profile. A new tab remembered Brave Search. Offline help, a local HTML file and an HTTP request to a loopback server opened in Falkon. An isolated networked guest reached DuckDuckGo and Brave Search results and the US and EU Bitwarden sign-in screens. |
| [Akita Labs](../../../docs/images/akita-labs.png) | The original publisher PNG matched the installer, installed icon and website assets byte for byte. The menu and Settings displayed the new mark. |
| [Appearance tools](../../../docs/images/appearance-tools.png) | Plasma Theme Explorer opened the Adamantium style. Global Theme Explorer showed Original and the selected Onyx preview while Original stayed active. [Icon Explorer](../../../docs/images/icon-explorer.png) displayed the installed icons. |

On the host, Chromium checked all five search destinations, preference
persistence, unavailable storage and the DuckDuckGo fallback with scripts
disabled. The network tests used the first R40 build. The browser and
start page were unchanged in the rebuild for Global Theme Explorer.
On the rebuilt image, adding Brave Search and Bing from the toolbar
worked offline. Both entries remained after restarting Falkon and
DuckDuckGo stayed selected.
No Bitwarden credentials were entered. Extension autofill, native GPU
performance and physical devices remain outside this run. See the
[browser and theme checks](README.md#full-offline-desktop-installation)
to repeat the tests.

## R39 private Workstation preview

The **0.1.0-dev.39** amd64 image adds [Falkon 26.12.0](../../../docs/images/falkon.png)
to both Workstation package plans and leaves Core headless. The kernel
and drivers are unchanged from R38. The December 30 run passed 672
automated tests across the desktop, installer and release tools. Both
image checksums verified.

| Area | What passed in QEMU/KVM |
| --- | --- |
| Media | The verifier checked 1,151 desktop archives, 53 firmware archives and all five Akita Labs payloads. PC and Q35 reached the installer with BIOS and UEFI. |
| Installation | The default offline Workstation install on ZFS selected Plasma LTS on X11. All five optional apps remained available after ejecting the ISO. |
| Desktop | Login, audio, logout, 40 launchers with 81 commands, 11 help topics, ten themes, five icon styles and Undo passed at 1920 × 1080. |
| Browser | Plasma selected Falkon for HTTP, HTTPS, HTML and XHTML. With networking disabled, the home page, new tab and expandable help opened. The test dismissed the KDE Wallet setup prompt. A saved HTML file and an HTTP request to a loopback server opened in Falkon through `xdg-open`. |
| Network | A separate guest opened the Akita Labs project site over HTTPS through `xdg-open`. Submitting a query from Adamantium Start returned live Brave Search results. |

See the [installed browser checks](README.md#full-offline-desktop-installation)
for the test procedure. These results cover the virtual display. Native
Wayland, physical GPU video playback and wallet enrollment remain untested
in this run. Keep the private image and test logs on the test host.

## R38 private Workstation preview

The final **0.1.0-dev.38** amd64 image passed the following checks in
December 2026. The release run recorded 669 passing automated tests
across the release tools, installer and desktop. Both image checksums
(SHA-256 and SHA-512) verified. R38 uses the R37 kernel and drivers.

| Area | What the R38 run verified |
| --- | --- |
| Boot and installation | Both PC and Q35 reached the installer under BIOS and UEFI. Workstation and Core installed offline on ZFS, and Base on UFS. The disk tests preserved a separate pool, encrypted provider and EFI partition. |
| Workstation | Plasma LTS on X11 completed sign-in, search and logout. The checks resolved 39 launcher entries and 77 commands, and covered the five System Settings modules, all 11 offline help topics, ten themes, five icon styles and Undo. |
| Optional apps | With the ISO ejected, each of the five Akita Labs apps installed and uninstalled from the offline cache. The inventory returned to its initial state. |
| Memory | System Monitor Overview and History agreed with the FreeBSD page counters within sampling variation. The default charts treat free and inactive pages as available. VM Center displays free pages separately. |
| Guests and jails | Nested Linux guests exercised TAP and VALE, queue changes, storage, NUMA placement and balloon controls. A LinuxBox VNET jail passed two verified transfers over a virtual bridge, restart and interface cleanup. |
| ZFS | Snapshot rollback, clone, mirror repair and full, incremental and encrypted backup restores passed on disposable storage. Interrupted and over-quota backups were rejected. |
| Updates | A signed test catalog on Core exercised staging, a one-boot trial, automatic fallback, confirmation and rollback. The release check returned no published records. An end-to-end OS upgrade still needs a published target. |
| Sound and radios | The Sound page applied a 128-frame PipeWire buffer and restored automatic selection. An emulated USB device passed stereo output checks. Wi-Fi roaming and Bluetooth protocol tests used simulated interfaces. |

See the [Workstation tour](../../../docs/README.md) for the installed
desktop and the [regression guide](README.md) for repeatable tests.
Keep the image and its private components on the test host.

**Hardware still to test.** These results cover QEMU/KVM and software
rendering. Use physical devices to check GPU reset and passthrough,
Wayland, sustained network and storage speeds, Wi-Fi roaming, Bluetooth
and BLE pairing, audio quality, suspend and resume, VR and wheel support.
Edited System Monitor pages are preserved. A custom widget using KDE's
physical memory sensor directly may still report all RAM in use.

## R37 private Workstation preview

On a new account, check the Adamantium boot mark and Eclipse sign-in
screen. Watch the splash transition to Veil and verify that Appearance
shows Original with Studio icons. Lock the screen and check for Eclipse.
Preview another theme and close Settings without applying it. The desktop
should remain unchanged. Apply a different theme and restart. Verify the
new splash and desktop persist, then select Original to restore the Veil
wallpaper, graphite and copper palette and Studio icons.

## R36 private Workstation preview

Check the three inset title bar keys. A fresh desktop starts in Ember
with Studio icons. Apply Onyx and verify the black surfaces, silver
selection and Alloy icons. Compare the gallery, top bar and dock after
switching just the icons to Pulse. Undo should restore Alloy without
moving the dock. Open Akita Labs → Licenses in Workstation Settings and
check the evaluation grant, all five original licenses and WAIS notices
with the media ejected. The private NVIDIA package remains in this image.

## R35 private Workstation preview

Workstation setup uses Adamantium icons for all four Control Center
header actions. The dark and light themes supply separate symbolic
colors for System Settings and Lock. Verify that opening the top bar
switches shows a palette, Adamantium mark, sliders and padlock. Click
the palette to open Appearance. The top bar settings shortcut opens
the System page.

## R34 private Workstation preview

R34 keeps the eight Workstation themes and corrects the Control Center
Appearance icon. On the R33 test desktop, a pointer click opened the right
page, but the monochrome mask had hidden the palette inside the icon.
The System page now uses the same palette icon and the display and
keyboard symbols follow the light or dark theme. A clean offline install passed the eight theme changes and Undo,
including the panel and launcher checks. With the original media ejected,
all five Akita apps were available, installed on request and removed.
Further pointer testing showed two missing header symbols. Use R35 for
the corrected Control Center.

## R33 private Workstation preview

Workstation is the default on the interactive amd64 and aarch64 profile
menu. R33 is private amd64 media. Keep the Akita Labs and NVIDIA payloads
local. The ISO uses the R32 kernel, firmware and package sets.

On an isolated FreeBSD Plasma LTS desktop, the gallery applied all eight
themes and restored Ember after switching to Pearl. Tests checked for the
selected wallpaper, the application and heading colors, unchanged panel
positions and pinned launchers. The first pass exposed stale Qt style
colors on a dark-to-light transition. The second passed after Settings
refreshed its cached stylesheet. These tests used a disposable disk
overlay and software rendering.

To qualify the assembled ISO, run the [desktop profile test](README.md)
with `--default-workstation --check-appearance --akita-apps`. Leave the
app list empty to verify the default selection after ejecting the ISO.
Repeat with the required app IDs to verify an opt-in installation.
Physical display scaling and accelerated Wayland require separate testing.

## R32 private Workstation preview

R31 completed two offline Plasma LTS installations on KVM with ZFS. Both
the all-selected and empty selections matched after media removal. All
four app windows opened and both consoles served HTTP. The T150 module
loaded automatically on the all-selected install. The empty install
added all five from the cache. Both removed all five via the helper,
reinstalled WAIS, and logged out and powered off cleanly.

A separate Qt interaction check then found that without a wheel the
T150 removal button was hidden. R32 limits that visibility rule to
wheel-specific controls. The regression test exercises confirmation and
cancellation of both actions on all five apps without a wheel.
The application files and licenses are unchanged from R31.

## R31 private Workstation preview

R31 retains the R30 kernel and profile packages. The Workstation installer
offers five optional applications, all initially unchecked. Verify the
separate media payload with the ISO verifier's `--require-akita` option.
Test a default install and a selected install without a network adapter.
Compare `akita-labs-launch list` before and after removing the media.

In a disposable FreeBSD 16 guest, the administrator helper installed,
detected and removed WAIS, OspreyVR, Supermodem, Areios Decepticon and
the T150 driver. The WAIS catalog started and stopped. The local consoles
served pages on ports 5000 and 8080. The guest loaded and unloaded
`ht150.ko`. Hardware streaming, radio operation and wheel input or force
feedback require physical devices. Keep the image and app cache private.

## R30 private Workstation preview

R29 completed eight consecutive Plasma login, search and logout cycles at
2560 × 1440 on Intel KVM. A separate clean ZFS installation refreshed the
signed app catalog and returned to SDDM before a clean poweroff. These
tests did not cover direct poweroff after the shell recovered both panels.

On that installation, direct poweroff after panel recovery caused a
`plasmashell` core dump. A second test invoked `refreshCurrentShell`
and reproduced the fault. The new shell had init as its parent. Closing X
while it was running triggered an X11 I/O error and a crash during
PulseAudioQt teardown.

R30 also recognizes a replacement shell when a single matching X11 login
exists for the same user. It verifies the executable paths, local display
and session bus before requesting termination. With this change on a
disposable R29 guest, the replacement shell and authorization agent exited
while Xorg and SDDM were still running. The direct poweroff finished
without a core dump. Run `test_sddm_shutdown.py` for the process matching
checks. For an end-to-end retest, start a disposable X11 session, run

```sh
dbus-send --session --print-reply --dest=org.kde.plasmashell /PlasmaShell \
    org.kde.PlasmaShell.refreshCurrentShell
```

Wait for the new shell and both panels, then power down from the guest's
root console. Check the console for signal exits and the test user's home
for new core files. Repeat with an ordinary Plasma logout before poweroff.
Keep the image local under the same restrictions as R29.

## R29 private Workstation preview

R29 carries forward the verified R28 kernel and offline package catalogues.
It updates the desktop and the matching source set. A disposable R28 guest
with the revised desktop opened Network and Displays through Control Center,
followed Settings search and history, and maximized and restored a window.
Disk Manager initially offered GPT creation on the virtual CD. The revised
version treats optical media as inspection-only and selects the VirtIO disk.

Run the [installed session checks](README.md#full-offline-desktop-installation)
on the assembled image. The launcher check resolves command paths including
terminal delegates. It leaves partition changes, real device pairing,
package installs and other privileged operations to separate tests. Keep
the image local because it includes a private NVIDIA package.

## R28 private Workstation preview

R28 reuses the verified R27 kernel and package catalogues. It updates
the installer, desktop and source sets. Keep this preview local because
it includes the private NVIDIA package.

Before assembly, a disposable R27 overlay reproduced the missing panels.
In a separate test the image wallpaper was held in the loading state
until Plasma replaced its shell. The desktop remained on screen 0 and
both panels reported screen -1. A single shell reload restored the
original panel IDs to screen 0 and both dock windows became visible.
The test change to the KDE wallpaper was confined to the guest overlay.
Two forced stalls recovered. An account migrated from R27 completed
five consecutive logins and logouts with the updated panel layout.

On the first R28 build, two serial test runs stopped at the complete
`boot` command followed by NUL. Sending one carriage return resumed
both immediately. The runner now completes only that exact input or a
complete `boot` without a terminator. This occurred after entering the
loader on both BIOS and UEFI, separately from the OVMF optical stall.

Use the [firmware matrix](README.md#firmware-and-chipset-boot-checks)
and the offline Core and Workstation tests on the finished image. Keep
the results with the ISO and its checksums. QEMU's chipset CD path can
still stall in OVMF before any code from the image runs. Use VirtIO
SCSI with OVMF on Q35 and i440FX.

## R27 private Workstation preview

On December 29, both installed editions reported `0.1.0-dev.27` (R27)
from the December 28 amd64 Workstation ISO. The image includes a private
NVIDIA package. Keep it local. Physical graphics, GPU reset, wireless,
audio and suspend qualification remain open.

Use preview source `ce14e0bf0cc831c50c59a2521725bfe019467449` and
vm-bhyve `ec83421686005d4bd4171879151cfdc3a175a24f` to reproduce
the [ISO verification](../../../release/tools/verify-desktop-iso.py).
Both SHA-256 and SHA-512 matched the build record. The verifier reproduced
the five distribution sets, 1,150 desktop archives, 53 firmware archives
and all 129 bundled manager files. The offline plans selected 1,064
Desktop, 1,086 Desktop LTS and 14 Core packages.

Both profiles installed offline on separate 48 GiB ZFS disks in QEMU/KVM.
The installer rejected a missing distribution, a repeated disk and a
conflicting imported pool. The unrelated pool, GELI device and EFI
partition survived the installation.

- **Workstation** completed two Plasma LTS sign-ins and logouts at
  1920 × 1080. The checks covered PipeWire, desktop portals, sudo, the
  VM manager session bus, the Hardware page and KRunner. A longer run
  exposed a [repeat login failure](#r27-repeat-logins).
- **Core** booted the nested Linux smoke image and passed the VirtIO
  multiqueue check. The signed test package advanced from version 1 to 2
  for a trial, fell back to 1, then passed confirmation and rollback.
  The restored boot environment reported version 1.
- **Boot media** reached the installer with a USB tablet on i440FX and
  Q35 under BIOS and UEFI. An emulated 8 GiB USB drive passed discovery,
  explicit boot priority and GPT checks. The installed EFI loader also
  booted with its theme enabled, disabled and removed.

The first Q35 UEFI boot on SATA timed out after 120 seconds. OVMF
emitted only 73 bytes of terminal setup, as in the
[R26 test](#debian-and-zfs-on-r26). Fresh runs on SATA and VirtIO SCSI
both reached the installer. In a separate cold boot test with fresh
OVMF variables for each attempt, 4 of 6 SATA boots and 6 of 6 VirtIO
SCSI boots reached the loader prompt. Both SATA timeouts produced the
same 73 bytes. These checks used QEMU 11.2.0 and edk2-ovmf 202611-1.
The intermittent stall remains open. To repeat the installer check
with the alternate optical drive, use the [firmware test](README.md#firmware-and-chipset-boot-checks)
with `--machine q35 --firmware UEFI --cdrom virtio-scsi`.

### R27 repeat logins

On a fresh overlay of the installed R27 disk, the first two X11 sessions
showed both the top panel and dock. The third rapid sign-in showed only
the desktop window. Both panels were still absent across 15 checks at
one-second intervals after the splash screen closed and the five-second
settling period elapsed. The run stopped before the fourth login. The
same failure occurred on a second overlay with the pending desktop
changes. Saved applet settings alone missed this problem.

After rebooting an overlay of the affected R27 disk, Plasma still listed
the top panel and dock with eight and four widgets. Both reported screen
`-1` and neither was visible. A separate boot from the same disk showed
both panels without intervention. A further three sign-ins and logouts
passed with both panels already on screen 0. With an extra 15 seconds at the greeter
between logins, all four sign-ins showed both panels. The test process
stopped before the final logout could be verified. The cause remains open.

To repeat, run [desktop_profile.py](desktop_profile.py) on its disposable
Workstation test disk with `--installed-disk`, `--resolution 1920x1080`
and `--login-cycles 4`. The settled X11 test now counts mapped dock
windows and logs the Plasma window tree if it finds fewer than two.

### Desktop changes after R27

Testing the pending Quick Launch changes on a disposable R27 installation
exposed a separate first-login issue. Removing Trash or its separator in
a Plasma startup script left the dock hidden until the next login. Running
the migration from the desktop session after the splash screen closed
kept both panels visible. The dock retained Krusader, Konsole, the VM
manager and Discover. On both new and migrated layouts the three top
bar shortcuts opened KRunner, System Settings and System Monitor.

System Monitor saved Overview and History without their original header
comments. The four saved pages retained identical checksums across a
subsequent refresh. The session test now checks the live pages and
verifies the default headers in a fresh data directory.

## Workstation settings after R26

These tests used disposable QEMU guests with the new desktop files
installed over R26. The device tests also added packages from the signed
ports catalogue. The R26 ISO and its offline package set are unchanged.
The desktop, installer and release suites passed 579 tests. The separate
vm-bhyve catalogue, Plasma UI and documentation checks also passed.

| Check | Observed result |
| --- | --- |
| Plasma System Settings | Listed the three Adamantium entries and the printer, camera, automount and proxy modules. |
| Network | Switched VirtIO Ethernet from DHCP to a manual IPv4 address and back. Reached the gateway and restored DHCP DNS after removing the manual preference. A simulated wtap station scanned, joined, saved and forgot a WPA2 network. |
| Printing | A desktop user submitted a PDF through CUPS to an IPP Everywhere simulator. Text extracted from the received PDF matched the source. The scheduler listened on loopback and its local socket. |
| Storage and cameras | Mounted and unmounted a virtual FAT USB drive through the UDisks2 interface. Read a known file from the drive. Verified CUSE, FUSE and the desktop account's video group. No camera was attached. |
| System Monitor | Inspected Overview, History, My Processes and Processes in Plasma. The ZFS guest used disk activity in place of an unavailable capacity sensor. |

One of three direct `shutdown -p now` tests with Plasma LTS still
signed in recorded a `plasmashell` segmentation fault. System Monitor
had already closed. The session log recorded X11 disconnecting and
KCrash trying to restart Plasma. The remaining core showed a Qt abort
during display initialization in that second process. It had replaced
the first core. The desktop regression guest now uses a PID in each
core filename for the test boot. A separate test using Plasma logout
returned to SDDM and powered off cleanly.

### Direct shutdown

The new SDDM stop hook checks the X11 session tree, user, jail and
executable paths. On system shutdown it asks the matching Plasma shell
and KDE authorization agent to exit. Both share a four-second grace
period with any active KDE configuration migration. The hook never
signals the migration process.
It leaves administrator stop hooks, service restarts and ordinary desktop
logouts alone.

Two traced direct power-offs with the Plasma LTS desktop fully loaded
showed the shell exiting while both X and SDDM were still running.
Neither left new cores. Normal KDE logout returned to the greeter
and the subsequent power-off did not signal another process. These
checks establish the shutdown order. The original intermittent fault
was not reproduced with a first-process backtrace.

During a separate shutdown partway through first login, two migration
utilities dumped core when the hook waited only for the shell. The
revised hook waited for both the shell and `kconf_update` to exit
before X closed. The disk check found no new cores, though the X session
log still recorded an unidentified KCrash event alongside an authorization
agent warning. In the final first-login test the hook also stopped the
verified KDE authorization agent. All three processes exited within the
shared wait while X and SDDM were alive. A fresh overlay found no new
cores and neither warning in the saved session log. Repeat under load
and on slower systems where migrations could outlast the shared timeout.

### System Monitor

The follow-up test replaced My Processes with the new Applications
view. In the [Overview capture](../../../docs/images/system-monitor.png),
two Konsole windows and their shells appear together as four processes.
The Applications page showed live CPU and resident memory, sorted by
CPU, filtered by name and activated a Konsole window. The
[History capture](../../../docs/images/system-monitor-history.png)
shows CPU totals, individual cores, memory, swap and network rates.
Neither page displayed a missing-sensor or unsupported-view warning.
Plasma logged out to SDDM and powered off cleanly.

### Network settings and guest media

On a disposable Workstation guest, `adam network` changed the VirtIO MTU
from 1500 to 1430 and back. The live interface and saved configuration
agreed. A locally generated WireGuard peer completed a handshake. An
OpenVPN client with inline certificates connected to a local test server
and received a tunnel address. Both profiles disconnected and were
removed. These checks used test peers inside the guest.

DoH and DoT each resolved a query through the local Blocky service using
Quad9, Cloudflare and Google. Removing the default route forced a failed
switch and verified rollback. Automatic mode restored network DNS. Qt
tests covered editing a WireGuard profile without displaying saved keys,
profile selection, DNS controls and panel layout at two widths.

In a second overlay, Plasma System Settings listed the four Adamantium
entries. The installed Qt window ran offscreen as a regular desktop user
with the guest's live inventory. All eight Workstation pages opened.
VPN & DNS showed the WireGuard profile and Quad9 over TLS. The user
could also read the active OpenVPN client status. After the administrator
removed the profiles and restored automatic DNS through the CLI, reopening
the window showed Automatic and no selected profile. These checks did
not exercise an interactive Polkit password prompt for every change.

The vm-bhyve catalogue resolved Alpine Linux, Fedora Silverblue and
Nobara against their upstream metadata. The checksum-verified Alpine
3.25.1 virtual ISO reached a login prompt in UEFI QEMU. SteamOS uses
locally supplied recovery media. Installation on bhyve remains untested
for all four entries.

### Offline package refresh

The primary catalogue lacked `waypipe`. The refresh used the individually
verified archive from the previous signed catalogue with the current
dependencies. Verification covered 1,111 primary packages, the Waypipe
supplement and 53 firmware and bootstrap archives. Dependency checks
covered 1,027 packages for Plasma, 1,049 for Plasma LTS and 14 for Core.
An offline Core guest verified Bash, sudo and the sudoers policy. A
separate installation verified the Waypipe origin, version, dependencies
and linked libraries. The test harness unmounted the temporary test CD
before shutdown after a lock-order warning with it mounted under `/tmp`.

The refreshed bundle has no release approval. The stock NVIDIA module
still carries its unload warning. Build and install both Workstation
profiles from fresh media before promotion. Physical printer output,
webcam video, photo import, SD readers and wireless hardware remain
untested.

## R26 private Workstation candidate

The December 28 build is a private amd64 test image with the NVIDIA
package. Keep it local. Physical GPU recovery, gaming, radio and
storage qualification remain open. The build host uses its only GPU
for the desktop and exposes no IOMMU groups.

R26 uses the R25 offline catalogue and userland with updated installer
assets, a relinked GENERIC kernel and rebuilt bhyve. The source snapshot
passed 514 Python tests. The [ISO verifier](../../../release/tools/verify-desktop-iso.py)
checked all five distribution sets, 1,089 desktop archives and 53 firmware
archives. It now compares the live and installed kernel, VMM, Linux and
NTSync modules and bhyve binary. Both live binary digests also matched
the build outputs in the running installer.

### Installation and recovery

The installer detected the xHCI tablet on both i440FX and Q35 with BIOS
and UEFI. i440FX UEFI used the VirtIO SCSI optical workaround. Both
profiles installed on fresh 48 GiB virtual disks. The desktop installer
rejected missing distributions, duplicate disk selections and an imported
pool before partitioning. It preserved the unrelated pool, GELI and EFI
partition fixtures. Core booted Linux with one and two network queue
pairs and passed the update trial, fallback, confirmation and rollback
checks. The restored fixture reported the original version.

The EFI loader passed video, serial, timeout, theme disable and removal
checks. An 8 GiB [USB image](../../../release/tools/desktop-usb-image.py)
booted from an emulated xHCI storage device through automatic discovery
and explicit priority. Both boots confirmed the media size, EFI and BIOS
partitions, intact GPT, installer payloads and modern Wi-Fi setting. This
exercise used a temporary image file. No external drive was written.

### VM console and graphics

The RFB and xHCI unit tests passed in the live system. Sending each
rectangle with a single vectored write reduced median sender CPU time
for raw 32 × 32 rectangles by 25% and 27% in two socket pair tests.
The first alternated two samples per revision at 20,000 rectangles per
sample. The repeat used four samples per revision at 50,000 rectangles
each. Compressed results ranged from 2% slower to 12% faster. These
measurements exclude the display and network. A separate short-write
test covers interruptions and partial header, length and pixel writes.

The NVIDIA module test passed startup, ten reloads, final unload and
WITNESS lock order checks with the matching DRM stack in a VM without an
assigned GPU. On the Linux build host, the updated acceptance tool
selected the RTX 3070 and ran 120 Vulkan cube frames on an isolated X
display. Steam gameplay and physical passthrough remain unverified.

Two CachyOS windows ran side by side in the installed Plasma session.
Quick Launch, independent input, both guest shutdowns, authenticated
login, desktop portals, audio services, sudo, VM D-Bus and logout to
SDDM passed on a 1080p desktop and again at 4K. Each guest rendered
at 1280 × 720 during measurement. The table shows milliseconds between
an injected key and matching pixels in the Qt canvas, 320 keys per VM.

| Desktop | Guest | Median | p95 | p99 | Maximum | Paint for slowest response |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1080p | Atlas | 39.3 | 64.1 | 127.6 | 148.8 | 130.0 |
| 1080p | Boreal | 43.0 | 69.4 | 125.3 | 213.1 | 181.0 |
| 4K | Atlas | 49.9 | 79.7 | 133.3 | 221.2 | 187.7 |
| 4K | Boreal | 51.9 | 75.0 | 101.2 | 237.4 | 200.5 |

On the slowest 4K key, dispatch took 0.615 ms. Another 234.655 ms
elapsed before scanout, then 1.095 ms to the reader and 1.048 ms to
the canvas. Guest paint includes allocating and filling a Wayland
buffer. It overlaps the other timings. The VMs used nested virtualization
on a busy host. See the [buffer reuse comparison](../../../usr.sbin/bsdinstall/desktop/PERFORMANCE.md#reusing-guest-drawing-buffers)
for a separate workload. Peak latency remains open.

### Installed applications and PCI ownership

At 2560 × 1440 the installed Hardware page opened under software
rendering. A Type 2 Linux X11 AppImage opened from Quick Launch on
both cold and warm launches and handled a key each time. The CLI test
verified the Linux ABI, shared import, extraction and damage detection.
These tests used the installed LinuxBox tools and small test clients.

With emulated VT-d caching enabled, the unsupported mode was rejected
and the USB controller returned to the host. With caching disabled,
ten consecutive handoffs passed and the desktop inventory followed
the idle, assigned and returned states. This test assigned a virtual
USB controller. It did not exercise a physical GPU reset.

### Debian and ZFS on R26

One outer Q35 VM stopped in OVMF before the host loader. The serial
log held only 73 bytes of terminal setup after 120 seconds. Six
subsequent loader probes passed on each of SATA and VirtIO SCSI. The
cause remains open. The post-build test runner now supports
`--cdrom virtio-scsi` to isolate the test CD without changing guest disks.
This harness change brought the checkout to 515 passing Python tests.

With the test CD on VirtIO SCSI, two complete reboot and shutdown
cycles passed. Debian reported two xHCI controllers on all four boots.
It checked both tablet identities across three controller rebinds per
boot, separate LinuxBox service state, framebuffer reconnection and the
guest agent. Guest uptime at readiness ranged from 29.58 to 34.22 s.

The initial storage fixture lacked `fio`. With `fio` 3.43 supplied on
the test CD, two concurrent Debian guests each tested a ZFS file and
a zvol on the same disposable pool. All four two-queue disks passed
direct I/O verification, guest discard, queue reset and recovery of
synced data after forced guest power loss. The pool reported healthy.
This doesn't test loss of host power or discard on a physical SSD.

## Post-R25 stability checks

**The R25 ISO lacks these fixes.** Keep valuable guest disks away from
the original xHCI emulation. These tests used disposable overlays of an
R25 installation under QEMU/KVM. Kernel and bhyve replacements were
limited to the tests identified below. No physical devices were assigned.

### Firmware, devices and desktop integration

The [firmware test](firmware_boot.py) reached the R25 Workstation
installer, checked the boot method, detected the USB tablet and powered
off in four QEMU configurations.

| Emulated chipset | BIOS | UEFI |
| --- | --- | --- |
| i440FX | xHCI passed | xHCI passed with a VirtIO SCSI CD. An earlier EHCI control also passed. |
| Q35 | xHCI passed | xHCI passed |

With QEMU 11.2.0 and 4 MiB OVMF, the intermittent i440FX stall
before the loader also occurred without any USB controller or tablet.
Moving the installer CD from PIIX IDE to VirtIO SCSI kept the tablet on
xHCI from reset. Ten of ten probes reached the loader in 0.82–0.86 s.
Three independent installer boots then verified UEFI, the Workstation
bundle, the xHCI driver, the tablet and shutdown. Adding a second IDE
CD reproduced the stall. Two SCSI CDs worked in the console tests below.
This [test configuration](README.md#firmware-and-chipset-boot-checks)
works around the stall. The firmware cause remains open. These tests
had no target disk. A separate Q35 UEFI installation reached Plasma X11
on ZFS.

With updated source and the Linux X11 packages on disposable overlays,
Plasma login, the [Hardware page](../../../docs/images/hardware.png)
and logout passed at 1920 × 1080, 2560 × 1440 and 3840 × 2160.
The desktop showed the USB
tablet as the desktop user even when `usbconfig` had no accessible devices.
The host used llvmpipe for a 32-frame Vulkan submission and readback test.
The native Linux environment passed the event, terminal, file descriptor
transfer and two memory checks. It lacked a render node and Linux
`libvulkan.so.1`. The GPU requirement failed as expected. Native namespace
and seccomp checks remain incomplete. A separate Linux test identified
the installed UMU and Proton runner and rejected a CPU-only SwiftShader
driver when a GPU was required. No physical GPU was assigned to these VMs.

The emulated VT-d test rejected unsupported caching mode and recovered
the USB controller. With caching disabled, the desktop account saw the
expected idle and assigned states on six consecutive handoffs, then ten
more on a fresh overlay. Neither run retained a stale owner after return.

Under load OVMF sometimes dropped characters after the test harness
selected a serial-only console. The harness now completes the loader
settings before switching the live installer to serial. Single-user
tests keep firmware input through the boot command and request the kernel
serial console with `boot_serial=YES`. The ten-cycle run used that path.
These changes affect only the test harness.

The simulated Wi-Fi run covered two roaming round trips, automatic
reconnection, profile isolation and rollback, TTLS, PEAP, certificate
rejection, PMF and protected PSK, SAE and OWE group rekey and reconnect.
The native Bluetooth ATT fixture passed GATT, LE bond and privacy tests,
resolving-list recovery and HID over GATT. A LinuxBox VNET jail retained
its MAC, address and default route through restart. Both ping runs passed
and teardown removed the interface pair. Physical radio performance and
live LE Audio still need separate testing.

### Console performance and gaming checks

The [bhyve RFB benchmark](../../../usr.sbin/bhyve/tests/rfb_bench.c)
compared the previous scanner (`ba08310da404`) with the new scanner
in the R25 live system. Each workload used 100 pairs in alternating
order with hardware CRC. The table gives the median ratio of new to
previous thread CPU time per pair. Lower is better. A second run
exchanged the two snapshot buffers every two iterations.

| Update | 1080p | 1080p exchanged | 4K | 4K exchanged |
| --- | ---: | ---: | ---: | ---: |
| Idle | 62.0% | 59.1% | 54.6% | 56.7% |
| Cursor | 63.5% | 55.3% | 55.4% | 58.3% |
| Terminal | 65.5% | 60.4% | 55.6% | 57.4% |
| Last pixel in each full band | 100.8% | 90.7% | 87.0% | 91.7% |
| Every cell | 100.4% | 92.0% | 88.3% | 91.2% |
| Every pixel | 103.1% | 90.4% | 88.7% | 93.2% |

Busy 1080p results varied with the run. The test writes to
`/dev/null` and excludes guest drawing, transport and presentation.
It cannot measure game FPS or input latency. The RFB unit tests also
passed in the live system. A separate sanitizer run compared 4,800
randomized frames with raw and zlib encoding and hardware and software
checksums. The wire bytes and checksums matched.

On the **CachyOS build host**, the Steam launcher, both Vulkan loaders,
Wine, UMU and Proton checks passed. The RTX 3070 reported Vulkan 1.4.357.
The [offscreen test](vulkan_frames.c) verified 32 frames at 640 × 360
in each of four runs. Both 32-bit and 64-bit Linux binaries passed.
The Windows binary passed under Wine 11.23 and Proton Experimental
11.0-20261221. The latter logged desktop and service startup errors.
Direct Proton-CachyOS SLR tests with an empty Steam directory failed
to find the Steam client or timed out preparing a prefix. These tests
did not launch Steam, display a game or assign the GPU to bhyve.

### Flatpak sandbox and portal

An isolated Linux session with Flatpak 1.18.6, GNOME Platform 50,
a private D-Bus session and a test portal verified sandbox metadata,
bus access, both portal query tools and the denied-property path.
The new check reads the OpenURI version from inside the app's sandbox.
It needs a separate test with a full guest desktop and a real file picker.
Native Flatpak still requires missing Linux namespace support.

### Debian USB fault

Controller reset could disable endpoints by writing to an old firmware
DMA context after Linux reused the memory. The original Debian 13
`usbcore.ko` for 6.12.122+deb13-amd64 contained bytes `f6` and `f3`
at text offsets `0x21a20` and `0x21a40`. The fault dump showed `f0` at
both locations. The spacing and cleared low three bits match the writes
to 32-byte endpoint contexts. This is strong evidence for the invalid
opcode. It does not establish the cause of every earlier startup stall.

The new bhyve reset discards old mappings and releases host state without
writing to the previous owner's memory. A [handoff regression](../../../usr.sbin/bhyve/tests/xhci_transfer_test.c)
detected a changed guest page on the original code and passed with the fix.
Normal guest endpoint disable commands still update live contexts.

| Debian configuration | Verified boots | Guest agent ready, Linux uptime |
| --- | ---: | ---: |
| Original bhyve, one controller | 2/2 | 28.94–29.23 s |
| Original bhyve, two controllers | 2/2 | 38.15–42.44 s |
| Original bhyve, two controllers, software EPT accessed and dirty bits | 4/4 | 28.26–52.09 s |
| Patched bhyve, two controllers, default EPT | 8/8 | 30.42–51.05 s |

All used the original image path, two vCPUs, two block queues and 2 GiB.
Linux verified the controller count. Each patched boot checked both
tablet serial numbers before and after three rebinds of the second
controller. All four reboot and shutdown pairs passed. Host load varied.
The short control runs also passed, so use the deterministic handoff
test to distinguish the builds. Retain the normal CPU and queue defaults.

An additional two reboot and shutdown cycles with LinuxBox and patched
bhyve passed all four Debian boots. Linux reported two controllers and
verified tablet identities through three rebinds on each boot. Agent
readiness occurred at 36.25, 29.24, 31.68 and 28.58 seconds of guest
uptime. Two LinuxBox services used distinct identities, private state
and loopback-only networking. These were nested tests with pinned vCPUs.

### Watchdog and lock ordering

The CachyOS test previously started a fixed 90-second countdown after
its initial checks while the viewer could still be timing up to 1,024
responses. The idle timer now observes completed paints and the timing
report. The 540-second service limit remains. The runner unmounts its
test CD before launching the guests, requests both shutdowns before
printing large reports and checks both serial streams through exit.

The R24 WITNESS trace included a path from devfs through the process
tree lock to ZFS during ELF core output, and a reverse order during
CD unmount at shutdown. The kernel now releases the tree lock after
collecting process details, before thread records can flush to disk.
The [core test](core_notes.py) reproduced the process tree to ZFS edge
on the original kernel. With the patched GENERIC kernel, WITNESS showed
no such edge and ELF64 and ELF32 cores each contained all 40 thread
records. One earlier outer VM boot timed out in firmware before the
kernel test. The trace alone cannot establish a deadlock or explain
the watchdog failure.

At 1080p under concurrent VM load, the patched bhyve and original kernel
completed 512 timed keys per window. At 4K both patches ran together
for 320 keys per window. Both guests powered off and Plasma returned
to SDDM without a watchdog or lock warning in each run. A 4K repeat
and a separate reusable-buffer workload also passed. Peak latency
reached 398.7 ms in the repeat and 138.4 ms in the buffer comparison.
Host load differed between runs. See the
[latency measurements](../../../usr.sbin/bsdinstall/desktop/PERFORMANCE.md#post-r25-input-under-load).

### Storage, memory and device recovery

| Isolated test | Result |
| --- | --- |
| [ZFS snapshots and clones](zfs_recovery.py) | A clone of a dataset with a 4 MiB payload initially used zero exclusive bytes. Independent writes and rollback preserved the expected contents. Pool-wide deduplication remains off by default. |
| Sparse virtual disk | Deallocating 4 MiB returned allocated space from 4,465,152 to 270,848 bytes while retaining the 32 MiB logical size and both boundary records. This tests the backing file, independent of automatic guest discard and physical SSD TRIM. |
| Mirror repair | A scrub repaired one damaged 128 KiB record and reported zero remaining errors. Both exported file-backed members contained the correct bytes. A good replica was available. Snapshots on the same pool cannot protect against losing that pool. |
| Snapshot backups | A second pool received a full backup, skipped retries before and after a source snapshot rename, and accepted an incremental backup from the renamed base. With the original pool exported, both filesystem generations matched byte for byte. A recovered volume returned the expected 128 KiB record. |
| Interrupted transfers | A 1 MiB quota stopped a 4 MiB initial backup without leaving a half-created dataset. Removing the final 512 bytes from the incremental stream caused the receiver to reject it. The previous snapshot survived. Both transfers succeeded on retry. |
| Locked backups | Raw full and incremental transfers preserved an encrypted filesystem with its key unloaded. After exporting the source, the backup stayed locked while the recovered dataset was unlocked using the original key. The two files matched all 262,144 bytes. |
| [Memory pressure](guest_pressure.py) | In two runs, concurrent Debian and Fedora guests each inflated to 128 MiB, returned to zero under guest pressure and verified 25 write, flush and readback cycles per run. Wired PCI guests are excluded from ballooning. |
| [Emulated VT-d](guest_ppt.py) | Unsupported caching mode refused assignment and recovered the tablet. With caching disabled, all 20 assignment, release and immediate controller return cycles passed. |

The new desktop ZFS checks keep inventory and scrubs available if the
running root cannot be verified. They block dataset creation, destruction
and snapshot rollback in that state. Physical GPU, USB controller and
Wi-Fi coverage, long Debian runs and latency under load remain open.

### Linux applications after R25

The [CLI probe](appimage_guest.py) verified the Linux ABI, two shortcuts
sharing one image and one extraction and rejection of a damaged image
before a fresh extraction. The [launch measurements](../../../usr.sbin/bsdinstall/desktop/PERFORMANCE.md#post-r25-appimage-comparison)
compare the installed and candidate launchers on the same test disk.

The non-NVIDIA R25 installation lacked Linux libX11. In a disposable
overlay the signed R25 repository supplied `linux-rl9-xorg-libs` and its
dependencies. With the candidate launchers, a [Linux X11 client](appimage_window.c)
packaged as a Type 2 AppImage opened from Quick Launch on Plasma X11 at
1080p. Both the first and cached launches exposed a window, received
keyboard input and exited successfully. The session returned to SDDM.

A fresh offline ZFS install repeated this test using the R25 ISO with
candidate desktop installer files mounted over the installer directory
in the test VM. With graphics set to `none`, the profile installed the
Linux X11 libraries without a separate package request. The test compared
the installed ZFS manager, LinuxBox and VM Center with the staged files.
Both window launches, portals, audio, sudo, VM D-Bus and logout passed.
The later snapshot rename change was tested in the separate recovery VM.

This is a small test client. Applications with additional libraries,
GPU acceleration, sandbox or Linux namespace requirements need separate tests.

The two [paired window runs](../../../usr.sbin/bsdinstall/desktop/PERFORMANCE.md#1080p-with-the-updated-launcher-and-workspace)
also exercised the updated Quick Launch picker, repeated dock pins,
workspace save and restore, independent keyboard and pointer input,
minimize and resume, both guest shutdowns and logout. Both completed.
Across 512 keys per run, 12 took over 100 ms when the guest test client
allocated a buffer per frame and two took over 100 ms with buffer reuse.

## R25 private Workstation preview

Use R25 for isolated testing. This amd64 build comes from
`b0ff9a6d70dc` on the private preview branch. It retains the R24 kernel
and package inputs, including the private NVIDIA package. It incorporates
the VM launcher correction, stricter PCI recovery checks, Debian timing
diagnostics and the [compressed console change](../../../usr.sbin/bsdinstall/desktop/PERFORMANCE.md#compressed-console-updates-in-r24).
The snapshot passed 427 automated tests and the release and loader checks.

The verifier rejected the first assembly because `src.txz` failed its
digest check. Regenerating that archive from the same commit reproduced
the original manifest digest and byte count. After replacing the damaged
archive, full qualification passed for the live installer, boot entries,
five distribution sets, 1,089 desktop archives and 53 firmware archives.
Both SHA-256 and SHA-512 of the saved ISO matched the verified copy.

The following checks used fresh 48 GiB ZFS test disks under QEMU/KVM
with no source overlays. The 4K run used a disposable child of the
installed Workstation disk. The Linux test in Core used the installed
profile launcher. The paired CachyOS tests started bhyve directly.

| Check | Observed result |
| --- | --- |
| Core | Both preflights passed. Linux verified VirtIO block reads, writes and flushes and exchanged ICMP packets with the host using one and two queue pairs. |
| Core app recovery | The signed test application booted at version 2, fell back to 1 without confirmation, booted and confirmed 2, then rolled back to 1. The VM inventory was checked across those boots. |
| Workstation installer | Rejected a missing distribution, a repeated disk and an imported pool before partitioning. Preserved the unrelated pool, GELI volume and EFI partition. |
| 1080p and 4K Plasma | Sign-in, audio, portals, sudo, VM D-Bus, Quick Launch, desktop search and logout to SDDM passed. Two CachyOS guests switched from 800 × 600 to 1280 × 720, received isolated input and returned the expected bhyve power-off status. The viewer exited successfully in each run. |

The [timing breakdown](../../../usr.sbin/bsdinstall/desktop/PERFORMANCE.md#r25-paired-guest-input)
records 320 samples per guest at each resolution. A later test-runner
check rejects a guest watchdog failure even if the subsequent exit status
is correct. Both desktop runs used that check.

Three nested Debian 13 trials used the same image contents, 2 GiB of
guest memory, two vCPUs and two VirtIO block queues. Times below are
Linux uptime when the agent was ready. Each complete pair included
a verified reboot and shutdown.

| Image storage | Virtual xHCI controllers | First boot | Second boot |
| --- | ---: | --- | --- |
| RAM-backed copy | 2 | 30.34 s | 25.16 s |
| Original disk | 2 | Invalid opcode in `usb_acpi_bus_match` at 5.607 s | Stopped on first fault |
| Original disk | 0 | 24.00 s | 21.82 s |

The last row was originally labeled as one controller. The saved cloud
test configuration attached none. The [follow-up](#debian-usb-fault)
verified a real one-controller configuration and isolated a reset defect.

The release gate still requires the [physical matrix](../../../share/examples/bhyve/acceptance.json),
including Wi-Fi, NVIDIA and xHCI recovery. Keep intermittent Debian boot
failures and long input delays on the checklist. The [upstream review](#upstream-review)
applies to both builds.

## R24 private Workstation preview

**Withdrawn from testing.** The Core run found a shared VM launcher
failure after the media checks passed. FreeBSD sh parses only a single
digit as a redirection descriptor. It passed `10` to bhyve as another
argument, so even `vmprofile check` failed before the guest could run.
The fix uses descriptors 6 and 7 for the lock probe and runner while
preserving the guest and registry locks on 8 and 9. Exercise the installed
launcher with the Core runner's `--linux-image` option on replacement
media. Direct bhyve tests alone do not cover this path.

On a disposable copy of the failed Core installation, the corrected
launcher passed preflight and booted Linux. Block reads, writes, flushes
and ICMP with one and two queue pairs passed. The signed test application
passed trial, fallback, confirmation and manual rollback.

During the R25 build two R24 CachyOS VMs each completed 320 key responses
at 1080p. The viewer exited normally. Both agents accepted the power-off
request but both bhyve exits were missing after 90 seconds. A guest
watchdog fired and WITNESS reported a ZFS to devfs lock-order reversal
while the host unmounted the test CD during cleanup. At 4K the session
reached Quick Launch but timed out waiting for both guest scanouts.
Both runs failed qualification. Storage contention was present.

In the Debian repeat on the R24 installation the first cloud-init probe
started at 155.93 seconds of Linux uptime. Device setup finished at
156.88 seconds and the agent was ready at 160.98 seconds. The reboot
succeeded. The second start timed out waiting for udev, reported that
`run-init` could not open the console and dropped to initramfs. The
runner stopped on that failure. No production queue count was changed.

The December 27 amd64 test build uses source snapshot `8810b18af337`.
It reuses the staged R23 kernel, libraries and package payload, rebuilds
the partition editor and refreshes the installer, base and source sets.
This incremental image includes a private NVIDIA package. Keep it local.
A clean release build with the reviewed package set is still required.

The 4,990,187,520-byte copy matched the build's SHA-256. Media
qualification verified the BIOS and UEFI boot entries, hybrid GPT, live
installer, all five distribution sets, 1,089 desktop archives and 53
firmware archives. Neither the live media nor the base set provided
`freebsd-update`, `phttpget` or the two upstream first-boot upgrade
scripts. Package verification covers the inputs to each profile.

### Upstream review

The comparison from `271753df62c4` through
[FreeBSD main at d61163828ccb](https://github.com/freebsd/freebsd-src/commit/d61163828ccb2e46625205499ef0447094ca9bd1)
covered 201 commits and 249 paths. Of these, 232 are protected and
39 overlap local work. The ABI marker remained 1600033. The last three
changes concern VLAN link events, NFS path configuration and arm64 SMMU.
The three new stable/15 changes through `989f6022bc3c` concern ENA.
The releng/15.2 reference stayed at `188a89823921`.

The local tree already contains the interrupted scan notification and
scan cache teardown fixes, the narrow bhyve snapshot display fix and the
lib9p minor device number correction. No upstream branch was merged.
Review DHCP lease expiry and resume together. Test protected management
frames with the matching supplicant, kernel and wireless drivers before
shipping them.

### VM and wireless checks

- The R24 snapshot passed 425 automated tests, release identity checks
  and the Lua loader tests. Wi-Fi regressions simulate a handoff at the
  deadline and a competing roam. The helper leaves recovery to the
  supplicant when it cannot confirm the requested access point.
- On a disposable R20 host disk with the same bhyve baseline, all 11
  native device test programs and the software Vulkan readback passed.
  The emulated VT-d test returned the xHCI controller ten times with
  caching off. With caching enabled, the unsupported case was rejected
  and the host recovered the controller.
- The R24 ISO supplied the private NVIDIA 620.85.02.1600033_1 package.
  The package and module hashes matched. The module stack passed startup,
  50 reloads, final unload and WITNESS checks under KVM without a card.
- Debian 13 on the earlier host completed three pairs of boots with two
  vCPUs, two active block queues and two xHCI controllers. Both tablets
  retained distinct serials through three controller rebinds on every
  boot. During concurrent media assembly one run was still waiting at
  poll 120. It reached the agent and rebooted. The wait includes device
  probes. No kernel fault was captured and the cause remains open.
- Two changes to the test tools postdate this image. The Debian runner
  now records guest uptime at cloud-init, device setup and readiness and
  reports failed services. Strict Workstation qualification also requires
  explicit PCI paths and PPT ownership, availability and reset fields.
  Use the updated source tools for hardware sign-off.
- The hardware matrix remains incomplete. Recovery reports must describe
  the same VM and devices across shutdown, forced power-off and VMM
  failure. Physical GPU and USB return, Wi-Fi roaming and resume, and
  input-to-display measurements still require a dedicated machine.

## Adamantium release channels

On December 27 the updated tools ran on the existing R22 Plasma preview
and on a fresh R23 Workstation VM under QEMU/KVM. Both received the source
changes after installation. The original images retain the upstream
updater and fail the new media check.

| Check | Observed result |
| --- | --- |
| Release and identity | Both VMs reported their installed build and Preview channel. The official release service returned no newer matching release. The upgrade command left the running system unchanged. Tests with sample release data exercised newer, wrong-edition and cross-channel releases. |
| Upstream commands | Both VMs had no `freebsd-update` or `phttpget`. The default `pkg-static upgrade -n` found no enabled repositories. R22 had no managed applications. |
| Desktop | [KDE About](../../../docs/images/about.png) showed the R23 build. **App updates** in [Discover](../../../docs/images/discover.png) opened [Workstation Settings](../../../docs/images/workstation-settings.png). |
| App installs | R23 installed `sl`, `qemu-tools` and `linux-rl9-strace` from the isolated catalog. The last two ran and reported versions 11.2.0 and 6.12. The registry contained those three requests and omitted the two new Linux dependencies. A Plasma install request was refused. |
| App preview | The catalog offered Wireshark 5.0.1 while the unregistered installation had 5.0.0_1. No app update was offered. With Linux virtual filesystems mounted, staging found no eligible apps and left only the original default ZFS boot environment. |

These checks cover the [managed update paths](../../../usr.sbin/bsdinstall/desktop/README.md#system-releases).
No in-place system upgrade or physical driver update was attempted.

### Core app recovery on R23

The [Core runner](README.md#headless-core-and-zfs-recovery) installed
the profile offline from R23 with the source overlay. The virtual DVD
retried three reads during installation. With VMX disabled the VM manager
could not initialize. Testing resumed with nested VMX on a disposable
child of the installed disk, using the updated OS identity script and
update helpers. This run tests the source changes separately from media
qualification.

The guest identified itself as Adamantium Core R23 on Preview. The VM
manager, inventory and placement checks passed. Staging with an empty app
registry or an unreachable repository left no clone. A signed local
repository then supplied version 2 of the registered test app. The running
root retained version 1. Cancelling and reselecting the trial worked.
The trial boot reached version 2 and an unconfirmed restart returned to
version 1. Confirming a second trial made version 2 the default. A manual
rollback and restart restored version 1. The runner checked both the
installed file and package database and listed VMs at each of the five
boots. No nested guest workload ran during these recovery checks.

## R23 Workstation update checks

The results below predate explicit registration of individual apps.
The current policy holds unregistered packages for Adamantium releases.

On December 27 a fresh installation of the private R23 Workstation ISO
booted under QEMU/KVM with a 48 GiB ZFS disk. The update tools were
installed separately after first boot. These results cover the patched
installation. The ISO itself is unchanged.

| Check | Observed result |
| --- | --- |
| Ordinary apps | The helper installed `games/sl` and `converters/dos2unix` from the signed Ports repository. It refused requests for KWin, vm-bhyve, OpenZFS, wpa_supplicant, Bluetooth firmware and the NVIDIA driver. |
| File conflict | A test file at `/usr/local/bin/figlet` was absent from the package database. The download passed pkg's conflict check. Discover's helper rejected the file list and the test file retained its contents. |
| Busy update jail | The first clone stayed mounted after the jail entered DYING state. It received no completion record and the trial was refused. After the jail released its files, the clone unmounted normally. |
| Staged upgrade | With bounded unmount retries, a new clone completed 30 upgrades and dependency verification. Qt image formats, PDF, WebEngine and Xorg documentation stayed at their installed versions. The updater verified protected files before issuing the receipt. |
| One-boot trial | Selecting and cancelling a trial worked. During the next pending trial the helper refused an install. The trial boot reached SDDM with xterm 415. A second restart without confirmation reached SDDM on the original default with xterm 414. Both roots retained `sl`. |
| Stale clone | After fallback, adding a test file below the clone's `/usr/local/share/adamantium` blocked another trial. The original root remained the default. |

On the existing R22 Plasma preview, the previous stock PackageKit rule
migrated successfully. Polkit rejected both direct package installation
and system updates. The filtered catalog contained 37,431 packages at the
time of testing. Preview left the installed packages unchanged.

These tests did not exercise a kernel upgrade, physical Wi-Fi or GPU
hardware, a base migration, or a UFS upgrade. See the
[update instructions](../../../usr.sbin/bsdinstall/desktop/README.md#transactional-ports-updates)
for the supported scope and recovery steps.

## Workstation changes after R19

### Stability checks on December 26

A fresh offline R19 installation preserved the unrelated ZFS pool, GELI
disk and EFI system partition. Plasma authenticated through SDDM, exposed
the portals, audio services and VM bus, and logged out. Later tests used
temporary disk overlays. The R19 ISO and its installed defaults are
unchanged.

* **Linux processes.** Static 32-bit and 64-bit x86 Linux programs ran
  under a regular account with matching GENERIC modules. Each ABI passed
  128 consecutive trials covering ordinary threads, `clone` and `clone3`.
  Linux Bash also ran. Namespace creation flags failed
  with `EINVAL` before a child was created. `unshare(CLONE_NEWUSER)`
  returned `ENOSYS`. The R19 Linux base has no Python interpreter. These
  ABI tests run independently of the Python diagnostics.
  The initial thread test logged 256 unsupported `madvise` messages for
  stack guard probes. With the updated common module, explicit checks of
  `MADV_GUARD_INSTALL` and `MADV_GUARD_REMOVE` still returned `EINVAL`.
  The same 256 runs completed without repeated guard messages. Guard
  advice remains unsupported.
* **Module compatibility.** A temporary test script selected
  GENERIC-NODEBUG Linux modules for a GENERIC kernel. A thread join
  triggered a WITNESS panic in the futex sleep path. The matched build
  passed the same test. The regression runner now checks the mutex calls
  of alternate modules before loading them. On R19 this accepted all
  three matching modules and rejected the mismatched `linux.ko`,
  `linux64.ko` and `vmm.ko` files. The VMM also loaded with its default
  VPID setting enabled and unloaded cleanly.
* **Flatpak.** In a separate Debian 13 VM, the guest user installed a
  local test runtime and app with Flatpak 1.16.6. Listing, checking
  `/.flatpak-info` inside a restricted sandbox and exporting the shortcut
  succeeded. A missing app and the native profile both failed the check.
  The guest's user namespace probe passed through Python and the libc
  fallback. After installing `xauth` in the guest, the exported launcher
  opened an XCB window on a private X11 test display over SSH. The
  application reported UID 1000 and readable sandbox metadata. The
  earlier Plasma window checks below used another fixture.
* **Test infrastructure.** Under host load the outer firmware dropped
  serial characters, sometimes turning a variable lookup into a paged
  dump. The runner now checks the setting echo and exits the pager before
  retrying. The next 32-bit and 64-bit run recovered from a truncated
  query and completed both probes. This is separate from failures inside
  the Debian kernel.

### Application integration

The post-R19 tests used disposable copies of a fresh private R19 ZFS
installation with a 1920 × 1080 Plasma X11 session. The test overlay
updates desktop files in `/usr/local` and includes the 1.1 window
decoration. The R19 ISO, kernel, bhyve and VM defaults are unchanged.

### Linux app windows

* Two shortcuts for the same x86-64 Type 2 AppImage shared one image
  and one extracted AppDir. Both launched as UID 1001 after moving the
  source file. A separate local test ran four concurrent preparations
  and observed a single extraction.
* In **Add Linux App**, a malformed file produced a format error. Retry
  accepted Ember, an X11 test application with a Linux Bash wrapper.
  **List apps** found Tide, a test Flatpak in a separate Debian 13
  QEMU VM. LinuxBox used SSH X11 forwarding. The test checked UID 1001
  locally and UID 1000 plus `/.flatpak-info` inside the Flatpak.
  Both [application windows](../../../docs/images/linux-apps.png) responded
  to clicks and closed independently. The session returned to SDDM.
* [Quick Launch](../../../docs/images/linux-launcher.png) displayed the local
  and VM shortcuts together. After closing both windows, Quick Launch
  reopened Ember with the slower LinuxBox fallback disabled in the test.
  The [launch measurements](../../../usr.sbin/bsdinstall/desktop/PERFORMANCE.md#linux-application-startup)
  use a separate command-line probe. Third-party app compatibility, Wayland
  forwarding of Flatpaks, graphics acceleration and time to a usable
  application window remain open.

### Debian boot comparison

The Intel nested test masked PCID, INVPCID and APICv. It used the R19
hypervisor, Debian 13 kernel `6.12.122+deb13-amd64`, 2048 MiB, pinned
guest vCPUs, two xHCI controllers and the tablet serial check. Each run
requested six pairs of boots and stopped at the first failure. One pair
includes a verified reboot and a verified shutdown.

| vCPUs | Block queues offered | Completed boots | Outcome |
| ---: | ---: | ---: | --- |
| 1 | 2 | 4 | Boot 5 timed out waiting for udev and reached the initramfs prompt. |
| 2 | 1 | 12 | All six pairs passed. |
| 2 | 2 | 6 | Boot 7 faulted in `mas_next_slot` in a udev worker. |

On the single-vCPU failure the kernel reported one active block queue.
A separate pair of boots for each configuration checked the new queue
reporting. All six completed. In table order, Linux reported one, one
and two hardware queues, respectively, on both boots of each pair.
The two-vCPU fault followed the root mount. Two diagnostic samples showed
changing instruction pointers and advancing exit counters on both vCPUs.
That rules out a complete stop at the sample times. It does not identify
the cause of the null pointer dereference. Earlier failures were in other
locations. A successful short run does not qualify a new default.

### Debian memory and translation tests

The follow-up used the same 2 GiB, two-vCPU, dual-tablet fixture and
two disk queues unless noted. Each fresh FreeBSD overlay started a
reboot and shutdown pair, stopping the run at its first failure.

| Change from R19 | Completed boots | Observation |
| --- | ---: | --- |
| Late attempt to disable EPT superpages | 0 | The preloaded VMM retained the original flags. Boot 1 faulted in `kmem_cache_alloc_noprof`. |
| 4 KiB EPT mappings selected in the loader | 4 | The large-page counter was zero. Boot 5 faulted in `inet_twsk_purge`. |
| Wired memory with `bhyve -S` | 6 | Boot 7 failed to reach the agent after cloud configuration. Both instruction pointers were unchanged between samples while timer interrupts advanced. |
| Test VMM with VPID disabled | 10 | Boot 11 faulted in `kmem_cache_alloc_noprof` with PID 1 running systemd. |
| VPID disabled through the regression command | 3 | Boot 4 reached a kernel assertion in `__slab_free`. The sysctl confirmed that the VPID override was active. |
| Two vCPUs with one disk queue, stock R19 | 8 | All four pairs passed, including tablet checks. Linux reported a single active queue on every boot. |

Two allocator failures showed a preceding warning at
`fs/kernfs/dir.c:526` in `kernfs_fop_readdir`. The later
`__slab_free` failure also showed a trace at the same instruction in
`kernfs_fop_readdir`. The runner retains the
first kernel warning even if the eventual oops pushes it out of the
serial tail. It rejects memory-management and kernfs warnings even
when the guest reaches shutdown. The shared warning is a lead. It
does not establish the source of the corruption.

These are nested Intel KVM results. The loader test checks the active
EPT flags because a late `kenv` change could leave the old settings in
effect. The new VPID switch is for diagnosis. None of the memory changes
or the VPID override resolved the failures.
The two-vCPU, one-queue configuration completed 20 boots across two
earlier runs. A later R24 repeat with `--vcpus 2 --disk-queues 1`
booted once, then reproduced the kernfs warning at `fs/kernfs/dir.c:526`
and a fatal allocator assertion at `mm/slub.c:550` on the second
start. Keep this configuration as a comparison only. Reducing the
queue count did not resolve the failure.

### Two guest windows

The [extended 320-pair comparison](../../../usr.sbin/bsdinstall/desktop/PERFORMANCE.md#tracing-slow-key-responses-on-december-26)
includes the slowest frame's timing breakdown and a separate run under
build load.

Each run delivered 64 pairs of keys to two CachyOS guests. The test
required the matching pixels in each Qt window, isolated input, a resize,
minimize and resume, a successful workspace restore, input after closing
one window, clean viewer exit and logout. Atlas used 2D damage tracking
and Boreal used the full-frame path. Values are median / p95 / maximum
milliseconds. The test excludes physical presentation.

| Workstation viewer | Atlas | Boreal |
| --- | ---: | ---: |
| R19 | 44.9 / 105.3 / 209.7 | 43.7 / 87.8 / 209.8 |
| Experimental polling | 58.4 / 111.4 / 333.5 | 55.3 / 175.2 / 402.6 |
| Experimental polling and redraw changes, host CPUs 0–7 | 55.4 / 100.3 / 299.1 | 48.3 / 69.8 / 385.0 |
| R19, host CPUs 0–7 | 43.9 / 105.8 / 145.8 | 37.1 / 129.4 / 260.6 |
| Experimental send and paint only, host CPUs 0–7 | 54.7 / 114.2 / 350.6 | 59.5 / 315.9 / 377.9 |

The runs overlapped other nested tests and host load varied. A separate
test held the guests, display session and desktop theme constant. After
64 warm-up pairs it switched only the console send and Qt paint methods
in four blocks of 64 pairs, in the order R19, experimental, experimental,
R19. Both versions used the original shared-frame polling.

| Same session, 128 pairs per version | Atlas | Boreal |
| --- | ---: | ---: |
| R19 methods | 42.6 / 60.4 / 73.3 | 36.8 / 61.4 / 82.8 |
| Experimental methods | 42.0 / 60.7 / 213.2 | 38.0 / 52.0 / 64.7 |

The worst case improved on one guest and regressed on the other. There
was no consistent advantage. The update keeps R19's shared-frame polling,
socket send and window painting code. The separate
[sparse console benchmark](../../../usr.sbin/bsdinstall/desktop/PERFORMANCE.md#sparse-console-updates-after-r19)
measures the RFB path only.

The packaged update ran a longer sequence on host CPUs 0–7 with no
other lab guests active. The guest counter wraps every 256 responses.
All 320 key pairs matched, including the wrap. After closing Atlas, the
next key still changed the correct pixels in Boreal.

| Packaged update, all 320 responses per guest | Median ms | p95 ms | p99 ms | Maximum ms |
| --- | ---: | ---: | ---: | ---: |
| Atlas | 49.51 | 71.83 | 157.82 | 204.39 |
| Boreal | 46.77 | 68.80 | 113.54 | 230.45 |

The test checks correctness under sustained input. The peaks still exceed
200 ms. These measurements do not show a live VM speedup. Repeat on
physical hardware before qualifying interactive workloads.

## R20 private Workstation preview

R20 is an incremental amd64 build on the private R19 image. It carries
the post-R19 desktop, virtualization, kernel and compatibility changes
summarized under [Workstation changes after R19](#workstation-changes-after-r19).
Use the accompanying SHA-256 and SHA-512 files to check
`Adamantium-0.1.0-dev.20-amd64-workstation.iso`. Keep the unsigned image
and its private NVIDIA package local. The image is 4,933,193,728 bytes;
its SHA-256 is
`4deb793654045c392d2d9eb217a916bb02d2d3c38b830dda818a1b42b135410d`
and SHA-512 is
`b18acfc47c8a3b459b05646ed3e3a05216cf5af9f62531e97c98caeeadac9ee2ede2cf89d1550e3aeb15e196689e273d32f15e583ed36224792ddd9fc8d4458`.

The release stamp identifies `0.1.0-dev.20 preview R20 16.0-CURRENT
1600033 amd64 main latest 271753df62c4632caf96a7ab4dcf9467abb151ac`.
The product check matched `0.1.0-dev.20`, revision R20 and label
`ADAMANTIUM_R20_AMD64`. Qualification passed both boot paths, the
hybrid partition table, all five distribution sets, the live installer,
53 firmware archives, 1,089 desktop archives and package profiles
desktop (997), desktop-lts (1,024) and core (13). The image carries
`xdg-desktop-portal` 1.22.2 and `nvidia-kmod` 620.85.02.1600033_1.
The image qualification known-issues list is empty.

### Desktop and automated checks

* All 329 automated desktop, installation and release tests passed
  (217 desktop and virtualization tests in 14.470 s, 77 installation
  and release tests in 7.101 s and 35 Adamantium release-tool tests in
  6.748 s). The vm-bhyve fixture suite passed all 15 checks, and desktop
  entry validation returned 0 with one non-blocking `communications.desktop`
  Categories hint.
* A fresh 1080p installation rejected a missing distribution, repeated
  disk and imported pool before partitioning. It preserved an unrelated
  ZFS pool, GELI disk and other ESP, installed both primary EFI loaders,
  verified the NVIDIA package and installed the full desktop profile
  with portals and PulseAudio on PipeWire 1.6.12. SDDM and Plasma
  authenticated (`DESKTOP_SESSION_PASSED`) and Quick Launch appeared
  (`QUICK_LAUNCH_VISIBLE`). The 1920 × 1080 screenshots are kept in
  `.desktop-release/r20-validation`.
* A 4K overlay on that installation also passed Plasma login and Quick
  Launch (3,840 × 2,160 screenshots), including the saved VM and
  LinuxBox diagnostics launcher.
* A separate non-nested 1080p overlay passed Plasma login, portals,
  audio, sudo authorization, VM D-Bus checks, KRunner Meta+Space search
  for `konsole` and clean logout through `org.kde.Shutdown`, returning
  to SDDM and completing a clean poweroff. A follow-up passed the same
  checks on separate 1920 × 1080 and 3840 × 2160 overlays, one login
  and logout at each resolution.
* The R20 ISO showed the centered graphical countdown in QEMU with UEFI
  video and the serial port disabled. Dual video and serial selects the
  80 × 25 text menu, which appears in the upper left on a larger display.
  The local GTK launcher uses video only. The boot, 1080p desktop and
  4K search captures are in `.desktop-release/r20-desktop-test`.
* R20's new AppImage/Flatpak, LinuxBox diagnostics, ZFS manager, Wi-Fi
  profile, LE Audio helper, notification appearance, console batching
  and bhyve/virtio/kernel changes are covered by the automated suites;
  the overlay runs confirm login, Quick Launch, search and logout.
  Hardware radio, speakers, microphones, physical NVIDIA control,
  third-party Flatpak/AppImage rendering and Debian guests still need
  workstation runs.

### Nested-VMX host blocker

The fresh 1080p and 4K overlay runs reached Quick Launch, then the
outer QEMU exited with `KVM internal error. Suberror: 1` and
`emulation failure` before `DISPLAY_PAIR_VISIBLE`. In the fresh serial
dump the fault is `RIP=ffffffff823637b3` with
`Code=...48 8b 3f <0f> 01 c2...`, the VMX `VMLAUNCH` instruction in
FreeBSD `vmm.ko` `vmx_enter_guest`. No `displays.png` or
`display-latency.json` was produced.

The exact R19 live ISO, booted single-user with no R20 files on the
boot path, failed at the first nested `VMLAUNCH` with the same KVM
internal error. The boot log recorded `FreeBSD 16.0-CURRENT #3
main-n293109-ee761c5748d6`, root
`/dev/iso9660/ADAMANTIUM_R19_AMD64_CD`, R19 `vmm.ko` SHA-256
`b64fa00659a8479ffee0d1633860e53559e5adc7a3330c2ab69651ee4e32e954`,
R19 `bhyve` SHA-256
`0030a5b81cafc976360151a4dce800c46b955c0ff9027e3d08ba7a70e34b3ed0`,
`hw.vmm.vmx.initialized: 1` and `hw.vmm.ept.pmap_flags: 3581`. The
wrapper recorded `LIVE19_RESULT=HOST_KVM_INTERNAL_ERROR`. Additional
R19 runs with `-smp 1` without pinning, `-smp 4` on CPU 2 and `-smp 4`
on CPU 9 failed identically; the CPU 9 dump includes
`RIP=ffffffff8301d7b3` and the same `VMLAUNCH` code bytes.

R20 stack-isolation probes all failed the same way:

* R20 kernel, `vmm.ko` and `bhyve` baseline.
* `hw.vmm.vmx.use_vpid=0`, confirmed as `VMX VPID enabled 0`.
* R19 `vmm.ko`, R19 `bhyve`, the full R19 `/boot/kernel` tree, and
  the R19 kernel tree with R19 `vmm.ko` and `bhyve`.
* No vCPU pinning on the R20 overlay.

R19 and R20 `vmm.ko` have identical `vmx_enter_guest` disassembly at
offset `0x1d6d0`; the only `vmm.ko` source difference in the update was
the VPID tunable in `vmx_modinit`, and `libvmmapi.so.7` is
byte-identical. The host is bare metal CachyOS Linux 7.3.9-1-cachyos
on an Intel Core i7-11700F with QEMU 11.2.0. It booted December 25 at
09:44:11; `nested`, `ept`, `vpid` and `unrestricted_guest` are all `Y`;
`kvm_intel` refcount is 0, `kvm` refcount is 1, no QEMU process was
running, and about 25 GiB memory and 29 GiB swap were free. `sudo -n`
requires a password, so the host was not rebooted and `kvm_intel` was
not reloaded.

The original host failure is documented in
`.desktop-release/r20-validation/nested-vmx.txt` with the probe and
isolation logs. The same host later ran the R20 Debian lifecycle
checks with its existing KVM modules and the same CPU feature mask.

### Remaining limitations

R20 qualification covers the image and desktop checks in QEMU. The
successful 4K logout covered one desktop session. Repeat it under guest
load and check the earlier WITNESS warning involving the process tree,
ZFS and devfs. Other open items include dock pinning under heavy disk
load, Linux `prctl` warnings, physical NVIDIA unload, passthrough and
GPU reset, USB and VR latency, Wi-Fi roaming, Bluetooth, LE Audio,
speakers and microphones, Clean Copy cloud download and SSH, and
third-party AppImage and Flatpak graphics, audio, portals and Wayland
behavior.

### R20 follow-up qualification

The local logs are in `.desktop-release/r20-final-validation`. The
checks used the checksummed private R20 ISO, disposable overlays of its
installed disk and the current regression suite at `4606b13a2264`.
All 331 automated source checks and the Lua loader check passed. The
Start and Trash panel changes at that revision postdate the ISO.

* All 11 shipped bhyve device regression binaries passed. Native Vulkan
  readback passed for 32 frames on llvmpipe. The hardware probe correctly
  refused the CPU device.
* The R20 installer’s pinned NVIDIA package completed startup, 50 full
  DRM stack reloads and final unload with WITNESS enabled. The signed
  stock archive reproduced the duplicate lock warning and the 16-byte
  unload leak in a separate control VM.
* Emulated VT-d passed ten xHCI assignments and returns with caching
  disabled. Caching mode produced the expected refusal, then the host
  reattached the controller and recognized its USB tablet. The Linux
  host’s RTX 3070 drives the desktop and has no exposed IOMMU group.
  Physical assignment, rendering, reset and unload after device use
  still require a hardware test.
* Six Debian 13 starts in bhyve passed across three reboot and shutdown
  pairs. Each verified the agent, two VirtIO block queues, a separate
  serial on each tablet and three xHCI rebinds. The slowest run still
  waited beyond 120 seconds for the agent under nested KVM. This sample
  leaves the intermittent boot issue open.
* A signed Debian trixie VNET jail passed bootstrap, APT, restart,
  unprivileged execution and cleanup. Both x86 Linux ABIs passed memfd,
  reads, seals and normal process and thread checks. Unsupported
  `prctl` options 27 and 47 still logged warnings. Namespace checks
  returned `ENOSYS` for `unshare(CLONE_NEWUSER)`. LinuxBox directs
  users to a Linux VM profile for Flatpak. A locally packaged Type 2
  CLI AppImage passed import, extraction and cached launch.
* The installed ZFS manager passed clone protection, inventory, and
  snapshot rollback on a temporary pool. Emulated USB playback delivered
  98,304 active samples per channel at the expected frequencies.
* Two CachyOS bhyve displays passed isolated keyboard and pointer input,
  scanout changes, dock pinning, tiling and workspace restore on both
  1080p and 4K host desktops. Each display had 320 key-to-canvas
  samples per run. The 1080p run reached 774 ms, including 644 ms
  inside the guest test client's draw call. Its first guest agent
  reported an abnormal child termination on power-off. At 4K the
  maximum was 254 ms, both guests powered off and the Plasma session
  returned to SDDM after using KRunner. In the 1080p repeat the maximum
  was 246 ms, both guest agents accepted shutdown and both bhyve
  processes reported the expected power-off exit status. The latency
  tail and intermittent guest-agent error remain open.

## R19 private Workstation preview

R19 is an incremental amd64 build on the private R18 image. It keeps the
R18 kernel, boot code, package catalogs and VM manager. It replaces bhyve,
its test binary, the installer desktop files, release stamp and matching
sources. Use the accompanying SHA-256 and SHA-512 files to check
`Adamantium-0.1.0-dev.19-amd64-workstation.iso`. Keep the unsigned image
and its private NVIDIA package local.

Use [Quick Launch](../../../usr.sbin/bsdinstall/desktop/README.md#quick-launch-and-workspaces)
to test the desktop changes. A saved workspace only reopens running
displays. A cloud guest needs network access, an SSH public key and
`qemu-img`. The offline media leaves that optional package out. The
manager's validator accepted Debian, Ubuntu and FreeBSD deployments.
The isolated storage test used a current signed package catalog to
install `qemu-tools` and ran the manager's FreeBSD integration test.
Two guests shared the same verified ZFS base, received distinct instance
IDs and kept writes separate. This used a small local disk image. Public
image download, guest login and removal still need a networked test.

### Desktop and device checks

* The final private ISO has SHA-256
  `e44a825cc0ab0188434a635c2a4230b5d187b9ccbd1bdeebd1918edef09e0050`.
  Both boot paths, five distribution sets, 53 firmware archives and
  1,089 desktop archives passed verification. A new 48 GiB virtual disk
  on temporary memory-backed storage passed ZFS installation, preservation
  checks, NVIDIA package verification, 1080p X11 login, portals, audio
  services, authorization, the two-guest exercise, viewer exit and logout.
  The [Quick Launch screenshot](../../../docs/images/quick-launch.png)
  comes from that installation.
* All 263 automated desktop, installation and release tests passed.
  Local D-Bus tests reopened a closed window and skipped a stopped VM.
* In an intermediate build the guest input checks passed, then System
  Health tried to update a deleted label as the viewer exited. The core
  dump produced a WITNESS lock-order warning involving the process tree,
  ZFS and devfs. The monitor now runs only while visible and stops its
  probe when hidden. A local test closed or hid it 200 times with an
  active subprocess. The Plasma regression also requires a clean viewer
  exit. The underlying kernel lock ordering remains a separate issue.
* On a 4K X11 desktop with the R19 changes applied to a disposable
  installation, Quick Launch listed both VMs and an exported Linux app.
  LinuxBox executed the Linux build of Bash as a regular user. Continue
  Working then listed that application first. Repeated pin requests
  kept existing launchers in order and added each shortcut once.
  During a separate 4K run with heavy host disk activity, Plasma did
  not confirm a pin. The application shortcut remained available for
  manual pinning. After the image copy finished, all four requests in
  a repeat run returned confirmations in 43–61 ms. The reason for the
  earlier missing confirmation is unresolved.
* **4K logout remains open.** On one X11 overlay the viewer exited with
  status 0 and both guests shut down, then `plasmashell` dumped core with
  signal 10 during logout. LLDB showed `libqqc2desktopstyleplugin.so`
  on a Qt Quick window teardown stack. WITNESS reported a lock-order
  reversal involving the process tree, ZFS and devfs during core writing.
  The regression failed despite a return to SDDM. A second 4K run on
  a snapshot of the final 1080p installation passed the full regression,
  including viewer exit, authorization, logout and a clean kernel log.
  The intermittent failure still needs investigation.
* A local signed Debian mirror supplied a fresh jail. APT installed
  `hello` over the jail's private VNET. The application ran after a
  jail restart under a non-root account. The Linux compatibility layer
  logged unsupported `prctl` options 27 and 47.
* The guest controller test returned the emulated xHCI device ten times
  with VT-d caching off. It also recovered the device after the expected
  refusal with caching on. NVIDIA startup, 50 reloads and final unload
  passed WITNESS order checks in a VM without an NVIDIA card. Physical
  GPU ownership changes, driver unload and VR latency remain open.

### Debian startup

The nested Intel comparison used 2 GiB Debian 13 guests with two xHCI
controllers and a reboot followed by shutdown per pair. With two vCPUs
and two block queues, the R18 comparison failed on boot 3 with PCID
exposed (udev timeout) and boot 6 with PCID masked (general protection
fault in `__kmalloc_noprof`). With PCID masked, three pairs completed
in each of the following runs.

| bhyve build | vCPUs | Block queues | Completed boots |
| --- | ---: | ---: | ---: |
| R18 | 1 | 2 | 6 |
| R19 test binary | 2 | 1 | 6 |
| R19 installation | 2 | 2 | 6 |

With PCID exposed on the same R19 installation, boot 3 panicked in
`__slab_free` (`mm/slub.c:550`). The local Intel KVM launcher continues
to mask PCID and INVPCID for this nested test setup.

Small samples, varying host load and intermittent failures leave the cause
open. Use the [reproduction switches](README.md) for further comparisons.
Guest CPU and queue defaults are unchanged.

### Display and package measurements

The installed Plasma tests exercised two independent CachyOS windows,
keyboard and tablet isolation, minimize and resume, a change from
800 × 600 to 1280 × 720, workspace restore and continued input to Boreal
after closing Atlas. The settings below describe the host desktop.
Each run used 64 simultaneous key pairs. Values are p50 / p95 / maximum
milliseconds to matching pixels in Qt. Atlas used experimental 2D damage
tracking. Boreal used the default full copies.

| Test | Atlas | Boreal |
| --- | ---: | ---: |
| 1080p development overlay | 35.7 / 60.9 / 142.9 | 37.0 / 78.1 / 157.3 |
| 4K development overlay | 69.4 / 141.6 / 183.8 | 60.1 / 104.7 / 132.2 |
| 4K overlay with subsequent logout failure | 55.6 / 107.5 / 279.7 | 62.0 / 116.3 / 243.6 |
| 1080p fresh R19 installation | 38.3 / 97.9 / 163.2 | 34.8 / 115.5 / 181.7 |
| 4K repeat on that installation | 61.1 / 109.8 / 235.9 | 60.3 / 115.9 / 216.6 |

Other 1080p runs reached 305.6 ms under competing workloads. The sample
size, simultaneous installations and guest differences preclude attributing
the results to one setting. Tail latency still needs work.

In a local offscreen Qt test, 128 small RAW console updates at 3840 ×
2160 took a median 3.24 ms for a full copy and 0.049 ms for a 64 × 64
patch. The bytes handed to the canvas fell from 33,177,600 to 16,384
per update. This measures decoding through the canvas update. It excludes
the guest, transport, window composition and physical presentation.
See the [viewer measurements](../../../usr.sbin/bsdinstall/desktop/PERFORMANCE.md#r19-viewer-experiments).

On a warm 135,731,185-byte archive, computing the catalog and manifest
digests in one pass took a median 110.49 ms across five runs. Two passes
took 216.40 ms. This measures a local archive read, excluding downloads
and package installation.

## R18 private Workstation preview

The December 26 amd64 build is an incremental update of R17. It reuses the
R17 userland, distribution sets for lib32 and tests, boot code, package
catalogs and manager. It includes rebuilt GENERIC and affected modules,
updated installer and desktop files, an updated source set and a separate
[private driver package](../../tools/nvidia-witness/README.md). The kernel's
original build string alone cannot identify the image. Use the release
stamp and hashes. The [upstream review](../../adamantium/RELEASING.md#r18-upstream-review)
lists the seven incorporated changes and unresolved merge conflicts.

Verify `Adamantium-0.1.0-dev.18-amd64-workstation.iso` against the SHA-256
and SHA-512 files that accompany the private build.
The ISO verifier checked BIOS and UEFI metadata, the hybrid GPT, live
installer, all five distribution sets, 53 firmware and 1,089 desktop
archives, source consistency and the package plans for all three profiles.
Keep this unsigned build local and use a disposable disk.

| Check | Evidence and limits |
| --- | --- |
| Installer | A fresh 48 GiB ZFS VM with the NVIDIA option preserved unrelated storage and verified the installed package revision, files and kernel module digest. |
| NVIDIA | The module extracted from the private package on the ISO passed startup, 50 full-stack reloads, final unload and WITNESS order checks without the previous leak or duplicate lock warning. No physical GPU was attached. |
| PCI | An emulated xHCI controller returned to the host once with VT-d caching enabled and ten times with caching disabled, including refusal of premature reuse. Physical GPU reset remains open. |
| USB audio | QEMU captured 98,304 active samples per channel at the expected 375 and 750 Hz. |
| Linux jail | A signed Debian trixie bootstrap, VNET apt, unprivileged `hello`, Linux memfd reads, seals and error checks, and jail restart passed. The kernel logged an unsupported madvise operation (102). |
| Displays | Both software-rendered guests passed independent input and resolution changes. [Viewer results](../../../usr.sbin/bsdinstall/desktop/PERFORMANCE.md#r18-viewer-response) distinguish the improved Qt handoff from occasional slow guest responses. |

### Post-build checks on the private ISO

The final ISO contains 5,054,332,928 bytes. Its SHA-256 is
`5c3e474c1287d6e99b3c62903e869d8e51e2add01a044bc7d4ddcf756d9dd2a7`.
The fresh 48 GiB ZFS install on this image reached SDDM and authenticated
Plasma X11 with the NVIDIA packages installed on a virtual framebuffer.
Portals, sudo, audio, VM D-Bus, two independent guest displays, guest
shutdown and logout passed. The ISO verifier and 251 automated tests passed.

These 1080p runs sent 64 simultaneous key pairs each. Entries show
p50 / p95 / maximum milliseconds to the matching guest pixels in Qt.

| Run | Atlas | Boreal |
| --- | ---: | ---: |
| First install with the display fix on an overlay, another install and ISO verification running | 78.4 / 147.3 / 205.1 | 75.1 / 245.0 / 518.5 |
| Final fresh install using the nested Intel settings below | 51.4 / 93.4 / 222.1 | 49.8 / 122.1 / 275.4 |

The CPU model and load differed between runs. The measurements cannot
isolate the effect of either change. The viewer itself delivered frames
faster, but the end-to-end maximum still exceeded R17 in both tests.

### Firmware graphics with NVIDIA installed

With the driver deliberately installed on a machine without an NVIDIA
card, Xorg hit a bus error in `libnvidia-egl-gbm.so.1` during software
GLX startup. Booting without the NVIDIA kernel module still failed.
Selecting the Mesa EGL vendor for SDDM restored login and logout.
The service override only runs for an Adamantium-managed scfb or VESA
display with both vendor manifests present and no GPU device node.
An explicit EGL selection or service environment file takes precedence.

### Repeating the Debian 13 startup test

On an Intel i7-11700F running nested KVM, five pinned 1536 MiB R17 pairs
passed. The pinned 2048 MiB R18 test with PCID exposed panicked during
boot four in `__slab_free` on the guest's RCU path. This differs from
earlier double-fault and out-of-memory reports. Keep the failure in the
regression set. Removing VPID prevented this FreeBSD host from initializing
vmm at all.

For a compatibility run, keep VPID and mask PCID and INVPCID in the
**outer QEMU CPU model**. The two bhyve vCPUs stay pinned to distinct
FreeBSD CPUs. Use the [console fixtures](README.md) with a trusted
cloud image and a fresh output directory.

```sh
cpu=host,vmx-apicv-vid=off,vmx-apicv-register=off,vmx-apicv-x2apic=off,vmx-posted-intr=off
python3 -B tools/regression/bsdinstall/guest_console.py \
    "$host_disk" "$debian_disk" "$output" --cpu "$cpu,pcid=off,invpcid=off" \
    --bhyve-uefi "$BHYVE_UEFI" --agent-dir "$agent_dir" \
    --performance --dual-xhci --tablet-serials --pin-vcpus --memory-mib 2048 --cycles 6
```

With these flags, all 12 boots passed. The test verified two unique
tablet serials, three secondary controller rebinds per boot, raw and
compressed console reconnects and guest-agent reboot or shutdown.

The compatibility setting only applies to this nested test. It leaves
the physical host and normal guest CPU settings unchanged. For comparison
repeat with `--cpu "$cpu"` in a separate directory. Use `--memory-mib 1536`
for the earlier memory limit. A clean sample cannot establish the underlying
cause or prove long-term stability.

### Remaining upstream work

Review [VirtIO PCI cleanup](https://github.com/freebsd/freebsd-src/commit/2cd2ed56a7ec)
on the FreeBSD guest driver, [Intel Bluetooth firmware loading](https://github.com/freebsd/freebsd-src/commit/b7e8f277eb26)
and [RTL8723BE interrupt handling](https://github.com/freebsd/freebsd-src/commit/00d19621a23e)
with the corresponding hardware or failure fixtures. These are separate
from the seven changes included in R18. The wireless authentication
changes still need integration with Adamantium's net80211 and WPA work.

## Identify the image

| Image | Decision | Evidence |
| --- | --- | --- |
| R9 | Withdrawn | A multi-disk test replaced a different imported ZFS pool with the requested name, detached an unrelated GELI provider and missed the primary ESP when a label was taken. |
| R10 | Rejected draft | The D-Bus activation helper was installed with the wrong group. ConsoleKit activation failed. |
| R11 | Disposable tests | The installer checked the selected archives, protected the other devices and ran package scripts in the target chroot. The desktop still needs the checks below. |

The local full R11 image is
`FreeBSD-16.0-CURRENT-desktop-amd64-20261222-r11-full-test.iso`
(4,693,991,424 bytes). Its SHA-256 is
`c45ae59f0ae9ea4f270ec14fb6aa3843f42ef2c5031510b30c526b93c2c995ae`.
The digest identifies this particular build. Rebuilding the same sources
can produce a different digest.

| Component | R11 revision |
| --- | --- |
| FreeBSD installer and source distribution | `48e74864767b589678811d9236aec216007a0b92` |
| Companion vm-bhyve | `3f27543b07bcd8e83901f0e4e7ec1d3246acac08` |
| Reused amd64 world and GENERIC build | Kernel reports `main-n293109-ee761c5748d6` with WITNESS enabled |

R11 reused the compiled world and kernel. The installer scripts, base and
source archives, manifest and hybrid image were regenerated. For historical
verification run `verify-desktop-iso.py` **from the R11 revision** with
the matching source and manager checkouts. The newer verifier requires
additional files. Comparing an older ISO against today's checkout can
correctly report a mismatch.

## What ran on R11

The host ran CachyOS. The FreeBSD machines ran under QEMU/KVM with
disposable disks. Linux ran under bhyve inside one of those machines.

| Check | Observed result | Coverage limit |
| --- | --- | --- |
| Boot and packaging | BIOS and UEFI reached the installer. The five distribution manifests, 1,087 desktop archives and 53 firmware and bootstrap archives verified. | Physical USB firmware remains untested. |
| Storage safety | Missing or corrupt sets, duplicate disks, mounted targets and imported pool conflicts stopped installation. A separate pool, encrypted provider and ESP survived the successful ZFS install. Both mirrored disks received loaders. | Selecting an idle disk still authorizes its erasure. |
| Desktop | Plasma LTS on X11 accepted a password through SDDM. Breeze Dark, PipeWire OSS nodes, the VM widget, D-Bus, graphical authorization and sudo worked. | The KDE authorization agent crashed on logout. |
| Current Plasma | The Intel and NVIDIA package paths installed Plasma 6.8.4. The driver modules loaded in single-user mode. | No physical GPU was assigned. NVIDIA 620.85.02 triggered a duplicate `os.rwlock_sx` warning at `nvidia_os.c:862`. |
| Networking and Bluetooth | The UFS installation loaded offline Intel firmware packages. Simulated radios exercised WPA2, SAE H2E, OWE, protected management frames, enterprise certificate rejection and roaming. ATT tests passed. | Firmware presence and protocol tests do not establish RF performance or interoperability. |
| Nested virtualization | A 7.3.9-1-cachyos kernel passed SMP, memory, VirtIO disk, multiqueue TAP, ICMP, balloon inflation and deflation, and guest poweroff. | This was a minimal kernel fixture. See the [installed guest measurements](../../../usr.sbin/bsdinstall/desktop/PERFORMANCE.md#installed-cachyos-wayland-guest) for a separate test. |

## Changes after R11

These changes are in the source checkout. They do not modify the R11 ISO.

- [USB image preparation](../../../usr.sbin/bsdinstall/desktop/README.md#preparing-a-usb-image)
  moved the backup GPT to the final LBA of a 16 GiB image. The image booted
  from emulated USB under UEFI with automatic discovery and an explicit
  boot index. FreeBSD reported a clean partition table in both cases.
  A byte-for-byte R11 copy on the same oversized medium reported `[CORRUPT]`.
  Use the [USB boot regression](README.md#removable-usb-boot) to repeat both modes.
- QEMU 11.1.4 and edk2-ovmf 202611-1 intermittently reported `Not Found`
  on xHCI before the loader. The same failure occurred with only an EFI
  marker program on a separate FAT volume. Slowing the port did not
  reliably help. An EHCI control completed 20 of 20 standalone boots.
  Confining the disposable xHCI VM to one host CPU completed 100 of 100
  standalone boots in two batches, then 10 of 10 in the new regression
  runner. The prepared 16 GiB image passed six full xHCI boots under this
  scheduling policy, three per selection mode. This is a test workaround.
  Unrestricted scheduling, physical firmware and bhyve performance are
  separate questions. Moving the backup GPT fixes a different issue.
- Automatic graphics selection skips display devices bound to `ppt` and
  distinguishes a controller's PCI vendor from its subsystem vendor.
  A same-vendor host and guest still require explicit PCI ownership.
- A fresh ZFS install used the R11 boot media and packages with the updated
  desktop scripts mounted over the live installer's assets. Automatic
  graphics selection chose the generic framebuffer path. The installer
  preserved the unrelated pool, GELI provider and EFI partition. The new
  system passed Plasma LTS login, desktop portals, audio, sudo, VM D-Bus
  and logout. A second boot with that installed disk as the backing file
  passed the same session checks. A rebuilt ISO still needs archive
  verification and an installation without the overlay.
- The [login test](README.md#full-offline-desktop-installation) now exercises
  desktop portals and logout. It reproduced the original agent failure
  even when QEMU powered off normally. The runner also accepts a shell
  prompt split by a CD-ROM attach message.
- The [Plasma LTS workaround](../../../usr.sbin/bsdinstall/desktop/README.md#plasma-lts-logout-on-r11)
  was tested on separate copies of the installed R11 ZFS disk under KVM.
  The unmodified control logged a KDE Polkit agent signal 10. Patched X11
  sessions with a clean home and a returning user both reached SDDM after
  logout without that signal. A separate run authenticated through the
  graphical agent and `pkexec --disable-internal-agent /usr/bin/id -u`
  returned 0. The tested LTS agent was version 6.6.7. Wayland and other
  versions remain unverified.
- R11's portal frontend 1.22.1_2 logged signal 10 during a previous
  login and signal 11 in a second control run with the new Polkit hook.
  [Version 1.22.2](https://github.com/flatpak/xdg-desktop-portal/releases/tag/1.22.2)
  fixes a caller-disconnect crash. The old log does not establish that
  exact cause. A native FreeBSD build of the 1.22.2 frontend replaced
  only that executable in disposable disk overlays. Two Plasma LTS X11
  runs of five and six login/logout cycles passed. The latter checked
  both Polkit and portal bus owners, FileChooser, Settings, OpenURI and
  return to SDDM each time. The package database still reported 1.22.1_2.
  An earlier accelerated logout test recorded `plasmashell` signals 11 and
  6 in the third session. Four later `--early-logout` cycles passed. Keep
  the prior failure open. The regular test waits for the splash to
  close and the desktop to settle.
- The original NVIDIA 620.85.02 package produced a duplicate
  `os.rwlock_sx` diagnostic on load and leaked 16 bytes on each unload.
  A separate unpatched build with GENERIC assertions panicked when
  destroying an idle mutex. The [local patch generator](../../tools/nvidia-witness/README.md)
  produced a module that passed startup, 50 reloads and final unload
  with matching modeset and NVIDIA DRM modules. The test checked
  `debug.witness.watch=1` and the observed 8 → 11 and 8 → 9 lock-order
  edges. The VM had no NVIDIA PCI device. This leaves actual rendering,
  GPU resets, driver packaging and hardware-specific lock paths open.
- The package portion of `verify-desktop-iso.py --qualification` identified
  both affected components in the archived R11 package set. The matching
  installer warnings also ran inside a FreeBSD test disk overlay. The
  module and frontend used in the successful experiments are absent
  from the signed R11 packages.

## Core and Adamantium Control on December 22

The [Core regression](README.md#headless-core-and-zfs-recovery) installed
offline to an empty 48 GiB ZFS disk under QEMU/KVM. It used the R11
archives and a development overlay for the installer and host tools.
QEMU received SIGTERM after the installer synced the disk, during first
boot. The disk passed `qemu-img check` and the remaining checks resumed
on a copy-on-write child using `--installed-disk`.

- A normal multi-user login verified the sudo policy, loaded vmm,
  initialized vm-bhyve and checked for unexpected Qt, Plasma, SDDM and
  Xorg packages. The local CLI returned hardware inventory, a placement
  preview and a VM list.
- The broker admitted a 768 MiB guest with two vCPUs, separate host and
  I/O cores and a shared L3 cache. The nested CachyOS kernel passed
  the VirtIO multiqueue and Linux boot probes. This exercised a smoke
  image. Installed games and PCI devices require separate tests.
- An unreachable repository left an unmounted environment that the CLI
  refused to trial. A locally signed repository upgraded one disposable
  package from version 1 to 2 on a separate clone. The running root
  stayed on version 1. Five boots verified the trial (2), unconfirmed
  fallback (1), second trial and confirmation (2), persistent default
  and rollback (2), then the restored default (1). The CLI also cancelled
  a pending trial and accepted a new trial request before reboot.
- The Workstation collector identified KVM and refused to count it as
  physical evidence. The Plasma controls ran offscreen. Installed Plasma
  authorization, real workstation updates and the physical matrix remain
  open. Repeat the Core test on rebuilt media without `--source-overlay`.

## Adamantium identity and P0.01

The [source inventory and 56-task reconciliation](../../adamantium/ROADMAP.md)
uses development commit `37ab2a8195d324a99e8feb8831129d4251417ed6`
as its pre-rename baseline. The product name, CLI, installer, Plasma
and artwork now use Adamantium. Prior command names and persisted ZFS
references have explicit compatibility handling.

- Regenerated both logo and loader ZIPs from the corrected source.
  All internal and top-level SHA-256 checks matched. A repeat generation
  with the same host tools produced identical files. Inspected the
  ten-letter vector wordmark and 80×25 welcome and options frames.
- Ran the loader harness against the local releng/15.2 Lua modules
  at `188a89823921121b43c933fdee8060a1775d8dab` with a host Lua 5.4.8
  built from that revision, and against the current development
  modules with the system Lua 5.5.1 interpreter. Fresh install, exact
  old hook upgrade, repeated install, custom-hook rejection, linked-hook
  rejection and removal passed on disposable directories.
- Passed 14 inventory/artwork tests, 136 desktop tests, 47 installer
  tests and the companion vm-bhyve test suite.
- Repeated a full offline Core installation using the R11 ISO and
  current development overlay. Both CLI names addressed the same
  executable. ZFS published matching old and new receipt properties.
  After removing the new local property in the test environment, the
  prior property still selected the validated trial. All five
  confirmation/fallback/rollback boots passed with fixture versions
  2, 1, 2, 2, 1, respectively.
- Ran the [actual EFI regression](README.md#adamantium-efi-theme)
  on a copy-on-write child of that installed Core disk. The welcome
  and boot-options video frames contained the complete corrected
  banner. Space, boot options, Backspace, loader escape and a serial-only
  three-second timeout were exercised. The installed host reached
  authenticated multi-user login. Disabling the theme and then removing
  the matching files restored the native FreeBSD display and login.

These checks use development source and R11's FreeBSD kernel. The
selected release-base build, physical host qualification, full guest
matrix and independent P0.01 review remain open.

## Before wider testing

1. Verify the new full image with `--qualification`, then run the
   [installer regressions](README.md) on that exact image. Keep
   the two serial logs, screenshots, image hash, kernel revision and manager
   revision. Check cold boot without the installation media.
2. Use a spare physical machine to repeat wireless association, reconnect,
   Bluetooth pairing, stereo playback and duplex capture across sleep.
   Record the hardware IDs, firmware versions, negotiated mode and band.
3. Test repeated authorization and logout on X11 and Wayland. Record the
   original kernel messages for any process signal, panic or WITNESS report.
4. Validate FreeBSD PCI assignment using `ppt`. Keep a host
   display and input path. Exercise resets after guest crashes, then test
   native versus guest latency with the [same devices and workload](../../../usr.sbin/bsdinstall/desktop/PERFORMANCE.md#measurement-protocol).
5. Track hardware wake, hibernation, 6 GHz, MLO, HaLow, LE Audio, Venus
   and installed guest compatibility separately. A successful synthetic
   check is evidence only for the code path it exercised.
