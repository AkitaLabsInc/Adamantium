#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Record and compare native and virtualized workload measurements."""

import argparse
import csv
import json
import math
import platform
from pathlib import Path
import shutil
import subprocess
import sys
import time


def distribution(values):
    samples = sorted(values)
    if not samples:
        raise ValueError("no valid latency samples")
    if any(not math.isfinite(value) or value < 0 for value in samples):
        raise ValueError("invalid latency sample")
    result = {"samples": len(samples)}
    for name, quantile in (("p50", .50), ("p95", .95), ("p99", .99),
                           ("p999", .999), ("max", 1)):
        result[name] = samples[math.ceil(len(samples) * quantile) - 1]
    return result


def csv_samples(path, column):
    """MangoHud logs may precede the data header with machine metadata."""
    target = column.strip().lower()
    with path.open(newline="", encoding="utf-8-sig") as file:
        rows = csv.reader(file)
        index = None
        for row in rows:
            fields = [field.strip().lower() for field in row]
            if target in fields:
                index = fields.index(target)
                break
        if index is None:
            raise ValueError(f"{path}: missing {column} column")
        for number, row in enumerate(rows, 1):
            if not row or all(not field.strip() for field in row):
                continue
            try:
                yield float(row[index])
            except (IndexError, ValueError) as exc:
                raise ValueError(f"{path}: invalid sample on data row {number}") from exc


def read_json(path):
    with path.open(encoding="utf-8") as file:
        return json.load(file)


def inventory():
    machine = {"platform": platform.platform(), "processor": platform.processor()}
    if Path("/etc/os-release").is_file():
        machine["os_release"] = Path("/etc/os-release").read_text()
    for name, args in (
        ("cpu", ["lscpu"]), ("pci", ["lspci", "-nnk"]),
        ("usb", ["lsusb", "-t"]), ("gpu", ["nvidia-smi", "-L"]),
        ("driver", ["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"]),
        ("vulkan", ["vulkaninfo", "--summary"]),
        ("freebsd", ["freebsd-version", "-kru"]), ("freebsd_pci", ["pciconf", "-l"]),
    ):
        if not shutil.which(args[0]):
            continue
        try:
            result = subprocess.run(args, text=True, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, timeout=10, check=False)
            machine[name] = {"status": result.returncode, "output": result.stdout,
                             "error": result.stderr}
        except (OSError, subprocess.TimeoutExpired) as exc:
            machine[name] = {"error": str(exc)}
    return machine


def record(args):
    measurements = {}
    if args.frametimes:
        measurements["frame_ms"] = distribution(csv_samples(args.frametimes, "frametime"))
    if args.latency:
        measurements["latency_us"] = distribution(csv_samples(args.latency, args.latency_column))
    if args.probe:
        probe = read_json(args.probe)
        if (probe["completed"] + probe["missed"] != probe["scheduled"] or
                probe["scheduled"] <= 0 or min(probe["completed"], probe["missed"]) < 0):
            raise ValueError("inconsistent vmframe probe counts")
        measurements["shared_probe"] = probe
    if args.fio:
        # Retain per-job percentiles. Percentiles from distinct queues must
        # not be averaged to manufacture an aggregate tail percentile.
        info = read_json(args.fio)
        jobs = {}
        for index, job in enumerate(info["jobs"]):
            if job.get("error", 0):
                raise ValueError(f"fio job {index} failed")
            name = f"{index}:{job['jobname']}"
            jobs[name] = {}
            for direction in ("read", "write", "trim"):
                stats = job.get(direction, {})
                if stats.get("total_ios", 0):
                    jobs[name][direction] = {"iops": stats["iops"],
                                             "bw_bytes": stats["bw_bytes"],
                                             "clat_ns": stats.get("clat_ns", {})}
        measurements["fio"] = jobs
    if args.iperf:
        info = read_json(args.iperf)
        if info.get("error"):
            raise ValueError(info["error"])
        measurements["iperf"] = {
            key: info["end"][key] for key in ("sum", "sum_sent", "sum_received")
            if key in info["end"]
        }
    result = {"version": 1, "target": args.target, "workload": args.workload,
              "settings": args.settings, "timestamp": time.time(),
              "inventory": inventory(), "measurements": measurements}
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(f"Recorded {args.target} {args.workload} in {args.output}")


