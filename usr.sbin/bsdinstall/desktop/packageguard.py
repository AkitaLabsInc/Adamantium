#!/usr/local/bin/python3 -I
# SPDX-License-Identifier: BSD-2-Clause
"""Common Ports policy for application installs and boot-environment updates."""

import os
from pathlib import Path
import re
import select
import subprocess
import sys
import time

ENV = {"PATH": "/sbin:/bin:/usr/sbin:/usr/bin:/usr/local/sbin:/usr/local/bin", "LC_ALL": "C"}
REPO = "FreeBSD-ports"
PORTS = Path("/usr/local/etc/adamantium/ports")
STAMP = Path("/usr/share/misc/adamantium-release")
OPTIONS = ("-o", "IGNORE_OSVERSION=no", "-o", "IGNORE_OSMAJOR=no",
           "-o", "ASSUME_ALWAYS_YES=no", "-o", "DEFAULT_ALWAYS_YES=no", "-o", "AUTOREMOVE=no")
PKG = ("/usr/local/sbin/pkg-static", "-R", str(PORTS), *OPTIONS)
NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9+_.-]{0,254}")
PROMPT = b"\nProceed with this action? [y/N]: "
DOWNLOAD_PROMPT = b"\nProceed with this download? [y/N]: "
FIELDS = "%n\t%v\t%o\t%p\t%C%{%Cn%| %}"
# The generic kde category also contains ordinary applications. Hold the
# desktop frameworks, session and integration points, including both flavors.
CATEGORIES = {"base", "kld", "kde-plasma", "kde-plasma6lts", "kde-frameworks",
              "x11-drivers", "x11-servers"}
PLATFORM = re.compile(
    r"^(?:adamantium|adamanium|freebsd|pkg|packagekit|polkit|dbus|consolekit2|sudo|"
    r"plasma\d*(?:lts)?|kf\d+|kde\d*|qt\d+|sddm|kwin|kio|dolphin|konsole|"
    r"xdg-desktop-portal|xorg|xwayland|wayland|libinput|libdrm|mesa|pipewire|wireplumber|"
    r"nvidia|linux-nvidia|gpu-firmware|drm|wifi|wifibox|wpa_supplicant|hostapd|"
    r"bhyve|vm-bhyve|edk2|grub2-bhyve|openzfs|zfs|python3\d*|py\d+-pyqt6)(?:-|$)"
    r"|(?:^|-)(?:kmod|bhyve|firmware)(?:-|$)", re.I)


def allowed(name):
    return bool(NAME.fullmatch(name) and not PLATFORM.search(name))


def eligible(name, origin, prefix, categories):
    group, _, port = origin.partition("/")
    return (allowed(name) and group and group not in CATEGORIES and allowed(port) and
            (prefix == "/usr/local" or prefix.startswith("/usr/local/")) and
            ".." not in prefix.split("/") and categories and not CATEGORIES.intersection(categories))


def verify_repository():
    # A damaged or redirected Workstation configuration must never select
    # the administrator's repositories or silently change branches.
    stamp = STAMP.read_text().split()
    if len(stamp) != 9 or stamp[7] not in ("latest", "quarterly"):
        raise ValueError("Missing or invalid Adamantium release stamp.")
    config = PORTS / "FreeBSD.conf"
    expected = ('FreeBSD-ports: {\n'
                '  url: "pkg+https://pkg.FreeBSD.org/${ABI}/' + stamp[7] + '",\n'
                '  mirror_type: "srv",\n  signature_type: "fingerprints",\n'
                '  fingerprints: "/usr/share/keys/pkg",\n  enabled: yes\n}\n')
    if (PORTS.resolve() != PORTS or sorted(PORTS.glob("*.conf")) != [config] or
            config.is_symlink() or not config.is_file() or config.read_text() != expected):
        raise ValueError("Missing or changed Workstation Ports configuration. Review it before updating.")


def query(command, *args, timeout=90):
    return subprocess.run([*command, *args], check=True, env=ENV, cwd="/", timeout=timeout,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          encoding="utf-8", errors="replace").stdout


def transact(command, validate, allow_current=False):
    # Inspect the actual solver prompt. pkg can change the solution after
    # a dry run, including a self-upgrade or an additional dependency.
    # Older pkg uses the same prompt for fetch and install.
    prompts = (PROMPT, DOWNLOAD_PROMPT) if "-F" in command else (PROMPT,)
    with subprocess.Popen(command, cwd="/", env=ENV, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, bufsize=0) as process:
        plan = bytearray()
        deadline = time.monotonic() + 90
        try:
            while not plan.endswith(prompts):
                wait = deadline - time.monotonic()
                if wait <= 0 or not select.select([process.stdout], [], [], wait)[0]:
                    raise ValueError("Timed out waiting for a package plan.")
                data = process.stdout.read(65536)
                if not data:
                    if (allow_current and process.wait(timeout=10) == 0 and
                            plan.rstrip().endswith(b"Your packages are up to date.")):
                        print("Your packages are up to date.")
                        return
                    raise ValueError("Cannot verify the package plan. Refresh the catalog and review updates.")
                plan.extend(data)
                if len(plan) > 1048576:
                    raise ValueError("Package plan too large to verify.")
            prompt = next(p for p in prompts if plan.endswith(p))
            summary = plan[:-len(prompt)].decode("utf-8")
            validate(summary)
            print(summary, flush=True)
            # Closing stdin after one answer prevents a second solver pass
            # from accepting a different transaction.
            output, _ = process.communicate(b"y\n", timeout=1800)
        except BaseException:
            process.kill()
            process.wait()
            raise
    print(output.decode("utf-8", errors="replace"), flush=True)
    if process.returncode:
        raise ValueError("The package transaction did not complete.")


