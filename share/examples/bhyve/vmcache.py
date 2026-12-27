#!/usr/local/bin/python3
# SPDX-License-Identifier: BSD-2-Clause
"""Warm ZFS ARC with a bhyve disk's previously observed read working set."""

import argparse
import fcntl
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys
import time


MAGIC = b"BHYVEC01"
CHUNK = 1024 * 1024
COUNT = 16384
HEADER = struct.Struct("<8sQQQ")
ENTRY = struct.Struct("<QQ")
PROFILE_SIZE = HEADER.size + COUNT * ENTRY.size
ARC = "kstat.zfs.misc.arcstats."
VM = "vm.stats.vm."
PROFILE_GUESTS = Path("/var/run/bhyve-profile/guests")
MANAGER_PROFILE = Path("/var/run/vm-bhyve/profile.active")
MANAGER = "/usr/local/sbin/vm"


def size(value, *, guest=False):
    match = re.fullmatch(r"\+?(0X[0-9A-F]+|0[0-7]*|[1-9][0-9]*)([KMGTPE]?)(B?)",
                         value.strip().upper())
    if not match:
        raise ValueError(f"invalid byte size {value}")
    base = 16 if match[1].startswith("0X") else 8 if match[1].startswith("0") else 10
    number = int(match[1], base)
    # vm_parse_memsize interprets small unsuffixed guest capacities as MiB.
    if guest and not match[2] and not match[3] and number < CHUNK:
        return number * CHUNK
    return number << (10 * " KMGTPE".index(match[2] or " "))


def output(*command):
    return subprocess.check_output(command, text=True, stderr=subprocess.DEVNULL)


def counters(prefix, names):
    data = output("/sbin/sysctl", "-n", *(prefix + name for name in names))
    return dict(zip(names, map(int, data.split()), strict=True))


def memory_status():
    vm = counters(VM, ("v_page_size", "v_page_count",
                       "v_free_count", "v_inactive_count"))
    free = (vm["v_free_count"] + vm["v_inactive_count"]) * vm["v_page_size"]
    arc = counters(ARC, ("size", "c_min", "c_max", "mru_evictable_data",
                         "mru_evictable_metadata", "mfu_evictable_data",
                         "mfu_evictable_metadata", "hits", "misses"))
    evictable = sum(arc[name] for name in arc if "evictable" in name)
    evictable = min(evictable, max(0, arc["size"] - arc["c_min"]))
    available = min(free + evictable, vm["v_page_count"] * vm["v_page_size"])
    return available, arc


def read_config(path):
    config = {}
    with open(path, encoding="utf-8") as stream:
        for line in stream:
            line = line.rstrip("\r\n")
            if line and not line.startswith("#"):
                key, sep, value = line.partition("=")
                if not sep:
                    raise ValueError(f"invalid bhyve setting {line}")
                config[key] = value
    return config


def read_profile(fd, media_size):
    """Caller holds a shared lock, so bhyve cannot change the profile."""
    if os.fstat(fd).st_size != PROFILE_SIZE:
        raise ValueError("invalid cache profile size")
    raw = os.pread(fd, PROFILE_SIZE, 0)
    if len(raw) != PROFILE_SIZE:
        raise ValueError("incomplete cache profile")
    magic, disk_size, chunk_size, count = HEADER.unpack_from(raw)
    if (magic, disk_size, chunk_size, count) != (MAGIC, media_size, CHUNK, COUNT):
        raise ValueError("cache profile format or disk size changed")
    hot = {}
    for chunk, hits in ENTRY.iter_unpack(memoryview(raw)[HEADER.size:]):
        offset = chunk * CHUNK
        if hits and offset < media_size:
            hot[offset] = max(hot.get(offset, 0), hits)
    return sorted(hot, key=lambda offset: (-hot[offset], offset))


