#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Read-only source, build and asset inventory for Adamantium (P0.01)."""

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import stat
import subprocess
import sys
from urllib.parse import urlsplit
from zipfile import BadZipFile, ZipFile


ROOT = Path(__file__).resolve().parents[2]
UPSTREAM = "refs/remotes/upstream/main"
CANDIDATE = "refs/remotes/upstream/releng/15.2"
SOURCE_REQUIRED = ("Makefile", "sys/conf/newvers.sh", "stand/lua/loader.lua",
                   "usr.sbin/bhyve", "release/Makefile")
MANAGER_REQUIRED = ("Makefile", "vm", "lib/vm-native")
ENTRY_POINTS = (
    "tools/build/make.py", "Makefile", "Makefile.inc1", "release/Makefile",
    "release/release.sh", "release/amd64/mkisoimages.sh",
    "release/tools/fetch-desktop-firmware.py", "release/tools/stage-desktop-firmware.py",
    "release/tools/verify-desktop-iso.py", "usr.sbin/bsdinstall/scripts/auto",
    "usr.sbin/bsdinstall/desktop/setup.sh", "tools/regression/bsdinstall/core_profile.py",
    "tools/regression/bsdinstall/loader_theme.py", "logos/build.py",
    "tools/regression/vmm/linux-smoke/make-image.sh",
)
OVERLAYS = ("usr.sbin/bsdinstall/desktop", "usr.sbin/bsdinstall/scripts",
            "share/examples/bhyve", "release/tools", "logos", "tools/adamantium",
            "tools/regression/bsdinstall", "tools/regression/vmm")
KIT_FILES = ("backlog.json", "ROADMAP.md", "tools/ready.py")
SHA256 = re.compile(r"[0-9a-f]{64}")
BRAND_ASSETS = {"Adamantium-" + name for name in (
    "Architectural-A-Hypervisor-Logo.png", "Boot-Screen.ans", "Boot-Screen.png",
    "Boot.txt", "Loader.zip", "Logo-Kit.zip", "Logo.svg")} | {"adamantium.png", "adamantium-hidpi.png"}


def git(root, *args, optional=False, raw=False):
    # Status need not refresh the index on disk. Disable configured
    # filesystem monitors and external diffs during discovery.
    environment = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"):
        environment.pop(key, None)
    environment.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", LC_ALL="C")
    result = subprocess.run(
        ["git", "--no-pager", "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false", *args],
        cwd=root, env=environment, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        timeout=90, encoding=None if raw else "utf-8",
        errors=None if raw else "replace", check=False)
    if result.returncode:
        if optional:
            return None
        raise ValueError(f"git {args[0]} exited with status {result.returncode}")
    return result.stdout


def revision(root, ref):
    value = git(root, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}", optional=True)
    return value.strip() if value else None


def public_remote(value):
    if not value:
        return None
    value = value.strip()
    # Export public repository identifiers only. Never include embedded
    # credentials, query strings, local filesystem paths or private remotes.
    match = re.fullmatch(r"(?:[^@]+@)?(github\.com|git\.freebsd\.org):(.+)", value)
    if match:
        host, path = match.groups()
    else:
        try:
            parsed = urlsplit(value)
            host, path = parsed.hostname, parsed.path.lstrip("/")
        except ValueError:
            return "configured (redacted)"
    path = path.removesuffix(".git")
    if ((host == "github.com" and path in ("freebsd/freebsd-src",
                                         "AkitaLabsInc/Adamantium",
                                         "sh4un-dot-com/freebsd-src", "sh4un-dot-com/vm-bhyve"))
            or (host == "git.freebsd.org" and path == "src")):
        return f"{host}/{path}"
    return "configured (redacted)"


