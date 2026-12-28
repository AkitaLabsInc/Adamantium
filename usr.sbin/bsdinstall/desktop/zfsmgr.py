# SPDX-License-Identifier: BSD-2-Clause
"""Read-only ZFS inventory and guarded pool, dataset and snapshot operations."""

from contextlib import contextmanager
import errno
import fcntl
import os
import re
import subprocess
import sys

ZPOOL = "/sbin/zpool"
ZFS = "/sbin/zfs"
SYSCTL = "/sbin/sysctl"
MOUNT = "/sbin/mount"
BECTL = "/sbin/bectl"
LOCK = "/var/run/adamantium-zfs.lock"
ENV = {"PATH": "/sbin:/bin:/usr/sbin:/usr/bin:/usr/local/sbin:/usr/local/bin",
       "HOME": "/root", "USER": "root", "LC_ALL": "C"}
NEW_COMPONENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:-]{0,62}")
COMPONENT = re.compile(r"[A-Za-z0-9_.: %\-]{1,255}")
POOL = re.compile(r"[A-Za-z][A-Za-z0-9_.: \-]{0,238}")
MAX_NAME = 256
MAX_DEPTH = 50
RESERVED_POOLS = frozenset(("mirror", "raidz", "draid", "anymirror", "anyraid"))
OPERATIONS = {
    "status": 0,
    "snapshot-create": 2,
    "snapshot-destroy": 1,
    "snapshot-rollback": 1,
    "dataset-create": 2,
    "dataset-destroy": 1,
    "scrub-start": 1,
    "scrub-stop": 1,
    "clear": 1,
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def command(*args, timeout=15):
    try:
        result = subprocess.run(args, cwd="/", env=ENV, text=True, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError(f"{args[0]}: {error}") from error
    if result.returncode:
        message = (result.stderr or result.stdout or f"exit status {result.returncode}").strip()
        raise ValueError(message or f"{args[0]} failed with status {result.returncode}")
    return result.stdout


def require_host_root():
    require(os.geteuid() == 0 and sys.platform.startswith("freebsd"), "requires root on Adamantium")
    require(command(SYSCTL, "-n", "security.jail.jailed", timeout=5).strip() == "0",
            "requires a host session")


@contextmanager
def locked():
    try:
        fd = os.open(LOCK, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    except OSError as error:
        raise ValueError(f"cannot open ZFS operation lock: {error}") from error
    with os.fdopen(fd, "r+") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            if error.errno in (errno.EACCES, errno.EAGAIN):
                raise ValueError("another ZFS operation is in progress") from error
            raise
        yield


def _number(value):
    return int(value) if value.isdigit() else None


def _valid_dataset(value):
    if not isinstance(value, str) or not 0 < len(value) < MAX_NAME:
        return False
    parts = value.split("/")
    if len(parts) > MAX_DEPTH or not _valid_pool(parts[0]):
        return False
    return all(COMPONENT.fullmatch(part) is not None and part not in (".", "..")
               for part in parts[1:])


def _valid_pool(value):
    return (isinstance(value, str) and POOL.fullmatch(value) is not None and
            value not in RESERVED_POOLS)


def _valid_snapshot(value):
    if (not isinstance(value, str) or len(value) >= MAX_NAME or
            value.count("@") != 1):
        return False
    dataset, name = value.split("@")
    return (_valid_dataset(dataset) and COMPONENT.fullmatch(name) is not None and
            name not in (".", ".."))


def parse_pool_list(text):
    pools = []
    for line in (text or "").splitlines():
        if not line.strip() or line == "no pools available":
            continue
        fields = line.split("\t")
        require(len(fields) == 8, "unexpected zpool list output")
        name, size, alloc, free, frag, cap, dedup, health = fields
        require(_valid_pool(name), "unexpected pool name in zpool list")
        pools.append({"name": name, "size": _number(size), "alloc": _number(alloc),
                      "free": _number(free), "frag": _number(frag), "cap": _number(cap),
                      "dedup": dedup, "health": health})
    return pools


def parse_pool_status(text):
    result = {}
    current = None
    for line in (text or "").splitlines():
        stripped = line.strip()
        if stripped.startswith("pool:"):
            current = stripped.partition(":")[2].strip()
            if _valid_pool(current):
                result[current] = {"state": "", "scan": "", "errors": ""}
        elif current in result:
            for key in ("state", "scan", "errors"):
                if stripped.startswith(key + ":"):
                    result[current][key] = stripped.partition(":")[2].strip()
                    break
    return result


def parse_datasets(text):
    datasets = []
    for line in (text or "").splitlines():
        if not line.strip() or line == "no datasets available":
            continue
        fields = line.split("\t")
        require(len(fields) == 11, "unexpected zfs list dataset output")
        (name, kind, used, avail, refer, mountpoint, compression, readonly,
         quota, origin, mounted) = fields
        require(_valid_dataset(name), "unexpected dataset name in zfs list")
        require(kind in ("filesystem", "volume"), "unexpected dataset type in zfs list")
        require(readonly in ("on", "off", "-"), "unexpected dataset readonly value")
        require(mounted in ("yes", "no", "-"), "unexpected dataset mounted value")
        datasets.append({"name": name, "pool": name.split("/", 1)[0], "type": kind,
                         "used": _number(used), "avail": _number(avail),
                         "refer": _number(refer), "mountpoint": mountpoint,
                         "compression": compression, "readonly": readonly == "on",
                         "quota": _number(quota), "origin": "" if origin == "-" else origin,
                         "mounted": mounted == "yes"})
    return datasets


def parse_snapshots(text):
    snapshots = []
    for line in (text or "").splitlines():
        if not line.strip() or line == "no datasets available":
            continue
        fields = line.split("\t")
        require(len(fields) == 4, "unexpected zfs list snapshot output")
        name, used, refer, creation = fields
        require(_valid_snapshot(name), "unexpected snapshot name in zfs list")
        dataset, snapshot = name.split("@")
        snapshots.append({"name": name, "dataset": dataset, "snapshot": snapshot,
                          "pool": dataset.split("/", 1)[0], "used": _number(used),
                          "refer": _number(refer),
                          "creation": _number(creation),
                          "creation_text": "" if creation.isdigit() else creation})
    return snapshots


def _root_dataset(timeout=5):
    # mount -p prints six fstab fields. A ZFS dataset can contain spaces.
    roots = []
    for row in command(MOUNT, "-p", timeout=timeout).splitlines():
        fields = row.rsplit(None, 5)
        if len(fields) == 6 and fields[1] == "/":
            roots.append((fields[0], fields[2]))
    require(len(roots) == 1, "Cannot identify the running root filesystem.")
    device, kind = roots[0]
    if kind != "zfs":
        return ""
    require(_valid_dataset(device), "Cannot identify the root ZFS dataset.")
    return device


def _boot_environments(timeout=5):
    try:
        text = command(BECTL, "list", "-H", timeout=timeout)
    except ValueError:
        return []
    entries = []
    for line in text.splitlines():
        fields = line.split("\t")
        if (len(fields) >= 3 and fields[0] and re.fullmatch(r"-|[NRT]+", fields[1])):
            entries.append({"name": fields[0], "flags": fields[1], "mount": fields[2]})
    return entries


def _be_datasets(root, datasets):
    if not root or root.count("/") < 2:
        return set()
    names = {row["name"] for row in datasets}
    parent = root.rsplit("/", 1)[0]
    result = {root, parent}
    result.update(name for name in names if name.startswith(parent + "/"))
    return result


def inside_boot_environment(name, root, datasets):
    return any(name == item or name.startswith(item + "/")
               for item in _be_datasets(root, datasets))


def _protected(root, datasets):
    names = {row["name"] for row in datasets}
    protected = set()
    if root and root in names:
        current = root
        protected.add(current)
        while "/" in current:
            current = current.rsplit("/", 1)[0]
            protected.add(current)
        protected.update(_be_datasets(root, datasets))
    return sorted(protected)


def _merge_pool_status(pools, parsed):
    for pool in pools:
        info = parsed.get(pool["name"], {})
        scan = info.get("scan", "")
        pool["state"] = info.get("state", "")
        pool["scan"] = scan
        pool["errors"] = info.get("errors", "")
        pool["scrub_active"] = "scrub in progress" in scan or "scrub paused" in scan
        pool["scrub_paused"] = "scrub paused" in scan
        pool["resilver_active"] = "resilver in progress" in scan


def probe(timeout=5):
    report = {"available": False, "error": "", "root": "", "boot_environments": [],
              "protected": [], "pools": [], "datasets": [], "snapshots": []}
    try:
        pools = parse_pool_list(command(
            ZPOOL, "list", "-Hp", "-o", "name,size,alloc,free,frag,cap,dedup,health",
            timeout=timeout))
        if not pools:
            report["available"] = True
            return report
        parsed = parse_pool_status(command(ZPOOL, "status", "-p", timeout=timeout))
        _merge_pool_status(pools, parsed)
        datasets = parse_datasets(command(
            ZFS, "list", "-Hp", "-t", "filesystem,volume",
            "-o", "name,type,used,avail,refer,mountpoint,compression,readonly,quota,origin,mounted",
            "-s", "name", timeout=timeout))
        snapshots = parse_snapshots(command(
            ZFS, "list", "-Hp", "-t", "snapshot", "-o", "name,used,refer,creation",
            "-s", "name", timeout=timeout))
        # Keep inventory and scrubs available if the mount table cannot be
        # verified. An unknown root must never look like a confirmed UFS root.
        try:
            root = _root_dataset(timeout)
            require(not root or any(row["name"] == root and row["type"] == "filesystem"
                                    for row in datasets), "Root dataset missing from inventory.")
        except ValueError:
            root = ""
            report["root_error"] = ("Cannot verify the root filesystem. "
                                    "Dataset changes and snapshot rollback are disabled.")
        report.update(available=True, root=root, boot_environments=_boot_environments(timeout),
                      protected=_protected(root, datasets), pools=pools,
                      datasets=datasets, snapshots=snapshots)
    except (OSError, ValueError) as error:
        report["error"] = str(error)
    return report


def status():
    report = probe()
    require(report["available"], report["error"] or "ZFS is unavailable")
    return report


def _pool(report, name):
    require(_valid_pool(name), "invalid pool name")
    for pool in report["pools"]:
        if pool["name"] == name:
            return pool
    raise ValueError(f"unknown pool '{name}'")


def _dataset(report, name):
    require(_valid_dataset(name), "invalid dataset name")
    for dataset in report["datasets"]:
        if dataset["name"] == name:
            return dataset
    raise ValueError(f"unknown dataset '{name}'")


def _snapshot(report, name):
    require(_valid_snapshot(name), "invalid snapshot name")
    for snapshot in report["snapshots"]:
        if snapshot["name"] == name:
            return snapshot
    raise ValueError(f"unknown snapshot '{name}'")


def _new_component(value, label):
    require(isinstance(value, str) and NEW_COMPONENT.fullmatch(value) is not None,
            f"invalid {label} name")
    return value


def _plan(report, operation, args):
    if operation in ("dataset-create", "dataset-destroy", "snapshot-rollback"):
        require(not report.get("root_error"), report.get("root_error"))
    if operation == "snapshot-create":
        dataset = _dataset(report, args[0])
        name = _new_component(args[1], "snapshot")
        snapshot = f"{dataset['name']}@{name}"
        require(_valid_snapshot(snapshot), "snapshot name is too long")
        require(not any(row["name"] == snapshot for row in report["snapshots"]),
                f"snapshot '{snapshot}' already exists")
        return (ZFS, "snapshot", snapshot), f"Created snapshot '{snapshot}'."
    if operation == "snapshot-destroy":
        snapshot = _snapshot(report, args[0])
        # zfs destroy interprets '%' in the suffix as a snapshot range.
        require("%" not in snapshot["snapshot"], "cannot destroy a snapshot range")
        clones = [row["name"] for row in report["datasets"]
                  if (row.get("origin") or "") == snapshot["name"]]
        require(not clones,
                f"snapshot '{snapshot['name']}' has dependent clone {clones[0] if clones else ''}")
        return (ZFS, "destroy", snapshot["name"]), f"Destroyed snapshot '{snapshot['name']}'."
    if operation == "snapshot-rollback":
        snapshot = _snapshot(report, args[0])
        _dataset(report, snapshot["dataset"])
        require(snapshot["dataset"] not in report.get("protected", []),
                f"refusing to roll back protected dataset '{snapshot['dataset']}'")
        return ((ZFS, "rollback", snapshot["name"]),
                f"Rolled back '{snapshot['dataset']}' to '{snapshot['name']}'.")
    if operation == "dataset-create":
        parent = _dataset(report, args[0])
        name = _new_component(args[1], "dataset")
        require(parent["type"] == "filesystem", "cannot create datasets inside a volume")
        require(not inside_boot_environment(parent["name"], report.get("root", ""),
                                            report["datasets"]),
                "cannot create datasets inside a boot environment")
        target = f"{parent['name']}/{name}"
        require(len(target) < MAX_NAME and target.count("/") < MAX_DEPTH,
                "dataset name is too long or too deep")
        known = ({row["name"] for row in report["datasets"]} |
                 {row["name"] for row in report["snapshots"]} |
                 {row["name"] for row in report["pools"]})
        require(target not in known and not any(item.startswith(target + "/") for item in known),
                f"dataset '{target}' already exists")
        return (ZFS, "create", target), f"Created dataset '{target}'."
    if operation == "dataset-destroy":
        dataset = _dataset(report, args[0])
        name = dataset["name"]
        require(name not in report.get("protected", []),
                f"refusing to destroy protected dataset '{name}'")
        require("/" in name, "cannot destroy a pool root dataset")
        require(not dataset.get("mounted"), f"dataset '{name}' is mounted")
        require(not any(row["name"].startswith(name + "/") for row in report["datasets"]),
                f"dataset '{name}' has child datasets")
        require(not any(row["dataset"] == name for row in report["snapshots"]),
                f"dataset '{name}' has snapshots")
        require(not any((row.get("origin") or "").startswith(name + "@")
                        for row in report["datasets"]),
                f"dataset '{name}' has dependent clones")
        return (ZFS, "destroy", name), f"Destroyed dataset '{name}'."
    if operation in ("scrub-start", "scrub-stop"):
        pool = _pool(report, args[0])
        if operation == "scrub-start":
            require(not pool.get("resilver_active"),
                    f"pool '{pool['name']}' is currently resilvering")
            require(not (pool["scrub_active"] and not pool["scrub_paused"]),
                    f"pool '{pool['name']}' is already scrubbing")
            return ((ZPOOL, "scrub", pool["name"]),
                    f"Started scrub on pool '{pool['name']}'.")
        require(pool["scrub_active"], f"pool '{pool['name']}' has no active scrub")
        return ((ZPOOL, "scrub", "-s", pool["name"]),
                f"Stopped scrub on pool '{pool['name']}'.")
    if operation == "clear":
        pool = _pool(report, args[0])
        return (ZPOOL, "clear", pool["name"]), f"Cleared errors on pool '{pool['name']}'."
    raise ValueError("unknown ZFS operation")


def manage(operation, args):
    require(operation in OPERATIONS, "unknown ZFS operation")
    count = OPERATIONS[operation]
    require(isinstance(args, (list, tuple)) and len(args) == count,
            f"{operation} expects {count} argument{'s' if count != 1 else ''}")
    args = list(args)
    if operation == "status":
        return status()
    require_host_root()
    with locked():
        report = status()
        command_args, message = _plan(report, operation, args)
        command(*command_args)
        updated = status()
        updated["message"] = message
        return updated


def _size(value):
    if value is None:
        return "—"
    units = ("B", "KiB", "MiB", "GiB", "TiB", "PiB")
    amount = float(value)
    unit = units[0]
    for unit in units:
        if amount < 1024 or unit == units[-1]:
            break
        amount /= 1024
    if unit == "B":
        return f"{int(amount)} B"
    return f"{amount:.1f} {unit}"


def _creation(snapshot):
    if snapshot.get("creation") is not None:
        from datetime import datetime
        return datetime.fromtimestamp(snapshot["creation"]).strftime("%Y-%m-%d %H:%M")
    return snapshot.get("creation_text") or "—"


def display(data):
    if not data.get("available"):
        print(f"ZFS unavailable: {data.get('error') or 'unknown error'}")
        return
    if data.get("message"):
        print(data["message"])
    if data.get("root_error"):
        print(data["root_error"])
    for pool in data.get("pools", []):
        text = (f"{pool['name']}  {pool['health']}  {pool['cap'] if pool['cap'] is not None else '—'}%  "
                f"{_size(pool['alloc'])} / {_size(pool['size'])} used  "
                f"{_size(pool['free'])} free  dedup {pool['dedup']}")
        print(text)
        if pool.get("scan"):
            print(f"  scan: {pool['scan']}")
        if pool.get("errors"):
            print(f"  errors: {pool['errors']}")
    if data.get("message"):
        return
    if not data.get("pools"):
        print("No ZFS pools imported")
    if data.get("datasets"):
        print("Datasets")
        for row in data["datasets"]:
            print(f"  {row['name']}  {row['type']}  used {_size(row['used'])}  "
                  f"avail {_size(row['avail'])}  {row['mountpoint']}  {row['compression']}")
    if data.get("snapshots"):
        print("Snapshots")
        for row in data["snapshots"]:
            print(f"  {row['name']}  {_size(row['used'])}  {_creation(row)}")
