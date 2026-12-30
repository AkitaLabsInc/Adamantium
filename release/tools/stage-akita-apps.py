#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Add prepared, private Akita Labs binaries to a Workstation ISO stage."""

import argparse
import json
from pathlib import Path
import shutil
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "usr.sbin/bsdinstall/desktop"))
import akitaoffline as kit


def stage(payload, root):
    dest = root / "usr/freebsd-akita"
    metalog = root / "METALOG"
    if dest.exists() or dest.is_symlink() or not metalog.is_file():
        raise ValueError("Expected a clean Workstation stage with a METALOG")
    if {p.name for p in payload.iterdir()} != kit.REQUIRED.keys():
        raise ValueError("Expected exactly five application directories")
    with tempfile.TemporaryDirectory(dir=dest.parent) as work:
        tmp = Path(work)
        apps = {}
        for app in kit.REQUIRED:
            folder = payload / app
            if not folder.is_dir() or folder.is_symlink():
                raise ValueError(f"Invalid directory: {app}")
            (tmp / app).mkdir()
            files = {}
            for item in sorted(folder.iterdir()):
                if not item.is_file() or item.is_symlink():
                    raise ValueError(f"Invalid file: {item}")
                if (item.name not in kit.REQUIRED[app] | {"LICENSE", "README.md",
                        "FORMAT.md", "PRICING.md", "install.sh"}
                        and not (app in kit.WHEELS and item.suffix == ".whl")):
                    raise ValueError(f"Unexpected file: {item}")
                files[item.name] = kit.digest(item)
                shutil.copyfile(item, tmp / app / item.name)
            kit.check_names(app, files)
            apps[app] = files
        doc = {"format": 1, "abi": kit.ABI, "kernel": kit.KERNEL, "apps": apps}
        (tmp / "manifest.json").write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n")
        kit.verify(tmp)
        kit.verify_publisher(tmp)
        shutil.copytree(tmp, dest)
    with metalog.open("a") as stream:
        for path in (dest, *sorted(dest.rglob("*"))):
            mode = 0o755 if path.is_dir() else 0o444
            path.chmod(mode)
            info = "dir" if path.is_dir() else f"file size={path.stat().st_size}"
            print(f"./{path.relative_to(root)} mode={mode:o} gid=0 uid=0 type={info}",
                  file=stream)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("payload", type=Path)
    parser.add_argument("stage", type=Path)
    args = parser.parse_args()
    stage(args.payload, args.stage)
