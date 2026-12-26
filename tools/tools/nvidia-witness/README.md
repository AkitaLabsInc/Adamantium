# NVIDIA module lifecycle on FreeBSD amd64

Use this **experimental, local** build only for NVIDIA **620.85.02** on a
FreeBSD host that needs a native NVIDIA display. The test covers module
initialization and teardown without a physical GPU. A card reserved for
bhyve belongs to `ppt`. It needs the guest driver inside CachyOS and no
FreeBSD NVIDIA driver attached to that card.

## What failed

The [R11 tests](../../regression/bsdinstall/VALIDATION.md#changes-after-r11)
reproduced duplicate `os.rwlock_sx` acquisition and a 16-byte allocation
left behind per unload with the packaged `nvidia.ko`. A separate build
from the original driver with the GENERIC assertion options also panicked
when freeing an idle mutex. Do not try to reproduce these failures on an
active display or a machine with work in progress.

The operating system interface allocates multiple global sleep locks with
one name. Instrumenting the initialization thread identified 12 allocations
and two nested pairs. The local patch does three things.

- Give the synchronous `rm_init_rm` allocations stable WITNESS names
  bounded to those 12 slots. The observed edges were 8 → 11 at startup
  and 8 → 9 at shutdown. Other threads and later allocations retain the
  default type. The acquire and release paths stay unchanged. WITNESS
  continues checking lock order.
- Allow an unowned mutex at destruction, retain the ownership assertion
  for other states and keep FreeBSD's `mtx_destroy` checks.
- Release the message buffer alongside the option string after sysctl
  teardown.

The mapping relies on this version's opaque resource manager constructing
its global objects in a stable order. Physical adapters can expose other
paths. Check the graph on each supported system. Do not extend the version
checks by replacing a digest without tracing that version.

## Prepare a local Ports build

Use Python 3.11 or later and a fresh FreeBSD Ports build environment with
matching kernel sources, object tree and configuration. These commands run
from the FreeBSD source root. They generate a private patch and build a
package. No package is installed on the running host.

```sh
set -eu
umask 077
port=/usr/ports/x11/nvidia-kmod
test "$(make -C "$port" -V DISTVERSION)" = 620.85.02
make -C "$port" checksum
distdir=$(make -C "$port" -V DISTDIR)
localdir=$(mktemp -d /var/tmp/nv-test.XXXXXXXX)
python3 tools/tools/nvidia-witness/prepare.py \
    "$distdir/NVIDIA-FreeBSD-x86_64-620.85.02.tar.xz" "$localdir/witness.patch"
env EXTRA_PATCHES="$localdir/witness.patch" make -C "$port" package
```

Use a clean work directory so the port applies all patches. Supplying the
extra patch through the environment allows the port to append its own
patches. Check the resulting work tree and package before use. The generator
validates the archive against the [FreeBSD Ports distinfo](https://github.com/freebsd/freebsd-ports/blob/main/x11/nvidia-driver/distinfo)
for this version, checks all three source files and refuses an existing
output. Keep the generated patch, distfile and driver binaries private.
The tool makes no changes to the proprietary object or signed repositories.

## Verify before deployment

Extract the built `nvidia.ko` into a private test directory. Collect matching
`nvidia-modeset.ko`, `nvidia-drm.ko`, `dmabuf.ko` and `drm.ko` in the same
directory. On the Linux KVM runner with QEMU, OVMF and xorriso, use a
matching FreeBSD ISO with WITNESS enabled.

```sh
python3 -B tools/regression/bsdinstall/nvidia_module.py \
    /path/to/disc1.iso /path/to/modules/nvidia.ko new-driver-run \
    --drm-dir /path/to/modules --cycles 50
```

The test loads the modules inside an isolated guest. It verifies the module
digest, checks `debug.witness.watch`, reloads the NVIDIA stack and checks
both graph edges after shutdown of the driver. Preserve `installer.log`.
A warning, panic, leaked kernel allocation or missing edge fails the run.
The test directory contains private module copies. Share only reviewed logs.

## Private R18 media

On a disposable FreeBSD amd64 builder, use the matching original
`620.85.02.1600033` package and the module that passed the reload test.
The packaging helper preserves the original file list, license, package
origin, scripts and modeset binary. It increments the port revision so
that pkg tracks the replacement.

```sh
python3 -B tools/tools/nvidia-witness/package.py base.pkg nvidia.ko private
```

Keep this package and any media containing it local. Supply its absolute
path as `DESKTOP_PRIVATE_NVIDIA` to the desktop disc build. The package is
outside the signed catalogs and only runs during an NVIDIA installation.
A normal release build never looks for it. The installer checks the base
module, package version, kernel ABI and private archive before running pkg,
then verifies the installed files and module. An older disc without the
private package keeps the warning.

| R18 private build | SHA-256 |
| --- | --- |
| Original package | `17d2563ceef66b3bdd149b45bfb748365c0ac6826c57be2ab157976bd0e90ee7` |
| Replacement package | `4d8ee3fbd969af22e6e547633bbc7f456b65bb82b0267907ec9d2439506d26a0` |
| Replacement nvidia.ko | `de275d5f59d35ef0fa3b77d58891e0b86ec64790860f5e831654710672e9a9e2` |

Package timestamps and build paths can change these hashes. Test the new
module extracted from each archive, check the complete package and repeat
the private installation before promoting a new digest in the staging
tool, ISO verifier, installer and regression fixtures. Do not rely on a
matching version string.

R18 used a cross-build against GENERIC with WITNESS enabled. A native
`pkg create`, replacement installation, `pkg check -s nvidia-kmod` and
stack unload passed in an isolated VM. The separate lifecycle test
passed 50 reloads and a final unload. This covers the original lock and
leak diagnostics. Hardware display, sleep and reset remain unqualified.

For an existing host, keep the working boot environment. Install the
tested package in an inactive clone with the matching kernel. Use
`pkg -r /path/to/clone check -s nvidia-kmod` and verify the module digest
before a trial boot. Keep the previous environment available in the boot
menu for rollback. Never unload a driver backing a live display. Check the
module hash again after a package or kernel upgrade.
