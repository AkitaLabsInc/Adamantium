# Adamantium boot menu

A Lua theme for the FreeBSD loader. The runtime consists of the two files
under `boot/lua`, plus optional PNGs under `boot/images`. It uses the existing `local.lua` extension point and
native loader actions. The welcome and boot-options images in the ZIP
are generated previews of the 80×25 terminal using the test harness.

## Prepare an image

Verify the archive's `SHA256SUMS` after extraction. Keep the source package
outside the target root. The target already needs the FreeBSD Lua tree.
Use the absolute path to an isolated, mounted image root.

```sh
sh manage.sh check /mnt/adamantium
sh manage.sh install /mnt/adamantium
```

The helper checks the required native Lua interfaces and publishes fully
written files using hard links. It installs the theme before its hook.
Run one helper operation at a time on the staging root. Linux-side
fixture checks exercise these file operations on disposable directories.

## Upgrade and existing hooks

The script can replace the exact predecessor's packaged hook while
leaving its old module available for recovery. It preserves existing
loader settings. The new setting takes precedence if both spellings are
present.

For a custom `local.lua`, save a copy outside the boot Lua directory.
Install `boot/lua/adamantium.lua` with root ownership and mode 0644. Merge
the supplied hook once before any top-level return. If the custom hook
already loads `adamanium.lua`, replace just that include and the associated
error message. Review other wrappers of the loader drawing and countdown
functions. The helper refuses to replace a custom hook or modified theme.
The previous module can be removed after confirming it has no remaining
callers.

Include the new files in the image's signed manifest where applicable.
Retain the original boot environment or loader files and independent
console access. The helper does not rewrite the ESP.

## Settings

The base system installs both PNG sizes. The standalone staging helper only
manages Lua files. For a graphical countdown on a staged system, also
install the two bundled PNGs in its `/boot/images`. Missing graphics fall
back to the full text menu. A serial console, verbose boot, single-user
boot and custom timeout commands keep the text interface.

Press **Space** during graphical startup to pause at the full menu and
boot with diagnostics. Press **Enter** to continue normally. The installer
and Core leave kernel messages enabled. Workstation installs can use the
same artwork for the kernel and shutdown via `desktop-appearance.conf`.
The graphical boot flag applies only to the automatic menu path.

| Setting | Effect |
| --- | --- |
| `adamantium_intro="NO"` | Keep the full console menu during the countdown. |
| `adamantium_quiet="YES"` | Request a kernel splash after the graphical countdown. |
| `adamantium_theme="NO"` | Use the original loader display. |
| `adamantium_palette="auto"` | Indexed colour on supported framebuffer consoles, basic ANSI elsewhere. |
| `adamantium_palette="256"` | Indexed colour, including orange at index 202. |
| `adamantium_palette="16"` | Use the terminal's basic colours. |
| `adamantium_frame="ascii"` | Simple ASCII borders. |
| `loader_color="NO"` | Disable native loader colours. |
| `autoboot_delay="10"` | Native ten-second countdown. |

The former `adamanium_theme`, `adamanium_palette` and
`adamanium_frame` settings are read if their corresponding new keys
are absent. The optional RGB palette is for external terminals.
The layout centres the 74-column wordmark within an 80×25 character
area. Keep serial terminals at least that size.

FreeBSD owns kernel choice, menu aliases, console, passwords, boot
environments and boot actions. Space pauses the countdown. Enter uses
the configured timeout command, and Escape leaves for the loader
prompt. Complex, unsupported or undersized menus use the native drawer.

## Remove or revert

At a loader prompt, use `set adamantium_theme=NO` followed by `menu`
to use the original display. From the previous boot environment or a
recovery image, restore any saved hook and its matching module. Remove
the packaged theme from a staging root with the command below.

```sh
sh manage.sh remove /mnt/adamantium
```

The helper removes only matching packaged files. For a merged hook,
remove its theme include manually and keep the surrounding code.

## Verification

```sh
lua tests/check.lua /usr/src/stand/lua
```

The harness uses the real Lua modules with simulated firmware bindings.
It checks the aliases, timer, boot environment menu, kernel selection,
native fallback, ASCII borders, repeated loading and compatibility with
the previous setting names. Optional second and third arguments save
simulated welcome and options frames using the RGB palette.

The predecessor ZIP's documentation recorded tests on FreeBSD 14.4
and 15.0 QEMU loader volumes that reached mountroot. Refer to the
current repository's validation record for the corrected theme and
full installation evidence. P1.02 still requires video and serial
testing of the exact release image through login and recovery.

## Upstream interfaces

- [FreeBSD 15.2 loader source](https://github.com/freebsd/freebsd-src/tree/releng/15.2/stand/lua)
- [FreeBSD Handbook installation and boot menu](https://docs.freebsd.org/en/books/handbook/bsdinstall/)
