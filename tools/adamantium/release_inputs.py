#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Capture and verify the FreeBSD 15.2 Core evaluation inputs (P0.02)."""

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tempfile

from backport_plan import report as backport_report
from inventory import ROOT, git, revision, digest_file, source_version


# The release signing fingerprint is published in the FreeBSD committers'
# keyring. Never import it into the operator's personal keyring.
SIGNER = "82563B84D0620EDC0DFB86413897F2E22E65AD3F"
RELEASE_TAG = "24b945f579714d73bae1d2438323e1f003797074"
RELEASE = "15.2-RELEASE"
OSRELDATE = 1502000
ABI = "FreeBSD:15:amd64"
PORTS_URL = "https://pkg.FreeBSD.org/FreeBSD:15:amd64/quarterly/"
KMODS_URL = "https://pkg.FreeBSD.org/FreeBSD:15:amd64/kmods_quarterly_2/"
MEDIA = f"FreeBSD-{RELEASE}-amd64-disc1.iso"
BASE_PACKAGES = tuple(f"FreeBSD-{name}-15.2.pkg" for name in (
    "bhyve", "clang", "clang-dev", "kernel-generic", "lld", "set-devel", "set-src",
    "src", "src-sys", "toolchain", "toolchain-dev")) + ("pkg-2.9.2.pkg",)
CPUID_PATCH = "0001-vmm-legacy-cpuid.patch"
KMODS = {"drm-612-kmod", "nvidia-kmod", "nvidia-drm-612-kmod"}
SHA256 = re.compile(r"[0-9a-f]{64}")

SPEC = importlib.util.spec_from_file_location(
    "desktop_fetch", ROOT / "release/tools/fetch-desktop-firmware.py")
fetch = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fetch)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def safe_file(root, name):
    path = PurePosixPath(name)
    require(name and not path.is_absolute() and str(path) == name and
            ".." not in path.parts and "\\" not in name, f"invalid input name {name!r}")
    result = root
    for part in path.parts:
        result = result / part
        require(not result.is_symlink(), f"linked input: {name}")
    require(result.is_file(), f"missing input: {name}")
    return result


def file_records(root, names):
    records = {}
    for name in sorted(set(names)):
        path = safe_file(root, name)
        records[name] = {"sha256": digest_file(path), "bytes": path.stat().st_size}
    return records


def verify_files(root, records):
    for name, entry in records.items():
        require(SHA256.fullmatch(entry["sha256"]) and type(entry["bytes"]) is int
                and entry["bytes"] >= 0, f"invalid input record: {name}")
        path = safe_file(root, name)
        require(path.stat().st_size == entry["bytes"] and digest_file(path) == entry["sha256"],
                f"input checksum mismatch: {name}")


