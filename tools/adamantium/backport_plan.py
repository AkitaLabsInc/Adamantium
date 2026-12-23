#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Inventory the fork-only delta against a selected FreeBSD release tree."""

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from inventory import git, revision, ROOT


# These are proposed responsibility areas for the release review. A
# successful textual merge still needs the listed native regression.
AREAS = {
    "virtualization": {
        "reviewer": "virtualization and kernel maintainers",
        "tests": ["usr.sbin/bhyve/tests", "tools/regression/vmm"],
        "retire": "An equivalent upstream device or VMM interface passes the guest and recovery tests.",
    },
    "network": {
        "reviewer": "networking and wireless maintainers",
        "tests": ["tools/regression/net80211", "tools/regression/bsdinstall"],
        "retire": "Upstream radio, security and network functionality passes the same compatibility checks.",
    },
    "power-storage": {
        "reviewer": "kernel, storage and recovery maintainers",
        "tests": ["tools/regression/hibernate", "tools/regression/bsdinstall"],
        "retire": "Upstream suspend or storage changes preserve the verified update and device recovery contracts.",
    },
    "bluetooth-audio": {
        "reviewer": "peripheral and audio maintainers",
        "tests": ["tools/regression", "usr.sbin/bsdinstall/desktop"],
        "retire": "Native upstream protocol and audio support meets the peripheral interoperability checks.",
    },
    "desktop": {
        "reviewer": "desktop and management maintainers",
        "tests": ["usr.sbin/bsdinstall/desktop", "tools/regression/bsdinstall", "tools/adamantium"],
        "retire": "Move product policy to versioned, independently installable components where possible.",
    },
    "release": {
        "reviewer": "release and security maintainers",
        "tests": ["tools/regression/bsdinstall", "tools/adamantium", "release/tools/verify-desktop-iso.py"],
        "retire": "Use the upstream installer or build implementation once the offline and recovery tests pass.",
    },
    "kernel-compatibility": {
        "reviewer": "kernel and ABI maintainers",
        "tests": ["tests/sys", "tools/regression/vmm", "tools/regression/bsdinstall"],
        "retire": "An upstream fix or supported interface removes the local change without a regression.",
    },
}


def area(path):
    if path.startswith(("usr.sbin/bsdinstall/desktop/", "logos/", "tools/adamantium/")) or path in (
            "README.md", "ADAMANTIUM.md", "ADAMANIUM.md"):
        return "desktop"
    if (path.startswith(("sys/net80211/", "sys/compat/linuxkpi/", "usr.sbin/wpa/",
                         "contrib/wpa/", "sbin/ifconfig/", "sbin/dhclient/",
                         "usr.sbin/rtsold/", "tools/regression/net80211/"))
            or re.search(r"/(?:iwlwifi|rtw88|rtw89|ath|morse|sdio)/", path)):
        return "network"
    if (path.startswith(("sys/netgraph/bluetooth/", "usr.sbin/bluetooth/", "lib/libbluetooth/",
                         "contrib/liblc3/", "sys/dev/sound/"))
            or "leaudio" in path or "bluetooth" in path):
        return "bluetooth-audio"
    if (path.startswith(("tools/regression/hibernate/", "sys/dev/acpica/", "sys/amd64/acpica/",
                         "sys/dev/nvme/", "sys/dev/virtio/block/", "usr.sbin/zzz/",
                         "sys/kern/subr_power", "libexec/rc/rc.suspend", "libexec/rc/rc.resume"))
            or "hibernate" in path):
        return "power-storage"
    if (path.startswith(("usr.sbin/bhyve/", "usr.sbin/bhyvectl/", "sys/amd64/vmm/",
                         "sys/arm64/vmm/", "sys/dev/vmm/", "lib/libvmmapi/",
                         "share/examples/bhyve/", "tools/regression/vmm/"))
            or "vmm" in path):
        return "virtualization"
    if path.startswith(("usr.sbin/bsdinstall/", "release/", "stand/", "tools/build/",
                        "tools/regression/bsdinstall/", ".github/")):
        return "release"
    return "kernel-compatibility"


