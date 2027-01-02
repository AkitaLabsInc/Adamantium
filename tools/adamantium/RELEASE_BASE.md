# FreeBSD 15.2 release candidate

P0.02 · December 22, 2026 · Review requested

The supported amd64 candidate is FreeBSD 15.2-RELEASE. The current
Adamantium development tree remains FreeBSD 16.0-CURRENT. The release
input lock and isolated compatibility tests are ready for independent
review. The full backport, release build and hardware qualification
remain open. The proposed responsible role is the Release maintainer,
with final assignment and signoff through the project coordinator.

## Pinned inputs

The [release input lock](core-15.2.lock.json) records the following Git
commits and their tree identities.

| Input | Commit |
| --- | --- |
| FreeBSD `releng/15.2`, release tag `release/15.2.0` | `188a89823921121b43c933fdee8060a1775d8dab` |
| FreeBSD development upstream | `6519d8446943554ca39889ce6f60412062da3abf` |
| Adamantium development delta evaluated | `0f6d394d0caa7ce24b8770ff4c0ff63b384a8642` |
| FreeBSD Ports `2026Q4` | `54f7cb3eea7486315e381fc3afdbc47b506ee8f9` |
| Companion vm-bhyve | `bd8007a4187c8db7f1d231147ce9293e44bcea6f` |

