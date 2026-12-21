#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Fetch the official Ports firmware packages for an offline desktop image."""

import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
import urllib.parse
import urllib.request


def package_digest(data, expected):
    if re.fullmatch(r"[0-9a-f]{64}", expected):
        return hashlib.sha256(data).hexdigest()
    # pkg's type 2 is BLAKE2b with its little-endian z-base-32 encoding.
    if expected.startswith("2$"):
        alphabet = "ybndrfg8ejkmcpqxot1uwisza345h769"
        value = int.from_bytes(hashlib.blake2b(data).digest(), "little")
        return "2$" + "".join(alphabet[(value >> shift) & 31] for shift in range(0, 512, 5))
    raise ValueError("Unsupported repository package digest")


def download(url, target, expected=None):
    if expected and target.is_file() and package_digest(target.read_bytes(), expected) == expected:
        return
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as temporary:
        path = Path(temporary.name)
        try:
            with urllib.request.urlopen(url, timeout=90) as response:
                while chunk := response.read(1024 * 1024):
                    temporary.write(chunk)
            temporary.close()
            if expected and package_digest(path.read_bytes(), expected) != expected:
                raise ValueError(f"Package checksum failed for {target.name}")
            path.replace(target)
        finally:
            path.unlink(missing_ok=True)


def fetch(args):
    if not re.fullmatch(r"FreeBSD:\d+:amd64", args.abi):
        raise ValueError("Use the matching FreeBSD amd64 Ports ABI")
    args.directory.mkdir(parents=True, exist_ok=True)
    repository = f"https://pkg.freebsd.org/{args.abi}/{args.branch}/"
    metadata = args.directory / "packagesite.pkg"
    if not args.cached_metadata:
        download(repository + "packagesite.pkg", metadata)
    contents = subprocess.check_output(["bsdtar", "-xOf", str(metadata), "packagesite.yaml"], text=True)
    packages = {entry["name"]: entry for line in contents.splitlines() if (entry := json.loads(line))}
    firmware = {name for name in packages if name.startswith("wifi-firmware-")}
    # The release meta-package supplies the supported installer drivers.
    # Include the additional radio-specific leaves without downloading
    # monolithic packages that duplicate the individual firmware families.
    selected = {"pkg", "ca_root_nss", "iwmbt-firmware", "wifi-firmware-kmod-release"}
    selected.update(name for name in firmware if not packages[name].get("deps") and
                    not any(other.startswith(name + "-") for other in firmware))
    pending = list(selected)
    while pending:
        name = pending.pop()
        for dependency in packages[name].get("deps", {}):
            if dependency not in selected:
                selected.add(dependency)
                pending.append(dependency)

    def one(name):
        entry = packages[name]
        filename = f"{name}-{entry['version']}.pkg"
        if not re.fullmatch(r"[A-Za-z0-9_.+,~-]+\.pkg", filename):
            raise ValueError(f"Invalid package name {filename}")
        relative = entry["path"]
        if not relative.startswith("All/") or ".." in Path(relative).parts:
            raise ValueError(f"Invalid package path {relative}")
        target = args.directory / filename
        download(repository + urllib.parse.quote(relative, safe="/:~$"), target, entry["sum"])
        print(f"{name} {entry['version']} verified", flush=True)
        return {"name": name, "version": entry["version"], "file": filename,
                "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
                "dependencies": sorted(entry.get("deps", {}))}

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        records = list(pool.map(one, sorted(selected)))
    (args.directory / "packages.json").write_text(json.dumps(
        {"version": 1, "repository": repository, "abi": args.abi, "packages": records}, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--abi", required=True, help="e.g. FreeBSD:16:amd64")
    parser.add_argument("--branch", choices=("latest", "quarterly"), default="latest")
    parser.add_argument("--cached-metadata", action="store_true")
    fetch(parser.parse_args())


if __name__ == "__main__":
    main()
