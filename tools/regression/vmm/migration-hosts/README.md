# Compare two physical migration hosts

Use this read-only check before a disposable amd64 bhyve migration trial.
It supplements the kernel version, CPU model and bhyve binary comparison
in vm-bhyve. No guest, network connection or SSH access is required.

On each already configured FreeBSD amd64 host, from this directory, use
a regular account with access to all logical CPUs and permission to read
the installed kernel and module. Use a fresh filename on each host.

```sh
umask 077
work=$(mktemp -d)
cc -Wall -Wextra -O2 -o "$work/cpuid" cpuid.c
"$work/cpuid" | python3 -B hosts.py collect > "$work/host.json"
echo "$work/host.json"
```

The helper temporarily pins its own thread to each allowed CPU. The
collector checks coverage against the running CPU count. A restricted
CPU set or mixed feature vectors requires review. It reads local sysctls,
checks the loaded module path with kldstat, examines its symbols with nm,
resolves libvmmapi with ldd and reads bhyvectl usage without a VM name.
It neither loads modules nor changes VM settings. Reports include a hash
of the installation UUID and detailed processor and build fingerprints.
Keep them private.

Collect after booting the intended kernel and loading its matching
snapshot-enabled vmm.ko. Keep both reports with the lab record. Once
both files are available locally, compare them on any system with Python 3.

```sh
python3 -B hosts.py compare source.json destination.json
```

Exit 0 means the probes found no discrepancies. Exit 1 calls for review,
including missing evidence. Exit 2 indicates invalid arguments or input.
The collector writes JSON even on exit 1. Both commands send diagnostics
to standard error. A nested guest, jail or duplicate installation ID
cannot count as two physical hosts.

The comparison intentionally flags even small TSC rate differences and
extra CPU features. Review CPUID leaf and register differences, the active
XCR0 mask, XSAVE area size and component offsets. Restore checks the
extended state size and permitted feature set exactly. Review VMX/APICv
or SVM/NPT differences separately. Missing configuration text, stripped
module symbols or a missing module path can leave useful builds unverified.

A clean comparison cannot prove migration compatibility. Disk hashes do
not authenticate the running kernel or module after an in-place update.
Reboot and recapture after changes. These reports cannot establish actual
guest CPUID policy, firmware, microcode, storage or networking behavior.
Retain vm-bhyve's runtime checks and run the [snapshot
tests](../snapshot-precopy/README.md) and a real application continuity
test on the intended host pair.

Run the synthetic collection and comparison tests offline with
`python3 -B -m unittest -v test_hosts` in this directory.
