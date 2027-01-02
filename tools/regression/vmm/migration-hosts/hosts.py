#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Gather local FreeBSD amd64 migration evidence or compare two reports offline."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys


REGS = ("max_basic max_ext signature 1.ecx 1.edx 7.0.eax 7.0.ebx 7.0.ecx 7.0.edx "
        "7.1.eax 7.1.ebx 7.1.ecx 7.1.edx 80000001.ecx 80000001.edx 80000008.eax "
        "80000008.ebx svm xcr0.lo xcr0.hi d.0.eax xsave_size d.0.ecx d.0.edx").split()
REGS += [f"d.{i}.{field}" for i in range(2, 8) for field in ("size", "offset")]
BACKENDS = {
    "GenuineIntel": ("vmx.initialized", "vmx.cap.virtual_interrupt_delivery",
                     "vmx.cap.posted_interrupts", "vmx.cap.unrestricted_guest",
                     "vmx.cap.invpcid", "vmx.cap.rdtscp", "ept.pmap_flags"),
    "AuthenticAMD": ("svm.features", "svm.vmcb_clean", "npt.pmap_flags"),
}
HASHES = ("kernel_version", "kernel", "vmm.ko", "bhyve", "bhyvectl", "libvmmapi")
PROBES = ("snapshot_config", "snapshot_module", "snapshot_ctl", "snapshot_bhyve")
SCHEMA = "bhyve-migration-host-v1"


def parse_cpu(lines):
    samples = {}
    for line in lines:
        cpu, vendor, *values = line.split()
        if (not cpu.isdecimal() or cpu in samples or len(values) != len(REGS) or
                not all(re.fullmatch("[0-9a-f]{8}", word) for word in values)):
            raise ValueError("invalid or duplicate logical CPU sample")
        samples[cpu] = dict(zip(REGS, values), vendor=vendor)
    return samples


def command(*args, usage=False):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=15,
                                env={"PATH": "/bin:/sbin:/usr/bin:/usr/sbin", "LC_ALL": "C"})
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if usage and result.returncode == 1:
        return result.stderr
    return result.stdout.rstrip("\n") if result.returncode == 0 else ""


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest() if value else None


