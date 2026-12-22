#!/usr/local/bin/python3 -I
# SPDX-License-Identifier: BSD-2-Clause
"""Opt-in, host-wide VirtIO balloon control for unwired desktop guests."""

import argparse
from dataclasses import dataclass
import fcntl
import json
import os
import re
import stat
import subprocess
import sys
import time

MIB = 1 << 20
CONFIG = "/etc/bhyve/balloon.json"
LOCK = "/var/run/desktop-vmpressure.lock"
CTL = "/usr/sbin/bhyvectl"
INTERVAL = 5
COOLDOWN = 60


def unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key in balloon configuration")
    return obj


def parse_config(data):
    def positive(value, maximum):
        return type(value) is int and 0 < value <= maximum

    config = json.loads(data, object_pairs_hook=unique_keys)
    if (not isinstance(config, dict) or set(config) != {"reserve_mib", "step_mib", "guests"}
            or not positive(config["reserve_mib"], 1 << 30)
            or not positive(config["step_mib"], 256)):
        raise ValueError("expected reserve_mib, step_mib (1-256) and guests")
    guests = config["guests"]
    if not isinstance(guests, dict) or not 1 <= len(guests) <= 64:
        raise ValueError("list between 1 and 64 guests")
    for name, limits in guests.items():
        if (not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", name)
                or not isinstance(limits, dict) or set(limits) != {"floor_mib", "limit_mib"}
                or not all(positive(v, 1 << 24) for v in limits.values())):
            raise ValueError("invalid VM name or missing positive floor_mib and limit_mib")
    return config


