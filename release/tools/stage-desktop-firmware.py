#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Add verified offline firmware and package archives to a release disc tree."""

import argparse
import filecmp
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import tempfile


def file_sha256(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


class Disc:
    def __init__(self, root):
        self.root = root
        self.metalog = root / "METALOG"
        self.entries = {line.split()[0] for line in self.metalog.read_text().splitlines() if line.startswith(".")}
        self.pending = []

    def directory(self, relative):
        if relative == Path("."):
            return
        self.directory(relative.parent)
        target = self.root / relative
        target.mkdir(exist_ok=True)
        self.metadata(relative, "dir", 0o755)

    def metadata(self, relative, kind, mode, extra=""):
        name = "./" + relative.as_posix()
        if name in self.entries:
            return
        self.entries.add(name)
        self.pending.append(f"{name} type={kind} uname=root gname=wheel mode={mode:04o}{extra}\n")

    def copy(self, source, relative, mode=None):
        self.directory(relative.parent)
        target = self.root / relative
        if source.is_symlink():
            link = source.readlink()
            if link.is_absolute() or ".." in link.parts:
                raise ValueError(f"Unsafe firmware package link {relative}")
            if not target.is_symlink() and not target.exists():
                target.symlink_to(link)
            elif not target.is_symlink() or target.readlink() != link:
                raise ValueError(f"Conflicting firmware link {relative}")
            self.metadata(relative, "link", 0o755, f" link={link.as_posix()}")
        elif source.is_file():
            mode = mode if mode is not None else stat.S_IMODE(source.stat().st_mode)
            if target.exists() or target.is_symlink():
                if target.is_symlink() or not filecmp.cmp(target, source, shallow=False):
                    raise ValueError(f"Conflicting firmware file {relative}")
            else:
                shutil.copyfile(source, target)
                target.chmod(mode)
            self.metadata(relative, "file", mode, f" size={source.stat().st_size}")

    def finish(self):
        with self.metalog.open("a") as log:
            log.writelines(self.pending)


def stage_desktop(disc, source, abi, *, supplement=None):
    manifest = source / "bundle.json"
    if not source.exists():
        return
    bundle = json.loads(manifest.read_text())
    if bundle["abi"] != abi or bundle["version"] != 1:
        raise ValueError("Desktop package bundle uses a different ABI or format")
    seen = set()
    root = Path("usr/freebsd-desktop")
    if supplement:
        root /= supplement
        expected = {"portal-update": "xdg-desktop-portal", "waypipe": "waypipe"}[supplement]
        archives = [r.get("name") for r in bundle["files"] if r["file"].endswith(".pkg")
                    and r["file"].startswith("All/")]
        if archives != [expected] or bundle.get("profile") != supplement:
            raise ValueError(f"Expected only {expected} in the {supplement} repository")
    elif (source / "waypipe").exists() != (bundle.get("waypipe") == "separate"):
        raise ValueError("Unexpected or missing Waypipe supplement")
    for entry in bundle["files"]:
        name = entry["file"]
        if (name not in ("meta.conf", "data.pkg", "packagesite.pkg") and
                not re.fullmatch(r"All/(?:Hashed/)?[A-Za-z0-9_.+,~$-]+\.pkg", name)):
            raise ValueError(f"Invalid desktop bundle filename {name}")
        if name in seen:
            raise ValueError(f"Duplicate desktop bundle filename {name}")
        path = source / name
        if not path.is_file() or path.is_symlink() or file_sha256(path) != entry["sha256"]:
            raise ValueError(f"Desktop package checksum failed for {name}")
        disc.copy(path, root / name, 0o644)
        seen.add(name)
    if not {"meta.conf", "data.pkg", "packagesite.pkg"} <= seen:
        raise ValueError("Desktop package bundle is missing signed catalogue files")
    disc.copy(manifest, root / "bundle.json", 0o644)
    print(f"Staged {len(seen) - 3} desktop package archives on {disc.root}")
    if not supplement:
        for name in ("waypipe", "portal-update"):
            stage_desktop(disc, source / name, abi, supplement=name)


PRIVATE_NVIDIA = "4d8ee3fbd969af22e6e547633bbc7f456b65bb82b0267907ec9d2439506d26a0"


def stage_private_nvidia(disc, packages, archive):
    # An explicit, local build input. Never search the distribution directory
    # for a replacement or insert it into a signed package catalogue.
    bundle = json.loads((packages / "desktop-ports/bundle.json").read_text())
    base = [e["sha256"] for e in bundle["files"] if e.get("name") == "nvidia-kmod"]
    if (bundle["abi"] != "FreeBSD:16:amd64" or
            base != ["17d2563ceef66b3bdd149b45bfb748365c0ac6826c57be2ab157976bd0e90ee7"] or
            archive.is_symlink() or not archive.is_file() or file_sha256(archive) != PRIVATE_NVIDIA):
        raise ValueError("Unverified private NVIDIA package or incompatible base")
    disc.copy(archive, Path("usr/freebsd-desktop/private-nvidia.pkg"), 0o644)


def stage(root, packages, private_nvidia=None):
    disc = Disc(root)
    bundle = json.loads((packages / "packages.json").read_text())
    destination = Path("usr/freebsd-firmware")
    disc.directory(destination)
    manifest = []
    paths = ("boot/firmware", "boot/modules", "boot/loader.conf.d",
             "usr/local/share/iwmbt-firmware", "usr/local/share/certs",
             "usr/local/share/licenses", "usr/local/sbin/pkg-static", "usr/local/sbin/pkg")
    for entry in bundle["packages"]:
        if not re.fullmatch(r"[A-Za-z0-9_.+,~-]+\.pkg", entry["file"]):
            raise ValueError("Invalid firmware package filename")
        archive = packages / entry["file"]
        if not archive.is_file() or archive.is_symlink() or file_sha256(archive) != entry["sha256"]:
            raise ValueError(f"Package checksum failed for {archive.name}")
        manifest.append(f"{entry['name']}\t{archive.name}\t{entry['sha256']}\n")
        disc.copy(archive, destination / archive.name, 0o644)
        # Extract verified packages in a private directory first. Only the
        # selected firmware, licence and bootstrap payloads enter the ISO.
        names = subprocess.check_output(["bsdtar", "-tf", str(archive)], text=True).splitlines()
        if any(".." in PurePosixPath(name).parts for name in names):
            raise ValueError(f"Unsafe package path in {archive.name}")
        with tempfile.TemporaryDirectory(dir=packages) as directory:
            subtree = Path(directory)
            subprocess.run(["bsdtar", "-xf", str(archive), "-C", directory, "--no-same-owner"],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for name in paths:
                source = subtree / name
                if source.is_dir():
                    for file in sorted(source.rglob("*")):
                        if file.is_file() or file.is_symlink():
                            disc.copy(file, file.relative_to(subtree))
                elif source.is_file() or source.is_symlink():
                    disc.copy(source, Path(name))
    with tempfile.TemporaryDirectory(dir=packages) as directory:
        temporary = Path(directory) / "MANIFEST"
        temporary.write_text("".join(manifest))
        disc.copy(temporary, destination / "MANIFEST", 0o644)
    disc.copy(packages / "packages.json", destination / "packages.json", 0o644)
    source = Path(__file__).resolve().parents[2] / "usr.sbin/bsdinstall/desktop/wifi-loader.conf"
    disc.copy(source, Path("boot/loader.conf.d/zz-desktop-wireless.conf"), 0o644)
    # A source-only cross build may lack certctl's generated trust link.
    certificate = root / "etc/ssl/cert.pem"
    if not certificate.exists() and not certificate.is_symlink():
        disc.directory(Path("etc/ssl"))
        certificate.symlink_to("/usr/local/share/certs/ca-root-nss.crt")
        disc.metadata(Path("etc/ssl/cert.pem"), "link", 0o755,
                      " link=/usr/local/share/certs/ca-root-nss.crt")
    stage_desktop(disc, packages / "desktop-ports", bundle["abi"])
    if private_nvidia is not None:
        stage_private_nvidia(disc, packages, private_nvidia)
    disc.finish()
    print(f"Staged {len(manifest)} verified packages and wireless firmware on {root}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("disc_root", type=Path)
    parser.add_argument("package_directory", type=Path)
    parser.add_argument("--private-nvidia", type=Path,
                        help="explicitly include the tested local driver on private media only")
    args = parser.parse_args()
    stage(args.disc_root.resolve(), args.package_directory.resolve(), args.private_nvidia)


if __name__ == "__main__":
    main()
