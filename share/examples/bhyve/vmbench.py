#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Record and compare native and virtualized workload measurements."""

import argparse
import csv
import ctypes
import json
import math
import os
import platform
from pathlib import Path
import re
import select
import shutil
import struct
import subprocess
import sys
import time


PERCENTILES = (("p50", 5000), ("p95", 9500), ("p99", 9900),
               ("p999", 9990), ("p9999", 9999), ("max", 10000))


def distribution(values):
    samples = sorted(values)
    if not samples:
        raise ValueError("no valid latency samples")
    if any(not math.isfinite(value) or value < 0 for value in samples):
        raise ValueError("invalid latency sample")
    result = {"samples": len(samples)}
    for name, basis_points in PERCENTILES:
        result[name] = samples[(len(samples) * basis_points - 1) // 10000]
    return result


def wakeup_summary(raw):
    """Summarize every scheduled slot, including ones covered by a late wake."""
    if not isinstance(raw, dict) or raw.get("version") != 1 or raw.get("kind") != "vmwake":
        raise ValueError("expected vmwake output")
    period, count, delays = raw.get("period_us"), raw.get("scheduled"), raw.get("delay_ns")
    if (type(period) is not int or not 100 <= period <= 1000000 or
            type(count) is not int or not 1 <= count <= 1000000 or
            not isinstance(delays, list) or len(delays) != count):
        raise ValueError("invalid vmwake schedule or incomplete capture")
    interval = period * 1000
    previous = missed = 0
    for delay in delays:
        if type(delay) is not int or not 0 <= delay < 2**64:
            raise ValueError("invalid vmwake delay")
        if previous >= interval and delay != previous - interval:
            raise ValueError("inconsistent vmwake delays across a missed period")
        missed += delay >= interval
        previous = delay
    return dict(distribution(delay / 1000 for delay in delays), period_us=period, missed=missed)


def smoke_wakeup(path):
    """Read one guest result without assigning the analysis host's inventory."""
    result = None
    passed = False
    with path.open("rb") as serial:
        for line in serial:
            if line.strip() == b"BHYVE_LINUX_WAKEUP":
                if result is not None:
                    raise ValueError("multiple wake-up runs in this log")
                result = wakeup_summary(json.loads(next(serial, b"")))
            elif result is not None and line.strip() == b"BHYVE_LINUX_SMOKE_PASS":
                passed = True
    if not passed:
        raise ValueError("missing wake-up result or Linux smoke success marker")
    if result["period_us"] != 1000 or result["samples"] != 10000:
        raise ValueError("unexpected Linux smoke wake-up schedule")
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
    machine = {"platform": platform.platform(), "system": platform.system(),
               "processor": platform.processor()}
    if Path("/etc/os-release").is_file():
        machine["os_release"] = Path("/etc/os-release").read_text()
    for name, args in (
        ("cpu", ["lscpu"]), ("pci", ["lspci", "-nnk"]),
        ("usb", ["lsusb", "-t"]), ("usb_ids", ["lsusb"]), ("gpu", ["nvidia-smi", "-L"]),
        ("driver", ["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"]),
        ("vulkan", ["vulkaninfo", "--summary"]),
        ("freebsd", ["freebsd-version", "-kru"]), ("freebsd_pci", ["pciconf", "-l"]),
        ("virtualization", ["systemd-detect-virt", "--vm"]),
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
    if platform.system() in ("FreeBSD", "OpenBSD"):
        try:
            command = ["sysctl", "-n", "kern.vm_guest"] if platform.system() == "FreeBSD" else ["sysctl", "-n", "hw.vendor", "hw.product"]
            result = subprocess.run(command, text=True, capture_output=True, timeout=5, check=False)
            machine["virtualization"] = {"status": result.returncode, "output": result.stdout,
                                         "error": result.stderr}
        except (OSError, subprocess.TimeoutExpired) as exc:
            machine["virtualization"] = {"error": str(exc)}
    elif platform.system() == "Windows":
        try:
            result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                                     "Get-CimInstance Win32_ComputerSystem | Select-Object Manufacturer,Model,HypervisorPresent | ConvertTo-Json"],
                                    text=True, capture_output=True, timeout=10, check=False)
            machine["virtualization"] = {"status": result.returncode, "output": result.stdout,
                                         "error": result.stderr}
        except (OSError, subprocess.TimeoutExpired) as exc:
            machine["virtualization"] = {"error": str(exc)}
    return machine


