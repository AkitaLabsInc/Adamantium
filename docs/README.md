# Adamantium Workstation tour

**R42 · 0.1.0-dev.42 · amd64** is a private preview from Akita Labs Inc.
Workstation is the default desktop. [Core](../usr.sbin/bsdinstall/desktop/README.md#headless-core)
runs without a display manager. The original desktop tour includes R38 screenshots.

[Project website](https://akitalabsinc.github.io/Adamantium/) ·
[Installation guide](../usr.sbin/bsdinstall/desktop/README.md#installation) ·
[Offline help](../usr.sbin/bsdinstall/desktop/HELP.md) ·
[R42 checks](../tools/regression/bsdinstall/VALIDATION.md#r42-private-workstation-preview)

## Sign in and find your way around

[![The Adamantium menu open on a new Workstation desktop](images/workstation.png)](images/workstation.png)

1. Sign in through [Eclipse](images/login.png) with the account you
   created during installation. The [Original desktop](images/desktop.png)
   uses the Veil wallpaper, graphite and copper colors and Studio icons.
2. Open the Adamantium menu at the top left or press **Meta + Space**
   and type **Workstation Settings**. The [System page](images/workstation-settings.png)
   shows the edition, version, channel and build. In Konsole, run `adam version`.
   Choose [About This System](images/about.png) for the Plasma and kernel versions.
3. Press **F1** for [help on the current page](images/offline-help.png).
   Choose another topic from the menu. Close Help and use **Ctrl+F**
   to find a setting, **F5** to refresh or **Alt+Left** to go back.
4. Click the switches beside the clock to open [Control Center](images/control-center.png).
   Adjust the volume, enable Focus or open display settings.

## Customize the dock

In the next build, **Falkon** sits beside the file manager on the
[default dock](images/desktop.png). **Search**, **Workstation Settings**
and **System Monitor** stay in the top bar. Look for the gear to open
Workstation Settings. The sliders in the app menu open KDE System
Settings.

Customized docks keep their pins. You can add any missing shortcuts yourself.

* **Add an app.** Open it from the Adamantium menu. Right-click its icon
  in the dock and choose **Pin to Task Manager**.
* **Move an app.** Drag the icon left or right and drop it where you want it.
* **Remove a shortcut.** Right-click it and choose **Unpin from Task Manager**.
  If the app is running, its icon stays visible until you close the last window.

Plasma remembers the order for your account across sign-ins and theme changes.

## Open the browser

[![Adamantium Start in Falkon with DuckDuckGo, Apps, Handbook, Bitwarden and Tor](images/falkon-start-preview.png)](images/falkon-start-preview.png)

Press **Meta + Space** and type **Falkon**. Adamantium Start defaults to
DuckDuckGo. Choose Brave Search, Google, Bing or Startpage beside the
search box. Open another tab with **Ctrl+T** to see the saved choice.

**[Apps](images/falkon-apps.png)** offers shortcuts for Workstation tools found at
setup. Choose **Open Discover** for the signed application catalog or
**Open Akita Labs** for the optional apps and manuals. **[Handbook](images/falkon-handbook.png)**
opens the local Adamantium guide. Click the logo for the Workstation website.

Click **Tor** on Adamantium Start. In the next build, local administrators
can start browsing in one click. When Tor connects, a [private Falkon
window](images/falkon-tor-preview.png) opens with DuckDuckGo ready for typing.
Standard accounts need administrator approval. Other windows keep their
usual connection.

If you see **External Protocol Request**, cancel it and open **Falkon over
Tor** from the desktop menu. On R42, confirm **Open** and authorize the
network jail. In the next build, check **Preferences → Extensions →
Adamantium Start** in Falkon if you want the button enabled on an existing profile.
Read [what the jail protects](../usr.sbin/bsdinstall/desktop/README.md#falkon-over-tor)
before browsing. For anonymity, use Tor Browser.

Falkon keeps a separate toolbar setting. On Adamantium Start, open the
search icon menu and choose **Add Brave Search** or **Add Bing** once.
Afterward, pick the engine by name above the **Add** entries. Use
**Manage Search Engines** to change the browser default.

**Bitwarden** opens the US web vault. For the EU vault, expand **Offline
help & shortcuts**. See the [browser guide](../usr.sbin/bsdinstall/desktop/README.md#web-browser)
for details on web access and extension support.

## Try a different look

Open [Appearance](images/appearance.png) to preview ten themes.
**Apply theme** changes the wallpaper, palette, icons and session splash.
Your panel layout and shortcuts stay in place. Choose **Undo** while
Settings is still open, or apply **Original** to restore the factory look.
Reapply a custom wallpaper separately. The shared sign-in screen and
the lock wallpaper have their own settings.

| [Pearl](images/pearl.png) | [Halo](images/halo.png) | [Onyx](images/onyx.png) |
| --- | --- | --- |
| [![Pearl in the light Appearance panel](images/pearl.png)](images/pearl.png) | [![Halo desktop with blue and violet arcs](images/halo.png)](images/halo.png) | [![Onyx desktop with silver lines on black](images/onyx.png)](images/onyx.png) |

Use [Icons](images/icons.png) to switch between Studio, Forma, Pulse,
Line and Alloy without applying a new desktop theme.

[Appearance → Tools](images/appearance-tools.png) opens KDE’s inspectors.
**Plasma Theme Explorer** shows the panel and widget artwork shared by
all ten themes. Green dots mark Adamantium artwork and red dots mark
elements inherited from Plasma. Select a card and open **Plasma Global
Theme Explorer** to inspect that look without applying it. [Icon
Explorer](images/icon-explorer.png) shows the available icons at
different sizes. Use **Apply theme** to switch looks.

### App icon preview

The next build adds 100 app designs to each style. These previews come
from the staged desktop after R40. Open **Appearance → Icons → Browse app
icons** to compare the five versions of a single app. Find an app by name
or filter by category. Try **AI**, **Browsers** or **Akita Labs**.

[![Falkon, Firefox, Chrome, Chromium and other browsers in the five icon styles](images/app-icons.png)](images/app-icons.png)

See all 100 icons in [Studio](images/app-icons-studio.png),
[Forma](images/app-icons-forma.png), [Pulse](images/app-icons-pulse.png),
[Line](images/app-icons-line.png) or [Alloy](images/app-icons-alloy.png).
Use **Copy icon name** to reuse the artwork on a custom launcher. Adding an
icon does not install the app or create a shortcut.

## Try the Akita Labs apps offline

[![The Akita Labs page with all five optional apps available offline](images/akita-labs.png)](images/akita-labs.png)

Leave the five installer choices unchecked for a clean desktop.
Workstation keeps a verified local copy. After ejecting the ISO,
open **Workstation Settings → Akita Labs → Licenses** to read the
[evaluation terms](../usr.sbin/bsdinstall/desktop/AKITA-EVALUATION.txt).
Choose **Install** beside an app or run `adam akita list` to check its
status. The [application guide](../usr.sbin/bsdinstall/desktop/README.md#akita-labs-applications)
covers WAIS Catalog, OspreyVR, Akita Supermodem, Akita Decepticon
and the T150 Wheel Driver. Some features need compatible hardware.

Read the [setup and user manuals for all five apps](../usr.sbin/bsdinstall/desktop/manuals/README.md).
The next build adds **Manuals** beside each app and **F1 → App manuals**
in Workstation Settings. Both guides remain available offline before
installation and after removal.

## Check the host

To change workspaces, open **Virtual Machines → Profiles**, select
**Desktop**, **Work** or **Clean**, then preview and confirm the change.
The updated manager has a **Choose profile** menu in the header. Use
**Profiles → Edit** to assign guests and service jails. **Work** quiets
noncritical notifications. **Desktop** restores normal notifications.
**Clean** ends the configured workloads and leaves files and personal
settings intact. Saving rules and applying them are separate steps.
Rules persist across restarts. The active selection lasts until reboot.
**Dev** and **Gaming** need the guests and devices named in their previews.

| Open in Workstation Settings | What to check |
| --- | --- |
| [Hardware](images/hardware.png) | Review the graphics driver, USB devices and Linux checks. Software rendering is expected in this VM. |
| [Network & Bluetooth](images/network.png) | Select an interface and refresh twice to see transfer rates. The link speed describes the connection. Measured traffic depends on the workload. |
| [Sound](images/sound.png) | Check the output and microphone. Start with the automatic PipeWire buffer and use **Audio diagnostics** during playback. |
| System → [System Monitor](images/system-monitor.png) | Compare Overview with [History](images/system-monitor-history.png). Both default memory charts count free and inactive pages as available. VM Center lists free pages separately. |
| System → [Virtual Machines or Jails](images/vm-center.png) | Inspect the inventory in VM Center. Closing a guest window leaves the guest running. Shut down from inside the guest. |
| [Adamantium Control](images/adamantium-control.png) | Preview placement before starting a guest. Check the ZFS pool and review boot environments here. |

## Check for updates

[Adamantium Updates](images/discover.png) in **System** checks the OS
release channel. A connection error leaves release availability unknown.
Reconnect and choose **Check again**. The empty application catalog on
a fresh install has a separate **Refresh catalog** action.

| Command | Purpose |
| --- | --- |
| `adam update` | Check for a newer system release for this edition, architecture and channel. |
| `adam upgrade` | Read the upgrade instructions when a release is available. |
| `sudo adam apps update` | Review updates for eligible registered applications. |
| `sudo adam apps status` | Inspect the boot environments for a staged update. |

Neither system command changes the installation. Use verified release
media for OS upgrades. See [app trials and rollback](../usr.sbin/bsdinstall/desktop/README.md#transactional-ports-updates)
before staging application changes on ZFS.

## About these screenshots

The System and About This System screenshots come from a fresh R42 installation.
The desktop, menu, Adamantium Start and private Falkon window show changes
tested on a copy of R42.
The earlier views include R38 and R40 installations and the R41 browser changes.
Apart from the app icon preview, these are unedited 1920 × 1080 captures
from December 30, 2026. The test account used Plasma LTS on X11,
QEMU/KVM, UEFI and ZFS. The VM had virtual Ethernet for the online checks.
The source guide may include more recent wording than the help on the ISO.

Earlier demonstrations show [two CachyOS guests](images/virtual-machines.png),
[Quick Launch](images/quick-launch.png), the [Linux app launcher](images/linux-launcher.png)
and [two Linux apps](images/linux-apps.png). Shaun Ollivierre built the
[tiled display test](../usr.sbin/bsdinstall/desktop/PERFORMANCE.md#two-tiled-displays)
to check that keyboard and mouse input reached the intended guest.
A key or click in Atlas changed its color while Boreal stayed the same.
The test also checked that one guest still responded after the other
window closed.

GitHub Pages publishes this directory from the main branch. The
[project README](../README.md), [website](index.html) and guides share
the files under `images/`. When refreshing a capture, inspect the entire
frame for private data, keep the existing filename and verify the caption,
alternative text and full-size link in both color modes on narrow and wide screens.