def digest_file(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def dirty_files(root):
    entries = git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all",
                  "--no-renames").split("\0")
    changes = []
    for entry in filter(None, entries):
        status, name = entry[:2], entry[3:]
        path = root / name
        digest = None
        if path.is_symlink():
            digest = hashlib.sha256(os.fsencode(os.readlink(path))).hexdigest()
        elif path.is_file():
            digest = digest_file(path)
        # Include staged object IDs as well as working-file contents.
        index = git(root, "--literal-pathspecs", "ls-files", "--stage", "-z", "--", name)
        changes.append({"path": name, "status": status, "sha256": digest,
                        "index": [row.split("\t", 1)[0] for row in index.split("\0") if row]})
    return sorted(changes, key=lambda entry: entry["path"])


def source_version(text):
    result = {}
    for key in ("REVISION", "BRANCH"):
        match = re.search(r'^' + key + r'="([^"\n]+)"$', text, re.M)
        if match:
            result[key.lower()] = match[1]
    return result


def repository(root, required, upstream=None):
    missing = [name for name in required if not (root / name).exists()]
    if missing:
        return {"available": False, "missing": missing}
    try:
        top = git(root, "rev-parse", "--show-toplevel", optional=True)
        if not top or Path(top.rstrip("\n")).resolve() != root.resolve():
            return {"available": False, "missing": ["independent git checkout"]}
        head = revision(root, "HEAD")
        if not head:
            return {"available": False, "missing": ["HEAD commit"]}
        branch = git(root, "symbolic-ref", "--quiet", "--short", "HEAD", optional=True)
        changes = dirty_files(root)
        fingerprint = hashlib.sha256(
            json.dumps([head, changes], sort_keys=True, ensure_ascii=True).encode()).hexdigest()
        info = {
            "available": True, "head": head, "branch": branch.strip() if branch else None,
            "working_tree_sha256": fingerprint, "dirty": changes,
            "origin": public_remote(git(root, "config", "--get", "remote.origin.url", optional=True)),
            "tracked_files": len(git(root, "ls-files", "-z").split("\0")) - 1,
        }
        if upstream:
            commit = revision(root, upstream)
            base = git(root, "merge-base", head, commit, optional=True) if commit else None
            base = base.strip() if base else None
            names = git(root, "diff", "--no-ext-diff", "--no-textconv", "--name-only", "-z",
                        base, head, "--") if base else ""
            paths = sorted(filter(None, names.split("\0")))
            info["upstream"] = {
                "remote": public_remote(git(root, "config", "--get", "remote.upstream.url", optional=True)),
                "local_ref": upstream, "commit": commit, "merge_base": base,
                "fork_commits": int(git(root, "rev-list", "--count", f"{base}..{head}")) if base else None,
                "fork_commit_ids": git(root, "rev-list", "--reverse", f"{base}..{head}").splitlines()
                    if base else [],
                "changed_paths": paths,
                "changed_by_tree": dict(sorted(Counter(p.split("/", 1)[0] for p in paths).items())),
            }
        return info
    except (OSError, ValueError, subprocess.SubprocessError):
        # Command errors can contain private paths or remote credentials.
        return {"available": False, "missing": ["readable repository state"]}


def relative_asset(name):
    path = PurePosixPath(name)
    if (not name or "\\" in name or path.is_absolute() or ".." in path.parts
            or str(path) != name or "\0" in name):
        raise ValueError("invalid asset path")
    return path


def manifest(text):
    records = {}
    for line in text.splitlines():
        digest, name = line.split("  ", 1)
        relative_asset(name)
        if not SHA256.fullmatch(digest) or name in records:
            raise ValueError("invalid checksum record")
        records[name] = digest
    if not records:
        raise ValueError("empty checksum manifest")
    return records