def vr_delta(before, after):
    """OpenVR counters belong to the scene application, not a polling sample."""
    if not before.m_nPid or before.m_nPid != after.m_nPid:
        raise ValueError("VR scene application changed during measurement")
    presented, dropped, reprojected = (
        getattr(after, field) - getattr(before, field) for field in
        ("m_nNumFramePresents", "m_nNumDroppedFrames", "m_nNumReprojectedFrames"))
    if presented <= 0 or dropped < 0 or reprojected < 0 or reprojected > presented:
        raise ValueError("VR compositor counters reset or no frames were presented")
    return {"frames": presented + dropped, "presented": presented, "dropped": dropped,
            "reprojected": reprojected, "scene_pid": before.m_nPid}


def vr_capture(args):
    if not 0 < args.seconds <= 3600 or not math.isfinite(args.seconds):
        raise ValueError("VR measurement duration must be between zero and 3600 seconds")
    try:
        import openvr
    except ImportError as exc:
        raise ValueError("The OpenVR Python binding is required inside the active SteamVR session") from exc
    try:
        system = openvr.init(openvr.VRApplication_Background)
        try:
            headset = openvr.k_unTrackedDeviceIndex_Hmd
            if not system.isTrackedDeviceConnected(headset):
                raise ValueError("No active VR headset")
            model = system.getStringTrackedDeviceProperty(headset, openvr.Prop_ModelNumber_String)
            serial = system.getStringTrackedDeviceProperty(headset, openvr.Prop_SerialNumber_String)
            if isinstance(model, bytes):
                model = model.decode("utf-8", errors="replace")
            if isinstance(serial, bytes):
                serial = serial.decode("utf-8", errors="replace")
            refresh = system.getFloatTrackedDeviceProperty(headset, openvr.Prop_DisplayFrequency_Float)
            if not model or not serial or not math.isfinite(refresh) or refresh <= 0:
                raise ValueError("VR headset identity or refresh rate is unavailable")
            compositor = openvr.VRCompositor()
            size = ctypes.sizeof(openvr.Compositor_CumulativeStats)
            before = compositor.getCumulativeStats(size)
            if before.m_nPid != compositor.getCurrentSceneFocusProcess():
                raise ValueError("Start the target VR application before measuring")
            start = time.monotonic()
            time.sleep(args.seconds)
            after = compositor.getCumulativeStats(size)
            if after.m_nPid != compositor.getCurrentSceneFocusProcess():
                raise ValueError("The VR application lost scene focus during measurement")
            result = vr_delta(before, after)
            result.update(version=1, kind="vr", source="openvr-cumulative", hmd_model=model,
                          hmd_serial=serial, refresh_hz=refresh, elapsed_seconds=time.monotonic() - start,
                          timestamp=time.time())
            args.output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
        finally:
            openvr.shutdown()
    except Exception as exc:
        raise ValueError(f"OpenVR capture failed: {exc}") from exc


def record(args):
    measurements = {}
    if args.frametimes:
        measurements["frame_ms"] = distribution(csv_samples(args.frametimes, "frametime"))
    if args.latency:
        measurements["latency_us"] = distribution(csv_samples(args.latency, args.latency_column))
    if args.wakeup:
        measurements["wakeup_us"] = wakeup_summary(read_json(args.wakeup))
    if args.hid:
        hid = read_json(args.hid)
        if hid.get("version") != 1 or hid.get("kind") != "evdev":
            raise ValueError("invalid evdev timing report")
        measurements["hid"] = hid
    if args.vr:
        vr = read_json(args.vr)
        frames, dropped, reprojected = (vr[name] for name in ("frames", "dropped", "reprojected"))
        if (any(type(value) is not int or value < 0 for value in (frames, dropped, reprojected)) or
                frames == 0 or max(dropped, reprojected) > frames):
            raise ValueError("invalid VR frame counts")
        measurements["vr"] = vr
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
    machine = inventory()
    result = {"version": 1, "target": args.target, "workload": args.workload,
              "settings": args.settings, "timestamp": time.time(),
              "inventory": machine, "measurements": measurements}
    uuids = set(re.findall(r"GPU-[0-9a-f-]+", machine.get("gpu", {}).get("output", ""), re.I))
    selected = getattr(args, "gpu_uuid", None)
    if selected:
        if selected not in uuids:
            raise ValueError("Selected GPU UUID is absent from the NVIDIA inventory")
        result["gpu_uuid"] = selected
    elif len(uuids) == 1:
        result["gpu_uuid"] = next(iter(uuids))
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


