# Adamantium artwork

![Adamantium symbol and wordmark](Adamantium-Architectural-A-Hypervisor-Logo.png)

The logo kit has transparent SVG and PNG lockups, application icons and
ASCII/ANSI versions. The loader kit contains the matching 74-column
banner, Lua theme, staging helper and checks. The welcome and options
screens are generated from the Lua harness.

| Asset | Use |
| --- | --- |
| [Akita Labs logo](Akita-Logo.png) | Publisher mark in Workstation Settings, the applications menu and the website. |
| [Logo kit](Adamantium-Logo-Kit.zip) | Dark, light and single-colour variants, icons and console artwork. |
| [Outlined SVG](Adamantium-Logo.svg) | Print and scalable display artwork. |
| [Boot art](Adamantium-Boot.txt) | Colour-independent console banner. |
| [Boot menu preview](Adamantium-Boot-Screen.png) | Simulated 80×25 menu. |
| [Lua loader kit](Adamantium-Loader.zip) | Source and helper for a disposable staging root. |

The [original Akita Labs PNG](https://akitaengineering.com/Akita-Logo.png)
is a separate 1500 × 1500 asset. The website and offline installer each
carry a byte-identical copy. Keep the publisher logo in color across
icon styles. The Adamantium symbol identifies the operating system.

The Adamantium source files are in `build.py` and `loader/`. The original geometric
symbol and palette are retained. The vector alphabet includes the
additional T required for the ten-letter name. Rebuild the PNG and ZIP
exports with Python 3, librsvg's `rsvg-convert`, DejaVu Sans Mono and a
host Lua interpreter.

```sh
python3 -B logos/build.py --lua-source stand/lua
(cd logos && sha256sum -c SHA256SUMS)
```

For reproducibility when comparing builds, record the Lua source
revision, interpreter, librsvg and font versions. The two archives
include their own SHA-256 manifests. The checked-in version uses the
local 15.2 candidate's Lua source for the terminal captures.

The base loader installs this theme. Set `adamantium_theme=NO` in
`loader.conf` to keep the files and draw the native menu. See the
[loader guide](loader/README.md) for compatibility, staging and
removal and the [EFI theme regression](../tools/regression/bsdinstall/README.md#adamantium-efi-theme)
for a disposable Core image. Use the [inventory and naming record](../tools/adamantium/ROADMAP.md)
to track qualification against actual release media.
