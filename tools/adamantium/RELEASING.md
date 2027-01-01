# Adamantium upstream and release workflow

Use [releases.json](releases.json) to translate a public build into its source,
Ports and package inputs. Keep the product release independent of FreeBSD's
kernel and package versions. A single upstream version can map to several
Adamantium builds. A new upstream patch never silently changes an existing row.

## Version decisions

| Adamantium | FreeBSD base | Ports and packages | Status |
| --- | --- | --- | --- |
| R12, R13 | 16.0-CURRENT | Historical media | Preserve original filenames and checksums |
| 0.1.0-dev.42 (R42) | 16.0-CURRENT, 1600033 | main, latest, FreeBSD:16:amd64 | Private preview with Intel Bluetooth, bhyve serial, IPFW table and ZFS image fixes on the R41 package catalog, which now includes Python 3.14, py314-sqlite3 and uv for Akita Labs Eva |
| 0.1.0-dev.41 (R41) | 16.0-CURRENT, 1600033 | main, latest, FreeBSD:16:amd64 | Private preview with local Workstation apps and Handbook, a dedicated Falkon network jail and Tor 0.4.9.18 from the R40 catalog |
| 0.1.0-dev.40 (R40) | 16.0-CURRENT, 1600033 | main, latest, FreeBSD:16:amd64 | Private preview with DuckDuckGo, a search picker, Bitwarden web vault links, Plasma theme tools and the Akita Labs logo |
| 0.1.0-dev.39 (R39) | 16.0-CURRENT, 1600033 | main, latest, FreeBSD:16:amd64 | Private preview with KDE Falkon and an offline start page on both Workstation profiles |
| 0.1.0-dev.38 (R38) | 16.0-CURRENT, 1600033 | main, latest, FreeBSD:16:amd64 | Private Workstation and Core preview with offline help, network and audio status, jail controls and app trial commands |
| 0.1.0-dev.37 (R37) | 16.0-CURRENT, 1600033 | main, latest, FreeBSD:16:amd64 | Private Workstation preview with the original Veil desktop and Eclipse startup sequence restored for new accounts |
| 0.1.0-dev.36 (R36) | 16.0-CURRENT, 1600033 | main, latest, FreeBSD:16:amd64 | Workstation preview with Onyx, icon families, inset keys and the Akita Labs Inc. evaluation license |
| 0.1.0-dev.35 (R35) | 16.0-CURRENT, 1600033 | main, latest, FreeBSD:16:amd64 | Private Workstation preview with palette-aware Control Center symbols |
| 0.1.0-dev.34 (R34) | 16.0-CURRENT, 1600033 | main, latest, FreeBSD:16:amd64 | Private Workstation preview with corrected Control Center and Settings icons |
| 0.1.0-dev.33 (R33) | 16.0-CURRENT, 1600033 | main, latest, FreeBSD:16:amd64 | Private Workstation preview with eight Adamantium themes and the Appearance gallery |
| 0.1.0-dev.32 (R32) | 16.0-CURRENT, 1600033 | main, latest, FreeBSD:16:amd64 | Private preview with T150 removal available without a connected wheel |
| 0.1.0-dev.31 (R31) | 16.0-CURRENT, 1600033 | main, latest, FreeBSD:16:amd64 | Private Workstation preview with five optional offline Akita Labs applications |
| 0.1.0-dev.30 (R30) | 16.0-CURRENT, 1600033 | main, latest, FreeBSD:16:amd64 | Private preview with clean shutdown after X11 panel recovery |
| 0.1.0-dev.29 (R29) | 16.0-CURRENT, 1600033 | main, latest, FreeBSD:16:amd64 | Private preview with revised window controls, Workstation navigation and installed launcher checks |
| 0.1.0-dev.28 (R28) | 16.0-CURRENT, 1600033 | main, latest, FreeBSD:16:amd64 | Private preview with offline installer guidance, Quick Launch, X11 panel recovery and a VirtIO SCSI UEFI test path |
| 0.1.0-dev.27 (R27) | 16.0-CURRENT, 1600033 | main, latest, FreeBSD:16:amd64 | Private preview with the offline Workstation and Core profiles. See the [repeat login findings](../regression/bsdinstall/VALIDATION.md#r27-repeat-logins). |
| 0.1.0-dev.20 (R20) | 16.0-CURRENT, 1600033 | main, latest, FreeBSD:16:amd64 | Linux launchers with Flatpak and AppImage, Quick Launch, Bluetooth, virtio/bhyve and ZFS management |
| 0.1.0-dev.19 (R19) | 16.0-CURRENT, 1600033 | main, latest, FreeBSD:16:amd64 | Private workspace preview with guest layouts, Linux launchers and experimental 2D damage tracking |
| 0.1.0-dev.18 (R18) | 16.0-CURRENT, 1600033 | main, latest, FreeBSD:16:amd64 | Quick Launch, event-driven guest displays and selective upstream fixes |
| 0.1.0-dev.17 (R17) | 16.0-CURRENT, 1600033 | main, latest, FreeBSD:16:amd64 | Tiled bhyve displays and PCI recovery checks |
| 0.1.0-dev.16 (R16) | 16.0-CURRENT, 1600033 | main, latest, FreeBSD:16:amd64 | Workstation navigation and window management preview |
| 0.1.0-dev.15 (R15) | 16.0-CURRENT, 1600033 | main, latest, FreeBSD:16:amd64 | Workstation appearance preview |
| 0.1.0-dev.14 (R14) | 16.0-CURRENT, 1600033 | main, latest, FreeBSD:16:amd64 | Workstation preview |
| 0.1.0-rc.1 | 15.2-RELEASE, 1502000 | 2026Q4, quarterly, FreeBSD:15:amd64 | Proposed Core validation target, blocked by integration work |

Use `MAJOR.MINOR.PATCH` for public releases. Increment MAJOR for incompatible
management or storage contracts, MINOR for compatible features and PATCH for
fixes, including upstream security rebuilds. Use `-dev.N` for previews and
`-rc.N` for frozen candidates. Assign each built image a unique increasing
`RN` and never replace published bytes. Reserve `adamantium/vVERSION` for
reviewed product tags. The current mapping is a proposal, with no promised
stable release date. The 16.x preview to 15.x candidate transition needs a
fresh installation. Never downgrade a running system across these ABIs.

From the source root, each query returns JSON. Reverse lookups return all
matches, so callers must select the exact build before choosing a repository.

```sh
python3 -B tools/adamantium/product_release.py lookup
python3 -B tools/adamantium/product_release.py lookup R19
python3 -B tools/adamantium/product_release.py lookup 16.0-CURRENT
python3 -B tools/adamantium/product_release.py lookup FreeBSD:15:amd64
python3 -B tools/adamantium/product_release.py lookup 1600033
```

On Workstation, open **Workstation Settings → System** to see the edition,
version, channel and build. On Workstation and Core, `adam version` shows
the same information. The longer `adamantium` command remains supported
with the same behavior. Use `adamantiumctl version` or `adam --json version`
for upstream, kernel, Ports and ABI details. Compare `freebsd-version -kru`,
`uname -KU` and `pkg -vv` before choosing a package set. The release stamp
records the intended branch. Local overrides can change what pkg uses.

The [generated stamp](../../share/misc/adamantium-release) supplies the product
version, channel, build, upstream release, OSVERSION, architecture, Ports
branch, package branch and integrated upstream commit, in that order.
The installer records `workstation` or `core` in
`/usr/local/etc/adamantium/edition`. At boot, `os-release` checks the userland,
OSVERSION, architecture and channel against the stamp before advertising
the product version. It keeps `ID=freebsd`, upstream `VERSION_ID`, CPE and
`FREEBSD_VERSION` for compatibility. Investigate a missing or inconsistent
stamp or edition before proceeding.

## System release notices

On Workstation, open **Discover** or choose **Adamantium Updates** in
Workstation Settings to check the installed release channel. On either
edition, `adam update` checks for a release and `adam upgrade` shows the
manual upgrade instructions. The explicit forms are `adam system update`
and `adam system upgrade`. All four commands are read-only. These examples
describe the current source. Earlier ISOs retain their original tools
and policies.

| System channel | Version suffix | Base | App catalog |
| --- | --- | --- | --- |
| Preview | `-dev.N` | CURRENT | `latest` |
| Candidate | `-rc.N` | RELEASE | `quarterly` |
| Stable | None | RELEASE | `quarterly` |

The [checker](../../usr.sbin/bsdinstall/desktop/releasecheck.py) requests
up to 100 public GitHub releases from `AkitaLabsInc/Adamantium` over HTTPS.
It selects the highest newer numeric version on the installed channel for
the same edition and architecture. It skips drafts, and Stable also skips
prereleases. A successful `adam --json update` reports the matching
version and project URL in `update`, or `null` if none qualified. Treat a
failed check as an unknown result.

After qualification, use the tag `adamantium/vVERSION`. Upload
`Adamantium-VERSION-ARCH-EDITION.iso` or its `.sha256` or `.sha512` file
before publishing the draft. Use lowercase `workstation` or `core` for
`EDITION`. A shared Workstation ISO alone cannot announce a Core release.
Private builds, bare tags and edits to `releases.json` do not publish a
notice. The checker only links to the project release page. Include media
verification, installation and recovery instructions in the release notes.
System upgrades require verified media and follow the release instructions.

## Proposed cadence

| Window | Owner and decision |
| --- | --- |
| Every working day and on advisories | Security maintainer checks upstream notices and package vulnerabilities. Triage urgent changes immediately and run an out-of-cycle patch through the same gates. |
| Monday | Integration maintainer reviews upstream commits, overlaps and branding. Update the downstream branch in a separate worktree. |
| Wednesday | Build maintainer produces a preview if the source and package checks pass. Skip a broken build. |
| Second Tuesday of each month | Release maintainer decides whether to ship a tested patch for each supported line. |
| First Monday in January, April, July and October | Review the new quarterly Ports branch, KMOD availability and base support horizon. Freeze candidate inputs, then allow at least two weeks for testing and rollback drills. |

Generate a calendar with `python3 -B tools/adamantium/product_release.py calendar --days 90`.
Use `--start YYYY-MM-DD` for a reproducible planning window. Only the Monday
review and pull request checks are defined in [CI](../../.github/workflows/adamantium-release.yml).
No job merges upstream code, signs packages, publishes an image or changes
installed hosts. Recheck [upstream schedules](https://www.freebsd.org/releng/),
[support](https://www.freebsd.org/security/),
[advisories](https://www.freebsd.org/security/advisories/) and
[errata](https://www.freebsd.org/security/notices/) before every freeze.
Plan a replacement base at least 90 days before upstream support ends.

## Bring in upstream changes

1. Fetch the chosen upstream branch. Pin the fetched commit for the
   comparison and any subsequent integration. Keep the JSON report outside
   the checkout and run this read-only check before merging.

   ```sh
   git fetch --no-tags upstream main
   target=$(git rev-parse --verify 'FETCH_HEAD^{commit}')
   python3 -B tools/adamantium/product_release.py check --upstream "$target"
   python3 -B tools/adamantium/product_release.py review --to "$target" \
       --fail-on-protected > ../upstream-review.json
   ```

   Stop on any error. `check --upstream` verifies the integrated baseline.
   The guarded `review` exits 1 after writing JSON if `requires_review` is
   true. Exit 2 means the comparison failed. Exit 0 means no protected path
   or version change was detected. The scheduled CI inventory omits
   `--fail-on-protected` so it can collect reports and posts a warning
   when review is required. Neither command applies changes or intercepts direct Git merges.

   Read `review` in the report. `protected_paths` counts each incoming path
   once across all groups except `other`. Groups cover the KDE and Plasma
   desktop defaults, Wi-Fi, bhyve, ZFS, kernel, base system, boot, installer,
   packaging and product identity. The check includes new files and
   deletions, treating a rename as two paths. `local_changes` flags overlaps
   with committed downstream edits. `working_changes` flags overlaps with
   staged, unstaged, untracked or ignored paths, including file and directory
   replacements. Save local work separately before integration. An ignored
   directory can flag any incoming file beneath it.

2. Review each flagged path and assign a disposition in the integration PR.
   Record the upstream commit, affected path, action, rationale and test.
   Inspect `other` for indirect effects and review any `remap_required`
   change before updating the release map. Repeat the comparison if the
   target or downstream checkout changes.
   Accept upstream behaviour where possible. Reapply product labels only
   to visible text. Rework adapters when APIs or behaviour change. Preserve
   licence notices, credits, firmware paths, Polkit IDs, package origins,
   repository trust, compiler targets, kernel identifiers and stored state.
   Use a development worktree for main. For releng, use the [backport
   ledger](RELEASE_BASE.md) and cherry-pick reviewed changes onto the target.

3. In the integration worktree, run the following after resolving the merge.

   ```sh
   python3 -B tools/adamantium/public_name.py check
   python3 -B tools/adamantium/public_name.py apply
   git diff
   python3 -B tools/adamantium/public_name.py check
   ```

   The repair command applies exact listed replacements. Investigate unknown
   strings and removed hooks manually. Add a narrow rule and a regression for
   new user-facing surfaces. For applications supplied by Ports, install
   distribution defaults or a maintained port overlay. Keep vendor package
   files intact. See [identity boundaries](NAMING.md).

4. Add a release row with the reviewed merge base, exact OSVERSION and
   package pins. Change `current` and run `python3 -B tools/adamantium/product_release.py sync`.
   Commit the map and generated stamp together. Once the integration commit
   exists, rerun `check --upstream upstream/main`. Use the appropriate releng
   ref on a release branch. The input lock supplies the candidate mapping.
   Never promote a planned row merely by removing its status. Resolve the
   outstanding backports, verify its inputs and provide the actual bundles.

## Ports, packages and installations

Review FreeBSD package advisories for both `www/falkon` and the Chromium
engine in `www/qt6-webengine`. Refresh the signed snapshot and qualify a
new system build promptly for browser fixes. Recheck the [browser tests](../regression/bsdinstall/README.md#full-offline-desktop-installation)
on the installed image. The app updater excludes both platform packages.

Pass `--archive-cache /path/to/archives` to
`release/tools/fetch-desktop-firmware.py` for successive builds. Keep the
cache outside the bundle and give each build its own output directory.
Concurrent fetches lock only the requested digest. Each hit is checked
against the selected catalog while copying into an independent temporary
file. The same read produces the manifest SHA-256. Signed metadata,
dependency checks and final ISO verification remain separate. Remove
unused archives between builds when space is needed.

The [FreeBSD Handbook](https://docs.freebsd.org/en/books/handbook/ports/)
describes quarterly, latest and matching kernel-module repositories. Keep a
single ABI and branch per image. Preserve PORTVERSION, PORTREVISION,
PORTEPOCH, origins, flavors and dependency versions. Independently version
Adamantium-owned ports. Use a clean poudriere jail built for the selected
base, pin the Ports tree and overlay commits, record options, build the
entire dependency closure and sign the catalogues before distribution.
A local catalogue hash records provenance. pkg signature checks still apply.

For this preview the bundle pin covers the manifest including package and
catalogue hashes. Record all Ports commits actually reported by the binary
catalogue. The separately pinned portal supplement replaces only the
frontend after dependency checks. The Core, Desktop and Desktop LTS sets
come from [the installer manifest](../../usr.sbin/bsdinstall/desktop/desktop-packages).
Their counts include dependencies and optional driver choices. The two
Plasma sets are alternatives. Never install their union.

```sh
python3 -B tools/adamantium/product_release.py packages "$BUNDLE/desktop-ports" > ../install-plan.json
python3 -B tools/adamantium/product_release.py check
```

Set `BUNDLE` to the prepared firmware directory, or pass an extracted
`usr/freebsd-desktop` directly to the planner. It checks the manifest,
catalogue, selected package identities, ABI, OSVERSION, build commits and
dependency closures. Staging and ISO verification check the archives.
To refresh a catalogue, prepare a new directory using
[fetch-desktop-firmware.py](../../release/tools/fetch-desktop-firmware.py)
with explicit `--abi`, `--branch` and `--desktop`. Review and record
new manifest hashes and build commits before rebuilding. Never repoint
an old release to a moving catalogue. Use the [input verifier](RELEASE_BASE.md)
for the authenticated Core lock. Keep base and KMOD builds tied to the
selected kernel and retest load, unload and graphics recovery.

### Installed application policy

New base builds omit `freebsd-update` and disable the upstream base repository.
The installer can still use dedicated installation repositories. After
provisioning a stamped Workstation or Core profile, it disables the general
`FreeBSD-ports`, `FreeBSD-base` and `FreeBSD-ports-kmods` repositories through
`/usr/local/etc/pkg/repos/zz-Adamantium.conf`. See [UPDATING](../../UPDATING)
for older installations. Review local changes before migrating a profile.

[Discover](../../usr.sbin/bsdinstall/desktop/README.md#discover-and-adamantium-updates)
and `sudo adam apps install APP` use an isolated signed catalog. Only
the requested package and its origin enter the registry after a successful
install. Dependencies, bundled software and older unregistered packages
stay outside the managed update set. A registered app must be manually
installed, unlocked, unused by other packages and still eligible at the
same origin. Reject any plan that also needs a dependency change.

In Workstation Settings, choose **Review app updates** to preview eligible
changes and **Update apps…** to stage them. On either edition,
`sudo adam apps update` previews the changes and
`sudo adam apps upgrade` stages them in an
[inactive ZFS boot environment](../../usr.sbin/bsdinstall/desktop/README.md#transactional-ports-updates).
Keep the previous environment until a one-boot trial passes. An empty
preview says nothing about outstanding platform fixes. Check advisories
and audit the entire pinned bundle separately.

For platform fixes, rebuild a candidate with the matching package versions
and reapply the Adamantium overlays. Compare login, Plasma panels and
shortcuts, Discover, Wi-Fi association, graphics, VM start and stop, and
storage access with the previous image. Record the checks and refresh
screenshots for changed screens. Qualify base, kernel, KMOD and ABI changes
with matching media and tested recovery. Direct administrator commands can
bypass the managed checks.

## Build and qualify

For the existing amd64 release build with its prepared world and kernel,
pass `ADAMANTIUM_RELEASE=yes`, `DESKTOP_FIRMWARE_DIR=$BUNDLE` and distsets
to the release Makefile. The opt-in path checks the map and package plan,
sets image names and labels, and writes `adamantium-packages.json` to the
object directory. Use a clean build directory for every new release.
Archive the exact source, companion manager revision and any downstream
diff, build options, input lock, package plan, test reports and digests.

```sh
python3 -B -m unittest discover -s tools/adamantium
python3 -B -m unittest discover -s tools/regression/bsdinstall
python3 -B -m unittest discover -s usr.sbin/bsdinstall/desktop
python3 -B release/tools/verify-desktop-iso.py "$ISO" --source . --manager ../vm-bhyve
python3 -B tools/regression/bsdinstall/desktop_profile.py "$ISO" "$RUN" --resolution 1920x1080 --login-cycles 2
python3 -B release/tools/verify-desktop-iso.py "$ISO" --source . --manager ../vm-bhyve --qualification
```

Use fresh output directories for 1440p and 4K sessions. Check the 8K theme
layout separately. Include BIOS, UEFI, virtual USB, offline installation,
Core recovery, physical graphics and guest tests from the [validation
record](../regression/bsdinstall/VALIDATION.md). A preview can document
known blockers. An unresolved driver, boot, identity, package, licensing
or recovery regression blocks promotion. After independent approval,
publish the tested bits with signed checksums and a rollback procedure.
Keep retired artifacts and signed repository snapshots available for recovery.

## R18 upstream review

On 2026-12-26 the [FreeBSD main comparison](https://github.com/freebsd/freebsd-src/compare/271753df62c4632caf96a7ab4dcf9467abb151ac...a7777f04b79ca27e08180bb89775c0d8e484cfa1)
covered 157 commits and 188 paths. R18 keeps the R17 merge base and ABI.
Seven changes are included individually.

| Area | Changes | Upstream |
| --- | --- | --- |
| Wi-Fi | Stop scan aging before teardown and notify interrupted foreground scans | [20f5f1da33fe](https://github.com/freebsd/freebsd-src/commit/20f5f1da33fea1e321fe85dc1d7014d88414096c), [26f95c070702](https://github.com/freebsd/freebsd-src/commit/26f95c0707022fc6e7285a050057657f647eeb9c) |
| USB | Correct the xHCI link TRB completion flag | [dd14a0ac1a34](https://github.com/freebsd/freebsd-src/commit/dd14a0ac1a344001129906b6666557488588de2d) |
| Linux applications | Handle a missing device during ntsync teardown and translate unsupported ioctl errors | [e300e2972b6c](https://github.com/freebsd/freebsd-src/commit/e300e2972b6c0464f2336665102947cc0fbe7683), [7e06b4423655](https://github.com/freebsd/freebsd-src/commit/7e06b4423655e472ecd0532e9ad8cc017f1d0c73), [9c70500dc04c](https://github.com/freebsd/freebsd-src/commit/9c70500dc04c692ca17d67935fcce08d288676d7) |
| Boot display | Skip CPU logos without a pixel callback | [0878c90ddbf8](https://github.com/freebsd/freebsd-src/commit/0878c90ddbf8687d964522ae79f120c4a16ff08a) |

A full merge conflicts in `ObsoleteFiles.inc`, `contrib/wpa/src/drivers/driver_bsd.c`,
`sbin/ifconfig/ifieee80211.c`, the net80211 CCMP, ioctl and node header files,
and `usr.bin/localedef/messages.c`. Resolve the wireless changes together and
retest association, authentication, interrupted scans and resume on hardware
before advancing the base. The reviewed stable/15 and releng/15.2 tips were
`3ccd6779610b` and `188a89823921`. Neither changes the CURRENT release map.

The optional [private driver](../tools/nvidia-witness/README.md) is a
separate local package. Omit `DESKTOP_PRIVATE_NVIDIA` from distribution
builds. The original R17 NVIDIA package still fails driver qualification.

## 2026-12-27 upstream review

FreeBSD main advanced 198 commits across 246 paths from the pinned base.
The reviewed `stable/15` tip was `7084d8fba345`. Carry the focused fixes
below on the current base and package ABI. [FreeBSD main comparison](https://github.com/freebsd/freebsd-src/compare/271753df62c4632caf96a7ab4dcf9467abb151ac...eb60fc95d20f80bf3c764c55a54be985f3e2d551)

| Area | Change | FreeBSD commits |
| --- | --- | --- |
| Linux applications | NTSync wait completion, timeout and ABI fixes | [de08be7a5236](https://github.com/freebsd/freebsd-src/commit/de08be7a5236), [883cc6b72461](https://github.com/freebsd/freebsd-src/commit/883cc6b72461), [ad59cbf4779e](https://github.com/freebsd/freebsd-src/commit/ad59cbf4779e), [a15ad78c1513](https://github.com/freebsd/freebsd-src/commit/a15ad78c1513), [e60ff86f365e](https://github.com/freebsd/freebsd-src/commit/e60ff86f365e), [cb245bbdd613](https://github.com/freebsd/freebsd-src/commit/cb245bbdd613) |
| Bhyve shares | FIFO and Unix socket creation and the minor device number in 9P | [8851fab72c2f](https://github.com/freebsd/freebsd-src/commit/8851fab72c2f), [625e9a9994e7](https://github.com/freebsd/freebsd-src/commit/625e9a9994e7) |

On disposable R20 overlays, the startup service loaded the rebuilt NTSync
module and both Linux ABIs passed unprivileged wait tests. The rebuilt
lib9p passed FIFO and Unix socket creation under Capsicum. Debian repeated
both operations and exchanged a regular file over VirtIO 9P after applying
the [nested KVM compatibility settings](../regression/bsdinstall/VALIDATION.md#repeating-the-debian-13-startup-test).

The narrow-terminal snapshot guard was already present. Review the wider
Linux `munmap` changes with the generated per-architecture syscall tables
in a base update. [Snapshot guard](https://github.com/freebsd/freebsd-src/commit/9544e737e487)
[Linux `munmap` change](https://github.com/freebsd/freebsd-src/commit/8c41e8a5e280)
