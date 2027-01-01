#!/usr/local/bin/python3 -I
# SPDX-License-Identifier: BSD-2-Clause
"""Common Ports policy for application installs and boot-environment updates."""

import json
import os
from pathlib import Path
import re
import select
import subprocess
import sys
import tempfile
import time

ENV = {"PATH": "/sbin:/bin:/usr/sbin:/usr/bin:/usr/local/sbin:/usr/local/bin", "LC_ALL": "C"}
REPO = "FreeBSD-ports"
PORTS = Path("/usr/local/etc/adamantium/ports")
REGISTRY = PORTS.parent / "applications.json"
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
    r"wifimgr|linux_base|linux-rl9-(?:xorg-libs|python3\d*)|ca_root_nss|pulseaudio|"
    r"wireguard-tools|openvpn|blocky|tor|bash|waypipe|krusader|virglrenderer|cups|gutenprint|avahi-app|bsdisks|"
    r"fusefs-(?:exfat|ntfs|libs)|webcamd|v4l-utils|kamera|kamoso|falkon|"
    r"py[0-9]+-(?:pyside6|qt6-pyqt)|firstboot-(?:freebsd-update|pkg-upgrade)|"
    r"plasma\d*(?:lts)?|kf\d+|kde\d*|qt\d+|sddm|kwin|kio|dolphin|konsole|"
    r"xdg-desktop-portal|xorg|xwayland|wayland|libinput|libdrm|mesa|pipewire|wireplumber|"
    r"nvidia|linux-nvidia|gpu-firmware|drm|wifi|wifibox|wpa_supplicant|hostapd|"
    r"bhyve|vm-bhyve|edk2|grub2-bhyve|openzfs|zfs|python3\d*|py\d+-pyqt6)(?:-|$)"
    r"|(?:^|-)(?:kmod|bhyve|firmware)(?:-|$)", re.I)
# Akita Labs Eva needs the standalone Python 3.14 runtime and its sqlite3
# module as installable applications. The default python3 and python312
# platform packages stay protected.
EXTRA_ALLOWED = frozenset({"python314", "py314-sqlite3"})


def allowed(name):
    return bool(NAME.fullmatch(name) and (name in EXTRA_ALLOWED or not PLATFORM.search(name)))


def linux_app(name, origin):
    return name.startswith("linux-rl9-") and origin.partition("/")[2].startswith("linux-rl9-")


def eligible(name, origin, prefix, categories):
    group, _, port = origin.partition("/")
    return (allowed(name) and group and group not in CATEGORIES and allowed(port) and
            (prefix == "/usr/local" or prefix.startswith("/usr/local/") or
             (prefix == "/compat/linux" and linux_app(name, origin))) and
            ".." not in prefix.split("/") and categories and not CATEGORIES.intersection(categories))


def registered():
    """Only a successful, explicit app install can opt a port into updates."""
    if REGISTRY.resolve() != REGISTRY or REGISTRY.is_symlink():
        raise ValueError("Redirected application registry.")
    if not REGISTRY.exists():
        return {}
    meta = REGISTRY.stat()
    if (not REGISTRY.is_file() or meta.st_uid not in (0, os.geteuid()) or
            meta.st_mode & 0o022):
        raise ValueError("Unsafe application registry.")
    records = json.loads(REGISTRY.read_text())
    if not isinstance(records, dict) or not all(
            NAME.fullmatch(name) and isinstance(origin, str) and
            re.fullmatch(r"[A-Za-z0-9_+.-]+/[A-Za-z0-9_+.-]+", origin)
            for name, origin in records.items()):
        raise ValueError("Invalid application registry.")
    return records


def register(name, origin):
    # Install and stage share beupdate's lock. Keep this file inside the
    # verified boot environment so receipts and apps roll back together.
    records = registered()
    records[name] = origin
    with tempfile.NamedTemporaryFile(mode="w", dir=REGISTRY.parent, delete=False) as output:
        try:
            json.dump(records, output, sort_keys=True)
            output.write("\n")
            output.flush()
            os.fchmod(output.fileno(), 0o644)
            os.fsync(output.fileno())
            os.replace(output.name, REGISTRY)
        finally:
            Path(output.name).unlink(missing_ok=True)