def disk_geometry(path, fd):
    st = os.fstat(fd)
    if stat.S_ISREG(st.st_mode):
        lines = output("/bin/df", "-P", "-T", path).splitlines()
        fields = lines[-1].split() if lines else []
        if len(fields) < 2 or fields[1] != "zfs":
            raise ValueError("backing file is outside ZFS")
        dataset = fields[0]
        media_size = st.st_size
        sector = 1
    elif stat.S_ISCHR(st.st_mode) and path.startswith("/dev/zvol/"):
        dataset = path.removeprefix("/dev/zvol/")
        fields = output("/usr/sbin/diskinfo", path).split()
        if len(fields) < 3:
            raise ValueError("missing zvol geometry")
        sector, media_size = int(fields[1]), int(fields[2])
    else:
        raise ValueError("cache warming requires a ZFS file or zvol")
    if output("/sbin/zfs", "get", "-H", "-o", "value",
              "primarycache", dataset).strip() != "all":
        raise ValueError(f"{dataset} does not cache data in ARC")
    if sector <= 0 or CHUNK % sector or media_size % sector:
        raise ValueError("incompatible backing store geometry")
    return media_size, sector


def latency_sensitive_vm():
    for marker in PROFILE_GUESTS.glob("*/active/latency-sensitive"):
        guest = marker.parent.parent
        try:
            fd = os.open(guest / "lock", os.O_RDONLY | os.O_NOFOLLOW |
                         os.O_NONBLOCK | os.O_CLOEXEC)
        except FileNotFoundError:
            continue
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                continue
            try:
                fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                # The runner or bhyve still owns the profile lock.
                if marker.is_file():
                    return guest.name
        finally:
            os.close(fd)
    return None


def gaming_workspace_marker():
    try:
        with MANAGER_PROFILE.open("rb") as marker:
            if marker.read(8) == b"gaming\n":
                info = os.fstat(marker.fileno())
                return info.st_ino, info.st_mtime_ns
    except OSError:
        pass
    return None


def gaming_workspace():
    if gaming_workspace_marker() is None:
        return None
    try:
        # The file names the last applied workspace. Ask the manager
        # whether its guests and devices are still active.
        status = subprocess.run([MANAGER, "profile", "status", "-T"], check=True,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=2, text=True)
    except (OSError, subprocess.SubprocessError):
        return None
    if "gaming\tActive" in status.stdout.splitlines():
        return "the Gaming workspace"
    return None


