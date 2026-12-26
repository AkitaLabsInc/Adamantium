# Engineering roadmap reconciliation

December 22, 2026 · P0.01 and P0.02 · Review requested

Use the existing FreeBSD fork and vm-bhyve manager as the implementation
reference. The supplied *Adamanium-Development-Roadmap.pdf* revision 1.0
contains seven phases and 56 tasks. The individual role prompts (team
edition 1.1) specify the canonical Adamantium name. The four supplied
copies have identical bytes. The separate `backlog.json`, phase kit,
`tools/ready.py` and shared tracker were unavailable. This is a proposed
checkout-specific reconciliation for the lead and reviewer.

## P0.01 source and build baseline

Run the read-only inventory from the source root. It emits JSON to
standard output without fetching, changing branches, refreshing the Git
index or executing an archive installer.

```sh
python3 -B tools/adamantium/inventory.py
python3 -B -m unittest discover -s tools/adamantium
```

Pass `--source /path/to/source`, `--manager /path/to/vm-bhyve` and
`--kit /path/to/kit` for another layout. The report includes the exact
commits, relative dirty paths and their contents' hashes, fork delta,
build tools, CI entry points, applicable instructions and archive
checksums. It redacts remote credentials and private paths. A missing
source checkout or failed asset check produces exit status 1 and a
machine-readable incomplete report. Unresolved optional inputs appear
in the report even when collection succeeds.

| Component | Observed baseline before the naming edits |
| --- | --- |
| Source | `main` at `37ab2a8195d324a99e8feb8831129d4251417ed6`, FreeBSD 16.0-CURRENT. |
| Upstream ancestry | Local `upstream/main` and merge base `6519d8446943554ca39889ce6f60412062da3abf`. The fork is 110 commits ahead, with 592 changed paths. |
| Release candidate | Local `upstream/releng/15.2` at `188a89823921121b43c933fdee8060a1775d8dab`. |
| Companion manager | Adjacent vm-bhyve checkout at `bd8007a4187c8db7f1d231147ce9293e44bcea6f` with separate Core and UI install targets. |
| Source structure | Distribution-specific code under `usr.sbin/bsdinstall/desktop`, the installer and release scripts, bhyve examples, regression tools and `logos`. Kernel, bhyve and contributed-code changes also exist in the fork. |
| Build entry points | `tools/build/make.py`, the FreeBSD buildworld and buildkernel targets, `release/Makefile`, desktop repository and firmware staging, `verify-desktop-iso.py`. |
| CI and issues | GitHub checklist, style and cross-bootstrap kernel workflows. Installer and manager regressions run locally. The fork's GitHub issues are disabled, so the local TODO and validation record identify open defects. |
| Local build host | CachyOS x86-64, kernel 7.3.9-1-cachyos, Intel i7-11700F, eight physical cores and 16 logical CPUs, one NUMA domain and approximately 62.5 GiB of detected RAM. KVM is accessible. |
| Existing validation | R11 test media and source-overlay QEMU/KVM FreeBSD runs, including headless installation, nested Linux and reversible Ports updates. Physical qualification remains open. |
| Instructions | No root repository instruction file was present. The nested OpenZFS instructions apply within that upstream subtree. |

Earlier pending work became commit 37ab2a8195d3 before this run's source
changes began. The live inventory records the subsequent working-tree
changes and their fingerprint.