def archive_check(path):
    # Inspect data in memory. No extraction, installation, symlink following
    # or execution of supplied ZIP contents occurs.
    with ZipFile(path) as archive:
        files = {}
        names = set()
        infos = archive.infolist()
        if len(infos) > 500 or sum(i.file_size for i in infos) > 64 * 1024 * 1024:
            raise ValueError("asset archive exceeds inventory limits")
        for info in infos:
            name = info.filename.rstrip("/") if info.is_dir() else info.filename
            relative_asset(name)
            if name in names or stat.S_ISLNK(info.external_attr >> 16):
                raise ValueError("duplicate or linked asset")
            names.add(name)
            if not info.is_dir():
                # ZipFile.read also verifies the stored CRC.
                files[name] = archive.read(info)
        manifests = [name for name in files if name.endswith("/SHA256SUMS")]
        if len(manifests) != 1:
            raise ValueError("expected one internal checksum manifest")
        checksum_name = manifests[0]
        parent = checksum_name.rsplit("/", 1)[0] + "/"
        expected = {parent + name: digest for name, digest in
                    manifest(files[checksum_name].decode("utf-8")).items()}
        if set(expected) != set(files) - {checksum_name}:
            raise ValueError("archive checksum coverage differs from contents")
        for name, digest in expected.items():
            if hashlib.sha256(files[name]).hexdigest() != digest:
                raise ValueError("archive checksum mismatch")
        return {"files": len(expected), "checksums": "matched", "members": sorted(files)}


def artwork(root):
    directory = root / "logos"
    checksum_file = directory / "SHA256SUMS"
    if not checksum_file.is_file():
        return {"status": "missing", "missing": ["logos/SHA256SUMS"]}
    items, errors = {}, []
    try:
        records = manifest(checksum_file.read_text(encoding="utf-8"))
        if not BRAND_ASSETS <= set(records):
            raise ValueError("incomplete logo manifest")
    except (OSError, ValueError):
        return {"status": "failed", "errors": ["invalid logo manifest"]}
    for name, expected in records.items():
        path = directory / name
        try:
            if (not path.is_file() or path.is_symlink()
                    or not path.resolve().is_relative_to(directory.resolve())):
                raise ValueError("missing or linked asset")
            actual = digest_file(path)
            if actual != expected:
                raise ValueError("checksum mismatch")
            item = {"sha256": actual, "bytes": path.stat().st_size}
            if path.suffix == ".zip":
                item["archive"] = archive_check(path)
            items[name] = item
        except (OSError, ValueError, BadZipFile, RuntimeError) as error:
            # Keep paths repository-relative and omit exception text with
            # accidental private path data.
            errors.append({"path": name, "error": type(error).__name__})
    return {"status": "failed" if errors else "matched", "assets": items, "errors": errors}


def tool_versions():
    result = {}
    for name in ("git", "python3", "cc", "clang", "ld.lld", "bmake", "make", "lua",
                 "rsvg-convert", "qemu-system-x86_64", "qemu-img", "xorriso", "zstd"):
        path = shutil.which(name)
        entry = {"available": path is not None, "version": None}
        result[name] = entry
        if not path or not Path(path).is_absolute():
            continue
        flags = {"bmake": ["-r", "-f", "/dev/null", "-V", "MAKE_VERSION"],
                 "xorriso": ["-version"], "lua": ["-v"]}.get(name, ["--version"])
        try:
            command = subprocess.run([path, *flags], cwd="/", text=True, errors="replace",
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     timeout=5, check=False)
            # Retain version numbers and omit paths, user names and vendor
            # build detail that can include machine-local information.
            version = re.search(r"\b(?:\d{4,8}|\d+\.\d+(?:\.\d+)*)(?:[-+][\w.]+)?\b",
                                command.stdout)
            if command.returncode == 0 and version:
                entry["version"] = version[0]
        except (OSError, subprocess.SubprocessError):
            pass
    return result


def linux_topology():
    fields = {"Architecture", "Model name", "Socket(s)", "Core(s) per socket",
              "Thread(s) per core", "CPU(s)", "NUMA node(s)", "Virtualization"}
    try:
        result = subprocess.run(["lscpu", "--json"], cwd="/", text=True, check=True,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5,
                                env=dict(os.environ, LC_ALL="C"))
        rows = json.loads(result.stdout)["lscpu"]
        return {row["field"].rstrip(":"): row["data"] for row in rows
                if row["field"].rstrip(":") in fields}
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return {}


