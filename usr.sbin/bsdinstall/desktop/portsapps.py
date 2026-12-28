#!/usr/local/bin/python3 -I
# SPDX-License-Identifier: BSD-2-Clause
"""List and install new applications from Adamantium's signed Ports source."""

import json
import os
import re
import select
import subprocess
import sys
import time


REPO = "FreeBSD-ports"
PKG = ("/usr/local/sbin/pkg-static", "-R", "/usr/local/etc/adamantium/ports",
       "-o", "IGNORE_OSVERSION=no", "-o", "IGNORE_OSMAJOR=no",
       "-o", "ASSUME_ALWAYS_YES=no", "-o", "DEFAULT_ALWAYS_YES=no", "-o", "AUTOREMOVE=no")
ENV = {"PATH": "/sbin:/bin:/usr/sbin:/usr/bin:/usr/local/sbin:/usr/local/bin", "LC_ALL": "C"}
NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9+_.-]{0,254}")
PROMPT = b"\nProceed with this action? [y/N]: "


def pkg(*args, timeout=90):
    return subprocess.run([*PKG, *args], check=True, env=ENV, cwd="/", timeout=timeout,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          encoding="utf-8", errors="replace").stdout


def allowed(name):
    return (NAME.fullmatch(name) and not name.startswith("FreeBSD-") and
            not re.search(r"(^|-)kmod($|-)", name, re.I))


def catalog():
    try:
        rows = pkg("rquery", "-U", "-r", REPO, "-a", "%n\t%v\t%o\t%C\t%c")
    except subprocess.CalledProcessError as exc:
        raise ValueError("Refresh the Ports catalog to browse applications.") from exc
    installed = set(pkg("query", "-a", "%n").splitlines())
    applications = {}
    blocked = set()
    # %C returns one row for each category. Exclude a driver even if its
    # first category was an ordinary Ports category like graphics.
    for row in rows.splitlines():
        fields = row.split("\t", 4)
        if len(fields) != 5:
            raise ValueError("Invalid Ports catalog. Refresh the catalog and try again.")
        name, version, origin, category, comment = fields
        if (not allowed(name) or category in ("base", "kld") or
                origin.startswith("base/") or not category or not version):
            blocked.add(name)
        elif name in applications:
            previous = applications[name]
            if (previous["version"], previous["origin"]) != (version, origin):
                blocked.add(name)
        else:
            applications[name] = dict(name=name, version=version, origin=origin,
                                      comment=comment, installed=name in installed)
    for name in blocked:
        applications.pop(name, None)
    if not applications:
        raise ValueError("Refresh the Ports catalog to browse applications.")
    return applications


def check_plan(plan, name, apps):
    # Check the exact pending transaction. A separate dry run skips pkg's
    # self-upgrade check and can produce a different solution.
    match = re.search(r"^The following (\d+) package\(s\) will be affected \(of \d+ checked\):\n\n"
                      r"New packages to be INSTALLED:\n((?:\t[^\n]+\n)+)\n"
                      r"Number of packages to be installed: (\d+)$", plan, re.M)
    if not match or "(vulnerable!)" in plan:
        raise ValueError("This install requires other changes. Check Adamantium Updates first.")
    packages = set()
    for line in match[2].splitlines():
        item, _, details = line.strip().partition(": ")
        app = apps.get(item)
        if not app or app["installed"] or details.partition(" ")[0] != app["version"]:
            raise ValueError(f"Cannot install {item} from the approved application catalog.")
        packages.add(item)
    if name not in packages or int(match[1]) != len(packages) or int(match[3]) != len(packages):
        raise ValueError("The proposed transaction does not match this application.")


def install(name, apps):
    if name not in apps:
        raise ValueError("Choose an available application from the Ports catalog.")
    if apps[name]["installed"]:
        raise ValueError(f"{name} is already installed. Check Adamantium Updates for updates.")
    command = [*PKG, "install", "-U", "-C", "--no-remove", "-r", REPO, "--", name]
    print(f"Checking dependencies for {name}…", flush=True)
    with subprocess.Popen(command, cwd="/", env=ENV, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, bufsize=0) as process:
        plan = bytearray()
        deadline = time.monotonic() + 90
        try:
            while not plan.endswith(PROMPT):
                wait = deadline - time.monotonic()
                if wait <= 0 or not select.select([process.stdout], [], [], wait)[0]:
                    raise ValueError("Timed out waiting for an installation plan.")
                data = process.stdout.read(65536)
                if not data or len(plan) > 1048576:
                    raise ValueError("Could not verify this installation. Refresh the Ports catalog.")
                plan.extend(data)
            summary = plan.decode("utf-8", errors="replace")
            check_plan(summary, name, apps)
            print(summary[:-len(PROMPT)], flush=True)
            # Answer once, closing stdin so any new solver pass cannot proceed.
            output, _ = process.communicate(b"y\n", timeout=1800)
        except BaseException:
            process.kill()
            process.wait()
            raise
    print(output.decode("utf-8", errors="replace"), flush=True)
    if process.returncode or name not in pkg("query", "-a", "%n").splitlines():
        raise ValueError(f"Installation of {name} did not complete. Refresh the Ports catalog.")
    print(f"Installed {name}.")


def main(args):
    if args == ["list"]:
        print(json.dumps(list(catalog().values()), separators=(",", ":")))
        return
    if args not in (["refresh"], ["preview"]) and not (
            len(args) == 2 and args[0] == "install" and allowed(args[1])):
        raise ValueError("Usage: portsapps.py list | refresh | preview | install NAME")
    if os.geteuid() != 0 or os.uname().sysname != "FreeBSD":
        raise ValueError("Authorize this operation through Adamantium on the local system.")
    if args == ["preview"]:
        ctl = "/usr/local/sbin/desktopctl"
        os.execve(ctl, [ctl, "updates"], dict(ENV, HOME="/root", USER="root", LOGNAME="root"))
    elif args == ["refresh"]:
        print("Refreshing the signed Ports catalog…", flush=True)
        print(pkg("update", "-r", REPO, timeout=300))
    else:
        install(args[1], catalog())


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)