The upstream project announced FreeBSD 15.2 on December 15, 2026 and
lists expected release security support through September 30, 2027.
Its errata still records an installer clock issue for packaged base.
The read-only upstream Git query on December 22 returned the same
15.2 commit as the local ref. [P0.02](RELEASE_BASE.md) verifies the signed
source tag and official media, records a Ports and package lock, and
tests the release ABI in isolated FreeBSD workers. The full Adamantium
delta requires further integration. Keep 16.0-CURRENT as the development
reference.
[Release announcement](https://www.freebsd.org/releases/15.2R/announce/) ·
[Support dates](https://www.freebsd.org/security/) ·
[15.2 errata](https://www.freebsd.org/releases/15.2R/errata/)

### Supplied asset provenance

The original documents and archives are retained in the attachments or
source history. The two original archive digests were collected before
the rename. Both ZIP CRC checks passed and all seven entries in the
supplied loader's internal manifest matched. The original logo ZIP
contained no internal checksum manifest.

| Original input | SHA-256 |
| --- | --- |
| Development roadmap PDF | `bebe22544a99a0f4e18a72fe12b80a4deb5a20225f875dba0ac9211b59d4dc8a` |
| Pasted prompts, identical copies | `d0dfe558297f7d1a177336c7bc1f0ef726d756d6a5fafe9aa374519a8c1e8a2f` |
| Previous loader ZIP | `b99a94e07cb5881ef955682e5ddb7662b045bf9fc634912e6f7308cde2a5c2ab` |
| Previous logo ZIP | `88b5fbec3f81fc65d395bef9a395108573f473bde544f76b8dcce0aa78a31151` |

The current [logo directory](../../logos/README.md) contains regenerated
artwork, source theme files and both corrected ZIP archives. The Lua
test harness runs against the real loader Lua modules from the local
release candidate with a host Lua interpreter. The corrected name,
retained compatibility identifiers and rollback choices are recorded in
[NAMING.md](NAMING.md).

## Decisions to carry forward

- Core is the first release qualification target. Workstation can build
  on the same lifecycle and storage interfaces and has a separate
  graphics, peripheral and mixed-load gate. Edge needs a reference board.
- Keep existing FreeBSD ABI, package trust and native loader mechanisms.
  Track the fork's patches with ownership and retirement conditions
  during the supported-base evaluation.
- Keep vm-bhyve as the starting lifecycle adapter. The existing direct
  vmprofile entry point and the manager share workload admission, but
  P2 must reconcile ownership, storage allocation, failure recovery and
  job state through one control contract. Evaluate Rust, SQLite and a
  local Unix socket with the selected FreeBSD build before adding a service.
- Retain the existing bhyve opt-in multiqueue network and block paths.
  They already have native guest regression coverage. Use matched
  physical measurements to decide further changes.
- Preserve the detailed [workstation TODO](../../usr.sbin/bsdinstall/desktop/TODO.md)
  for Wi-Fi 7, HaLow, Bluetooth, hibernation, GPU, Venus and VR.
  These are concrete implementation and hardware gaps within the phases.

## Phase reconciliation

The dependencies come from the PDF. P0.01 and the P0.02 input lock are
ready for independent review. The other rows identify existing work and
the missing acceptance evidence. The full release integration and
physical qualification gates remain pending.

### P0 · Baseline

| Task | Requires | Current evidence and remaining gate |
| --- | --- | --- |
| P0.01 Map the source tree | Start | **Review**. Inventory utility, fixture checks, source delta, asset checks and identity audit. Independent review remains open. |
| P0.02 Pin upstream | 0.01 | **Review**. [Signed 15.2 baseline](RELEASE_BASE.md), 89 locked artifacts, clean-checkout verification and deliberate checksum rejection. Core install and native VMM backport passed. Resolve the 53 conflicting paths, complete the Workstation package closure and review the input lock before the release gate. |
| P0.03 Define profiles | 0.01 | Core and Workstation installer selections exist. Resolve package closures and module/flag contracts. Edge hardware is unknown. |
| P0.04 Map privilege and data | 0.01 | Fixed Polkit allowlist, sudo and workload broker exist. Map all privileged operations, ownership, auditing and recovery. |
| P0.05 Inventory hardware | 0.01 | Linux build workstation and KVM available. Record reference FreeBSD hardware, IOMMU, NIC queues, GPU, input and recovery access. |
| P0.06 Define measurements | 0.05 | Existing wake-up, frame/HID and shared-memory collectors. Freeze workloads and run a matched physical control comparison. |
| P0.07 Build pipeline | 0.02, 0.03 | [Release workflow](RELEASING.md), version translation, upstream review, profile plans and ISO checks are available. Reproducible image jobs, release approval and physical-lab results remain open. |
| P0.08 Approve baseline | 0.04, 0.06, 0.07 | Assemble the architecture and release decisions with independently reviewed inputs and control measurements. |

### P1 · Distribution

| Task | Requires | Current evidence and remaining gate |
| --- | --- | --- |
| P1.01 Build pinned image | 0.08 | Source-based release build and test ISO exist. Produce and compare two clean builds on the selected release base, with provenance and SBOM. |
| P1.02 Lua overlay | 0.08 | Corrected ZIP, harness, staging fixtures and real EFI on a disposable R11/Core child, through login and native fallback. Repeat on the pinned 15.2 release image. |
| P1.03 Safe installation | 1.01 | Corrected disk and pool collision checks, offline media and Core regression. Repeat on pinned media with clock and cancellation cases. |
| P1.04 ZFS recovery layout | 1.01 | Separate VM datastore and boot environments. Prove persistence sentinels and encrypted recovery. |
| P1.05 Staged updates | 1.03, 1.04 | Signed Ports test package trial, fallback and rollback under KVM, including the legacy receipt migration. Add pkgbase/base and matching kernel-module recovery. |
| P1.06 Service startup | 1.01 | Native rc.d and manager services. Measure startup and verify dependency/crash behaviour across ten boots. |
| P1.07 Provenance | 1.01 | Offline signed repositories and manifest verifier. Add complete dependency licence records, expiry and test-key rotation. |
| P1.08 Recoverable Core | 1.02, 1.05, 1.06, 1.07 | Actual R11 Core overlay tests. Rebuild pinned media and repeat clean install and independent recovery on a second worker. |

### P2 · Single-host operations

| Task | Requires | Current evidence and remaining gate |
| --- | --- | --- |
| P2.01 Host service | 1.08 | Adamantium CLI, manager and JSON reports. Choose service ownership, durable jobs, idempotency and audit schema. |
| P2.02 Privilege separation | 2.01 | Explicit desktop authorization and host broker. Enforce per-object authorization and rejected-operation audit tests. |
| P2.03 Lifecycle | 2.02 | vm-bhyve and native vmprofile lifecycle. Qualify a single adapter with restart reconciliation and booted physical guests. |
| P2.04 Virtual networks | 2.02 | Native bridge/TAP, VNET and accelerated networking paths. Verify owned networking and recovery under failures. |
| P2.05 Storage service | 2.02 | Manager ZFS/file backends and admission. Document volume ownership and prove quotas, clone independence and concurrent recovery. |
| P2.06 CLI/API | 2.03, 2.04, 2.05 | Local CLI and Plasma. Route complete lifecycle through a versioned operation interface, with jobs and cancellation. |
| P2.07 Backup | 2.03, 2.04, 2.05 | vm-bhyve backup code and guest-agent tooling. Verify quiesce/thaw, independent storage and application-level restore. |
| P2.08 Single-host recovery | 2.06, 2.07 | Separate launch and recovery tests exist. Run three complete create-to-restore cycles, including interrupted jobs, with durable evidence. |

### P3 · Latency and I/O

| Task | Requires | Current evidence and remaining gate |
| --- | --- | --- |
| P3.01 Benchmark stock | 2.08 | Native and nested collector tests. Compare matched native, stock bhyve and Adamantium workloads on physical hardware. |
| P3.02 CPU/memory placement | 3.01 | Whole-core topology, cache/NUMA/IRQ previews, wired memory and ARC admission. Verify actual placement during competing starts. |
| P3.03 Interrupt and power | 3.02 | IRQ inventory, I/O affinity and reset-aware policies. Measure MSI-X/RSS locality, thermal behaviour and restoration. |
| P3.04 Network multiqueue | 3.01 | Opt-in VirtIO net queue pairs in the fork; nested Linux exercised. Verify flow ordering, reset, fallback and physical p99.99. |
| P3.05 Block multiqueue | 3.01 | Opt-in VirtIO block queues and existing I/O tests. Run matched fio integrity, flush and interrupted-write comparisons. |
| P3.06 Direct devices | 3.02 | PCI ownership, device profiles and reset tooling. Qualify IOMMU isolation, NVIDIA/USB and NIC/VF reassignment on reference systems. |
| P3.07 Execution/memory tuning | 3.03, 3.04, 3.05 | Characterized ARC and wired memory controls. Use traces to identify new bottlenecks before allocator/scheduler changes. |
| P3.08 Qualified policies | 3.06, 3.07 | Profile planner and performance targets. Publish measured physical limits and reversible settings after mixed-load comparisons. |

### P4 · Workstation

| Task | Requires | Current evidence and remaining gate |
| --- | --- | --- |
| P4.01 Graphics stack | 2.08 | Plasma, Wayland and X11 fallback, driver selection. Qualify actual GPUs and corrected NVIDIA/portal packages. |
| P4.02 Visual system | 4.01 | Adamantium vector, console and theme artwork. Integrate in desktop and test scale, contrast, focus and motion. |
| P4.03 Installer and first run | 4.02 | Profile menu and offline installer. Complete graphical plan, first-run workflow and physical accelerated login. |
| P4.04 Settings | 4.02 | Qt Control, Wi-Fi, sound, disk and power tools. Verify role boundaries, configuration diffs and network recovery. |
| P4.05 Peripherals | 4.01 | Native radio and audio work, suspended-guest coordination. Complete MLO/HaLow/BLE/audio paths and repeated physical sleep/reconnect. |
| P4.06 VMs as applications | 4.02 | VM Center, manager and native viewer/guest launchers. Verify single lifecycle, sharing permission and device revocation. |
| P4.07 Software and recovery | 4.03, 4.04 | Linuxbox, package actions and ZFS trials. Complete package UI, independent file/VM restore and application compatibility. |
| P4.08 Mixed workload | 4.05, 4.06, 4.07, 3.08 | Require physical gaming, display, input/VR, audio and guest-latency evidence under desktop load. |

### P5 · Operations and qualification

| Task | Requires | Current evidence and remaining gate |
| --- | --- | --- |
| P5.01 Control | 2.08 | Local CLI/Plasma/manager integration. Unify underlying service and secure browser operations. |
| P5.02 Remote administration | 2.08 | Local management and authorization. Complete identity, TLS/MFA, roles, session and API permission tests. |
| P5.03 Hardware and failure diagnostics | 5.01, 5.02 | Inventory, recovery and pressure tools. Provide monitored failures and verified actionable diagnostics. |
| P5.04 Disaster recovery | 5.03 | Boot environment recovery and backup helpers. Restore host and guest data independently and measure recovery. |
| P5.05 Release security | 5.02 | Signed repository fixtures and ISO checks. Qualify signing, rollback, licence and vulnerability review. |
| P5.06 Fleet automation | 5.03, 5.04 | Installer automation. Define and test safe provisioning, update rings, drift and recovery. |
| P5.07 Qualify Core | 5.04, 5.05, 3.08 | KVM installer and recovery evidence. Complete pinned installed-host performance and operational acceptance. |
| P5.08 Qualify Workstation/Edge | 5.06, 5.07, 4.08 | Workstation test matrix exists, Edge board unresolved. Decide release support separately for each profile. |

### P6 · Assigned research

These optional investigations require a specific research assignment
and an agreed baseline. Existing experiments remain in the project
checklist with their current qualification status.

| Task | Requires | Research subject |
| --- | --- | --- |
| P6.01 Scheduler | 5.07 | Isolate repeatable scheduler latency and whole-core/IRQ limitations. |
| P6.02 Guest capabilities | 5.07 | Assess expanded guest device and acceleration interfaces. |
| P6.03 Mobility | 5.07 | Establish complete VM state capture and device migration constraints. |
| P6.04 Fenced failover | 5.06, 5.07 | Validate ownership, fencing and recovery before enabling failover. |
| P6.05 Specialist data paths | 5.07 | Compare high-speed NIC and fabric paths under matching workloads. |
| P6.06 Confidential workloads | 5.07 | Evaluate isolation and attestation capabilities on supported hardware. |
| P6.07 Application compatibility | 5.08 | Extend desktop, Linux application and graphics integrations with reproducible compatibility tests. |
| P6.08 Research review | 6.01–6.07 | Record adopt, defer or stop for explicitly selected investigations. |

## Evidence and handoff

Use the [current validation record](../regression/bsdinstall/VALIDATION.md),
[performance methods](../../usr.sbin/bsdinstall/desktop/PERFORMANCE.md)
and [guest acceptance procedures](../../share/examples/bhyve/README.profile).
After the independent P0.01 and P0.02 reviews, continue with P0.03 profile
manifests, alongside the privilege and hardware decisions in P0.04–P0.05.
The exact release and Ports lock is available for review. The remaining
inputs include a reference physical FreeBSD host with recovery access
and the shared kit/tracker if team dispatch is desired. Current work can
continue on isolated CachyOS/KVM fixtures.

The inventory is read-only. Keep its output with the captured revision
and working-tree fingerprint. Remove these generated reports or revert
the source additions when rolling back. The independently reversible
identity and theme changes have their own migration procedures.