def build_host():
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        size = os.sysconf("SC_PAGE_SIZE")
        memory_mib = (pages * size) // (1024 * 1024) if pages > 0 and size > 0 else None
    except (AttributeError, OSError, ValueError):
        memory_mib = None
    distro = None
    if platform.system() == "Linux":
        try:
            distro = platform.freedesktop_os_release().get("ID")
        except OSError:
            pass
    return {"system": platform.system(), "release": platform.release(),
            "architecture": platform.machine(), "distribution": distro,
            "logical_cpus": os.cpu_count(), "memory_mib": memory_mib,
            "kvm_access": os.access("/dev/kvm", os.R_OK | os.W_OK),
            "python": platform.python_version(), "tools": tool_versions(),
            "cpu_topology": linux_topology() if platform.system() == "Linux" else {},
            "target": "FreeBSD amd64 UEFI", "physical_qualification": "unverified"}


def collect(root, manager, kit=None):
    source = repository(root, SOURCE_REQUIRED, UPSTREAM)
    companion = repository(manager, MANAGER_REQUIRED)
    inputs = []
    if not source["available"]:
        inputs.append("FreeBSD source checkout")
    if not companion["available"]:
        inputs.append("vm-bhyve checkout")
    kit = kit or root
    kit_missing = [name for name in KIT_FILES if not (kit / name).is_file()]
    if kit_missing:
        inputs.append("shared engineering kit and tracker")
    report = {"version": 1, "task": "P0.01", "source": source, "manager": companion,
              "kit": {"available": not kit_missing, "missing": kit_missing},
              "build_host": build_host(), "artwork": artwork(root)}
    if source["available"]:
        source["version"] = source_version((root / "sys/conf/newvers.sh").read_text())
        candidate = revision(root, CANDIDATE)
        candidate_version = git(root, "show", candidate + ":sys/conf/newvers.sh",
                                optional=True) if candidate else None
        source["candidate"] = {"local_ref": CANDIDATE, "commit": candidate,
                               "version": source_version(candidate_version or ""),
                               "status": "candidate, release pin pending"}
        if not candidate:
            inputs.append("local releng/15.2 reference")
        source["entry_points"] = [name for name in ENTRY_POINTS if (root / name).is_file()]
        source["overlays"] = [name for name in OVERLAYS if (root / name).is_dir()]
        source["ci"] = sorted(str(p.relative_to(root)) for p in (root / ".github/workflows").glob("*.yml"))
        source["instructions"] = sorted(filter(None, git(
            root, "ls-files", "-z", "--", "AGENTS.md", ":(glob)**/AGENTS.md").split("\0")))
        if (root / "AGENTS.md").is_file() and "AGENTS.md" not in source["instructions"]:
            source["instructions"].insert(0, "AGENTS.md")
        source["ancestor_instruction_levels"] = [
            level for level, parent in enumerate(root.parents, 1) if (parent / "AGENTS.md").is_file()
        ]
        inputs.extend("applicable " + name for name in ENTRY_POINTS if not (root / name).is_file())
    # P0.02 through P0.08 record and qualify these inputs. Presence of a
    # working tree, toolchain binary or prior ISO does not establish a pin.
    inputs.extend(("approved upstream and Ports manifest", "reference FreeBSD hardware",
                   "matched native/bhyve measurements", "independent review"))
    if report["artwork"]["status"] != "matched":
        inputs.append("verified artwork archives")
    report["unresolved_inputs"] = inputs
    report["status"] = ("collected" if source["available"] and report["artwork"]["status"] != "failed"
                        else "incomplete")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT)
    parser.add_argument("--manager", type=Path, help="path to the companion checkout")
    parser.add_argument("--kit", type=Path, help="path to the supplied engineering kit, if available")
    args = parser.parse_args()
    root = args.source.resolve()
    manager = args.manager.resolve() if args.manager else root.parent / "vm-bhyve"
    try:
        report = collect(root, manager, args.kit.resolve() if args.kit else None)
    except (OSError, ValueError, subprocess.SubprocessError):
        report = {"version": 1, "task": "P0.01", "status": "incomplete",
                  "unresolved_inputs": ["readable inventory inputs"]}
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "collected" else 1


if __name__ == "__main__":
    sys.exit(main())
