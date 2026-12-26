#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Fetch the official Ports firmware packages for an offline desktop image."""

import argparse
import concurrent.futures
from contextlib import contextmanager
import datetime
import fcntl
import email.utils
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request


REQUEST_LOCK = threading.Lock()
NEXT_REQUEST = 0.0


def request_slot():
    global NEXT_REQUEST
    while True:
        with REQUEST_LOCK:
            remaining = NEXT_REQUEST - time.monotonic()
            if remaining <= 0:
                NEXT_REQUEST = time.monotonic() + 0.15
                return
        time.sleep(remaining)


def retry_after(error, attempt):
    delay = 2 ** attempt
    if isinstance(error, urllib.error.HTTPError):
        if error.code not in (429, 500, 502, 503, 504):
            raise error
        header = error.headers.get("Retry-After")
        if header:
            try:
                seconds = (int(header) if header.isdecimal() else
                           (email.utils.parsedate_to_datetime(header) -
                            datetime.datetime.now(datetime.timezone.utc)).total_seconds())
                delay = max(delay, seconds)
            except (ValueError, TypeError):
                pass
        if error.code == 429:
            delay = max(delay, 30)
            print(f"Repository rate limit, waiting {delay:.0f} seconds", flush=True)
            global NEXT_REQUEST
            with REQUEST_LOCK:
                NEXT_REQUEST = max(NEXT_REQUEST, time.monotonic() + delay)
    time.sleep(delay)


def archive_digest(source, expected, *outputs):
    """Check the catalog and obtain the bundle SHA-256 during one read."""
    sha = hashlib.sha256()
    if expected.startswith("2$"):
        pkg = hashlib.blake2b()
    elif re.fullmatch(r"[0-9a-f]{64}", expected):
        pkg = None
    else:
        raise ValueError("Unsupported repository package digest")
    while chunk := source.read(1024 * 1024):
        sha.update(chunk)
        if pkg:
            pkg.update(chunk)
        for output in outputs:
            output.write(chunk)
    digest = sha.hexdigest()
    if pkg is None:
        return digest if digest == expected else None
    # pkg's type 2 uses little-endian z-base-32 encoding.
    alphabet = "ybndrfg8ejkmcpqxot1uwisza345h769"
    value = int.from_bytes(pkg.digest(), "little")
    encoded = "2$" + "".join(alphabet[(value >> shift) & 31] for shift in range(0, 512, 5))
    return digest if encoded == expected else None


def archive_matches(target, expected):
    if not target.is_file():
        return False
    with target.open("rb") as source:
        return archive_digest(source, expected) is not None


@contextmanager
def staging(target):
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as temporary:
        try:
            yield temporary
        finally:
            Path(temporary.name).unlink(missing_ok=True)


def publish(temporary, target):
    temporary.close()
    Path(temporary.name).replace(target)


def download(url, target, expected=None, cache=None):
    target.parent.mkdir(parents=True, exist_ok=True)
    if expected and cache:
        # Serialize only identical archives, even across concurrent builds.
        # Catalog names, signed metadata and mutable staging files stay local.
        cache.mkdir(parents=True, mode=0o700, exist_ok=True)
        entry = cache / (hashlib.sha256(expected.encode()).hexdigest() + ".pkg")
        with entry.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            return fetch_file(url, target, expected, entry)
    return fetch_file(url, target, expected, None)


def fetch_file(url, target, expected, entry):
    if expected and target.is_file():
        with target.open("rb") as source:
            if entry and not entry.is_file():
                with staging(entry) as tmp:
                    digest = archive_digest(source, expected, tmp)
                    if digest:
                        publish(tmp, entry)
            else:
                digest = archive_digest(source, expected)
            if digest:
                return digest
    if entry and entry.is_file():
        # Never hard-link writable build outputs to other builds. Even a
        # local cache hit must match the currently selected catalog.
        with entry.open("rb") as source, staging(target) as tmp:
            digest = archive_digest(source, expected, tmp)
            if digest:
                publish(tmp, target)
                return digest
    for attempt in range(4):
        try:
            request_slot()
            with urllib.request.urlopen(url, timeout=90) as response, staging(target) as tmp:
                digest = None
                if not expected:
                    shutil.copyfileobj(response, tmp, length=1024 * 1024)
                elif entry:
                    with staging(entry) as cached:
                        digest = archive_digest(response, expected, tmp, cached)
                        if digest:
                            publish(cached, entry)
                else:
                    digest = archive_digest(response, expected, tmp)
                if expected and not digest:
                    raise ValueError(f"Package checksum failed for {target.name}")
                publish(tmp, target)
                return digest
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            if attempt == 3:
                raise
            retry_after(error, attempt)


