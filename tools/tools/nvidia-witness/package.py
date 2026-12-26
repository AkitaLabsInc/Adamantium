#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Assemble the local 620.85.02 test package on a disposable FreeBSD builder."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile


BASE = "17d2563ceef66b3bdd149b45bfb748365c0ac6826c57be2ab157976bd0e90ee7"
AFFECTED = "ca9fc60f7a144ed83e7c07f0c1fac70d7a6d8475703f0fa63ed32ee9e640d9b2"
VERSION = "620.85.02.1600033_1"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path, help="original FreeBSD nvidia-kmod archive")
    parser.add_argument("module", type=Path, help="privately built and tested nvidia.ko")
    parser.add_argument("output", type=Path, help="new, private directory")
    args = parser.parse_args()
    if digest(args.base) != BASE:
        parser.error("expected the original 620.85.02.1600033 package")
    if not args.module.stat().st_size or digest(args.module) == AFFECTED:
        parser.error("provide a rebuilt nvidia.ko")
    info = json.loads(subprocess.check_output(["tar", "-xOf", args.base, "+MANIFEST"]))
    files = info.pop("files")
    info.pop("flatsize")
    info["version"] = VERSION
    info["annotations"] = {"FreeBSD_version": "1600033", "built_by": "Adamantium private WITNESS build",
                           "base_pkg_sha256": BASE}
    info["desc"] = ("Private Adamantium build of the NVIDIA 620.85.02 FreeBSD interface "
                    "with WITNESS-safe lock classes and module teardown fixes.")
    args.output.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(dir=args.output) as tmp:
        work = Path(tmp).resolve()
        stage = work / "stage"
        stage.mkdir()
        subprocess.run(["tar", "-xf", args.base, "-C", stage, "--exclude=+*"], check=True)
        module = stage / "boot/modules/nvidia.ko"
        if digest(module) != AFFECTED:
            raise ValueError("unexpected original module")
        module.unlink()
        shutil.copyfile(args.module, module)
        module.chmod(0o444)
        (work / "manifest").write_text(json.dumps(info))
        (work / "plist").write_text("".join(name + "\n" for name in files))
        subprocess.run(["pkg", "create", "-r", stage, "-M", work / "manifest",
                        "-p", work / "plist", "-o", args.output.resolve()], check=True)
    package = args.output / f"nvidia-kmod-{VERSION}.pkg"
    print(f"Module   {digest(args.module)}\nPackage  {digest(package)}  {package}")


if __name__ == "__main__":
    main()
