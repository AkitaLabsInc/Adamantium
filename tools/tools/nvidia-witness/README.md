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

The local validation used a cross-build against the R11 GENERIC headers.
The native Ports packaging recipe and physical GPU remain to be qualified.
Use a spare host with a recovery console and a tested boot environment for
display, sleep, passthrough and reset tests. Record kernel, package and
firmware revisions. Recheck after every kernel or driver update, since
a package upgrade can replace the local module.