def dependency_closure(packages, selected):
    selected = set(selected)
    pending = list(selected)
    while pending:
        name = pending.pop()
        if name not in packages:
            raise ValueError(f"Required package {name} is missing from the repository")
        for dependency, info in packages[name].get("deps", {}).items():
            if dependency not in packages or packages[dependency]["version"] != info["version"]:
                raise ValueError(f"Unresolved dependency {dependency} for {name}")
            if dependency not in selected:
                selected.add(dependency)
                pending.append(dependency)
    return selected


def package_groups(text=None):
    path = (Path(__file__).resolve().parents[2] /
            "usr.sbin/bsdinstall/desktop/desktop-packages")
    groups = {}
    if text is None:
        text = path.read_text()
    for line in text.splitlines():
        if line.strip() and not line.startswith("#"):
            group, *names = line.split()
            groups[group] = names
    return groups


def core_selection(packages, groups=None):
    if groups is None:
        groups = package_groups()
    return dependency_closure(packages, set(groups["bootstrap"] + groups["guest"] + ["python3"]))


def firmware_selection(packages):
    firmware = {name for name in packages if name.startswith("wifi-firmware-")}
    # The release meta-package supplies the supported installer drivers.
    # Include the radio-specific leaves without the duplicate monolithic
    # firmware families.
    selected = {"pkg", "ca_root_nss", "iwmbt-firmware", "wifi-firmware-kmod-release"}
    selected.update(name for name in firmware if not packages[name].get("deps") and
                    not any(other.startswith(name + "-") for other in firmware))
    return dependency_closure(packages, selected)


def desktop_profiles(packages, groups=None):
    groups = package_groups() if groups is None else dict(groups)
    python = [name for name in packages["python3"].get("deps", {})
              if re.fullmatch(r"python\d+", name)]
    if len(python) != 1:
        raise ValueError("Cannot determine default Python flavor")
    for group, names in groups.items():
        if group in ("python", "python-extra"):
            groups[group] = [python[0].replace("python", "py", 1) + "-" + name for name in names]
    common = {name for group, names in groups.items()
              if group not in ("latest", "lts") for name in names}
    profiles = {}
    for flavor in ("latest", "lts"):
        closure = dependency_closure(packages, common | set(groups[flavor]))
        for name in closure:
            if name.startswith("plasma6lts-"):
                counterpart = name.replace("plasma6lts-", "plasma6-", 1)
                if counterpart in closure:
                    raise ValueError(f"Plasma {flavor} profile requires both {name} and {counterpart}")
        profiles["desktop" if flavor == "latest" else "desktop-lts"] = closure
    return profiles


def desktop_selection(packages):
    return set().union(*desktop_profiles(packages).values())


def package_path(entry):
    relative = entry["path"]
    if not re.fullmatch(r"All/(?:Hashed/)?[A-Za-z0-9_.+,~$-]+\.pkg", relative):
        raise ValueError(f"Invalid package path {relative}")
    return relative


def portal_selection(packages, bundle, abi):
    """Allow a newer portal only when its dependencies are already on the disc."""
    versions = {r["name"]: r["version"] for r in bundle["files"] if "name" in r}
    name = "xdg-desktop-portal"
    if bundle["abi"] != abi or name not in versions:
        raise ValueError("Expected a complete desktop bundle for the selected ABI")
    portal = packages.get(name)
    if not portal:
        raise ValueError("Repository does not contain xdg-desktop-portal")
    if portal["abi"] != abi:
        raise ValueError("Portal package uses a different ABI")
    version = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:_\d+)?(?:,\d+)?", portal["version"])
    if not version or tuple(map(int, version.groups())) < (1, 22, 2):
        raise ValueError("Portal update requires xdg-desktop-portal 1.22.2 or newer")
    for dep, info in portal.get("deps", {}).items():
        if versions.get(dep) != info["version"]:
            raise ValueError(f"Portal update requires a different {dep} package")
    return {name}