def compare_distribution(name, x, y, unit, suffix=""):
    for key, _ in PERCENTILES:
        field = key + suffix
        # Existing captures predate p99.99. Never substitute a maximum.
        if key == "p9999" and (field not in x or field not in y):
            continue
        display_metric(f"{name} {field}", x[field], y[field], unit)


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
    if "wakeup_us" in a and "wakeup_us" in b:
        x, y = a["wakeup_us"], b["wakeup_us"]
        if x["period_us"] != y["period_us"] or x["samples"] != y["samples"]:
            raise ValueError("wake-up periods or sample counts differ")
    print(f"# {native['workload']}\n")
    print("| Metric | Native | Guest | Guest change |")
    print("| --- | ---: | ---: | ---: |")
    for metric, unit in (("frame_ms", "ms"), ("latency_us", "µs"), ("wakeup_us", "µs")):
        if metric in a and metric in b:
            x, y = a[metric], b[metric]
            display_metric(f"{metric} samples", x["samples"], y["samples"], "")
            if metric == "wakeup_us":
                display_metric("Wake-up period", x["period_us"], y["period_us"], unit)
                display_metric("Missed periods", x["missed"], y["missed"], "")
            compare_distribution(metric, x, y, unit)
    if "shared_probe" in a and "shared_probe" in b:
        x, y = a["shared_probe"], b["shared_probe"]
        if x["rate_hz"] != y["rate_hz"]:
            raise ValueError("shared-memory probe rates differ")
        display_metric("Probe missed requests", x["missed"] * 100 / x["scheduled"],
                       y["missed"] * 100 / y["scheduled"], "%")
        for series in ("scheduled_latency", "roundtrip"):
            if x.get(series) and y.get(series):
                compare_distribution(f"Probe {series}", x[series], y[series], "µs", "_us")
    if "hid" in a and "hid" in b:
        x, y = a["hid"], b["hid"]
        if x["duration_seconds"] != y["duration_seconds"]:
            raise ValueError("HID capture durations differ")
        for series in ("report_interval_us", "arrival_interval_us"):
            compare_distribution(f"HID {series}", x[series], y[series], "µs")
        display_metric("HID dropped synchronization events", x["sync_dropped"], y["sync_dropped"], "")
    if "vr" in a and "vr" in b:
        x, y = a["vr"], b["vr"]
        for key in ("dropped", "reprojected"):
            display_metric(f"VR {key} frames", 100 * x[key] / x["frames"],
                           100 * y[key] / y["frames"], "%")
    for job in sorted(a.get("fio", {}).keys() & b.get("fio", {}).keys()):
        x, y = a["fio"][job], b["fio"][job]
        for direction in sorted(x.keys() & y.keys()):
            for key, scale, unit in (("iops", 1, "IOPS"), ("bw_bytes", 1024 ** 2, "MiB/s")):
                display_metric(f"fio {job} {direction} {key}", x[direction][key] / scale,
                               y[direction][key] / scale, unit)
            px = x[direction]["clat_ns"].get("percentile", {})
            py = y[direction]["clat_ns"].get("percentile", {})
            for key in sorted(px.keys() & py.keys(), key=float):
                if float(key) in (50, 95, 99, 99.9, 99.99):
                    display_metric(f"fio {job} {direction} p{float(key):g}",
                                   px[key] / 1000, py[key] / 1000, "µs")
    for key in sorted(a.get("iperf", {}).keys() & b.get("iperf", {}).keys()):
        x, y = a["iperf"][key], b["iperf"][key]
        for metric, scale, unit in (("bits_per_second", 1e6, "Mb/s"),
                                    ("jitter_ms", 1, "ms"), ("lost_percent", 1, "%")):
            if metric in x and metric in y:
                display_metric(f"iperf {key} {metric}", x[metric] / scale,
                               y[metric] / scale, unit)


