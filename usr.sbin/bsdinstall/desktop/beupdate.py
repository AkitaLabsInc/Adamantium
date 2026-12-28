# SPDX-License-Identifier: BSD-2-Clause
"""Stage Ports updates on a shallow ZFS boot environment, with a one-boot trial."""

from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

BECTL = "/sbin/bectl"
ZFS = "/sbin/zfs"
RECEIPT = "org.adamantium:update"
# A prior version can still select a completed environment after a
# rollback. Both versions also serialize updates using the same lock.
LEGACY_RECEIPT = "org.adamanium:update"
UPDATE_LOCK = "/var/run/adamanium-update.lock"
NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,62}")
ENV = {"PATH": "/sbin:/bin:/usr/sbin:/usr/bin:/usr/local/sbin:/usr/local/bin",
       "HOME": "/root", "USER": "root", "LC_ALL": "C"}

# Run package scripts inside a transient jail with a restricted devfs. The
# installed system supplies the repository definitions, CA roots and keys.
UPGRADE = r"""set -efu
pkg=/usr/local/sbin/pkg-static
test -s /var/db/pkg/local.sqlite
test -x "$pkg"
ports=/usr/local/etc/adamantium/ports
if [ -d "$ports" ] || { [ -e /usr/local/bin/desktop-settings ] &&
    [ -e /usr/share/misc/adamantium-release ]; }; then
    test -s "$ports/FreeBSD.conf" || { echo 'Missing Workstation Ports configuration' >&2; exit 1; }
    set -- "$pkg" -R "$ports" -o IGNORE_OSVERSION=no -o IGNORE_OSMAJOR=no
    "$@" update -f -r FreeBSD-ports
    # The Ports catalogue also contains some kernel modules. Do not publish
    # the clone if dependency resolution changes those or the base system.
    before=$("$@" query -a '%n %v %C%{%Cn%| %}')
    packages=$(printf '%s\n' "$before" |
        awk '!/^FreeBSD-/ && $1 !~ /(^|-)kmod(-|$)/ && !/ kld( |$)/ { print $1 }')
    test -n "$packages"
    "$@" upgrade -U -y -r FreeBSD-ports -- $packages
    "$@" check -da
    after=$("$@" query -a '%n %v %C%{%Cn%| %}')
    protected() {
        printf '%s\n' "$1" |
            awk '/^FreeBSD-/ || $1 ~ /(^|-)kmod(-|$)/ || / kld( |$)/ { print $1, $2 }' | sort
    }
    test "$(protected "$before")" = "$(protected "$after")" ||
        { echo 'A package dependency changed the base system or kernel modules' >&2; exit 1; }
else
    # Core can use a dedicated signed repository, including offline installs.
    "$pkg" update -f
    "$pkg" upgrade -U -y
    "$pkg" check -da
fi
test -x /usr/local/sbin/adamantiumctl
test -x /usr/local/bin/python3
"""


def require(ok, message):
    if not ok:
        raise ValueError(message)


def run(*args, progress=False, quiet=False):
    return subprocess.run(args, check=True, env=ENV, cwd="/", text=True, stdin=subprocess.DEVNULL,
                          stderr=subprocess.PIPE if quiet else None,
                          stdout=sys.stderr if progress else subprocess.PIPE).stdout


def boot_state(output):
    entries = {}
    for row in output.splitlines():
        name, flags, mount, *_ = row.split("\t")
        require(name not in entries and re.fullmatch(r"-|[NRT]+", flags), "invalid bectl listing")
        entries[name] = {"flags": flags, "mount": mount}

    def role(flag):
        matches = [name for name, entry in entries.items() if flag in entry["flags"]]
        if not matches and flag == "T":
            return None
        require(len(matches) == 1, f"ambiguous boot environment flag {flag}")
        return matches[0]

    return dict(active=role("N"), default=role("R"), trial=role("T"), entries=entries)


def status():
    run(BECTL, "check")
    return boot_state(run(BECTL, "list", "-H"))


def filesystems():
    mounts = {}
    for row in run("/sbin/mount", "-p").splitlines():
        device, path, kind, *_ = row.split()
        if kind == "zfs" or path.startswith("/"):
            mounts[path] = (device, kind)
    return mounts


def root_dataset(state, mounts, recovery=False):
    require("/" in mounts, "cannot identify the running root")
    dataset, kind = mounts["/"]
    require(kind == "zfs" and "/" in dataset and dataset.rsplit("/", 1)[1] == state["active"],
            "running root is not the active ZFS boot environment")
    if recovery:
        return dataset
    # A shallow BE must own the package DB, boot files and software tree.
    for path, (_, fs) in mounts.items():
        # The installer's EFI system partition is mounted during multi-user
        # startup. It is deliberately absent from the package jail.
        if path == "/" or (path == "/boot/efi" and fs == "msdosfs"):
            continue
        for required in ("/boot", "/etc", "/usr/local", "/var/db/pkg", "/var/cache/pkg",
                         "/bin", "/sbin", "/lib", "/libexec", "/usr/bin", "/usr/sbin", "/usr/lib"):
            if (path == required or path.startswith(required + "/") or required.startswith(path + "/")):
                raise ValueError(f"shared system mount {path} cannot be updated transactionally")
    return dataset


def guid(dataset):
    value = run(ZFS, "get", "-Hp", "-o", "value", "guid", dataset).strip()
    require(value.isdecimal(), "could not verify boot environment identity")
    return value