def fingerprint(path):
    sha = hashlib.sha256()
    try:
        with open(path, "rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                sha.update(chunk)
            if stream.tell() == 0:
                return None
    except OSError:
        return None
    return sha.hexdigest()


def collect(cpus):
    uname = os.uname()
    if uname.sysname != "FreeBSD" or uname.machine != "amd64":
        raise ValueError("capture requires FreeBSD amd64")
    if not cpus:
        raise ValueError("pipe the cpuid helper's output to collect")

    def sysctl(key):
        return command("/sbin/sysctl", "-n", key)

    uuid = sysctl("kern.hostuuid").lower()
    if (not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", uuid) or
            len(set(uuid.replace("-", ""))) < 2):
        uuid = ""
    vendor = next(iter(cpus.values()))["vendor"]
    caps = {key: sysctl("hw.vmm." + key) for key in BACKENDS.get(vendor, ())}
    report = {"schema": SCHEMA, "os": uname.sysname, "arch": uname.machine,
              "host_id": digest(uuid), "guest": sysctl("kern.vm_guest"),
              "jail": sysctl("security.jail.jailed"), "model": sysctl("hw.model"),
              "ncpus": sysctl("kern.smp.cpus"), "cpus": cpus, "vmm": caps,
              "invariant": sysctl("kern.timecounter.invariant_tsc"),
              "smp_tsc": sysctl("kern.timecounter.smp_tsc"),
              "tsc_hz": sysctl("machdep.tsc_freq"),
              "kernel_version": digest(sysctl("kern.version"))}
    loaded = command("/sbin/kldstat", "-vn", "vmm.ko")
    module = re.search(r" vmm\.ko \((/[^\n]+/vmm\.ko)\)$", loaded, re.M)
    bhyve = "/usr/sbin/bhyve"
    ctl = "/usr/sbin/bhyvectl"
    library = re.search(r"libvmmapi\.so\.\d+ => (/\S+)", command("/usr/bin/ldd", bhyve))
    paths = {"kernel": sysctl("kern.bootfile"), "vmm.ko": module[1] if module else "",
             "bhyve": bhyve, "bhyvectl": ctl, "libvmmapi": library[1] if library else ""}
    report.update({key: fingerprint(path) for key, path in paths.items()})
    symbols = command("/usr/bin/nm", "-g", module[1]) if module else ""
    report["snapshot_module"] = all(re.search(rf" T {name}$", symbols, re.M)
                                    for name in ("vm_snapshot_req", "vm_restore_time"))
    report["snapshot_config"] = bool(re.search(r"(?m)^options\s+BHYVE_SNAPSHOT\b",
                                               sysctl("kern.conftxt")))
    usage = command(ctl, usage=True)  # No VM name or operation. Only show usage.
    report["snapshot_ctl"] = all(flag in usage for flag in (
        "--suspend=", "--precopy=", "--suspend-delta=", "--check-snapshot]"))
    image = Path(bhyve).read_bytes() if report["bhyve"] else b""
    report["snapshot_bhyve"] = all(tag in image for tag in (b"check_snapshot\0", b"suspend_delta\0"))
    return report


def check(report):
    problems = []
    for key, expected in (("schema", SCHEMA), ("os", "FreeBSD"), ("arch", "amd64"),
                          ("guest", "none"), ("jail", "0"), ("invariant", "1"), ("smp_tsc", "1")):
        if report.get(key) != expected:
            problems.append(f"{key} must be {expected!r}, observed {report.get(key)!r}")
    for key in (*HASHES, "host_id"):
        if not re.fullmatch("[0-9a-f]{64}", report.get(key) or ""):
            problems.append(f"missing {key} fingerprint")
    for key in PROBES:
        if report.get(key) is not True:
            problems.append(f"missing {key} evidence")
    if not report.get("model") or not re.fullmatch("[1-9][0-9]*", report.get("tsc_hz", "")):
        problems.append("missing CPU model or TSC frequency")
    cpus = report.get("cpus", {})
    if not cpus or str(len(cpus)) != report.get("ncpus"):
        return problems + ["missing logical CPU samples"]
    cpu = next(iter(cpus.values()))
    if any(not re.fullmatch("[0-9a-f]{8}", cpu.get(key, "")) for key in REGS):
        return problems + ["incomplete CPUID or XCR0 evidence"]
    if any(sample != cpu for sample in cpus.values()):
        problems.append("heterogeneous CPU features within host")
    vendor = cpu.get("vendor")
    if vendor not in BACKENDS:
        return problems + ["unrecognized CPU vendor"]
    ecx = int(cpu["1.ecx"], 16)
    if ecx & (1 << 31):
        problems.append("CPUID reports a hypervisor")
    if int(cpu["max_basic"], 16) < 1 or int(cpu["max_ext"], 16) < 0x80000008:
        problems.append("missing required CPUID leaves")
    if ecx & (1 << 27) and (int(cpu["xsave_size"], 16) < 576 or
                            not int(cpu["xcr0.lo"], 16) & 1):
        problems.append("invalid OSXSAVE state")
    vmm = report.get("vmm", {})
    for key in BACKENDS[vendor]:
        if not re.fullmatch("-?[0-9]+", vmm.get(key, "")):
            problems.append(f"missing hw.vmm.{key}")
    if vendor == "GenuineIntel":
        if not ecx & (1 << 5) or vmm.get("vmx.initialized") != "1":
            problems.append("VMX missing or inactive")
    elif not int(cpu["80000001.ecx"], 16) & 4 or not int(cpu["svm"], 16) & 1:
        problems.append("SVM or nested paging missing")
    return problems


def compare(source, destination):
    problems = [f"{role}: {problem}" for role, report in
                (("source", source), ("destination", destination)) for problem in check(report)]
    if source.get("host_id") and source["host_id"] == destination.get("host_id"):
        problems.append("same host identity on both sides")
    for key in (*HASHES, "model", "tsc_hz"):
        if source.get(key) != destination.get(key):
            problems.append(f"{key} differs")
    src_caps, dst_caps = source.get("vmm", {}), destination.get("vmm", {})
    for key in sorted(src_caps.keys() | dst_caps.keys()):
        if src_caps.get(key) != dst_caps.get(key):
            problems.append(f"hw.vmm.{key} differs ({src_caps.get(key)} -> {dst_caps.get(key)})")
    left, right = (next(iter(report.get("cpus", {}).values()), {}) for report in (source, destination))
    for key in ("vendor", *REGS):
        if left.get(key) != right.get(key):
            problems.append(f"CPU {key} differs ({left.get(key)} -> {right.get(key)})")
    return problems


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("collect", help="read local cpuid samples from standard input")
    pair = actions.add_parser("compare", help="read reports only")
    pair.add_argument("reports", nargs=2, type=Path, metavar="REPORT")
    args = parser.parse_args()
    try:
        if args.action == "collect":
            report = collect(parse_cpu(sys.stdin))
            print(json.dumps(report, indent=2))
            problems = check(report)
        else:
            problems = compare(*(json.loads(path.read_text()) for path in args.reports))
    except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
        parser.error(str(exc))
    for problem in problems:
        print("REVIEW", problem, file=sys.stderr)
    if not problems:
        print("No discrepancies in sampled fields. Live compatibility remains untested.", file=sys.stderr)
    return int(bool(problems))


if __name__ == "__main__":
    sys.exit(main())