def delta(root, first, second):
    data = git(root, "diff", "--name-status", "--no-renames", "--no-ext-diff",
               "--no-textconv", "-z", first, second, "--")
    names = data.rstrip("\0").split("\0") if data else []
    if len(names) % 2:
        raise ValueError("invalid changed-path listing")
    return dict(zip(names[1::2], names[::2]))


def fork_patch(root, upstream, development):
    # A fixed diff format makes the binary-capable overlay reproducible.
    return git(root, "diff", "--binary", "--full-index", "--no-renames",
               "--no-ext-diff", "--no-textconv", "--no-color", "--src-prefix=a/",
               "--dst-prefix=b/", "--diff-algorithm=myers", upstream, development, "--", raw=True)


def isolated_merge(root, base, upstream, development):
    common_dir = Path(git(root, "rev-parse", "--git-common-dir").strip())
    if not common_dir.is_absolute():
        common_dir = (root / common_dir).resolve()
    with tempfile.TemporaryDirectory(prefix="adamantium-merge-") as directory:
        environment = os.environ.copy()
        for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"):
            environment.pop(key, None)
        environment.update(
            GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0",
            GIT_OBJECT_DIRECTORY=directory,
            GIT_ALTERNATE_OBJECT_DIRECTORIES=str(common_dir / "objects"),
            LC_ALL="C",
        )
        result = subprocess.run(
            ["git", "-c", "merge.conflictStyle=merge", "merge-tree", "--write-tree",
             "--name-only", "-z", "--no-messages", f"--merge-base={upstream}",
             base, development], cwd=root, env=environment, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, timeout=300, check=False)
        fields = result.stdout.decode("utf-8", "replace").rstrip("\0").split("\0")
        if result.returncode not in (0, 1) or not re.fullmatch(r"[0-9a-f]{40}", fields[0]):
            raise ValueError(f"isolated merge-tree failed with status {result.returncode}")
        conflicts = sorted(set(filter(None, fields[1:])))
        if bool(conflicts) != bool(result.returncode):
            raise ValueError("merge result lacks conflict paths")
        return {"exit_code": result.returncode, "tree": fields[0], "conflicts": conflicts}


def report(root, base, upstream, development):
    paths = delta(root, upstream, development)
    merged = isolated_merge(root, base, upstream, development)
    conflicts = set(merged["conflicts"])
    groups = Counter(area(path) for path in paths)
    conflict_groups = Counter(area(path) for path in conflicts)
    changes = []
    for path, action in sorted(paths.items()):
        changes.append({"path": path, "change": action, "area": area(path),
                        "merge": "conflict" if path in conflicts else "textual merge"})
    patches, merges = [], []
    for commit in git(root, "rev-list", "--reverse", f"{upstream}..{development}").splitlines():
        parents = git(root, "show", "-s", "--format=%P", commit).split()
        reason = git(root, "show", "-s", "--format=%s", commit).strip()
        if len(parents) != 1:
            merges.append({"commit": commit, "parents": parents, "reason": reason})
            continue
        affected = sorted(delta(root, parents[0], commit))
        areas = sorted({area(path) for path in affected})
        patches.append({"commit": commit, "reason": reason, "areas": areas,
                        "paths": affected, "conflict_paths": sorted(set(affected) & conflicts)})
    return {
        "version": 1, "base": base, "development_upstream": upstream, "development": development,
        "fork_patch_sha256": hashlib.sha256(fork_patch(root, upstream, development)).hexdigest(),
        "fork_paths": len(paths), "patches": patches, "merge_commits": merges,
        "review_areas": AREAS, "paths_by_area": dict(sorted(groups.items())),
        "conflicts_by_area": dict(sorted(conflict_groups.items())),
        "merge": merged, "changes": changes,
        "status": "conflicts" if conflicts else "textually merged, native build pending",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT)
    parser.add_argument("--base", default="refs/remotes/upstream/releng/15.2")
    parser.add_argument("--upstream", default="refs/remotes/upstream/main")
    parser.add_argument("--development", default="HEAD")
    args = parser.parse_args()
    root = args.source.resolve()
    refs = [revision(root, ref) for ref in (args.base, args.upstream, args.development)]
    if not all(refs):
        parser.error("all three refs must identify local commits")
    print(json.dumps(report(root, *refs), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
