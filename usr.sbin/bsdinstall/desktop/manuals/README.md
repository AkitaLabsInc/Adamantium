# Akita Labs manuals for Adamantium

Start with **Setup** to install an optional app and check that it works.
Use the **User manual** for everyday tasks and troubleshooting. All ten
guides are available offline, even if you install none of the apps.

| Application | Setup | User manual | Command ID |
| --- | --- | --- | --- |
| WAIS Catalog | [Connect to a catalog](wais-setup.md) | [Find, save and share files](wais-user.md) | `wais` |
| OspreyVR | [Pair a headset](ospreyvr-setup.md) | [Use a desktop in VR](ospreyvr-user.md) | `ospreyvr` |
| Akita Supermodem | [Connect two endpoints](supermodem-setup.md) | [Send and receive a file](supermodem-user.md) | `supermodem` |
| Akita Decepticon | [Prepare the reader](decepticon-setup.md) | [Open a file you received](decepticon-user.md) | `decepticon` |
| T150 Wheel Driver | [Connect a T150 or TMX](t150-setup.md) | [Tune and test a wheel](t150-user.md) | `t150` |

## Where to start

In the Workstation installer, press **Space** to select each app you
want. You can also leave all five unchecked and install them later from
**Workstation Settings → Akita Labs**. Workstation keeps the packages
locally. Core and Base omit the app cache. Some features need a second
device, a network or compatible hardware.

On the R40 preview, use the links above. On builds with the offline
reader, choose **Manuals** beside an app or press **F1** in Workstation
Settings and choose **App manuals**. In Konsole, substitute a command ID
from the table in these examples.

```sh
adam akita list
adam akita manual wais setup
adam akita manual wais user
```

Omit the last word to read both guides. The files are also available in
`/usr/share/bsdinstall/desktop/manuals`. To check terms and notices before
installing, choose **Licenses** on the Akita Labs page.

For help, contact **Akita Labs Inc.** at **info@akitalabs.ca**. Include
the Adamantium build, app name and the step where you got stuck.
Leave out private files, pairing links, keys and passphrases.
