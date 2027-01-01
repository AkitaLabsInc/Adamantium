# Adamantium Workstation Help

Akita Labs Inc. · Offline guide for Workstation Settings

Press **F1** on any page to open its guide. Choose another topic from the
menu. **Ctrl+F** searches Settings, **F5** refreshes the host and **Alt+Left**
returns to the last page.

## System

Check your edition, version and build here or run `adam version` in
Konsole. **About This System** also shows the Plasma and kernel versions.

Press **Meta + Space** and type **Falkon** to browse the web. **Ctrl+T**
opens a new tab. Adamantium Start uses DuckDuckGo. Choose Brave Search,
Google, Bing or Startpage next to the arrow. The toolbar has its own
**Manage Search Engines** menu. **Bitwarden** opens the US web vault.
Find the EU link under **Offline help & shortcuts**. KDE Wallet may ask
to store passwords. You can cancel and keep browsing. To switch browsers,
search for **Default Applications** in System Settings.

Choose **Apps** on Adamantium Start for Workstation tools, **Adamantium
Discover** and the optional Akita Labs apps. **Handbook** opens this
guide from disk. Select the logo for the Workstation website.

Click **Tor** on Adamantium Start. When Tor connects, a separate private
window opens with DuckDuckGo ready for your search. You can also open
**Falkon over Tor** from the desktop menu. Standard accounts need an
administrator to authorize the temporary network jail.
Only the window marked **Tor** and **Private Browsing** uses this client.
If Tor stops, close the window and try again. Browser fingerprints and
sign-ins can still identify you. For anonymity, use Tor Browser.

**Adamantium Updates** checks the official channel for this edition and
architecture. In a terminal, `adam update` checks for a release and
`adam upgrade` shows instructions. Neither command installs an update.
If the check fails, reconnect and choose **Check again**. Release
availability stays unknown until a check succeeds.

Both editions include Python 3.14 (`python3.14`) with its `sqlite3`
module and `uv` beside the system Python 3.12. To install Eva's build
tools, run `sudo adam apps install NAME` in Konsole for each tool and
follow the Eva checkout instructions in the workstation guide.

**Review app updates** checks eligible registered apps. **Update apps…**
stages changes in a separate ZFS boot environment. Open **Adamantium
Control** for a trial boot, confirmation or rollback.

**System Monitor** groups open applications and their processes. Choose
**History** to compare activity over time. The default charts count free
and inactive memory as available, just like Settings. VM Center shows
free pages separately.

**Virtual Machines** opens the bhyve manager. Use **Choose profile** in
the header or **Profiles** to preview a workspace. Check which guests
and jails will start or stop, then confirm **Apply profile**. The header
shows the active name. Click it to switch again. Profile selection is
local to this boot.

**Desktop** uses your normal notification settings. **Work** quiets
noncritical notifications while the profile is active. **Clean** releases
the workspace's quiet setting and stops only the guests and jails on its
stop list. It leaves your files and personal settings alone. **Dev** and
**Gaming** require configured guests and devices.

In **Profiles**, select a row and choose **Edit**. The editor shows the
current state of each guest and service jail. Choose **Start**, **Stop**
or **Leave alone**. For example, start a development service in Work and
stop it in Clean. **Save settings** stores the rules without running them.
Use **Preview** and **Apply** to switch. If a profile needs review, check
its live plan again. Closing a guest display leaves it running.

## Appearance

**Customize the dock.** The bottom dock starts with the file manager,
Falkon, Konsole, VM Center and Discover. Open an app, right-click its
icon in the bottom dock and choose **Pin to Task Manager** to keep it
there. Drag a pinned icon left or right to move it. Right-click it and
choose **Unpin from Task Manager** to remove the shortcut. A running app
stays visible until you close it. These choices carry over to your next
sign-in.

New accounts start with **Original**, the Veil wallpaper, graphite and
copper colors and Studio icons. Select a card to preview it. Only **Apply
theme** changes your desktop and next sign-in animation.

Choose **Original → Apply theme** to return to the factory look. The
separate **Veil** theme uses the same artwork with silver accents and Line
icons. Try **Onyx** for black and silver.

**Tools** opens the Plasma theme and icon inspectors. Use **Plasma Theme
Explorer** to inspect panel and widget artwork. Select a card and open
**Plasma Global Theme Explorer** to inspect its complete look. Choose
**Apply theme** to use it.

Open **Icons → Browse app icons** to compare an app in all five styles.
Search for its name or choose a category. **Copy icon name** gives you
the name to use on a custom launcher, such as `chatgpt` or `bitwarden`.
Browsing leaves your desktop unchanged and installs no apps.

