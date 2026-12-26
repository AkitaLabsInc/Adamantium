#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Time a trusted short-lived CLI AppImage in a disposable Workstation account."""

import argparse
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time


def elapsed(run):
    start = time.monotonic_ns()
    run()
    return time.monotonic_ns() - start


def measure(run, count):
    run()
    samples = sorted(elapsed(run) for _ in range(count))
    return {f"p{p}_ms": samples[math.ceil(count * p / 100) - 1] / 1e6
            for p in (50, 95, 100)}


def benchmark(image, count, directory):
    # Keep test shortcuts and history out of the account's regular library.
    # The program itself has the permissions of the caller.
    for name in ("CONFIG", "DATA", "CACHE", "STATE"):
        os.environ[f"XDG_{name}_HOME"] = str(directory / name)
    sys.path.insert(0, "/usr/local/libexec/freebsd-desktop")
    from vmworkspace import WorkspaceStore, applications

    def cli(*args):
        subprocess.run(["/usr/local/bin/linuxbox", *args], check=True,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)

    cli("appimage", image, "--launcher", "timing")
    shortcut, = applications()
    store = WorkspaceStore()

    def launch():
        cli("launch", shortcut.name)

    def cached():
        # Quick Launch replaces itself. Use a disposable fork to repeat
        # the real exec path without timing another Python startup.
        pid = os.fork()
        if pid == 0:
            try:
                os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
                shortcut.open_cached_image(store)
            finally:
                os._exit(125)
        if os.waitpid(pid, 0)[1]:
            raise RuntimeError("Cached launch failed or the program returned an error")

    return {"samples": count, "first_ms": elapsed(launch) / 1e6,
            "linuxbox": measure(launch, count), "loaded_picker": measure(cached, count)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path, help="trusted Type 2 AppImage that immediately exits with 0")
    parser.add_argument("--samples", default=32, type=int)
    args = parser.parse_args()
    if os.geteuid() == 0 or not 1 <= args.samples <= 1000:
        parser.error("use an ordinary test account and 1 to 1000 samples")
    with tempfile.TemporaryDirectory(dir=Path.home()) as tmp:
        print(json.dumps(benchmark(args.image.absolute(), args.samples, Path(tmp)), indent=2))
