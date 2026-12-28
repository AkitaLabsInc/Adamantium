# Distribution identity

The operator confirmed **Adamantium**, wordmark **ADAMANTIUM** and the
product prefix `adamantium`. [identity.json](identity.json) records the
product names. The earlier PDF and prototype archives used the previous
spelling. Keep the original attachments and historical test records as
source evidence.

| Surface | Treatment | Verification or migration |
| --- | --- | --- |
| Installer and Plasma | Adamantium Workstation, Adamantium Control and Adamantium Core. The profile values `desktop`, `desktop-lts` and `core` continue to work. | Existing profile installation paths and GUI tests. |
| Command line | Use `adam` in user guides. The longer `adamantium` command remains supported with the same behavior. | Keep `adamantiumctl` for administration and the earlier `adamaniumctl` alias for existing scripts. |
| Plasma launcher | `freebsd-adamantium.desktop`. | If the previous desktop file exists, update it with the new label and hide its duplicate menu entry while retaining the original pinned ID. |
| ZFS recovery | New stages write the same dataset-bound receipt to `org.adamantium:update` and `org.adamanium:update`, plus a digest in `org.adamantium:platform`. | Retain `/var/run/adamanium-update.lock` for existing tools. A legacy local receipt supports rollback. A new trial requires a matching platform digest. |
| Loader | `adamantium.lua` and the `adamantium_theme`, `adamantium_palette` and `adamantium_frame` keys. | The reader falls back to old settings if the new keys are absent. The helper migrates an exact old hook and preserves custom hooks. The native drawer remains accessible. |
| Artwork and guides | Corrected filenames, outlined wordmarks, terminal banners, archive entries, installer text and docs. The README shows the logo centered at the top. | Check the two internal manifests, top-level hashes, rendered previews and the 80×25 cell layout. |
| Public name | Boot menu, login banner, MOTD, `os-release` `NAME` and `PRETTY_NAME`, installer dialogs and the EFI boot label say Adamantium. | The base loader installs `adamantium.lua`. Set `adamantium_theme=NO` for the native menu, which still captions itself Adamantium. |
| FreeBSD identity | Existing upstream names, `uname`, `kern.ostype`, `__FreeBSD_version`, `os-release` `ID`, compiler targets, package ABI, package origins, repository trust and upstream licence notices. | Keep these compatibility interfaces and legal references. See the [release map](RELEASING.md) for product versions and matching upstream builds. |
| VM and host state | Keep vm-bhyve guest names, existing ZFS datasets, configuration paths, Polkit IDs, certificates, MAC addresses, UEFI state and stored keys. | A product rename must not require recreating guest state. Qualify upgrades against existing installations. |
| Historical evidence | Earlier revision names, logs, archive digests and links to original sources. | Preserve the original evidence hash and describe the new qualification separately. |

The logo sources retain the predecessor's hook and setting names. The
host regression uses the prior CLI and update property to exercise
compatibility. Keep these spellings where existing installations rely on
them.

## Installed identity and update commands

On Workstation, open **Workstation Settings → System** for the edition,
version, channel and build. Choose **Adamantium Updates** for release
notices or **Discover** for applications. Workstation and Core share
the `adam` commands below. Older images can lack `adam` or an edition
marker. Check the installed build before following the
[release workflow](RELEASING.md).

Both `/usr/local/bin/adam` and `/usr/local/bin/adamantium` point to
`adamantium.py`. The installer stops if another command or link occupies
either path, preserving the existing file for review.

The installer writes `workstation` or `core` to
`/usr/local/etc/adamantium/edition`. The `desktop` and `desktop-lts` profiles
both select Workstation. The startup script uses this marker for
`VARIANT_ID` and the release stamp for the product version, channel and
build. Keep `VERSION_ID` available for FreeBSD compatibility. Workstation
Settings shows the edition and reports unavailable release information
if the stamp fails validation.

| Command | Purpose |
| --- | --- |
| `adam version` | Show the edition, version, channel and build. |
| `adamantiumctl version` | Inspect the upstream userland, running kernel, Ports branch and ABI. |
| `adam update`, `adam upgrade` | Check the official system channel or show manual upgrade instructions. Both leave the installation unchanged. |
| `adam apps list` | List the explicitly registered app names and Ports origins. |
| `sudo adam apps update`, `sudo adam apps upgrade` | Preview eligible app updates or stage them on ZFS. |
| `sudo adamantiumctl update status` | Inspect boot environments. Keep `adamantiumctl update` with the `stage`, `trial`, `confirm` and `rollback` operations for [boot environment management](../../usr.sbin/bsdinstall/desktop/README.md#transactional-ports-updates). |

## Public name after an upstream merge

[public_name.py](public_name.py) reads [public_name.json](public_name.json).
After reviewing [protected upstream changes](RELEASING.md#bring-in-upstream-changes),
run it from the source root in the integration worktree.

```sh
python3 -B tools/adamantium/public_name.py check
python3 -B tools/adamantium/public_name.py apply
git diff
python3 -B tools/adamantium/public_name.py check
```

`apply` rewrites only listed boot, login, MOTD, os-release, desktop and installer
phrases back to Adamantium. It refuses paths under `sys/`, `contrib/`,
`crypto/` and `cddl/`. `check` fails when one of those phrases returns,
when a required public string is gone, or when a protected compatibility
string changes. Protected strings include `TYPE="FreeBSD"` in
`newvers.sh`, `ID=freebsd`, the package `uname` check, and the
`EFI/freebsd` firmware directory. The boot2 banner is not allowed to
grow, because that loader is capped at 7680 bytes. An older FreeBSD
`boot1` image is still recognized by `tools/boot/install-boot.sh`.

To reverse the source change, restore the earlier product commit and its
matching host tools or use the previous boot environment. Stage a fresh
app update if a previous receipt lacks the current digest. To reverse theme staging, use
the packaged removal command or restore the saved hook and matching
module. The installed machine identity and storage references retain
their upstream compatibility contracts.
