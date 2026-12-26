# Distribution identity

The operator confirmed **Adamantium**, wordmark **ADAMANTIUM** and the
product prefix `adamantium`. [identity.json](identity.json) records the
product names. The earlier PDF and prototype archives used the previous
spelling. Keep the original attachments and historical test records as
source evidence.

| Surface | Treatment | Verification or migration |
| --- | --- | --- |
| Installer and Plasma | Adamantium Core, Adamantium Workstation and Adamantium Control. The profile values `core`, `desktop` and `desktop-lts` continue to work. | Existing profile installation paths and GUI tests. |
| Control CLI | `adamantiumctl` and `adamantium.py`. | The installer points `adamaniumctl` at the canonical executable. The Core regression calls both and checks that they address one file. |
| Plasma launcher | `freebsd-adamantium.desktop`. | If the previous desktop file exists, update it with the new label and hide its duplicate menu entry while retaining the original pinned ID. |
| ZFS recovery | New stages publish `org.adamantium:update` and the previous property with the same dataset-bound receipt. | The reader accepts a local legacy record and rejects conflicts or inherited receipts. Retain `/var/run/adamanium-update.lock` to serialize both CLI versions. Existing BE names, datasets and GUIDs stay valid. |
| Loader | `adamantium.lua` and the `adamantium_theme`, `adamantium_palette` and `adamantium_frame` keys. | The reader falls back to old settings if the new keys are absent. The helper migrates an exact old hook and preserves custom hooks. The native drawer remains accessible. |
| Artwork and guides | Corrected filenames, outlined wordmarks, terminal banners, archive entries, installer text and docs. The README shows the logo centered at the top. | Check the two internal manifests, top-level hashes, rendered previews and the 80×25 cell layout. |
| Public name | Boot menu, login banner, MOTD, `os-release` `NAME` and `PRETTY_NAME`, installer dialogs and the EFI boot label say Adamantium. | The base loader installs `adamantium.lua`. Set `adamantium_theme=NO` for the native menu, which still captions itself Adamantium. |
| FreeBSD identity | Existing upstream names, `uname`, `kern.ostype`, `__FreeBSD_version`, `os-release` `ID`, compiler targets, package ABI, package origins, repository trust and upstream licence notices. | Keep these compatibility interfaces and legal references. See the [release map](RELEASING.md) for product versions and matching upstream builds. |
| VM and host state | Keep vm-bhyve guest names, existing ZFS datasets, configuration paths, Polkit IDs, certificates, MAC addresses, UEFI state and stored keys. | A product rename must not require recreating guest state. Qualify upgrades against existing installations. |
| Historical evidence | Earlier revision names, logs, archive digests and links to original sources. | Preserve the original evidence hash and describe the new qualification separately. |

The logo sources intentionally include the predecessor's exact hook and
setting names. The host regression uses the prior CLI and update property
to exercise compatibility. These are the retained old-spelling references
in current executable code.

## Public name after an upstream merge

[public_name.py](public_name.py) reads [public_name.json](public_name.json).
Run it from the source root after merging FreeBSD main:

```sh
python3 -B tools/adamantium/public_name.py check
python3 -B tools/adamantium/public_name.py apply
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
matching host tools or use the previous boot environment. Existing update
records remain readable by both versions. To reverse theme staging, use
the packaged removal command or restore the saved hook and matching
module. The installed machine identity and storage references retain
their upstream compatibility contracts.