def unmount(name, directory, dataset):
    # jail -c can leave mount.devfs in place after a successful command.
    # A failed command may already have removed it. Match both filesystems
    # before unmounting anything, and leave unrelated mounts alone.
    mounts = filesystems()
    require(mounts.get(str(directory)) == (dataset, "zfs"), "update root changed")
    dev = str(directory / "dev")
    if dev in mounts:
        require(mounts[dev] == ("devfs", "devfs"), "unexpected mount in the update jail")
        run("/sbin/umount", dev)
    # A dying jail can retain a vnode briefly. Retry BE_ERR_PATHBUSY from
    # libbe only while our original mount is still there. Never force it.
    for attempt in range(3):
        require(filesystems().get(str(directory)) == (dataset, "zfs"),
                f"mount changed during update, inspect {name} manually")
        try:
            run(BECTL, "unmount", name, quiet=True)
            return
        except subprocess.CalledProcessError as error:
            if error.returncode != 8 or attempt == 2:
                raise ValueError(f"cannot unmount {name} at {directory}: {error.stderr}") from error
            time.sleep(0.25)


@contextmanager
def mounted(name, dataset):
    # Never recursively delete a mountpoint, even if an unmount fails.
    directory = Path(tempfile.mkdtemp(prefix="adamantium-", dir="/var/run"))
    try:
        run(BECTL, "mount", name, str(directory))
        try:
            mounts = filesystems()
            require(mounts.get(str(directory)) == (dataset, "zfs") and
                    not any(p.startswith(str(directory) + "/") for p in mounts),
                    "unexpected dataset or child mount in the update root")
            yield directory
        finally:
            unmount(name, directory, dataset)
    finally:
        if not directory.is_mount():
            directory.rmdir()


def stage(name, state, root):
    old = state["active"]
    require(old == state["default"] and not state["trial"], "resolve the current boot change first")
    require(name not in state["entries"], "boot environment already exists")
    require(run(ZFS, "list", "-Hr", "-t", "filesystem", "-o", "name", root).splitlines() == [root],
            "only shallow boot environments are supported")
    packages = run("/usr/local/sbin/pkg-static", "query", "-a", "%n").splitlines()
    require(packages and not any(pkg.startswith("FreeBSD-") for pkg in packages),
            "staging requires a source-built base and a Ports package database")
    dataset = root.rsplit("/", 1)[0] + "/" + name
    source = guid(root)
    run(BECTL, "create", name)
    target = guid(dataset)
    require(source != target, "the update target must be a clone")
    with mounted(name, dataset) as directory:
        run("/usr/sbin/jail", "-c", f"path={directory}", "host.hostname=adamantium-update",
            "ip4=inherit", "ip6=inherit", "mount.devfs", "devfs_ruleset=4",
            "command=/bin/sh", "-c", UPGRADE, progress=True)
    current = status()
    require(current["active"] == current["default"] == old and not current["trial"] and
            current["entries"].get(name, {}).get("mount") == "-" and
            guid(root) == source and guid(dataset) == target,
            "boot environments changed during the update")
    # Publish only after every command and the unmount succeeded. Snapshots
    # or renamed/replaced BEs cannot reuse another target's receipt.
    record = f"1:{old}:{source}:{name}:{target}"
    run(ZFS, "set", f"{RECEIPT}={record}", f"{LEGACY_RECEIPT}={record}", dataset)


def update_receipt(dataset):
    """Read a local receipt, including environments staged by the old CLI."""
    records = {}
    output = run(ZFS, "get", "-H", "-o", "property,value,source",
                 f"{RECEIPT},{LEGACY_RECEIPT}", dataset)
    for line in output.splitlines():
        prop, value, origin = line.split("\t")
        require(prop in (RECEIPT, LEGACY_RECEIPT) and prop not in records,
                "unexpected update receipt")
        records[prop] = value if origin == "local" else None
    require(set(records) == {RECEIPT, LEGACY_RECEIPT}, "incomplete update receipt listing")
    current, previous = records[RECEIPT], records[LEGACY_RECEIPT]
    require(current or previous, "no completed update on this boot environment")
    require(current is None or previous is None or current == previous,
            "conflicting update receipts")
    return current if current is not None else previous


def transition(action, name, state, root):
    parent = root.rsplit("/", 1)[0]
    dataset = f"{parent}/{name}"
    require(name in state["entries"], "unknown boot environment")
    version, old, source, staged, target = update_receipt(dataset).split(":")
    require(version == "1" and staged == name and NAME.fullmatch(old) and old != name and
            old in state["entries"] and guid(f"{parent}/{old}") == source and guid(dataset) == target,
            "the update or recovery environment has changed")
    active, default, trial = state["active"], state["default"], state["trial"]
    if action == "trial":
        require(active == default == old and not trial and state["entries"][name]["mount"] == "-",
                "trial requires the original default and an unmounted update")
        run(BECTL, "activate", "-t", name)
    elif action == "confirm":
        require(active == name and default == old and not trial, "boot the staged trial before confirming")
        run(BECTL, "activate", name)
    elif action == "rollback":
        if trial == name and active == default == old:
            run(BECTL, "activate", "-T")
        else:
            require(active == name and default in (name, old) and not trial,
                    "unrelated boot change, refusing rollback")
            if default == name:
                run(BECTL, "activate", old)
    else:
        raise ValueError("unknown update action")


def update(action, name=None):
    require(os.geteuid() == 0 and sys.platform.startswith("freebsd"), "requires root on Adamantium")
    require(run("/sbin/sysctl", "-n", "security.jail.jailed").strip() == "0", "requires a host session")
    if action == "status":
        return status()
    require(name and NAME.fullmatch(name), "invalid boot environment name")
    with os.fdopen(os.open(UPDATE_LOCK, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
                           0o600), "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        state = status()
        require(NAME.fullmatch(state["active"]), "unsupported source boot environment name")
        root = root_dataset(state, filesystems(), recovery=action == "rollback")
        if action == "stage":
            stage(name, state, root)
        else:
            transition(action, name, state, root)
        return status()