def independent_apps(flags, records):
    selected = {}
    for row in flags.splitlines():
        name, origin, automatic, locked, consumers = row.split("\t")
        if (records.get(name) == origin and (automatic, locked, consumers) == ("0", "0", "0")
                and allowed(name)):
            selected[name] = origin
    return selected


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
    consumers = set()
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
            # pkg may explain a new dependency in the plan. Only accept a
            # reference to another checked package in this same transaction.
            if not upgrading:
                note = re.search(r" \(required by ([^()]+)\)$", detail)
                if note:
                    consumers.add(note[1])
                    detail = detail[:note.start()]
            expected = f"{installed[name][0]} -> {version}" if upgrading else version
            source = re.escape(repository) if repository else r"[\w.-]+"
            if detail != expected and not re.fullmatch(re.escape(expected) + r" \[" + source + r"\]", detail):
                raise ValueError(f"Unexpected package version or origin for {name}.")
            seen.add(name)
    if not seen or len(seen) != int(header[0]) or not consumers <= seen:
        raise ValueError("This update includes unapproved changes, removals or reinstalls.")
    return seen


def app_source():
    # A Core host can use a local signed application repository. Never
    # inherit arbitrary repositories from pkg.conf or /etc/pkg.
    offline = PORTS.parent / "offline"
    if offline.exists() or offline.is_symlink():
        config = offline / "Adamantium-apps.conf"
        if ((PORTS.parent / "edition").read_text().strip() != "core" or
                offline.resolve() != offline or list(offline.glob("*.conf")) != [config] or
                config.is_symlink() or config.read_text() != (
                    'Adamantium-apps: {\n  url: "file:///var/db/adamantium/apps",\n'
                    '  signature_type: "pubkey",\n  pubkey: "/usr/local/etc/adamantium/apps.pub",\n'
                    '  enabled: yes\n}\n')):
            raise ValueError("Invalid Core offline application repository.")
        return (PKG[0], "-R", str(offline), *OPTIONS), "Adamantium-apps"
    verify_repository()
    return PKG, REPO


def updates(stage):
    if stage and query(("/sbin/sysctl",), "-n", "security.jail.jailed").strip() != "1":
        raise ValueError("Stage updates only in the boot environment jail.")
    records = registered()
    if not records:
        print("No managed apps installed. Use adam update to check for system releases.")
        return False
    command, repository = app_source()
    repo = ("-r", repository)
    flags = query(command, "query", "-a", "%n\t%o\t%a\t%k\t%#r")
    selected = independent_apps(flags, records)
    if not selected:
        print("No independent apps eligible for updates.")
        return False
    print(query(command, "update", *repo, timeout=300), flush=True)
    installed, held = inventory(query(command, "query", "-a", FIELDS))
    remote, blocked = inventory(query(command, "rquery", "-U", *repo, "-a", FIELDS))
    # No transitive upgrade, even if pkg tries to self-update or upgrade a
    # library as a side effect of a legitimate application change.
    candidates = {name: remote[name] for name, origin in selected.items()
                  if name in installed and name in remote and name not in held and name not in blocked and
                  origin == installed[name][1] == remote[name][1]}
    names = sorted(name for name in candidates if installed[name] != candidates[name])
    if not names:
        print("No app updates available. System components follow Adamantium releases.")
        return False
    args = ("upgrade", "-U", "-C", "--no-remove", *repo, "--", *names)
    if not stage:
        plan = query(command, "upgrade", "-n", *args[1:])
        if plan.rstrip().endswith("Your packages are up to date."):
            print("No app updates available.")
            return False
        check_upgrade(plan, installed, candidates, repository)
        print(plan, flush=True)
        return True
    expected = dict(installed)

    def approve(plan):
        for name in check_upgrade(plan, installed, candidates, repository):
            expected[name] = candidates[name]

    transact([*command, *args], approve, allow_current=True)
    after, now_held = inventory(query(command, "query", "-a", FIELDS))
    if after != expected or now_held - held:
        raise ValueError("Package inventory changed outside the approved app update.")
    print(query(command, "check", "-dna", timeout=300), flush=True)
    return expected != installed


if __name__ == "__main__":
    try:
        if sys.argv[1:] not in (["preview"], ["stage"]) or os.geteuid() or not sys.platform.startswith("freebsd"):
            raise ValueError("Use desktopctl updates or adamantiumctl update stage on Adamantium.")
        stage = sys.argv[1] == "stage"
        if not updates(stage) and stage:
            raise ValueError("There are no app updates to stage.")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)