def fetch_desktop(args, repository, packages, metadata, profile="workstation"):
    root = args.directory / "desktop-ports"
    if profile == "portal-update":
        selected = portal_selection(packages, json.loads((root / "bundle.json").read_text()), args.abi)
        root = root / profile
    else:
        selected = core_selection(packages) if profile == "core" else desktop_selection(packages)
    root.mkdir(exist_ok=True)
    # Preserve the original signed catalogues. pkg verifies their signatures
    # against the base system's trusted Ports fingerprints during installation.
    for name in ("meta.conf", "data.pkg"):
        if not args.cached_metadata or not (root / name).is_file():
            download(repository + name, root / name)
    if metadata != root / "packagesite.pkg":
        shutil.copyfile(metadata, root / "packagesite.pkg")
    data = subprocess.check_output(["bsdtar", "-xOf", root / "data.pkg", "data"])
    catalogue = {entry["name"]: entry for entry in json.loads(data)["packages"]}
    for name in selected:
        if any(catalogue.get(name, {}).get(key) != packages[name][key]
               for key in ("version", "sum", "path")):
            raise ValueError(f"Repository catalogues changed while fetching {name}")

    def one(name):
        entry = packages[name]
        relative = package_path(entry)
        target = root / relative
        digest = download(repository + urllib.parse.quote(relative, safe="/:~$"),
                          target, entry["sum"], args.archive_cache)
        print(f"desktop {name} {entry['version']} verified", flush=True)
        return {"name": name, "version": entry["version"], "file": relative,
                "sha256": digest}

    print(f"Fetching {len(selected)} {profile} packages", flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        records = list(pool.map(one, sorted(selected)))
    for name in ("meta.conf", "data.pkg", "packagesite.pkg"):
        with (root / name).open("rb") as file:
            records.append({"file": name, "sha256": hashlib.file_digest(file, "sha256").hexdigest()})
    (root / "bundle.json").write_text(json.dumps(
        {"version": 1, "repository": repository, "abi": args.abi,
         "profile": profile, "files": records}, indent=2) + "\n")


def fetch(args):
    if not re.fullmatch(r"FreeBSD:\d+:amd64", args.abi):
        raise ValueError("Use the matching FreeBSD amd64 Ports ABI")
    args.directory.mkdir(parents=True, exist_ok=True)
    repository = f"https://pkg.freebsd.org/{args.abi}/{args.branch}/"
    metadata = args.directory / "packagesite.pkg"
    if args.portal_update:
        metadata = args.directory / "desktop-ports/portal-update/packagesite.pkg"
    if not args.cached_metadata:
        download(repository + "packagesite.pkg", metadata)
    contents = subprocess.check_output(["bsdtar", "-xOf", str(metadata), "packagesite.yaml"], text=True)
    packages = {entry["name"]: entry for line in contents.splitlines() if (entry := json.loads(line))}
    if args.portal_update:
        fetch_desktop(args, repository, packages, metadata, "portal-update")
        return
    selected = firmware_selection(packages)

    def one(name):
        entry = packages[name]
        filename = f"{name}-{entry['version']}.pkg"
        if not re.fullmatch(r"[A-Za-z0-9_.+,~-]+\.pkg", filename):
            raise ValueError(f"Invalid package name {filename}")
        relative = package_path(entry)
        target = args.directory / filename
        digest = download(repository + urllib.parse.quote(relative, safe="/:~$"),
                          target, entry["sum"], args.archive_cache)
        print(f"{name} {entry['version']} verified", flush=True)
        return {"name": name, "version": entry["version"], "file": filename,
                "sha256": digest,
                "dependencies": sorted(entry.get("deps", {}))}

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        records = list(pool.map(one, sorted(selected)))
    (args.directory / "packages.json").write_text(json.dumps(
        {"version": 1, "repository": repository, "abi": args.abi, "packages": records}, indent=2) + "\n")
    if args.desktop or args.core:
        fetch_desktop(args, repository, packages, metadata, "core" if args.core else "workstation")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--abi", required=True, help="e.g. FreeBSD:16:amd64")
    parser.add_argument("--branch", choices=("latest", "quarterly"), default="latest")
    parser.add_argument("--cached-metadata", action="store_true")
    parser.add_argument("--archive-cache", type=Path,
                        help="reuse verified archives across builds in this separate directory")
    profiles = parser.add_mutually_exclusive_group()
    profiles.add_argument("--desktop", action="store_true",
                          help="also download the full Plasma and desktop dependency sets")
    profiles.add_argument("--core", action="store_true",
                          help="also download the headless Core dependency set")
    profiles.add_argument("--portal-update", action="store_true",
                          help="add a separate signed portal repository to an existing desktop bundle")
    args = parser.parse_args()
    if args.archive_cache and args.archive_cache.resolve().is_relative_to(args.directory.resolve()):
        parser.error("keep the shared archive cache outside the bundle directory")
    fetch(args)


if __name__ == "__main__":
    main()
