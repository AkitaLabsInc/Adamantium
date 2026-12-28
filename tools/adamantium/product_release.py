#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Translate Adamantium releases, check the selected tree and plan integration."""

import argparse
from datetime import date, timedelta
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

import inventory
import public_name

ROOT = Path(__file__).resolve().parents[2]
STAMP = "share/misc/adamantium-release"
NUMBER = r"(?:0|[1-9][0-9]*)"
VERSION = re.compile(rf"{NUMBER}\.{NUMBER}\.{NUMBER}(?:-(dev|rc)\.[1-9][0-9]*)?")
UPSTREAM = re.compile(r"([1-9][0-9]*)\.([0-9]+)-(CURRENT|STABLE|RELEASE)(?:-p[0-9]+)?")

# Match whole paths and subtrees so a newly added file gets the same review as
# an existing one. Keep the legacy public, compatibility and packages groups.
REVIEW_TREES = {
    "compatibility": ("sys", "stand", "libexec/rc", "tools/boot"),
    "packages": ("release", "usr.sbin/bsdinstall", "usr.sbin/pkg", "share/mk",
                 "etc/pkg", "packages", "tools/pkgbase"),
    "desktop": ("usr.sbin/bsdinstall/desktop", "usr.sbin/bsdinstall/scripts/desktop",
                "share/skel", "etc/xdg", "share/plasma", "share/kde", "share/kwin",
                "release/tools/fetch-desktop-firmware.py",
                "release/tools/stage-desktop-firmware.py", "release/tools/verify-desktop-iso.py"),
    "wifi": ("sys/net80211", "sys/dev/usb/wlan", "lib/lib80211", "contrib/wpa",
             "usr.sbin/wpa", "sbin/ifconfig/ifieee80211.c", "packages/wpa",
             "libexec/rc/rc.d/wpa_supplicant", "libexec/rc/rc.d/hostapd",
             "usr.sbin/bsdinstall/scripts/wlanconfig", "usr.sbin/bsdinstall/scripts/wlanconfig.subr",
             "usr.sbin/bsdinstall/desktop/wifi-profiles.sh", "usr.sbin/bsdinstall/desktop/wifi-loader.conf"),
    "bhyve": ("usr.sbin/bhyve", "usr.sbin/bhyvectl", "usr.sbin/bhyveload",
              "lib/libvmmapi", "contrib/lib9p", "share/examples/bhyve", "packages/bhyve",
              "sys/dev/virtio", "sys/dev/iommu"),
    "zfs": ("sys/contrib/openzfs", "sys/modules/zfs", "sys/cddl/boot/zfs", "lib/libbe",
            "sbin/bectl", "sbin/zfsbootcfg", "stand/libsa/zfs", "packages/zfs", "cddl/sbin",
            "cddl/share/zfs", "cddl/lib/pam_zfs_key", "cddl/usr.sbin/zfsd"),
    "kernel": ("sys",),
    "base": ("bin", "sbin", "usr.bin", "usr.sbin", "lib", "libexec", "include", "etc",
             "cddl", "contrib", "rescue", "secure", "crypto", "kerberos5", "krb5",
             "targets", "tools/build", "UPDATING",
             "Makefile", "Makefile.inc1", "Makefile.libcompat", "Makefile.sys.inc",
             "ObsoleteFiles.inc"),
    "boot": ("stand", "logos/loader", "tools/boot", "libexec/rc"),
    "installer": ("usr.sbin/bsdinstall", "usr.sbin/bsdconfig", "release",
                  "tools/regression/bsdinstall"),
    "identity": ("tools/adamantium", "logos", STAMP, "libexec/rc/rc.d/os-release",
                 "sys/conf/newvers.sh", "sys/sys/param.h", ".github/workflows/adamantium-release.yml"),
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def expand(row, directory):
    row = row.copy()
    if "input_lock" in row:
        name = row["input_lock"]
        require(re.fullmatch(r"core-[0-9]+\.[0-9]+\.lock\.json", name), "unexpected lock path")
        lock = json.loads((directory / name).read_text())
        target = lock["target"]
        row.update(upstream=target["release"], osreldate=target["osreldate"],
                   architecture=target["architecture"], commit=lock["base"]["commit"],
                   branch="releng/" + target["release"].split("-")[0],
                   ports=lock["ports_branch"], ports_commit=lock["ports"]["commit"],
                   packages="quarterly", support_review=target["expected_support_end"],
                   integration_conflicts=len(lock["backport"]["conflicts"]))
    match = UPSTREAM.fullmatch(row["upstream"])
    require(match and row["architecture"] == "amd64", "invalid upstream release or architecture")
    major, minor, branch = match.groups()
    row["abi"] = f"FreeBSD:{major}:{row['architecture']}"
    if "version" not in row:
        row["channel"] = "legacy"
        return row
    version = VERSION.fullmatch(row["version"])
    require(version and row["channel"] == {
        "dev": "preview", "rc": "candidate", None: "stable"
    }[version[1]], "version and channel disagree")
    require(re.fullmatch("[0-9a-f]{40}", row["commit"]), "pin the full upstream commit")
    require(row["osreldate"] // 1000 == int(major) * 100 + int(minor), "OSVERSION mismatch")
    if row["channel"] == "preview":
        require(branch == "CURRENT" and row["branch"] == "main" and
                row["ports"] == "main" and row["packages"] == "latest",
                "preview requires CURRENT and matching Ports main/latest")
    else:
        require(branch == "RELEASE" and row["branch"] == f"releng/{major}.{minor}" and
                re.fullmatch(r"[0-9]{4}Q[1-4]", row["ports"]) and
                re.fullmatch("[0-9a-f]{40}", row["ports_commit"]) and
                row["packages"] == "quarterly", "release requires pinned releng and quarterly Ports")
        row["kmods"] = f"kmods_quarterly_{minor}"
    row["repository"] = f"https://pkg.freebsd.org/{row['abi']}/{row['packages']}/"
    if "input_lock" in row:
        require(target["abi"] == row["abi"] and
                lock["ports_packages"]["repository"].lower() == row["repository"].lower() and
                lock["kernel_packages"]["repository"].lower() ==
                f"https://pkg.freebsd.org/{row['abi']}/{row['kmods']}/".lower(),
                "release lock uses a different ABI or package branch")
    if not row.get("planned"):
        require(re.fullmatch(r"R[1-9][0-9]*", row["revision"]), "invalid build revision")
        bundles = row["bundles"]
        require("base" in bundles and set(bundles) <= {"base", "portal-update", "waypipe"},
                "unexpected package bundles")
        for bundle in bundles.values():
            require(re.fullmatch("[0-9a-f]{64}", bundle["manifest"]) and bundle["ports_commits"]
                    and all(re.fullmatch("[0-9a-f]{40}", c) for c in bundle["ports_commits"]),
                    "unlocked package bundle")
        row["image"] = f"Adamantium-{row['version']}-{row['architecture']}-workstation.iso"
        row["label"] = f"ADAMANTIUM_{row['revision']}_AMD64"
        require(len(row["label"]) <= 28, "ISO label too long")
    return row


def catalogue(root=ROOT):
    directory = root / "tools/adamantium"
    data = json.loads((directory / "releases.json").read_text())
    require(data["schema"] == 1, "unknown release map schema")
    rows = []
    seen = set()
    for section in ("releases", "legacy"):
        for entry in data[section]:
            require(("version" in entry) == (section == "releases"), "invalid release entry")
            row = expand(entry, directory)
            for key in ("version", "revision"):
                if key in row:
                    require(row[key] not in seen, "duplicate version or revision")
                    seen.add(row[key])
            rows.append(row)
    current = next((r for r in rows if r.get("version") == data["current"]), None)
    require(current and "image" in current, "current release must be a buildable version")
    return current, rows


def lookup(rows, query):
    matches = [r for r in rows if any(query == str(r[k]) for k in
               ("version", "revision", "upstream", "abi", "commit", "osreldate", "image") if k in r)]
    require(matches, f"no release matches {query!r}")
    return matches


def stamp(row):
    return " ".join(str(row[key]) for key in (
        "version", "channel", "revision", "upstream", "osreldate", "architecture",
        "ports", "packages", "commit")) + "\n"


def base_version(newvers, param):
    fields = inventory.source_version(newvers)
    match = re.search(r"^#define\s+__FreeBSD_version\s+([0-9]+)\b", param, re.M)
    require(match and len(fields) == 2, "missing upstream version declarations")
    return fields["revision"] + "-" + fields["branch"], int(match[1])


def check_tree(root, row, *, sync=False):
    actual = base_version((root / "sys/conf/newvers.sh").read_text(),
                          (root / "sys/sys/param.h").read_text())
    require(actual == (row["upstream"], row["osreldate"]), f"unmapped upstream version {actual}")
    policy = public_name.load_policy(root / "tools/adamantium/public_name.json")
    problems = public_name.check(root, policy)
    require(not problems, f"branding review required: {problems[:5]}")
    path = root / STAMP
    require(not path.is_symlink(), "refusing a symlinked release stamp")
    if sync:
        path.write_text(stamp(row))
    require(path.read_text() == stamp(row), "stale product stamp, run product_release.py sync")


def schedule(start, days):
    require(1 <= days <= 366, "use a horizon of 1 to 366 days")
    for offset in range(days):
        day = start + timedelta(days=offset)
        events = []
        if day.weekday() == 0:
            events.append("upstream review")
            if day.month in (1, 4, 7, 10) and day.day <= 7:
                events.append("quarterly Ports and base review")
        if day.weekday() == 2:
            events.append("preview build")
        if day.weekday() == 1 and 8 <= day.day <= 14:
            events.append("maintenance decision")
        if events:
            yield {"date": day.isoformat(), "events": events}


def git(root, *args):
    # Git's NUL-delimited names may include carriage returns or non-UTF-8 bytes.
    return subprocess.check_output(["git", "-C", str(root), *args]).decode("utf-8", "surrogateescape")


def overlaps(incoming, local):
    """Include file/directory replacements in both directions, but not siblings."""
    def parents(path):
        while "/" in path:
            path = path.rsplit("/", 1)[0]
            yield path

    directories = {parent for path in local for parent in parents(path)}
    return {path for path in incoming if path in local or path in directories
            or any(parent in local for parent in parents(path))}


def review_groups(root, before, changed, policy):
    public = {item["path"] for item in policy["replacements"] + policy["require"]}
    protected = {item["path"] for item in policy["protect"]}
    trees = REVIEW_TREES | {"public": tuple(policy["scan"])}
    groups = {key: [] for key in (*trees, "local_changes", "working_changes", "other")}
    if not changed:
        return groups
    committed = git(root, "diff", "--name-only", "--no-renames", "-z", before, "HEAD")
    # Include both index and worktree changes. An ignored directory can also
    # contain local files that a checkout would silently replace.
    status = git(root, "--no-optional-locks", "status", "--porcelain=v1", "-z", "--no-renames",
                 "--untracked-files=all", "--ignored=matching")
    local = overlaps(changed, set(committed.split("\0")[:-1]))
    working = overlaps(changed, {item[3:].rstrip("/") for item in status.split("\0")[:-1]})
    for path in changed:
        tags = {tag for tag, roots in trees.items()
                if any(path == p or path.startswith(p + "/") for p in roots)}
        if path in public:
            tags.add("public")
        if path in protected:
            tags.add("compatibility")
        if re.search(r"^sys/(?:dev|contrib/dev|modules)/(?:ath|bwi|bwn|ipw|iw[lminx]|"
                     r"mwl|otus|ral|rtw|wlan|wpi|wtap|linuxkpi_wlan)", path) or (
                path.startswith("sys/compat/linuxkpi/") and "80211" in path):
            tags.add("wifi")
        if re.search(r"^sys/[^/]+/(?:include/)?vmm(?:[./_]|$)", path):
            tags.add("bhyve")
        if path.startswith(("cddl/lib/libz", "cddl/usr.libexec/z", "libexec/rc/rc.d/zfs",
                            "usr.sbin/bsdinstall/scripts/zfsboot",
                            "usr.sbin/bsdinstall/desktop/zfs")):
            tags.add("zfs")
        if path in local:
            tags.add("local_changes")
        if path in working:
            tags.add("working_changes")
        for tag in tags or ["other"]:
            groups[tag].append(path)
    return groups


def check_integration(root, row, ref):
    tip = git(root, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").strip()
    merge_base = git(root, "merge-base", "HEAD", tip).strip()
    require(merge_base == row["commit"],
            f"integrated upstream is {merge_base}, review the delta and update the release map")


def review(root, row, target):
    """Compare upstream commits, never applying incoming content to the checkout."""
    before = row["commit"]
    after = git(root, "rev-parse", "--verify", "--end-of-options", target + "^{commit}").strip()
    require(re.fullmatch("[0-9a-f]{40}", after), "invalid upstream revision")
    git(root, "merge-base", "--is-ancestor", before, after)
    version = base_version(*(git(root, "show", after + ":" + path)
                             for path in ("sys/conf/newvers.sh", "sys/sys/param.h")))
    policy = public_name.load_policy(root / "tools/adamantium/public_name.json")
    changed = git(root, "diff", "--name-only", "--no-renames", "-z", before, after).split("\0")[:-1]
    groups = review_groups(root, before, changed, policy)
    protected = len(changed) - len(groups["other"])
    remap = version != (row["upstream"], row["osreldate"])
    return {"from": before, "to": after, "upstream": version[0], "osreldate": version[1],
            "remap_required": remap, "protected_paths": protected,
            "requires_review": remap or protected > 0,
            "commits": int(git(root, "rev-list", "--count", before + ".." + after)),
            "paths": len(changed), "review": groups}


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_package(row, entry, package):
    name = entry["name"]
    require((entry["version"], entry["file"]) == (package["version"], package["path"]),
            f"package identity mismatch for {name}")
    abi = row["abi"]
    require(package["abi"] in (abi, abi.rsplit(":", 1)[0] + ":*"), f"wrong ABI for {name}")
    annotations = package.get("annotations", {})
    if package["abi"] == abi:
        built = int(annotations["FreeBSD_version"])
        require(built <= row["osreldate"], f"{name} needs newer userland")
        if "kmod" in name or package["origin"].endswith("-kmod"):
            require(built == row["osreldate"], f"wrong kernel build for {name}")
    return annotations["ports_top_git_hash"]


def package_plan(root, directory, row):
    """Bind the installer's dependency resolver to the exact offline catalogues."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "desktop_resolver", ROOT / "release/tools/fetch-desktop-firmware.py")
    resolver = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(resolver)
    groups = resolver.package_groups((root / "usr.sbin/bsdinstall/desktop/desktop-packages").read_text())
    details = {}
    profiles = {}
    base = None
    waypipe = None
    require((directory / "portal-update").exists() == ("portal-update" in row["bundles"]),
            "unexpected or missing portal supplement")
    require((directory / "waypipe").exists() == ("waypipe" in row["bundles"]),
            "unexpected or missing Waypipe supplement")
    for key in ("waypipe", "base", "portal-update"):
        if key not in row["bundles"]:
            continue
        location = directory if key == "base" else directory / key
        pin = row["bundles"][key]
        path = location / "bundle.json"
        require(sha256(path) == pin["manifest"], f"{key} manifest differs from release pin")
        data = json.loads(path.read_text())
        require(data["version"] == 1 and data["repository"].lower() == row["repository"].lower()
                and data["abi"] == row["abi"], f"unexpected {key} repository")
        files = {e["file"]: e for e in data["files"]}
        metadata = location / "packagesite.pkg"
        require(sha256(metadata) == files[metadata.name]["sha256"], f"{key} catalogue changed")
        entries = {e["name"]: e for e in data["files"] if "name" in e}
        require(len(files) == len(data["files"]) == len(entries) + 3, "duplicate package or path")
        lines = subprocess.check_output(["bsdtar", "-xOf", metadata, "packagesite.yaml"])
        packages = {}
        for package in map(json.loads, lines.splitlines()):
            name = package["name"]
            if name in entries and entries[name]["file"] == package["path"]:
                require(name not in packages, f"ambiguous {name} in {key}")
                packages[name] = package
        require(set(packages) == set(entries), f"{key} archives missing from catalogue")
        hashes = {check_package(row, entry, packages[name]) for name, entry in entries.items()}
        require(hashes == set(pin["ports_commits"]), f"{key} Ports revision drift")
        if key == "waypipe":
            require(data.get("profile") == "waypipe" and set(entries) == {"waypipe"},
                    "expected a single Waypipe archive")
            waypipe = packages["waypipe"]
            expected = {"waypipe"}
        elif key == "base":
            base = data
            require((base.get("waypipe") == "separate") == (waypipe is not None),
                    "Waypipe source does not match base manifest")
            profiles = resolver.desktop_profiles(packages, groups, waypipe=waypipe)
            profiles["core"] = resolver.core_selection(packages, groups)
            expected = set().union(*profiles.values())
            if waypipe is not None:
                expected.remove("waypipe")
        else:
            expected = resolver.portal_selection(packages, base, row["abi"])
        require(expected == set(entries), f"{key} does not match installer profiles")
        for name, package in packages.items():
            details[name] = {"version": package["version"], "origin": package["origin"],
                             "source": key, "sha256": entries[name]["sha256"]}
    return {"product": row["version"], "abi": row["abi"], "repository": row["repository"],
            "profiles": {key: sorted(names) for key, names in profiles.items()},
            "packages": details}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    lookup_parser = sub.add_parser("lookup", help="translate product, upstream, revision or ABI")
    lookup_parser.add_argument("query", nargs="?")
    check = sub.add_parser("check", help="check release inputs")
    check.add_argument("--upstream", help="also verify the exact integrated Git baseline")
    sub.add_parser("sync", help="refresh the tracked stamp after updating releases.json")
    dates = sub.add_parser("calendar", help="plan reviews and builds, never publish automatically")
    dates.add_argument("--start", type=date.fromisoformat, default=date.today())
    dates.add_argument("--days", type=int, default=90)
    compare = sub.add_parser("review", help="inventory incoming upstream changes without merging")
    compare.add_argument("--to", help="upstream Git ref, defaults to the selected branch")
    compare.add_argument("--release", help="select a mapped version or revision")
    compare.add_argument("--fail-on-protected", action="store_true",
                         help="exit 1 after reporting protected changes or a version remap")
    packages = sub.add_parser("packages", help="resolve the pinned offline installation profiles")
    packages.add_argument("directory", type=Path, help="extracted usr/freebsd-desktop")
    args = parser.parse_args()
    try:
        current, rows = catalogue()
        if args.action == "lookup":
            result = lookup(rows, args.query) if args.query else [current]
        elif args.action == "review":
            if args.release:
                matches = lookup(rows, args.release)
                require(len(matches) == 1 and "commit" in matches[0], "select one mapped release")
                current = matches[0]
            result = review(ROOT, current, args.to or "upstream/" + current["branch"])
        elif args.action == "calendar":
            result = list(schedule(args.start, args.days))
        elif args.action == "packages":
            result = package_plan(ROOT, args.directory, current)
        else:
            check_tree(ROOT, current, sync=args.action == "sync")
            if args.action == "check" and args.upstream:
                check_integration(ROOT, current, args.upstream)
            result = {"version": current["version"], "image": current["image"],
                      "abi": current["abi"], "label": current["label"], "status": "matched"}
        print(json.dumps(result, indent=2, sort_keys=True))
        if args.action == "review" and args.fail_on_protected and result["requires_review"]:
            print("Upstream changes require manual review. See the JSON report.", file=sys.stderr)
            return 1
        return 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
