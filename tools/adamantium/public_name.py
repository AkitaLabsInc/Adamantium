#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Restore Adamantium on user-facing text without rewriting compatibility code.

Run this after merging FreeBSD main. ``check`` reports public phrases that
came back and compatibility strings that disappeared. ``apply`` rewrites only
the phrases listed in public_name.json. It does not edit the kernel, uname,
package names, copyrights, or the EFI/freebsd firmware path.
"""

import argparse
import json
from pathlib import Path, PurePosixPath
import sys


ROOT = Path(__file__).resolve().parents[2]
POLICY_PATH = Path(__file__).with_name("public_name.json")
DENIED_PREFIXES = ("sys/", "contrib/", "crypto/", "cddl/")
SKIP_SUFFIXES = {".png", ".jpg", ".zip", ".gz", ".o", ".a", ".ko", ".iso"}


class PolicyError(ValueError):
    """The public-name policy itself is inconsistent."""


def load_policy(path=POLICY_PATH):
    policy = json.loads(Path(path).read_text(encoding="utf-8"))
    if policy.get("version") != 1:
        raise PolicyError("public-name policy version must be 1")
    if policy.get("product") != "Adamantium" or policy.get("upstream") != "FreeBSD":
        raise PolicyError("public-name policy has an unexpected product")
    for rule in policy["replacements"]:
        _relative(rule["path"])
        if rule["path"].startswith(DENIED_PREFIXES):
            raise PolicyError(f"replacement would edit compatibility code: {rule['path']}")
        find, replace = rule["find"], rule["replace"]
        if not find or find == replace or find in replace:
            raise PolicyError(f"unsafe replacement in {rule['path']}")
        growth = len(replace) - len(find)
        if growth > rule.get("max_growth", growth):
            raise PolicyError(f"replacement grows a size-capped banner: {rule['path']}")
    for group in ("require", "protect"):
        for rule in policy[group]:
            _relative(rule["path"])
            if not rule["text"]:
                raise PolicyError(f"empty {group} text in {rule['path']}")
    allowed = {_relative(path) for path in policy["scan"]}
    for rule in policy["watch"]:
        if not rule["text"]:
            raise PolicyError("empty watch text")
        for path in rule.get("allow", []):
            _relative(path)
    if not allowed:
        raise PolicyError("public-name scan set is empty")
    return policy


def _relative(value):
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or not value:
        raise PolicyError(f"path escapes the source tree: {value}")
    return path.as_posix()


def _file(root, relative):
    relative = _relative(relative)
    path = (Path(root) / relative).resolve()
    root = Path(root).resolve()
    if path != root and root not in path.parents:
        raise PolicyError(f"path escapes the source tree: {relative}")
    return path


def _read(root, relative):
    path = _file(root, relative)
    if not path.is_file():
        return None
    return path.read_text(encoding="utf-8")


def rewrite(root, policy):
    """Apply listed replacements. Return the relative paths that changed."""
    written = []
    for rule in policy["replacements"]:
        text = _read(root, rule["path"])
        if text is None or rule["find"] not in text:
            continue
        updated = text.replace(rule["find"], rule["replace"])
        _file(root, rule["path"]).write_text(updated, encoding="utf-8")
        written.append(rule["path"])
    return written


def check(root, policy):
    """Return findings. An empty list means the tree matches the policy."""
    findings = []
    for rule in policy["replacements"]:
        text = _read(root, rule["path"])
        if text is None:
            findings.append({"kind": "missing-file", "path": rule["path"]})
            continue
        if rule["find"] in text:
            findings.append({"kind": "revert", "path": rule["path"], "text": rule["find"]})
    for kind, group in (("missing", policy["require"]), ("protected", policy["protect"])):
        for rule in group:
            text = _read(root, rule["path"])
            if text is None:
                findings.append({"kind": "missing-file", "path": rule["path"]})
            elif rule["text"] not in text:
                findings.append({"kind": kind, "path": rule["path"], "text": rule["text"]})
    findings.extend(_watch(root, policy))
    return findings


def _watch(root, policy):
    findings = []
    seen = set()
    for relative in policy["scan"]:
        path = _file(root, relative)
        files = [path] if path.is_file() else path.rglob("*") if path.is_dir() else []
        for file in files:
            if not file.is_file() or file.suffix in SKIP_SUFFIXES:
                continue
            data = file.read_bytes()
            if b"\0" in data[:8192]:
                continue
            text = data.decode("utf-8", "replace")
            display = file.resolve().relative_to(Path(root).resolve()).as_posix()
            for rule in policy["watch"]:
                if display in rule.get("allow", []) or rule["text"] not in text:
                    continue
                for number, line in enumerate(text.splitlines(), 1):
                    if rule["text"] not in line:
                        continue
                    item = (display, number, rule["text"])
                    if item not in seen:
                        seen.add(item)
                        findings.append({
                            "kind": "watch", "path": display,
                            "line": number, "text": rule["text"],
                        })
    return findings


def _print_findings(findings):
    labels = {
        "revert": "upstream phrase returned",
        "missing": "public name missing",
        "protected": "compatibility string changed",
        "watch": "unlisted public phrase",
        "missing-file": "policy file missing",
    }
    for item in findings:
        where = item["path"]
        if "line" in item:
            where += f":{item['line']}"
        detail = item.get("text", "")
        print(f"{labels[item['kind']]}: {where}: {detail}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "apply"))
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--policy", type=Path, default=POLICY_PATH)
    args = parser.parse_args(argv)
    try:
        policy = load_policy(args.policy)
    except (OSError, json.JSONDecodeError, PolicyError) as error:
        print(f"public-name policy: {error}", file=sys.stderr)
        return 2
    if args.action == "apply":
        for path in rewrite(args.root, policy):
            print(f"updated {path}")
    findings = check(args.root, policy)
    _print_findings(findings)
    if findings:
        return 1
    print("public name matches the policy")
    return 0


if __name__ == "__main__":
    sys.exit(main())