def display_metric(name, native, guest, unit):
    if native is None or guest is None:
        return
    base = float(native)
    value = float(guest)
    change = (value - base) / base * 100 if base else None
    delta = f"{change:+.2f}%" if change is not None else "—"
    print(f"| {name} | {base:.3f} {unit} | {value:.3f} {unit} | {delta} |")


def compare(args):
    native, guest = read_json(args.native), read_json(args.guest)
    if (native["version"] != 1 or guest["version"] != 1 or
            native["target"] != "native" or guest["target"] != "guest"):
        raise ValueError("compare a native capture followed by a guest capture")
    if native["workload"] != guest["workload"] or native["settings"] != guest["settings"]:
        raise ValueError("workload and settings must match for a meaningful comparison")
    a, b = native["measurements"], guest["measurements"]
    if not a.keys() & b.keys():
        raise ValueError("the records have no matching measurements")
    print(f"# {native['workload']}\n")
    print("| Metric | Native | Guest | Guest change |")
    print("| --- | ---: | ---: | ---: |")
    for metric, unit in (("frame_ms", "ms"), ("latency_us", "µs")):
        if metric in a and metric in b:
            for key in ("samples", "p50", "p95", "p99", "p999", "max"):
                display_metric(f"{metric} {key}", a[metric][key], b[metric][key],
                               "" if key == "samples" else unit)
    if "shared_probe" in a and "shared_probe" in b:
        x, y = a["shared_probe"], b["shared_probe"]
        if x["rate_hz"] != y["rate_hz"]:
            raise ValueError("shared-memory probe rates differ")
        display_metric("Probe missed requests", x["missed"] * 100 / x["scheduled"],
                       y["missed"] * 100 / y["scheduled"], "%")
        for series in ("scheduled_latency", "roundtrip"):
            if x.get(series) and y.get(series):
                for key in ("p50_us", "p95_us", "p99_us", "p999_us", "max_us"):
                    display_metric(f"Probe {series} {key}", x[series][key], y[series][key], "µs")
    for job in sorted(a.get("fio", {}).keys() & b.get("fio", {}).keys()):
        x, y = a["fio"][job], b["fio"][job]
        for direction in sorted(x.keys() & y.keys()):
            for key, scale, unit in (("iops", 1, "IOPS"), ("bw_bytes", 1024 ** 2, "MiB/s")):
                display_metric(f"fio {job} {direction} {key}", x[direction][key] / scale,
                               y[direction][key] / scale, unit)
            px = x[direction]["clat_ns"].get("percentile", {})
            py = y[direction]["clat_ns"].get("percentile", {})
            for key in sorted(px.keys() & py.keys(), key=float):
                if float(key) in (50, 95, 99, 99.9):
                    display_metric(f"fio {job} {direction} p{float(key):g}",
                                   px[key] / 1000, py[key] / 1000, "µs")
    for key in sorted(a.get("iperf", {}).keys() & b.get("iperf", {}).keys()):
        x, y = a["iperf"][key], b["iperf"][key]
        for metric, scale, unit in (("bits_per_second", 1e6, "Mb/s"),
                                    ("jitter_ms", 1, "ms"), ("lost_percent", 1, "%")):
            if metric in x and metric in y:
                display_metric(f"iperf {key} {metric}", x[metric] / scale,
                               y[metric] / scale, unit)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    capture = sub.add_parser("record")
    capture.add_argument("--target", choices=("native", "guest"), required=True)
    capture.add_argument("--workload", required=True)
    capture.add_argument("--settings", required=True, help="matching resolution, driver and test settings")
    capture.add_argument("--output", type=Path, required=True)
    capture.add_argument("--frametimes", type=Path)
    capture.add_argument("--latency", type=Path)
    capture.add_argument("--latency-column", default="latency_us")
    capture.add_argument("--probe", type=Path)
    capture.add_argument("--fio", type=Path)
    capture.add_argument("--iperf", type=Path)
    diff = sub.add_parser("compare")
    diff.add_argument("native", type=Path)
    diff.add_argument("guest", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "record":
            record(args)
        else:
            compare(args)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"vmbench: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
