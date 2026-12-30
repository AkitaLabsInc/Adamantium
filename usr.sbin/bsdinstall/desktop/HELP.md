# Adamantium Workstation Help

Akita Labs Inc. · Offline guide for Workstation Settings

Press **F1** on any page to open its guide. Choose another topic from the
menu. **Ctrl+F** searches Settings, **F5** refreshes the host and **Alt+Left**
returns to the last page.

## System

**Adamantium Updates** checks the official channel for this edition and
architecture. Follow the release instructions to upgrade the operating
system. A failed check means the release status is unknown.

**Review app updates** checks eligible registered apps. **Update apps…**
stages changes in a separate ZFS boot environment. Open **Adamantium
Control** for a trial boot, confirmation or rollback.

**System Monitor** shows applications, processes and history. The memory
chart counts free and inactive pages as available, like Settings. VM Center
shows free pages separately. **Virtual
Machines** opens the bhyve manager. Choose **Jails** to manage services
or create a Debian jail in VM Center. A guest keeps running when you close
its display. Shut it down from inside the guest or use a graceful stop.

## Appearance

New accounts start with **Original**, the Veil wallpaper, graphite and
copper colors and Studio icons. Select a card to preview it. Only **Apply
theme** changes your desktop and next sign-in animation.

Choose **Original → Apply theme** to return to the factory look. The
separate **Veil** theme uses the same artwork with silver accents and Line
icons. Try **Onyx** for black and silver.

**Icons** changes the icons independently. **Undo** is available while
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

The installer leaves the five evaluation apps unchecked. Choose **Install**
for an individual app from the offline cache. Open **Licenses** for the
Adamantium evaluation terms and included notices.

WAIS Catalog has separate service controls. The T150 / TMX driver needs a
restart after installation or removal. A compatible headset, wheel or
other device is required for hardware features. Removing an app is
separate from updating Adamantium.