def hid_timing(args):
    if platform.system() not in ("FreeBSD", "Linux") or struct.calcsize("@l") != 8:
        raise ValueError("HID timing currently supports 64-bit Linux and FreeBSD evdev")
    if not 0 < args.seconds <= 600:
        raise ValueError("capture duration must be between 0 and 600 seconds")
    event = struct.Struct("@llHHi")
    intervals, arrivals = [], []
    previous = last_arrival = None
    dropped = reports = 0
    deadline = time.monotonic() + args.seconds
    fd = os.open(args.device, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        import fcntl
        # EVIOCGID has the same 8-byte payload on both supported evdev ABIs.
        ioc_read = 0x40000000 if platform.system() == "FreeBSD" else 0x80000000
        identity = struct.unpack("@HHHH", fcntl.ioctl(fd, ioc_read | (8 << 16) | 0x4502, bytes(8)))
        device_id = dict(zip(("bus", "vendor", "product", "version"), identity))
        while (remaining := deadline - time.monotonic()) > 0:
            readable, _, _ = select.select([fd], [], [], remaining)
            if not readable:
                break
            try:
                raw = os.read(fd, event.size * 64)
            except BlockingIOError:
                continue
            arrived = time.monotonic_ns() / 1000
            if not raw or len(raw) % event.size:
                raise ValueError("evdev returned an incomplete event packet")
            for sec, usec, kind, code, _ in event.iter_unpack(raw):
                if kind != 0:  # EV_SYN
                    continue
                if code == 3:  # SYN_DROPPED
                    dropped += 1
                    previous = last_arrival = None
                    continue
                if code != 0:  # SYN_REPORT
                    continue
                stamp = sec * 1000000 + usec
                if previous is not None:
                    if stamp < previous:
                        raise ValueError("evdev event clock moved backwards")
                    intervals.append(stamp - previous)
                    arrivals.append(arrived - last_arrival)
                previous, last_arrival = stamp, arrived
                reports += 1
    finally:
        os.close(fd)
    result = {"version": 1, "kind": "evdev", "device": str(args.device), "device_id": device_id,
              "duration_seconds": args.seconds, "reports": reports, "sync_dropped": dropped,
              "report_interval_us": distribution(intervals),
              "arrival_interval_us": distribution(arrivals)}
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(f"Recorded {reports} HID reports and {dropped} synchronization drops in {args.output}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    capture = sub.add_parser("record")
    capture.add_argument("--target", choices=("native", "guest"), required=True)
    capture.add_argument("--workload", required=True)
    capture.add_argument("--settings", required=True, help="matching resolution, driver and test settings")
    capture.add_argument("--gpu-uuid", help="NVIDIA GPU measured when multiple GPUs are present")
    capture.add_argument("--output", type=Path, required=True)
    capture.add_argument("--frametimes", type=Path)
    capture.add_argument("--latency", type=Path)
    capture.add_argument("--latency-column", default="latency_us")
    capture.add_argument("--wakeup", type=Path, help="raw periodic timer delays from vmwake")
    capture.add_argument("--probe", type=Path)
    capture.add_argument("--fio", type=Path)
    capture.add_argument("--iperf", type=Path)
    capture.add_argument("--hid", type=Path, help="evdev timing report")
    capture.add_argument("--vr", type=Path, help="VR compositor JSON frame counts")
    hid = sub.add_parser("hid", help="capture physical or virtual evdev report cadence")
    hid.add_argument("device", type=Path)
    hid.add_argument("--seconds", type=float, default=30)
    hid.add_argument("--output", type=Path, required=True)
    vr = sub.add_parser("vr", help="capture active OpenVR compositor counters")
    vr.add_argument("--seconds", type=float, default=30)
    vr.add_argument("--output", type=Path, required=True)
    wake = sub.add_parser("wakeup", help="summarize timer delay without recording a host inventory")
    wake.add_argument("input", type=Path, help="raw vmwake JSON or Linux smoke serial log")
    wake.add_argument("--serial", action="store_true", help="read the Linux smoke result from a log")
    diff = sub.add_parser("compare")
    diff.add_argument("native", type=Path)
    diff.add_argument("guest", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "record":
            record(args)
        elif args.action == "hid":
            hid_timing(args)
        elif args.action == "vr":
            vr_capture(args)
        elif args.action == "wakeup":
            summary = smoke_wakeup(args.input) if args.serial else wakeup_summary(read_json(args.input))
            print(json.dumps({"wakeup_us": summary}, indent=2, allow_nan=False))
        else:
            compare(args)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"vmbench: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