FreeBSD identifies the release as 15.2-RELEASE, `__FreeBSD_version`
1502000, with expected security support through September 30, 2027.
The December 22 upstream branch query matched the signed release tag.
The release notes record earlier bhyve and VMM security fixes, including
FreeBSD-SA-26:72.bhyve and FreeBSD-SA-26:84.vmm. The errata page records a
packaged-base installer clock issue. No post-release 15.2 advisory or
erratum had been published at the time of evaluation. Recheck security
notices and the supported branch before each build. The next planned
minor-version rebase is the next supported 15.x release after its source,
package and kernel module compatibility has been established.
[Release announcement](https://www.freebsd.org/releases/15.2R/announce/) ·
[Support schedule](https://www.freebsd.org/security/) ·
[Release notes](https://www.freebsd.org/releases/15.2R/relnotes/) ·
[Errata](https://www.freebsd.org/releases/15.2R/errata/)

The lock verifies **89 separate artifacts** and records individual
digests for 13 signed-media members, including the kernel, bhyve,
compiler, linker, source packages and pkg bootstrap. The official Git
tag and disc1 checksum signature both validate under the published
release engineering key with fingerprint
`82563B84D0620EDC0DFB86413897F2E22E65AD3F`. The uncompressed disc1 SHA-256
is `ca434b4ab155ac8d68938ef19bcbbda18041dd7b67e3c9ce2ffa5ac2d5185b7a`.
The compressed image checksum is also verified.
[Official checksums](https://www.freebsd.org/releases/15.2R/checksums/CHECKSUM.SHA256-FreeBSD-15.2-RELEASE-amd64.asc) ·
[FreeBSD release signing key](https://docs.freebsd.org/en/articles/pgpkeys/)

| Component | Locked set and observed version |
| --- | --- |
| Core | 13 quarterly Ports packages, including `pkg` 2.9.2, `sudo` 1.9.17p2_3, Python 3.12.16_1 and `edk2-bhyve` g202508_4. |
| Firmware and bootstrap | 53 packages containing 443 firmware data files. The selected archives contain zero kernel module `.ko` files. Core and firmware have 64 unique package names across both closures. |
| Native build toolchain | FreeBSD clang and LLD 21.1.8, revision `llvmorg-21.1.8-0-g2078da43e25a`, from the signed 15.2 packaged base. |
| Firmware for the isolated test worker | CachyOS `edk2-ovmf` 202611-1, exact CODE and VARS files. |
| Stock 15.2 kernel module candidates | `drm-612-kmod` 6.12.110.1502000_4, `nvidia-kmod` 620.85.02.1502000 and `nvidia-drm-612-kmod` 620.85.02.1502000_1 from `kmods_quarterly_2`. |

The verifier authenticates both Ports catalogues against the package
fingerprints in the pinned FreeBSD source. It checks repository package
digests, sizes, ABI, selected dependencies and SHA-256 file manifests.
The ordinary quarterly repository is incremental. The recorded build
commits of all 64 unique ordinary packages are ancestors of the pinned
Ports snapshot. The three stock kernel modules advertise OSVERSION
1502000. Their build-source annotations omit the Ports top commit, so the
signed binary catalogue and bytes provide their recorded provenance.
Rebuild and qualify these modules against the integrated kernel, and
review their recorded licensing metadata before release distribution.

The complete Workstation dependency closure requires additional work.
The authenticated quarterly catalogue lacked `plasma6lts-ksshaskpass`,
`plasma6lts-kwin-x11` and `plasma6lts-plasma`. The authenticated latest
catalogue lacked `py312-pyside6` and the LTS Plasma metapackage. Both
ordinary catalogues contained 15.1-targeted graphics kernel modules and
`xdg-desktop-portal` 1.22.1_2. Resolve the desktop package set and repeat
the logout, portal and hardware driver checks before approval.

## Integration ledger

Shaun Ollivierre built the [backport planner](backport_plan.py) to
identify conflicts before changing the development checkout. It runs
Git's three-way merge against an explicit upstream baseline in a
temporary object directory, leaving the working tree, index and refs
intact. The [ledger](backport-15.2.json) covers 98 non-merge commits,
13 merge commits and 607 changed paths. It identified 53 conflicts.

| Review area | Conflicting paths |
| --- | ---: |
| Virtualization | 23 |
| Kernel and compatibility | 10 |
| Power and storage | 9 |
| Networking and wireless | 8 |
| Release and installer | 2 |
| Bluetooth and audio | 1 |

Each ledger entry has its original commit reason, changed paths and
responsibility area. The ledger identifies the test locations and
retirement criteria for each area. Resolve the upstream differences in
isolated release work, preserving the 15.2 bhyve TSC_AUX, framebuffer,
HDA and xHCI fixes and the development branch's device and performance
work. Textually merged paths still require compatible builds and tests.
A successful stock 15.2 module build covers one candidate backport.

## Native compatibility probe

The test ran FreeBSD in QEMU/KVM 11.1.4 on the CachyOS workstation with
an Intel i7-11700F. Each worker used four virtual CPUs, 8 GiB of RAM, a
fresh 48 GiB qcow2 disk with ZFS, official disc1 packaged base and
isolated networking. The headless runner omits the emulated xHCI tablet
and audio devices. One earlier attempt with the Workstation device set
stalled before the loader, consistent with the existing firmware issue.

| Check | Result |
| --- | --- |
| Install 214 official base and development packages, then the Core overlay and vm-bhyve `install-core` | Pass |
| Normal console login, sudo configuration, VMM, `vm init`, guest inventory, placement preview and ZFS update status | Pass |
| Installed package check for Qt, Plasma, SDDM and Xorg | Pass, zero matching GUI packages |
| Stock 15.2 bhyve with Linux 7.3.9-1-cachyos, two vCPUs and 768 MiB RAM | Fail, guest kernel general-protection fault in `write_ibpb` on MSR 0x49 followed by panic |
| Same Linux image with the 15.2 CPUID backport compiled and loaded natively | Pass, guest SMP and memory, VirtIO disk read/write/flush, network ICMP exchange and clean poweroff |
| Unload candidate, load the original stock VMM and shut down | Pass, original module checksum retained |

The legacy VMM advertised AMD extended speculation-control capabilities
under nested Intel virtualization even though it lacked the corresponding
MSR implementation. The [release-specific backport](backports/0001-vmm-legacy-cpuid.patch)
adapts the existing fork fix from `3535f90bd83d` and FreeBSD review
D61316. It applies the existing supported-feature allowlist for extended
leaf `80000008` EBX on both CPU vendors. The probe retains the host's
mitigation settings and avoids treating unsupported MSR writes as
successful. Physical Intel and AMD guest isolation and mitigation
qualification remain required before broad deployment.

The source packages were extracted from the verified ISO. The runner
checks the original `x86.c` digest, dry-runs and applies the patch, uses
the stock GENERIC kernel configuration and builds `vmm.ko` with the
native toolchain. It loads the candidate from the object directory. The
stock `/boot/kernel/vmm.ko` SHA-256 was
`32347bfc5ef54892ac5974a6390807e0cf6e4c5cc445d320d81e39a9b8454aa3` before
and after the rollback. The build's module SHA-256 was
`ff45e2ab24dae194810f1475dac3efe86e50e6ec48e881e116ba71d64e9d349e`.
The same Linux image was used for both bhyve comparisons, with SHA-256
`567cddab9b242ba974b64a21d3e56de6e264fe736fd60137f36a6d86fbb32578`.
Both successful Core worker disks passed `qemu-img check`.

## Reproduce and inspect

The local ignored cache `.desktop-release/adamantium-p0.02` contains the
89 locked input files, the shallow Ports snapshot with the pinned tree
and build-commit ancestry, the exact Linux test image and serial logs.
Retain the cache for rebuilding. The upstream binary package repositories
change over time. The cached Ports object store contains the materialized
pinned tree and limited history, so use a copied object store for offline
checkout. A normal Git clone of the partial historical object store can
request historical blobs outside the pinned tree.

From the current repository root, materialize new workers against the
locked source and manager revisions. The commands below use a new
temporary directory and preserve the active checkouts.

```sh
cache="$PWD/.desktop-release/adamantium-p0.02"
worker=$(mktemp -d -t adamantium-release.XXXXXX)
git worktree add --detach "$worker/development" 0f6d394d0caa7ce24b8770ff4c0ff63b384a8642
git -C ../vm-bhyve worktree add --detach "$worker/manager" bd8007a4187c8db7f1d231147ce9293e44bcea6f
mkdir "$worker/ports"
cp -a "$cache/ports.git" "$worker/ports/.git"
git -C "$worker/ports" config core.bare false
GIT_NO_LAZY_FETCH=1 git -C "$worker/ports" checkout --detach --force 54f7cb3eea7486315e381fc3afdbc47b506ee8f9
GIT_NO_LAZY_FETCH=1 python3 -B tools/adamantium/release_inputs.py verify \
    tools/adamantium/core-15.2.lock.json --inputs "$cache/inputs" \
    --source "$worker/development" --ports "$worker/ports" \
    --manager "$worker/manager"
```

The clean worker verification returned exit 0 with 89 artifacts and
53 conflicting paths. A separate input directory containing a modified
`backport-plan.json` returned exit 1 with `input checksum mismatch`.
The verifier can also check Git objects with `--objects-only` during
source preparation. Use materialized checkout verification for the
review gate.

For a new package evaluation, the fetcher supports a Core-only closure.
Keep the resulting catalogue and manifests with the selected binary
inputs and recapture the lock when the upstream inputs are deliberately
changed.

```sh
python3 -B release/tools/fetch-desktop-firmware.py new-package-cache \
    --abi FreeBSD:15:amd64 --branch quarterly --core
```

Run the clean stock Core installation first. Repeat with the locked
Linux image and the candidate VMM module. The outer QEMU CPU options
address nested VMX APIC virtualization on the local KVM workstation.

```sh
iso="$cache/inputs/downloads/FreeBSD-15.2-RELEASE-amd64-disc1.iso"
digest=ca434b4ab155ac8d68938ef19bcbbda18041dd7b67e3c9ce2ffa5ac2d5185b7a
cpu=host,vmx-apicv-vid=off,vmx-apicv-register=off,vmx-apicv-x2apic=off,vmx-posted-intr=off
python3 -B tools/regression/bsdinstall/release_core.py \
    "$iso" "$cache/inputs/packages" "$worker/core-only" --iso-sha256 "$digest" \
    --source "$worker/development" --manager "$worker/manager" --cpu "$cpu" \
    --code "$cache/inputs/firmware/OVMF_CODE.4m.fd" \
    --vars "$cache/inputs/firmware/OVMF_VARS.4m.fd"
python3 -B tools/regression/bsdinstall/release_core.py \
    "$iso" "$cache/inputs/packages" "$worker/core-backport" --iso-sha256 "$digest" \
    --source "$worker/development" --manager "$worker/manager" --cpu "$cpu" \
    --code "$cache/inputs/firmware/OVMF_CODE.4m.fd" \
    --vars "$cache/inputs/firmware/OVMF_VARS.4m.fd" \
    --linux-image "$cache/evidence/linux-boot.raw" --cpuid-backport
```

Both successful native probes exited 0. The earlier stock kernel-only
smoke with `--linux-image` exited 1 and retained the guest panic log.
The candidate probe verifies the guest success marker and restores the
original module before its clean shutdown. Remove the disposable VM
directories after retaining the logs. The patch stays separate from the
development kernel and can be reverted within the release integration
branch using its inverse diff.

Source regressions from the repository root passed with 19 engineering
tests, 48 installer regressions, 136 desktop tests and the companion
manager suite (each exit 0).

```sh
python3 -B -m unittest discover -s tools/adamantium
python3 -B -m unittest discover -s tools/regression/bsdinstall
QT_QPA_PLATFORM=offscreen python3 -B -m unittest discover -s usr.sbin/bsdinstall/desktop
make -C ../vm-bhyve test
```

The evidence is available under the local cache's `evidence` directory.
Continue with independent review, the P0.03 profile manifests, the
release backport and a rebuilt Core image. Installed guest operating
systems, physical GPU and USB recovery, radio support, VR, accelerated
graphics and native-versus-guest latency retain their separate acceptance
gates in the [roadmap](ROADMAP.md) and [workstation checklist](../../usr.sbin/bsdinstall/desktop/TODO.md).