def inventory(rows):
    packages = {}
    held = set()
    for row in rows.splitlines():
        name, version, origin, prefix, categories = row.split("\t")
        if (not version or not eligible(name, origin, prefix, categories.split()) or
                name in packages and packages[name] != (version, origin)):
            held.add(name)
        packages[name] = (version, origin)
    if not packages:
        raise ValueError("Empty package inventory.")
    return packages, held


def check_upgrade(plan, installed, candidates, repository=REPO):
    # Only additions and version upgrades are eligible. Require all entries,
    # both totals and both sides of each upgrade to match the inventories.
    header = re.findall(r"^The following (\d+) package\(s\) will be affected \(of \d+ checked\):$", plan, re.M)
    if len(header) != 1 or "(vulnerable!)" in plan:
        raise ValueError("Cannot verify this upgrade. Review the package plan.")
    seen = set()
    for title, action, upgrading in (("New packages to be INSTALLED", "installed", False),
                                     ("Installed packages to be UPGRADED", "upgraded", True)):
        section = re.findall(r"^" + title + r":\n((?:\t[^\n]+\n)+)", plan, re.M)
        count = re.findall(r"^Number of packages to be " + action + r": (\d+)$", plan, re.M)
        if not section and not count:
            continue
        if len(section) != 1 or count != [str(len(section[0].splitlines()))]:
            raise ValueError("Incomplete package plan.")
        for line in section[0].splitlines():
            name, _, detail = line.strip().partition(": ")
            if name not in candidates or name in seen or (name in installed) != upgrading:
                raise ValueError(f"Update held for Adamantium review: {name}. No changes approved.")
            version = candidates[name][0]
            expected = f"{installed[name][0]} -> {version}" if upgrading else version
            source = re.escape(repository) if repository else r"[\w.-]+"
            if detail != expected and not re.fullmatch(re.escape(expected) + r" \[" + source + r"\]", detail):
                raise ValueError(f"Unexpected package version or origin for {name}.")
            seen.add(name)
    if not seen or len(seen) != int(header[0]):
        raise ValueError("This update includes unapproved changes, removals or reinstalls.")
    return seen


def updates(stage):
    if stage and query(("/sbin/sysctl",), "-n", "security.jail.jailed").strip() != "1":
        raise ValueError("Stage updates only in the boot environment jail.")
    workstation = PORTS.exists() or PORTS.is_symlink() or (
        STAMP.exists() and (Path("/usr/local/bin/desktop-settings").exists() or
                            Path("/usr/local/bin/adamantium-discover").exists()))
    if workstation:
        verify_repository()
    command = PKG if workstation else (PKG[0], *OPTIONS)
    repo = ("-r", REPO) if workstation else ()
    print(query(command, "update", *(("-f",) if stage else ()), *repo, timeout=300), flush=True)
    installed, held = inventory(query(command, "query", "-a", FIELDS))
    remote, blocked = inventory(query(command, "rquery", "-U", *repo, "-a", FIELDS))
    held |= blocked
    candidates = {name: item for name, item in remote.items() if name not in held and
                  (name not in installed or installed[name][1] == item[1])}
    names = sorted(installed.keys() & candidates.keys())
    protected = installed.keys() - candidates.keys()
    print(f"Keeping {len(protected)} platform or unmatched packages at their installed versions.", flush=True)
    pending = sorted(n for n in protected if n in remote and installed[n] != remote[n])
    if pending:
        print("Held for Adamantium review: " + ", ".join(pending), flush=True)
    if names:
        args = ("upgrade", "-U", "-C", "--no-remove", *repo, "--", *names)
        if not stage:
            plan = query(command, *args[:1], "-n", *args[1:])
            print(plan, flush=True)
            if not plan.rstrip().endswith("Your packages are up to date."):
                check_upgrade(plan, installed, candidates, REPO if workstation else None)
            return
        expected = dict(installed)

        def approve(plan):
            for name in check_upgrade(plan, installed, candidates, REPO if workstation else None):
                expected[name] = candidates[name]

        transact([*command, *args], approve, allow_current=True)
        after, now_held = inventory(query(command, "query", "-a", FIELDS))
        if after != expected or now_held - held:
            raise ValueError("Package inventory changed outside the approved update.")
    if stage:
        print(query(command, "check", "-dna", timeout=300), flush=True)


if __name__ == "__main__":
    try:
        if sys.argv[1:] not in (["preview"], ["stage"]) or os.geteuid() or not sys.platform.startswith("freebsd"):
            raise ValueError("Use desktopctl updates or adamantiumctl update stage on Adamantium.")
        updates(sys.argv[1] == "stage")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)
