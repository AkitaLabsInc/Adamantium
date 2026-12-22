#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Summarize completed two-guest ZFS storage trials by effective ARC limit."""

import argparse
from collections import defaultdict
from itertools import product
import json
import math
from pathlib import Path
import re
from statistics import median


def trial(path):
    # Periodic progress output includes fragments of guest logs. Only
    # consume the final dumps bracketed by the FreeBSD host markers.
    log = path.read_bytes().replace(b"\r", b"").decode(errors="replace")
    markers = ["STORAGE_ARC start", "STORAGE_HOST_RTT_MS write", "STORAGE_GUEST 0 write",
               "STORAGE_GUEST 1 write", "STORAGE_ARC write", "write verified",
               "STORAGE_HOST_RTT_MS recover", "STORAGE_GUEST 0 recover", "STORAGE_GUEST 1 recover",
               "STORAGE_ARC recover", "recover verified", "__STATUS__0"]
    sections = {}
    for label in reversed(markers):
        log, found, section = log.rpartition("\n" + label)
        if not found:
            raise ValueError(f"missing {label}")
        sections[label] = section

    def counter(stage, name):
        match = re.search(r"^kstat\.zfs\.misc\.arcstats\." + name + r": (\d+)$",
                          sections["STORAGE_ARC " + stage], re.M)
        if not match:
            raise ValueError(f"missing {stage} ARC {name}")
        return int(match[1])

    cap = counter("start", "c_max")
    misses = counter("recover", "misses") - counter("start", "misses")
    if cap != counter("recover", "c_max") or misses < 0:
        raise ValueError("ARC settings changed or counters reset")
    rtt = {}
    for phase in ("write", "recover"):
        n, low, mid, high = sections["STORAGE_HOST_RTT_MS " + phase].splitlines()[0].split()
        if int(n) < 40 or not 0 <= float(low) <= float(mid) <= float(high) < math.inf:
            raise ValueError(f"invalid {phase} RTT")
        rtt[phase] = float(high)
    rows = defaultdict(list)
    for guest, backend in product(range(2), ("image", "zvol")):
        writes = sections[f"STORAGE_GUEST {guest} write"].splitlines()
        recovery = sections[f"STORAGE_GUEST {guest} recover"].splitlines()
        if (f"STORAGE_TRIM_PASS {backend}" not in writes or
                f"STORAGE_RESET_PASS {backend}" not in writes or
                f"STORAGE_RECOVERY_PASS {backend}" not in recovery):
            raise ValueError(f"incomplete guest {guest} {backend} recovery or discard")
        for job in ("qd1", "qd8", "buffered", "repeat"):
            prefix = f"STORAGE_READ {backend} {job} "
            lines = [s[len(prefix):] for s in writes if s.startswith(prefix)]
            if len(lines) != 1:
                raise ValueError(f"expected one guest {guest} {backend} {job} sample")
            rate, p50, p95, p99 = lines[0].split()
            if not 0 < float(rate) < math.inf or not 0 < int(p50) <= int(p95) <= int(p99):
                raise ValueError(f"invalid guest {guest} {backend} {job} sample")
            rows[f"{backend}/{job}"].append((float(rate), int(p99) / 1000))
    return cap, {"arc_misses": misses, "host_p99_ms": rtt}, rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logs", type=Path, nargs="+", help="serial logs produced with --zfs --zfs-peer")
    args = parser.parse_args()
    if len(set(p.resolve() for p in args.logs)) != len(args.logs):
        parser.error("duplicate input")
    results = {}
    for path in args.logs:
        try:
            cap, run, rows = trial(path)
        except (ValueError, OSError) as error:
            parser.error(f"{path}: {error}")
        group = results.setdefault(cap, {"runs": [], "read": defaultdict(list)})
        group["runs"].append(dict(log=str(path), **run))
        for job, records in rows.items():
            group["read"][job].extend(records)
    for group in results.values():
        for job, records in group["read"].items():
            rates, tails = zip(*records)
            group["read"][job] = dict(samples=len(rates), median_iops=round(median(rates), 3),
                                       median_guest_p99_us=round(median(tails), 4))
    print(json.dumps(results, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
