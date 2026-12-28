#!/usr/local/bin/python3 -I
# SPDX-License-Identifier: BSD-2-Clause
"""List and install new applications from Adamantium's signed Ports source."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import beupdate
import packageguard as guard
import platformfiles
from packageguard import ENV, PKG, REPO, allowed


def pkg(*args, timeout=90):
    return guard.query(PKG, *args, timeout=timeout)


def catalog():
    try:
        rows = pkg("rquery", "-U", "-r", REPO, "-a", guard.FIELDS + "\t%c")
    except subprocess.CalledProcessError as exc:
        raise ValueError("Refresh the Ports catalog to browse applications.") from exc
    installed = set(pkg("query", "-a", "%n").splitlines())
    applications = {}
    blocked = set()
    # Check every category and reject ambiguous name/origin pairs.
    for row in rows.splitlines():
        fields = row.split("\t", 5)
        if len(fields) != 6:
            raise ValueError("Invalid Ports catalog. Refresh the catalog and try again.")
        name, version, origin, prefix, categories, comment = fields
        if not version or not guard.eligible(name, origin, prefix, categories.split()):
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
    # An empty installed set forbids upgrades and reinstalls in this plan.
    candidates = {key: (app["version"], app["origin"]) for key, app in apps.items()
                  if not app["installed"]}
    packages = guard.check_upgrade(plan, {}, candidates)
    if name not in packages:
        raise ValueError("The proposed transaction does not include the requested application.")
    return packages


def check_files(cache, apps):
    # pkg detects conflicts with other packages. The installer and the
    # administrator also own files which are absent from the package DB.
    verified = set()
    parents = set()
    for archive in cache.glob("*.pkg"):
        if archive.is_symlink():
            continue  # pkg also creates a name-version symlink to each archive.
        metadata = pkg("query", "-F", str(archive), "%n\t%v\t%o").rstrip("\n")
        name, version, origin = metadata.split("\t")
        app = apps.get(name)
        if (not app or app["installed"] or name in verified or
                (version, origin) != (app["version"], app["origin"])):
            raise ValueError(f"Unapproved package in download: {name}.")
        for filename in pkg("query", "-F", str(archive), "%Fp").splitlines():
            if (not filename.startswith("/usr/local/") or platformfiles.protected(filename) or
                    os.path.lexists(filename)):
                raise ValueError(f"Installation would replace an existing or protected file: {filename}")
            parent = Path(filename).parent
            if parent not in parents:
                if parent.resolve() != parent:
                    raise ValueError(f"Redirected installation directory: {parent}")
                parents.add(parent)
        verified.add(name)
    return verified


def install(name, apps):
    if name not in apps:
        raise ValueError("Choose an available application from the Ports catalog.")
    if apps[name]["installed"]:
        raise ValueError(f"{name} is already installed. Check Adamantium Updates for updates.")
    print(f"Checking dependencies for {name}…", flush=True)
    with tempfile.TemporaryDirectory(prefix="adamantium-app-", dir="/var/tmp") as directory:
        # Use a private cache for both runs. Only files in this download may
        # appear in the final transaction, even if the solver changes its mind.
        command = [*PKG, "-o", "PKG_CACHEDIR=" + directory, "install"]
        args = ["-U", "-C", "--no-remove", "-r", REPO, "--", name]
        requested = set()

        def download(plan):
            requested.update(check_plan(plan, name, apps))

        guard.transact([*command, "-F", *args], download)
        verified = check_files(Path(directory), apps)
        if verified != requested:
            raise ValueError("The downloaded packages differ from the requested plan.")

        def approve(plan):
            if check_plan(plan, name, apps) != verified:
                raise ValueError("The installation plan changed after download. Try again.")

        guard.transact([*command, *args], approve)
    if name not in pkg("query", "-a", "%n").splitlines():
        raise ValueError(f"Installation of {name} did not complete. Refresh the Ports catalog.")
    print(f"Installed {name}.")


def main(args):
    if args == ["list"]:
        guard.verify_repository()
        print(json.dumps(list(catalog().values()), separators=(",", ":")))
        return
    if args not in (["refresh"], ["preview"]) and not (
            len(args) == 2 and args[0] == "install" and allowed(args[1])):
        raise ValueError("Usage: portsapps.py list | refresh | preview | install NAME")
    if os.geteuid() != 0 or os.uname().sysname != "FreeBSD":
        raise ValueError("Authorize this operation through Adamantium on the local system.")
    if args == ["preview"]:
        ctl = "/usr/local/sbin/desktopctl"
        return os.execve(ctl, [ctl, "updates"], dict(ENV, HOME="/root", USER="root", LOGNAME="root"))
    guard.verify_repository()
    if args == ["refresh"]:
        print("Refreshing the signed Ports catalog…", flush=True)
        print(pkg("update", "-r", REPO, timeout=300))
    else:
        with beupdate.live_install():
            install(args[1], catalog())


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)