def read_config():
    directory = os.stat(os.path.dirname(CONFIG), follow_symlinks=False)
    if not stat.S_ISDIR(directory.st_mode) or directory.st_uid or directory.st_mode & 0o022:
        raise ValueError("unsafe balloon configuration directory")
    fd = os.open(CONFIG, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        meta = os.fstat(fd)
        if (not stat.S_ISREG(meta.st_mode) or meta.st_uid or meta.st_mode & 0o022
                or meta.st_size > 65536):
            raise ValueError("unsafe balloon configuration file")
        return parse_config(source.read(65537))


def command(*args):
    return subprocess.run(args, timeout=3, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, check=True, text=True).stdout


def counters(prefix, names):
    keys = [prefix + name for name in names.split()]
    values = command("/sbin/sysctl", "-n", *keys).split()
    if len(values) != len(keys) or not all(v.isdecimal() for v in values):
        raise ValueError("invalid host memory counters")
    return list(map(int, values))


def host_available():
    size, total, free, target, inactive = counters(
        "vm.stats.vm.v_", "page_size page_count free_count free_target inactive_count")
    if not size or not total or free + inactive > total or target > total:
        raise ValueError("inconsistent host memory counters")
    # Use bhyve's admission estimate, but preserve the page daemon's free target.
    available = max(0, free + inactive - target) * size
    try:
        arc, minimum, *evictable = counters("kstat.zfs.misc.arcstats.",
            "size c_min mru_evictable_data mru_evictable_metadata "
            "mfu_evictable_data mfu_evictable_metadata")
    except subprocess.CalledProcessError:
        pass  # No ZFS or an older ARC without evictable counters.
    else:
        if minimum:
            available += min(max(0, arc - minimum), sum(evictable))
    return min(available, size * total) // MIB


@dataclass(frozen=True)
class Sample:
    token: int
    target: int
    actual_bytes: int
    available: int
    capacity: int
    pressure: tuple


def parse_sample(output):
    values = {}
    for line in output.splitlines():
        key, sep, value = line.partition("=")
        if not sep or not value.isdecimal() or key in values:
            raise ValueError("invalid balloon output")
        values[key] = int(value)
    if values.get("balloon_enabled") != 1 or not values.get("balloon_sample"):
        raise ValueError("no active balloon statistics")
    if values["balloon_age_ms"] >= INTERVAL * 1000:
        raise ValueError("stale balloon report")
    capacity = values["balloon_capacity_bytes"]
    target = values["balloon_target_bytes"]
    actual = values["balloon_actual_bytes"]
    total = values["balloon_guest_total"]
    available = values["balloon_guest_available"]
    if not 0 < total <= capacity or available > total or actual > capacity or target >= capacity:
        raise ValueError("inconsistent guest memory counters")
    if target % MIB:
        raise ValueError("manual target is not in whole MiB")
    pressure = tuple(values.get("balloon_guest_" + field)
                     for field in ("oom_kills", "swap_out", "alloc_stalls"))
    return Sample(values["balloon_sample"], target // MIB, actual, available // MIB,
                  capacity // MIB, pressure)


@dataclass(frozen=True)
class Change:
    name: str
    sample: Sample
    target: int
    reason: str

    def apply(self):
        # A concurrent report, manual change or reset invalidates this request.
        command(CTL, "--vm=" + self.name, f"--set-balloon={self.target}M",
                f"--if-balloon-sample={self.sample.token}")


class Controller:
    def __init__(self, config):
        self.guests = config["guests"]
        self.reserve = config["reserve_mib"]
        self.step = config["step_mib"]
        self.previous = {}
        self.expected = {}
        self.paused = set()
        self.cooldown = {}
        self.last_change = {}

    def plan(self, host_mib, samples, now, preview=False):
        # Limit the entire host to one step each interval. Prefer guest
        # distress, then a host deficit, then returning surplus memory.
        candidates = []
        deficit = self.reserve - host_mib
        previous, self.previous = self.previous, samples
        for name, current in samples.items():
            limits = self.guests[name]
            target = current.target
            if self.expected.setdefault(name, target) != target:
                self.paused.add(name)
            cap = min(limits["limit_mib"], current.capacity // 2)
            if name in self.paused or target > cap:
                continue
            last = previous.get(name)
            if last and last.token == current.token:
                continue
            margin = current.available - limits["floor_mib"]
            if margin < 0 or (last and last.pressure != current.pressure):
                self.cooldown[name] = now + COOLDOWN
            if target and now < self.cooldown.get(name, 0):
                priority, delta, reason = 2, -min(target, self.step), "guest pressure"
            elif current.actual_bytes != target * MIB:
                continue  # Don't stack changes on a slow or unresponsive driver.
            elif deficit > 0 and margin > self.step and target < cap:
                if (None in current.pressure or (not last and not preview)
                        or now < self.cooldown.get(name, 0)):
                    continue
                delta = min(self.step, margin - self.step, cap - target, deficit)
                priority, reason = 1, "host below reserve"
            elif target and deficit <= -2 * self.step:
                priority, delta, reason = 0, -min(target, self.step), "host surplus"
            else:
                continue
            rank = (priority, -self.last_change.get(name, 0), margin if delta > 0 else -margin)
            candidates.append((rank, Change(name, current, target + delta, reason)))
        return max(candidates, key=lambda item: item[0])[1] if candidates else None

    def tick(self, preview=False):
        samples = {}
        for name in self.guests:
            if name in self.paused:
                continue
            try:
                samples[name] = parse_sample(command(CTL, "--vm=" + name, "--get-balloon"))
            except (KeyError, ValueError, subprocess.SubprocessError) as exc:
                if preview:
                    print(f"{name} skipped ({exc})")
        host = host_available()
        now = time.monotonic()
        paused = self.paused.copy()
        change = self.plan(host, samples, now, preview)
        for name in self.paused - paused:
            print(f"{name} target changed externally, paused until restart", flush=True)
        if preview:
            print(f"Host {host} MiB available, reserve {self.reserve} MiB")
            for name, sample in samples.items():
                print(f"{name} available {sample.available} MiB, balloon {sample.target} MiB")
            if not change:
                print("No change proposed")
        if change:
            if not preview:
                change.apply()
                self.expected[change.name] = change.target
                self.last_change[change.name] = now
            verb = "Would request" if preview else "Requested"
            print(f"{verb} {change.name} balloon {change.sample.target} -> "
                  f"{change.target} MiB ({change.reason})", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("check", "preview", "run"))
    args = parser.parse_args()
    if os.geteuid() != 0 or not sys.platform.startswith("freebsd"):
        parser.error("requires root on FreeBSD")
    controller = Controller(read_config())
    if args.mode == "check":
        return
    if args.mode == "preview":
        controller.tick(preview=True)
        return
    fd = os.open(LOCK, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    while True:
        try:
            controller.tick()
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            print(f"Balloon adjustment skipped ({exc})", file=sys.stderr, flush=True)
        time.sleep(INTERVAL)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"vmpressure: {exc}")