def read_member(path, member, limit):
    # Bound the size even before authenticating an untrusted catalogue.
    with subprocess.Popen(["bsdtar", "-xOf", str(path), member],
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        data = process.stdout.read(limit + 1)
        if len(data) > limit:
            process.kill()
            process.wait()
            raise ValueError(f"oversized archive member: {member}")
        require(process.wait(timeout=120) == 0, f"missing or invalid archive member: {member}")
        return data


def verify_release_media(root, source, base_commit):
    directory = "downloads/"
    key = safe_file(root, directory + "release-key.asc")
    signed = safe_file(root, directory + "CHECKSUM.SHA256.asc")
    tag, marker, signature = git(source, "cat-file", "tag", RELEASE_TAG, raw=True).partition(
        b"-----BEGIN PGP SIGNATURE-----")
    require(marker and tag.startswith(
        f"object {base_commit}\ntype commit\ntag release/15.2.0\n".encode()),
        "release tag does not identify the pinned base")
    with tempfile.TemporaryDirectory(prefix="adamantium-keyring-") as home:
        base = ["gpg", "--homedir", home, "--batch", "--no-options"]
        listing = subprocess.check_output(base + ["--with-colons", "--show-keys", str(key)],
                                          stderr=subprocess.DEVNULL, text=True, timeout=30)
        fingerprints = [row.split(":")[9] for row in listing.splitlines() if row.startswith("fpr:")]
        require(fingerprints and fingerprints[0] == SIGNER and
                sum(row.startswith("pub:") for row in listing.splitlines()) == 1,
                "unexpected FreeBSD release signing key")
        subprocess.run(base + ["--import", str(key)], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=30, check=True)
        tag_file = Path(home) / "tag"
        tag_signature = Path(home) / "tag.asc"
        tag_file.write_bytes(tag)
        tag_signature.write_bytes(marker + signature)
        for verify_args in ([str(signed)], [str(tag_signature), str(tag_file)]):
            result = subprocess.run(base + ["--status-fd", "1", "--verify", *verify_args],
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    text=True, timeout=30, check=True)
            require(any(row.startswith(f"[GNUPG:] VALIDSIG {SIGNER} ")
                        for row in result.stdout.splitlines()), "unexpected release signature")
        clear = subprocess.check_output(base + ["--decrypt", str(signed)],
                                        stderr=subprocess.DEVNULL, text=True, timeout=30)
    checksums = dict(re.findall(r"^SHA256 \(([^)]+)\) = ([0-9a-f]{64})$", clear, re.M))
    names = [directory + n for n in ("release-key.asc", "CHECKSUM.SHA256.asc", MEDIA, MEDIA + ".xz")]
    for filename in (MEDIA, MEDIA + ".xz"):
        require(filename in checksums and digest_file(safe_file(root, directory + filename)) == checksums[filename],
                f"official release image checksum mismatch: {filename}")
    # These compiler, source and kernel package bytes are covered by the
    # verified disc1 checksum. Record individual digests for native workers.
    image = safe_file(root, directory + MEDIA)
    base_packages = {}
    for name in (*BASE_PACKAGES, "pkg-static"):
        member = ("usr/local/sbin/pkg-static" if name == "pkg-static" else
                  "usr/freebsd-packages/offline/" + name)
        data = read_member(image, member, 256 * 1024 * 1024)
        base_packages[member] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    return {"signer": SIGNER, "release_tag": RELEASE_TAG, "image": directory + MEDIA,
            "compressed": directory + MEDIA + ".xz", "base_packages": base_packages,
            "checksum_signature": directory + "CHECKSUM.SHA256.asc",
            "public_key": directory + "release-key.asc"}, names


def ports_fingerprints(source, base):
    trusted, revoked = set(), set()
    for folder, fingerprints in (("trusted", trusted), ("revoked", revoked)):
        paths = git(source, "ls-tree", "-r", "--name-only", base, f"share/keys/pkg/{folder}").splitlines()
        for path in paths:
            value = git(source, "show", f"{base}:{path}")
            found = re.search(r'^fingerprint:\s*"([0-9a-f]{64})"', value, re.M)
            if found and re.search(r'^function:\s*"sha256"', value, re.M):
                fingerprints.add(found[1])
    require(trusted - revoked, "release source supplies no trusted Ports fingerprints")
    return trusted - revoked


def authenticated_member(path, name, trusted):
    data = read_member(path, name, 256 * 1024 * 1024)
    pub = read_member(path, name + ".pub", 32 * 1024)
    signature = read_member(path, name + ".sig", 32 * 1024)
    fingerprint = hashlib.sha256(pub).hexdigest()
    require(fingerprint in trusted, f"untrusted repository signer: {path.name}")
    # pkg's RSA catalogue signature signs the ASCII SHA-256 digest of
    # the uncompressed member. Verify it using the release's pinned key.
    with tempfile.TemporaryDirectory(prefix="adamantium-pkg-signature-") as directory:
        key = Path(directory) / "key.pem"
        sig = Path(directory) / "signature"
        key.write_bytes(pub)
        sig.write_bytes(signature)
        result = subprocess.run(
            ["openssl", "dgst", "-sha256", "-verify", str(key), "-signature", str(sig)],
            input=hashlib.sha256(data).hexdigest().encode(), stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=30)
        require(result.returncode == 0, f"repository signature failed: {path.name}")
    return data, fingerprint


def indexed_packages(rows):
    result = {}
    ambiguous = set()
    for entry in rows:
        name = entry["name"]
        if name in result:
            ambiguous.add(name)
        result[name] = entry
    return result, ambiguous


def catalogue(root, directory, trusted):
    site, signer = authenticated_member(safe_file(root, directory + "/packagesite.pkg"),
                                        "packagesite.yaml", trusted)
    data, data_signer = authenticated_member(safe_file(root, directory + "/data.pkg"),
                                             "data", trusted)
    rows, site_ambiguous = indexed_packages(json.loads(line) for line in site.splitlines() if line)
    alternate, data_ambiguous = indexed_packages(json.loads(data)["packages"])
    require(signer == data_signer, "repository catalogues have different signers")
    return rows, alternate, signer, site_ambiguous | data_ambiguous


def package_record(root, primary, alternate, name, relative, kernel=False):
    entry = primary[name]
    other = alternate.get(name, {})
    require(all(other.get(key) == entry.get(key) for key in ("name", "version", "origin", "path", "sum", "abi")),
            f"catalogues disagree for {name}")
    require(entry["abi"] in (ABI, "FreeBSD:15:*"), f"wrong Ports ABI: {name}")
    annotations = entry.get("annotations", {})
    osreldate = annotations.get("FreeBSD_version")
    if kernel:
        require(str(osreldate) == str(OSRELDATE), f"kernel package targets another OS version: {name}")
    path = safe_file(root, relative)
    require(fetch.archive_matches(path, entry["sum"]) and
            path.stat().st_size == entry["pkgsize"], f"repository checksum or size mismatch: {name}")
    return {
        "name": name, "origin": entry["origin"], "version": entry["version"], "abi": entry["abi"],
        "osreldate": osreldate, "ports_top_git_hash": annotations.get("ports_top_git_hash"),
        "port_git_hash": annotations.get("port_git_hash"), "build_timestamp": annotations.get("build_timestamp"),
        "licenses": entry.get("licenses", []), "dependencies": {
            dep: info["version"] for dep, info in sorted(entry.get("deps", {}).items())},
        "catalogue_digest": entry["sum"], "file": relative,
    }


def check_bundle(root, trusted, groups):
    directory = "packages/desktop-ports"
    rows, alternate, signer, ambiguous = catalogue(root, directory, trusted)
    core = fetch.core_selection(rows, groups)
    firmware = fetch.firmware_selection(rows)
    # Official catalogues can contain the same package name at different
    # origins, for example openssl. Refuse ambiguity in the selected
    # dependency closure without rejecting unrelated catalogue entries.
    require(not ambiguous & (core | firmware), "ambiguous Core or firmware package in catalogue")
    files = [directory + "/" + n for n in ("meta.conf", "packagesite.pkg", "data.pkg", "bundle.json")]
    bundle = json.loads(safe_file(root, directory + "/bundle.json").read_text())
    require(bundle["version"] == 1 and bundle["abi"] == ABI and bundle.get("profile") == "core"
            and bundle["repository"].lower() == PORTS_URL.lower(), "wrong Core package bundle")
    listed = {entry["file"]: entry["sha256"] for entry in bundle["files"]}
    require(len(listed) == len(bundle["files"]) and
            set(listed) == {"meta.conf", "data.pkg", "packagesite.pkg"} |
            {fetch.package_path(rows[name]) for name in core}, "unexpected Core package closure")

    packages = []
    for name in sorted(core):
        relative = fetch.package_path(rows[name])
        file = directory + "/" + relative
        packages.append(package_record(root, rows, alternate, name, file))
    for name, expected in listed.items():
        file = directory + "/" + name
        require(digest_file(safe_file(root, file)) == expected, f"Core manifest mismatch: {name}")
        files.append(file)

    firmware_data = json.loads(safe_file(root, "packages/packages.json").read_text())
    require(firmware_data["version"] == 1 and firmware_data["abi"] == ABI and
            firmware_data["repository"].lower() == PORTS_URL.lower(), "wrong firmware package bundle")
    require(digest_file(safe_file(root, "packages/packagesite.pkg")) ==
            digest_file(safe_file(root, directory + "/packagesite.pkg")), "firmware catalogue changed")
    files.extend(("packages/packages.json", "packages/packagesite.pkg"))
    listed_firmware = {entry["name"]: entry for entry in firmware_data["packages"]}
    require(len(listed_firmware) == len(firmware_data["packages"]) and set(listed_firmware) == firmware,
            "unexpected firmware dependency closure")
    firmware_packages = []
    for name in sorted(firmware):
        row = listed_firmware[name]
        filename = f"{name}-{rows[name]['version']}.pkg"
        require(row["file"] == filename and row["version"] == rows[name]["version"],
                f"firmware manifest identity changed: {name}")
        relative = "packages/" + filename
        require(digest_file(safe_file(root, relative)) == row["sha256"], f"firmware manifest mismatch: {name}")
        firmware_packages.append(package_record(root, rows, alternate, name, relative))
        files.append(relative)
    return {"repository": PORTS_URL, "signer_sha256": signer,
            "unselected_ambiguous_names": sorted(ambiguous),
            "core": packages, "firmware": firmware_packages}, files


def check_kernel_bundle(root, trusted):
    directory = "kmods-quarterly-2"
    rows, alternate, signer, ambiguous = catalogue(root, directory, trusted)
    selected = fetch.dependency_closure(rows, KMODS)
    require(not ambiguous & selected, "ambiguous kernel module package in catalogue")
    listed = json.loads(safe_file(root, directory + "/selected.json").read_text())
    require(len(listed) == len(selected) and {row["name"] for row in listed} == selected,
            "unexpected kernel module selection")
    packages = []
    files = [directory + "/" + n for n in ("meta.conf", "packagesite.pkg", "data.pkg", "selected.json")]
    for entry in sorted(listed, key=lambda row: row["name"]):
        name = entry["name"]
        require(entry["path"] == fetch.package_path(rows[name]) and entry["version"] == rows[name]["version"],
                f"kernel module manifest changed: {name}")
        relative = directory + "/" + entry["path"]
        packages.append(package_record(root, rows, alternate, name, relative, kernel=True))
        files.append(relative)
    return {"repository": KMODS_URL, "signer_sha256": signer, "packages": packages,
            "qualification": "stock ABI candidates; rebuild and test against the integrated kernel"}, files


def pin(root, ref):
    commit = revision(root, ref)
    require(commit, "required Git commit is unavailable")
    tree = git(root, "rev-parse", "--verify", commit + "^{tree}").strip()
    return {"commit": commit, "tree": tree}


def check_checkout(root, expected, objects_only):
    bare = git(root, "rev-parse", "--is-bare-repository").strip() == "true"
    require(pin(root, "HEAD") == expected, "worker checked out a different Git revision")
    if bare:
        require(objects_only, "worker needs a materialized, clean source checkout")
    elif not objects_only:
        require(Path(git(root, "rev-parse", "--show-toplevel").strip()).resolve() == root.resolve(),
                "worker path is not the repository root")
        require(not git(root, "status", "--porcelain=v1", "--untracked-files=all", "-z"),
                "worker checkout has local modifications")


def collect(args, refs):
    source, ports, manager, root = args.source, args.ports, args.manager, args.inputs
    base = pin(source, refs["base"])
    upstream = pin(source, refs["development_upstream"])
    development = pin(source, refs["development"])
    ports_pin = pin(ports, refs["ports"])
    manager_pin = pin(manager, refs["manager"])
    versions = source_version(git(source, "show", base["commit"] + ":sys/conf/newvers.sh"))
    require(versions == {"revision": "15.2", "branch": "RELEASE"}, "expected the selected 15.2 release")
    header = git(source, "show", base["commit"] + ":sys/sys/param.h")
    require(re.search(r"^#define\s+__FreeBSD_version\s+1502000\b", header, re.M),
            "unexpected release OSVERSION")
    require(git(source, "merge-base", upstream["commit"], development["commit"]).strip() ==
            upstream["commit"], "development overlay has a different base")

    media, files = verify_release_media(root, source, base["commit"])
    trusted = ports_fingerprints(source, base["commit"])
    groups = fetch.package_groups(git(source, "show",
        development["commit"] + ":usr.sbin/bsdinstall/desktop/desktop-packages"))
    ordinary, ordinary_files = check_bundle(root, trusted, groups)
    modules, module_files = check_kernel_bundle(root, trusted)
    # The binary repository is incremental. Check the recorded source
    # ancestors independently of the pinned source-build snapshot.
    package_ancestors = sorted({row["ports_top_git_hash"] for row in
                                ordinary["core"] + ordinary["firmware"]
                                if row["ports_top_git_hash"]})
    for commit in package_ancestors:
        require(re.fullmatch(r"[0-9a-f]{40}", commit) and
                revision(ports, commit) == commit and
                git(ports, "merge-base", commit, ports_pin["commit"], optional=True) == commit + "\n",
                "package build source is outside the locked Ports history")
    files.extend(ordinary_files + module_files)
    files.extend(("firmware/OVMF_CODE.4m.fd", "firmware/OVMF_VARS.4m.fd", "firmware/ovmf.json",
                  "fork.delta", "backport-plan.json"))
    plan = json.loads(safe_file(root, "backport-plan.json").read_text())
    require(plan == backport_report(source, base["commit"], upstream["commit"], development["commit"]),
            "backport ledger disagrees with the locked source delta")
    patch_digest = plan["fork_patch_sha256"]
    require(digest_file(safe_file(root, "fork.delta")) == patch_digest, "fork patch does not match Git")
    merged = plan["merge"]
    evaluation_patch = "evaluation/" + CPUID_PATCH
    require(digest_file(safe_file(root, evaluation_patch)) ==
            digest_file(ROOT / "tools/adamantium/backports" / CPUID_PATCH),
            "evaluation CPUID backport differs from the candidate source")
    files.append(evaluation_patch)
    return {
        "version": 1, "task": "P0.02", "target": {
            "release": RELEASE, "architecture": "amd64", "abi": ABI, "osreldate": OSRELDATE,
            "expected_support_end": "2027-09-30",
        },
        "base": base, "development_upstream": upstream, "development": development,
        "ports": ports_pin, "ports_branch": "2026Q4", "manager": manager_pin,
        "ports_binary_build_ancestors": package_ancestors,
        "media": media, "ports_packages": ordinary, "kernel_packages": modules,
        "ovmf": json.loads(safe_file(root, "firmware/ovmf.json").read_text()),
        "backport": {"patch_sha256": patch_digest, "conflicts": merged["conflicts"],
                     "status": "requires backport" if merged["conflicts"] else "native build pending",
                     "evaluation_patch": evaluation_patch},
        "artifacts": file_records(root, files),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    for action in ("capture", "verify"):
        sub = actions.add_parser(action)
        sub.add_argument("--inputs", type=Path, required=True)
        sub.add_argument("--source", type=Path, default=ROOT)
        sub.add_argument("--manager", type=Path, default=ROOT.parent / "vm-bhyve")
        sub.add_argument("--ports", type=Path, required=True)
        if action == "capture":
            sub.add_argument("--base", default="refs/remotes/upstream/releng/15.2")
            sub.add_argument("--development-upstream", default="refs/remotes/upstream/main")
            sub.add_argument("--development", default="HEAD")
            sub.add_argument("--ports-ref", default="HEAD")
            sub.add_argument("--manager-ref", default="HEAD")
        else:
            sub.add_argument("lock", type=Path)
            sub.add_argument("--objects-only", action="store_true",
                             help="verify pinned Git objects before materializing worker checkouts")
    args = parser.parse_args()
    try:
        for key in ("inputs", "source", "ports", "manager"):
            setattr(args, key, getattr(args, key).resolve(strict=True))
        if args.action == "capture":
            refs = {"base": args.base, "development_upstream": args.development_upstream,
                    "development": args.development, "ports": args.ports_ref, "manager": args.manager_ref}
            print(json.dumps(collect(args, refs), indent=2, sort_keys=True))
        else:
            locked = json.loads(args.lock.read_text())
            require(type(locked["version"]) is int and locked["version"] == 1, "unsupported release lock format")
            verify_files(args.inputs, locked["artifacts"])
            refs = {key: locked[key]["commit"] for key in (
                "base", "development_upstream", "development", "ports", "manager")}
            for name, root in (("development", args.source), ("ports", args.ports), ("manager", args.manager)):
                check_checkout(root, locked[name], args.objects_only)
            actual = collect(args, refs)
            require(actual == locked, "release input manifest differs from the locked inputs")
            print(json.dumps({"status": "verified inputs", "artifacts": len(actual["artifacts"]),
                              "backport_conflicts": len(actual["backport"]["conflicts"]),
                              "objects_only": args.objects_only}, sort_keys=True))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(f"release_inputs: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