**Apply icons** changes the icons independently. **Undo** is available while
Settings stays open. Reapply a custom wallpaper after a full theme change.
The boot logo and sign-in screen are shared. Set a different lock wallpaper
in Plasma System Settings.

## Hardware

Check the detected graphics driver, radios, firmware and USB devices.
Refresh after attaching a device. The Vulkan check starts a separate probe.
Software rendering is common in a virtual machine.

Before assigning hardware to a VM, keep a display, keyboard and network
connection available to Adamantium. A device marked busy or in recovery
needs attention before reassignment. Check **Adamantium Control → Preview
placement** to review the host reserve.

## Network & Bluetooth

Select an interface to see its media, address, MTU and route. **Transfer
rate** measures actual traffic between readings. Press **F5** for a second
sample. Compare sustained transfers in System Monitor. Leave the MTU at
its working value unless the whole path supports a change.

For Wi-Fi, choose **Enable Wi-Fi** if needed, then **Join network**.
Use **Reconnect** for a saved profile or **Recover interface** after
sleep. Check the selected interface before signing into a captive portal.

Choose the Bluetooth controller first. **Pair classic device** opens an
interactive terminal. For Bluetooth Low Energy, run **Scan LE devices**,
then **Pair LE device** with the address and type shown. Confirm matching
codes on both devices. LE Audio also needs compatible controller and
headset features.

## Sound

Use **Sound settings** to choose the playback device, microphone and
volume. Start with **auto** for everyday use. The session override reports
what PipeWire accepted. Select a buffer size and choose **Apply**.

A smaller buffer reduces scheduling delay and leaves less time to process
each block. If playback crackles, try 256 or 512 frames or return to
**auto**. Use **Audio diagnostics** during playback to check the graph.

For a bonded LE headset, open **Network & Bluetooth**, select its
controller and choose playback, microphone or duplex. Keep the session
terminal open while streaming.

## Power & Storage

Save your work before sleep. Check the host and guest state after resume.
Use **Recover devices and guests** when a previous wake needs recovery.
Hibernate requires compatible hardware and configured storage.

For ZFS pools, snapshots and backups, open **Adamantium Control**.
For removable media, open **Devices**. Eject a drive before unplugging it.

## Adamantium Control

**Preview placement** checks CPU, memory and device assignments without
starting a VM. Leave enough memory and CPU capacity for Plasma, storage
and the services running on your host.

**App updates** — Stage eligible changes on ZFS, note the environment name
and choose **Try once**. Restart and check login, sound, networking and
guests. Choose **Confirm** in the trial to keep it. Restarting without
confirmation returns to the previous default. **Roll back** selects the
earlier default for the next boot.

**ZFS storage** — Check pool health before starting a scrub. Snapshot a
dataset before changes. A snapshot shares the pool with the original.
Keep another copy on a separate pool and verify the restore before
removing any source data.

## Devices

Select a print queue to inspect pending jobs. Refresh after connecting a
camera, phone or external drive. Open the file manager to mount supported
media and eject it after transfers finish.

If a device does not appear, check **Hardware** and confirm that a guest
has released the USB controller. Formatting or repartitioning a drive can
erase its contents. Verify its identity and your backup first.

## VPN & DNS

Use **VPN connections** for a WireGuard or OpenVPN profile. Check the
connection state after connecting or disconnecting. **DNS settings**
lets you return to automatic configuration.

Mullvad and Tailscale require their own clients and services. Complete
browser sign-in when prompted. Check for conflicting routing modes before
switching services. Changing the active route can interrupt a remote session.

## Encryption & Keys

This page manages the signed-in user's GnuPG keys. Verify the fingerprint
with the owner before using an imported key. Export a public key to share
it. Keep a separate private backup before deleting a key.

Disk encryption is configured separately from the personal keyring.

## Akita Labs

The installer leaves all five evaluation apps unchecked. Workstation
keeps a local copy so you can add an app after ejecting the ISO. Open
**Licenses** for the Adamantium evaluation terms and included notices.
Choose **Manuals** beside any app or **App manuals** in this help window.
Switch between **Setup** and **User manual** and press **Ctrl+F** to
search the current guide. Press **Enter** to find the next match.
You can read both guides before installing the app.

Choose **Install** beside an app to try it. Run `adam akita list` in
Konsole to check which apps are installed and which are available offline.
For a terminal copy of both guides, run `adam akita manual wais`,
substituting the app ID you want.

WAIS Catalog has separate service controls. The T150 / TMX driver needs a
restart after installation or removal. A compatible headset, wheel or
other device is required for hardware features. Removing an app is
separate from updating Adamantium.
