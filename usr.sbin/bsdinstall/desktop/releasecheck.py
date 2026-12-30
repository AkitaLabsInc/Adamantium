#!/usr/local/bin/python3 -I
# SPDX-License-Identifier: BSD-2-Clause
"""Read-only checks for published Adamantium releases."""

import http.client
import json
from pathlib import Path
import platform
import re
import subprocess
import sys
from urllib.parse import quote

EDITION = Path("/usr/local/etc/adamantium/edition")
PROJECT = "AkitaLabsInc/Adamantium"
VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-(dev|rc)\.([1-9][0-9]*))?")
CHANNEL = {"dev": "preview", "rc": "candidate", None: "stable"}
LIMIT = 4 * 1024 * 1024


def parse_version(value):
    match = VERSION.fullmatch(value)
    if not match:
        raise ValueError("Invalid Adamantium version")
    major, minor, patch, suffix, sequence = match.groups()
    return CHANNEL[suffix], tuple(map(int, (major, minor, patch, sequence or 0)))


def installed():
    # rc.d/os-release checks the stamp against the actual userland and architecture.
    info = platform.freedesktop_os_release()
    version = info.get("ADAMANTIUM_VERSION", "")
    channel = info.get("ADAMANTIUM_CHANNEL")
    if not version or parse_version(version)[0] != channel:
        raise ValueError("Cannot identify this Adamantium installation")
    edition = EDITION.read_text().strip()
    if edition not in ("core", "workstation") or info.get("VARIANT_ID", edition) != edition:
        raise ValueError("Cannot identify the installed Adamantium edition")
    return version, channel, platform.machine(), edition


def latest(releases, version, channel, architecture, edition="workstation"):
    """A source tag, draft, different edition or build on a different channel is not an update."""
    current_channel, best = parse_version(version)
    if current_channel != channel or edition not in ("workstation", "core") or not isinstance(releases, list):
        raise ValueError("Invalid Adamantium release information")
    result = None
    for row in releases:
        if not isinstance(row, dict) or not isinstance(row.get("tag_name"), str):
            raise ValueError("Invalid release entry")
        tag = row["tag_name"]
        if not tag.startswith("adamantium/v") or row.get("draft") is not False:
            continue
        candidate = tag.removeprefix("adamantium/v")
        if not VERSION.fullmatch(candidate):
            continue
        target_channel, number = parse_version(candidate)
        if target_channel != channel or number <= best or (channel == "stable" and row.get("prerelease")):
            continue
        image = f"Adamantium-{candidate}-{architecture}-{edition}.iso"
        # The image itself may be hosted separately. Only link to the project
        # release page, never download or execute a URL from the response.
        if not any(isinstance(a, dict) and a.get("state") == "uploaded" and
                   a.get("name") in (image, image + ".sha256", image + ".sha512")
                   for a in row.get("assets", [])):
            continue
        best = number
        result = dict(version=candidate,
                      url=f"https://github.com/{PROJECT}/releases/tag/{quote(tag, safe='')}")
    return result


def published():
    # A fixed TLS origin. Do not follow redirects to mirrors or other projects.
    releases = []
    remaining = LIMIT
    for page in range(1, 9):
        client = http.client.HTTPSConnection("api.github.com", timeout=8)
        try:
            path = f"/repos/{PROJECT}/releases?per_page=100"
            if page > 1:
                path += f"&page={page}"
            client.request("GET", path, headers={"Accept": "application/vnd.github+json",
                                                 "User-Agent": "Adamantium-Discover"})
            response = client.getresponse()
            if response.status != 200:
                raise ValueError(f"Release service returned HTTP {response.status}")
            data = response.read(remaining + 1)
            remaining -= len(data)
            if remaining < 0:
                raise ValueError("Release list is too large")
            rows = json.loads(data)
            if not isinstance(rows, list):
                raise ValueError("Invalid Adamantium release list")
            releases.extend(rows)
            # Use only the relation. Construct the next request on our own
            # origin and never follow URLs supplied in the response.
            if 'rel="next"' not in response.getheader("Link", ""):
                return releases
        finally:
            client.close()
    raise ValueError("Incomplete release list. Check the Adamantium releases page.")


def check():
    version, channel, arch, edition = installed()
    try:
        update = latest(published(), version, channel, arch, edition)
    except (http.client.HTTPException, TypeError, RecursionError) as exc:
        raise ValueError("Invalid response from the Adamantium release service") from exc
    return dict(version=version, channel=channel, edition=edition, architecture=arch, update=update)


def main():
    try:
        result = check()
    except (OSError, http.client.HTTPException, ValueError, TypeError, RecursionError) as exc:
        print(f"Unable to check Adamantium releases. {exc}", file=sys.stderr)
        return 1
    if sys.argv[1:] == ["--notify"]:
        if result["update"]:
            subprocess.run(["/usr/local/bin/notify-send", "--app-name=Discover",
                            "--icon=system-software-update", "Adamantium update available",
                            f'Open Adamantium Updates to review {result["update"]["version"]}.'],
                           check=False)
    else:
        print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
