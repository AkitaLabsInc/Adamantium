#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Verify a workstation ISO's distsets, package archives and bundled sources."""

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import subprocess
import tarfile
import tempfile


ASSETS = "usr/share/bsdinstall/desktop"
RELEASE_SOURCES = {
    "etc/mtree/BSD.usr.dist",
    "release/amd64/mkisoimages.sh",
    "release/tools/verify-desktop-iso.py",
    "sys/dev/acpica/acpi.c",
    "sys/kern/sys_generic.c",
    "sys/sys/errno.h",
    "tools/regression/bsdinstall/desktop_profile.py",
    "usr.sbin/bsdinstall/bsdinstall",
    "usr.sbin/bsdinstall/scripts/script",
}
EXPECTED = {
    "base.txz": ("usr/bin/cc", "usr/bin/clang", "usr/bin/ld.lld",
                 "libexec/ld-elf32.so.1",
                 "usr/sbin/bhyve", "usr/libexec/bsdinstall/script",
                 "usr/libexec/bsdinstall/desktop",
                 ASSETS + "/setup.sh", ASSETS + "/desktop-packages",
                 ASSETS + "/vm-bhyve-source.tar.gz"),
    "kernel.txz": ("boot/kernel/kernel", "boot/kernel/vmm.ko",
                   "boot/kernel/linux64.ko", "boot/kernel/linux.ko"),
    "lib32.txz": ("usr/lib32/libc.so.7",
                  "usr/lib32/libc++.so.1"),
    "src.txz": ("usr/src/Makefile", "usr/src/sys/conf/newvers.sh"),
    "tests.txz": ("usr/tests/usr.sbin/bhyve/virtio_pci_test",),
}


def digest(path, algorithm="sha256"):
    with path.open("rb") as file:
        return hashlib.file_digest(file, algorithm).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify_packages(root):
    manifest = json.loads((root / "bundle.json").read_text())
    require(manifest["version"] == 1, "Unknown desktop bundle format")
    names = set()
    for entry in manifest["files"]:
        relative = PurePosixPath(entry["file"])
        require(not relative.is_absolute() and ".." not in relative.parts and
                relative not in names, f"Invalid bundle filename {relative}")
        path = root / relative
        require(path.is_file() and not path.is_symlink() and
                digest(path) == entry["sha256"], f"Desktop archive changed: {relative}")
        names.add(relative)
    for name in ("meta.conf", "data.pkg", "packagesite.pkg"):
        require(PurePosixPath(name) in names, f"Missing catalogue {name}")
    return len(names) - 3


def verify_distsets(root, source=None, manager=None, full=True):
    seen_distsets = {}
    for entry in (root / "MANIFEST").read_text().splitlines():
        name, sha, count = entry.split()[:3]
        require(Path(name).name == name and name not in seen_distsets,
                "Invalid distribution name")
        path = root / name
        require(digest(path) == sha, f"Distribution digest failed for {name}")
        expected = set(EXPECTED.get(name, ())) if full else set()
        seen = set()
        total = 0
        with tarfile.open(path, "r|xz") as archive:
            for member in archive:
                total += 1
                key = member.name.removeprefix("./").rstrip("/")
                if name == "src.txz":
                    require(not any(key.startswith("usr/src/" + folder + "/") or
                                    key == "usr/src/" + folder
                                    for folder in (".desktop-release", ".codex", ".agents", ".aws", ".git")),
                            f"Private workspace data in source archive: {key}")
                    if source and member.isfile() and key.startswith("usr/src/"):
                        relative = key.removeprefix("usr/src/")
                        if relative in RELEASE_SOURCES or relative.startswith("usr.sbin/bsdinstall/desktop/"):
                            require(archive.extractfile(member).read() ==
                                    (source / relative).read_bytes(),
                                    f"Release source mismatch: {relative}")
                if key in expected:
                    if key.startswith("usr/libexec/bsdinstall/"):
                        require(member.isfile() and member.mode & 0o111,
                                f"{key} is not an executable installer command")
                    seen.add(key)
                if name == "base.txz" and source and key.startswith(ASSETS + "/") and member.isfile():
                    filename = Path(key).name
                    data = archive.extractfile(member).read()
                    if filename == "vm-bhyve-source.tar.gz":
                        if manager:
                            import io
                            with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as bundle:
                                sources = 0
                                for item in bundle:
                                    if item.isfile():
                                        require(bundle.extractfile(item).read() ==
                                                (manager / item.name).read_bytes(),
                                                f"Manager source mismatch: {item.name}")
                                        sources += 1
                                require(sources > 0, "Empty manager archive")
                    else:
                        expected_file = source / "usr.sbin/bsdinstall/desktop" / filename
                        require(data == expected_file.read_bytes(),
                                f"Desktop source mismatch: {filename}")
        require(total == int(count), f"Wrong archive entry count for {name}")
        require(expected <= seen, f"{name} is missing {sorted(expected - seen)}")
        seen_distsets[name] = {"sha256": sha, "entries": total}
    if full:
        require(set(EXPECTED) <= seen_distsets.keys(), "Incomplete workstation distsets")
    return seen_distsets


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--manager", type=Path)
    parser.add_argument("--firmware-only", action="store_true",
                        help="verify a smaller engineering ISO without full desktop packages")
    args = parser.parse_args()
    iso = args.iso.absolute()
    boot = subprocess.check_output(
        ["xorriso", "-indev", iso, "-report_el_torito", "plain",
         "-report_system_area", "plain"], text=True, stderr=subprocess.DEVNULL)
    require("BIOS" in boot and "UEFI" in boot and "GPT" in boot,
            "ISO lacks expected BIOS, UEFI or hybrid boot metadata")
    if not args.firmware_only:
        require("GPT backup problems:" not in boot, "Invalid hybrid backup GPT")
    with tempfile.TemporaryDirectory(prefix="verify-desktop-") as folder:
        root = Path(folder)
        sections = ["freebsd-dist", "freebsd-firmware"]
        if not args.firmware_only:
            sections.append("freebsd-desktop")
        for section in sections:
            subprocess.run(["xorriso", "-osirrox", "on", "-indev", iso,
                            "-extract", "/usr/" + section, root / section],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        firmware_root = root / "freebsd-firmware"
        firmware = (firmware_root / "MANIFEST").read_text().splitlines()
        for line in firmware:
            _, name, sha = line.split()
            require(Path(name).name == name and digest(firmware_root / name) == sha,
                    f"Firmware archive changed: {name}")
        report = {
            "iso": str(iso),
            "bytes": iso.stat().st_size,
            "sha256": digest(iso),
            "sha512": digest(iso, "sha512"),
            "distsets": verify_distsets(root / "freebsd-dist", args.source, args.manager,
                                        full=not args.firmware_only),
            "firmware_archives": len(firmware),
            "desktop_archives": 0 if args.firmware_only else verify_packages(root / "freebsd-desktop"),
            "bios_uefi_hybrid": True,
        }
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
