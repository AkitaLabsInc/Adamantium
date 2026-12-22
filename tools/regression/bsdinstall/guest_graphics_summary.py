#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Check a complete CachyOS graphics run and optionally compare its p95 with another."""

import argparse
import json
import math
from pathlib import Path
import re

DEVICE = re.compile(r"^VULKAN_DEVICE type=(\d+) vendor=([0-9a-f]+) device=([0-9a-f]+) "
                    r"driver=(\d+) api=([\d.]+) name=(.+)$", re.M)
TIMING = re.compile(r"^VULKAN_FRAMES 32 640x360 submit_to_fence_ns p50=(\d+) p95=(\d+) p99=(\d+)$", re.M)
BOOT = re.compile(r"^Guest (reboot|shutdown) verified$", re.M)


def once(pattern, text):
    matches = re.findall(pattern, text, re.M)
    if len(matches) != 1:
        raise ValueError(f"expected one record matching {pattern}")
    return matches[0]


def read(path, *, hardware=False, proton=False, multilib=False):
    text = path.read_text(errors="replace").replace("\r", "")
    if BOOT.findall(text) != ["reboot", "shutdown"] or once(r"^__STATUS__(\d+)$", text) != "0":
        raise ValueError("expected a successful reboot and shutdown")
    runs = []
    chunks = BOOT.split(text)
    for index in (0, 2):
        chunk = chunks[index]
        once(r"^CACHY_COMPLETE$", chunk)
        # Boot diagnostics may repeat the serial tail. Only the workload
        # output following CACHY_COMPLETE is authoritative.
        chunk = chunk.split("CACHY_COMPLETE")[-1]
        kernel = once(r"^(\S+-cachyos)$", chunk)
        samples = int(once(r"^VULKAN_WAYLAND distinct_samples=(\d+)$", chunk))
        if samples < 3:
            raise ValueError("insufficient Wayland samples")
        versions = {name: once("^" + name + r" (\S+)$", chunk)
                    for name in ("vulkan-tools", "vulkan-icd-loader")}
        paths = ["linux"]
        if multilib or "VULKAN_ELF32" in chunk:
            once(r"^VULKAN_ELF32$", chunk)
            paths.append("linux32")
        for package in ("vulkan-swrast", "lib32-vulkan-icd-loader", "lib32-vulkan-swrast", "lib32-glibc"):
            values = set(re.findall("^" + package + r" (\S+)$", chunk, re.M))
            if len(values) > 1:
                raise ValueError(f"inconsistent {package} versions")
            if values:
                versions[package] = values.pop()
        if "linux32" in paths and "lib32-vulkan-icd-loader" not in versions:
            raise ValueError("missing 32-bit Vulkan loader version")
        if proton or "PROTON_VULKAN_PASSED" in chunk or "STEAM_OFFLINE_EXIT" in chunk:
            once(r"^STEAM_ELF32_LOADED$", chunk)
            once(r"^PROTON_VULKAN_PASSED$", chunk)
            versions["steam"] = once(r"^steam (\S+)$", chunk)
            versions["client_sha256"] = once(r"^([a-f0-9]{64})  steam$", chunk)
            versions["proton"] = once(r"^\d+ (\S+)$", chunk)
            versions["wine"] = once(r"^wine-(\S+)$", chunk)
            paths.append("proton")
        client_exit = None
        if "STEAM_OFFLINE_EXIT" in chunk:
            client_exit = int(once(r"^STEAM_OFFLINE_EXIT (\d+)$", chunk))
        devices, times = DEVICE.findall(chunk), TIMING.findall(chunk)
        if len(devices) != len(paths) or len(times) != len(paths):
            raise ValueError("expected one device and one timing per workload")
        workloads = {}
        for name, device, timing in zip(paths, devices, times):
            kind, vendor, model, driver, api, label = device
            if hardware and kind not in ("1", "2", "3"):
                raise ValueError(f"non-CPU graphics required for {name}")
            p50, p95, p99 = map(int, timing)
            if not 0 < p50 <= p95 <= p99:
                raise ValueError("invalid timing percentiles")
            workloads[name] = dict(type=int(kind), vendor=vendor, device=model, driver=driver,
                                   api=api, name=label, p50=p50, p95=p95, p99=p99)
        runs.append(dict(boot=chunks[index + 1], kernel=kernel, packages=versions,
                         distinct_samples=samples, steam_offline_exit=client_exit, submit_to_fence_ns=workloads))
    if any(runs[0][key] != runs[1][key] for key in ("packages", "kernel")):
        raise ValueError("guest versions changed across reboot")
    for path, device in runs[0]["submit_to_fence_ns"].items():
        peer = runs[1]["submit_to_fence_ns"].get(path, {})
        if any(device[key] != peer.get(key) for key in ("vendor", "device", "driver", "type", "api", "name")):
            raise ValueError("device or driver changed across reboot")
    if runs[0]["submit_to_fence_ns"].keys() != runs[1]["submit_to_fence_ns"].keys():
        raise ValueError("workloads changed across reboot")
    return runs


def compare(previous, current, limit):
    if not math.isfinite(limit) or limit < 0:
        raise ValueError("invalid p95 increase limit")
    failures = []
    for before, after in zip(previous, current):
        old, new = before["submit_to_fence_ns"], after["submit_to_fence_ns"]
        if set(old) != set(new):
            raise ValueError("different workloads")
        for name in new:
            if any(old[name][k] != new[name][k] for k in ("type", "vendor", "device")):
                raise ValueError("different graphics devices")
            change = (new[name]["p95"] / old[name]["p95"] - 1) * 100
            new[name]["p95_change_percent"] = round(change, 2)
            if new[name]["p95"] * 100 > old[name]["p95"] * (100 + limit):
                failures.append(f"{after['boot']} {name} p95 increased by {change:.2f}%")
    return failures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path)
    parser.add_argument("--hardware", action="store_true", help="reject CPU and unknown device types")
    parser.add_argument("--proton", action="store_true", help="require both Windows runs")
    parser.add_argument("--multilib", action="store_true", help="require 32-bit Linux readback on both boots")
    parser.add_argument("--require-steam-exit-zero", action="store_true",
                        help="require the offline Steam client version query to exit successfully on both boots")
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--max-p95-increase", type=float, metavar="PERCENT")
    args = parser.parse_args()
    if bool(args.baseline) != (args.max_p95_increase is not None):
        parser.error("supply --baseline and --max-p95-increase together")
    try:
        required = dict(hardware=args.hardware, proton=args.proton, multilib=args.multilib)
        current = read(args.log, **required)
        failures = []
        if args.baseline:
            failures = compare(read(args.baseline, **required), current, args.max_p95_increase)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    if args.require_steam_exit_zero and any(run["steam_offline_exit"] != 0 for run in current):
        failures.append("Steam client query failed or was unavailable")
    print(json.dumps(current, indent=2))
    if failures:
        raise SystemExit("\n".join(failures))


if __name__ == "__main__":
    main()