def warm_disk(path, profile_path, budget, needed, rate, *, initial_workspace):
    path = os.path.abspath(path)
    disk_fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        if stat.S_ISREG(os.fstat(disk_fd).st_mode):
            fcntl.flock(disk_fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        media_size, sector = disk_geometry(path, disk_fd)
        hint_fd = os.open(profile_path, os.O_RDONLY | os.O_NONBLOCK |
                          os.O_CLOEXEC | os.O_NOFOLLOW)
        try:
            if not stat.S_ISREG(os.fstat(hint_fd).st_mode):
                raise ValueError("cache profile is not a regular file")
            fcntl.flock(hint_fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            offsets = read_profile(hint_fd, media_size)
            warmed = 0
            next_check = 0
            ceiling = budget
            start = time.monotonic()
            for offset in offsets:
                try:
                    if warmed >= next_check:
                        guest = latency_sensitive_vm()
                        # The manager publishes its marker atomically. Yield
                        # to a new activation without running its status
                        # command under the memory admission lock.
                        if guest is None:
                            workspace = gaming_workspace_marker()
                            if workspace is not None and workspace != initial_workspace:
                                guest = "the Gaming workspace"
                        if guest is not None:
                            return warmed, guest
                        available, _ = memory_status()
                        ceiling = min(budget, warmed + max(0, available - needed))
                        next_check = warmed + 64 * CHUNK
                    length = min(CHUNK, media_size - offset, ceiling - warmed)
                    length -= length % sector
                    if length <= 0:
                        break
                    data = os.pread(disk_fd, length, offset)
                except (OSError, ValueError, subprocess.CalledProcessError) as error:
                    print(f"vmcache: {path}: {error}", file=sys.stderr)
                    break
                warmed += len(data)
                if len(data) != length:
                    break
                delay = warmed / rate - (time.monotonic() - start)
                if delay > 0:
                    time.sleep(delay)
            return warmed, None
        finally:
            os.close(hint_fd)
    finally:
        os.close(disk_fd)


def warm(args):
    config = read_config(args.config)
    guest_memory = size(config["memory.size"], guest=True)
    domain_memory = sum(size(value, guest=True) for key, value in config.items()
                        if re.fullmatch(r"domains\.[0-9]+\.size", key))
    guest_memory = max(guest_memory, domain_memory)
    reserve = size(config.get("memory.host_reserve", "4G"))
    display_memory = 0
    displays = set()
    for key, device in config.items():
        if (device not in ("ivshmem", "virtio-gpu") or
                not re.fullmatch(r"pci\.[0-9]+\.[0-9]+\.[0-9]+\.device", key)):
            continue
        prefix = key.removesuffix(".device")
        region = size(config.get(prefix + ".size", "64M"))
        if (device in displays or region < CHUNK or region > 512 * CHUNK or
                region & (region - 1)):
            raise ValueError(f"invalid {device} region")
        displays.add(device)
        display_memory += region
        if device == "virtio-gpu":
            renderer = config.get(prefix + ".renderer", "2d")
            resources = size(config.get(prefix + ".resource_memory", "2G" if renderer == "venus" else "256M"))
            maximum = (16 * 1024 if renderer == "venus" else 1024) * CHUNK
            if resources < 16 * CHUNK or resources > maximum or resources % 4096:
                raise ValueError("invalid virtio-gpu resource memory")
            if renderer == "venus":
                aperture = size(config.get(prefix + ".host_visible", "4G"))
                if aperture < 64 * CHUNK or aperture > 16 * 1024 * CHUNK or aperture & (aperture - 1):
                    raise ValueError("invalid virtio-gpu host-visible aperture")
            elif prefix + ".host_visible" in config:
                raise ValueError("host-visible aperture requires Venus")
            if renderer in ("virgl", "venus"):
                display_memory += resources + 16 * CHUNK + 64 * 1024
            elif renderer == "2d":
                display_memory += resources + min(region // 2, 3840 * 2160 * 4)
            else:
                raise ValueError("invalid virtio-gpu renderer")
    needed = guest_memory + reserve + display_memory
    initial_workspace = gaming_workspace_marker()
    interactive = latency_sensitive_vm() or gaming_workspace()
    if interactive is not None:
        print(f"Cache warming deferred while {interactive} is running.")
        return
    # Coordinate with bhyve's existing memory admission check.
    lock = os.open("/var/run/bhyve-memory.lock", os.O_RDWR | os.O_CREAT |
                   os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        available, arc = memory_status()
        remaining = min(args.budget, max(0, available - needed), arc["c_max"])
        warmed = 0
        for key, profile_path in config.items():
            if remaining <= 0:
                break
            if not key.endswith(".cache_profile"):
                continue
            prefix = key.removesuffix(".cache_profile")
            if config.get(prefix + ".nocache", "false").lower() in ("true", "on", "yes", "1"):
                continue
            path = config.get(prefix + ".path")
            if not path:
                continue
            try:
                count, interactive = warm_disk(path, profile_path, remaining, needed, args.rate,
                                               initial_workspace=initial_workspace)
            except (OSError, ValueError, subprocess.CalledProcessError) as error:
                print(f"vmcache: {path}: {error}", file=sys.stderr)
                continue
            warmed += count
            remaining -= count
            if interactive is not None:
                print(f"Remaining cache warming deferred while {interactive} is running.")
                break
        print(f"Pre-read {warmed // CHUNK} MiB of profiled ZFS guest storage.")
    finally:
        os.close(lock)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="display ARC and available host memory")
    prewarm = commands.add_parser("warm", help="warm disks in an expanded bhyve config")
    prewarm.add_argument("config")
    prewarm.add_argument("--budget", type=size, default=2 << 30)
    prewarm.add_argument("--rate", type=size, default=512 << 20,
                         help="maximum bytes per second (default 512M)")
    args = parser.parse_args()
    try:
        if args.command == "status":
            available, arc = memory_status()
            print(f"ARC resident: {arc['size'] // CHUNK} MiB")
            print(f"ARC maximum: {arc['c_max'] // CHUNK} MiB")
            print(f"Free and reclaimable host memory: {available // CHUNK} MiB")
            print(f"ARC hits: {arc['hits']}  misses: {arc['misses']}")
            # The guest lock tree is private to root. ARC statistics are
            # useful to desktop users without access to those profiles.
            if os.geteuid() == 0:
                interactive = latency_sensitive_vm() or gaming_workspace()
                if interactive is not None:
                    print(f"Cache warming deferred while {interactive} is running.")
        else:
            if args.rate <= 0:
                parser.error("rate must be positive")
            warm(args)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        print(f"vmcache: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
