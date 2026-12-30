#!/usr/local/bin/python3 -I
# SPDX-License-Identifier: BSD-2-Clause
"""Adapt Plasma System Monitor's default charts to this session's providers."""

import configparser
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time


PAGES = Path("/usr/local/share/plasma-systemmonitor")
SERVICE = "org.kde.ksystemstats1"
SENSOR_KEYS = ("highPrioritySensorIds", "lowPrioritySensorIds", "totalSensors")
APPLICATIONS = "org.kde.ksysguard.applicationstable"
WINDOWS = "org.adamantium.applications"
MEMORY = "org.adamantium.memory"
PROCESSES = "org.kde.ksysguard.processtable"
TEXT = "org.kde.ksysguard.textonly"


def inventory():
    """Read only dictionary keys, ignoring the localized sensor metadata."""
    result = subprocess.run([
        "/usr/local/bin/dbus-send", "--session", "--print-reply", "--reply-timeout=5000",
        "--dest=" + SERVICE, "/org/kde/ksystemstats1", SERVICE + ".allSensors",
    ], capture_output=True, timeout=6, check=True, env={**os.environ, "LC_ALL": "C"})
    return set(re.findall(r'dict entry\(\s*string "([^"\n]+)"\s*struct \{',
                          result.stdout.decode(errors="replace")))


def available(selectors, sensors):
    result = []
    for selector in selectors:
        pattern = re.compile(selector)
        if any(map(pattern.fullmatch, sensors)):
            result.append(selector)
    return result


def process_tables(groups):
    """FreeBSD has process data but no systemd application scopes."""
    changed = False
    for path, options in list(groups.items()):
        table = options.get("chartFace")
        if table == APPLICATIONS:
            options["chartFace"] = WINDOWS
            groups.pop((path[0], table, "General"), None)
            changed = True
            continue
        if table != PROCESSES:
            continue
        # Per-process network counters require a Linux-specific provider.
        settings = groups.setdefault((path[0], table, "General"), {})
        settings.update({
            "userFilterMode": "3",
            "sortedColumns": "name,pid,usage,memory",
            "columnWidths": "0.4,0.15,0.225,0.225",
            "columnDisplay": '{"name":"text","pid":"text","usage":"lineScaled","memory":"text"}',
        })
        changed = True
    return changed


def disk_activity(groups, face, sensors):
    """ZFS providers can expose I/O without per-partition used space."""
    pattern = "disk/(?!all).*/"
    rates = available([pattern + "read", pattern + "write"], sensors)
    if not rates:
        # Some providers export only a pool-wide activity counter.
        rates = available(["disk/all/read", "disk/all/write"], sensors)
        if rates:
            groups[(face, "Appearance")]["chartFace"] = TEXT
            groups[(face, "Sensors")]["totalSensors"] = "[]"
            return rates
    if rates:
        groups[(face, "Appearance")]["chartFace"] = TEXT
        names = available([pattern + "name"], sensors)
        if names:
            groups[(face, "Sensors")]["totalSensors"] = json.dumps(names)
            groups[(face, TEXT, "General")] = {"groupByTotal": "true"}
    return rates


def layout(groups, removed):
    """Prune empty columns, dangling separators and orphaned History titles."""
    def children(parent):
        return [path for path in groups if path[:-1] == parent]

    pending_title = None
    history = groups[("page",)].get("Title") == "History"
    for row in children(("page",)):
        if groups[row].get("isTitle") == "true":
            pending_title = row
            continue
        columns = []
        for column in children(row):
            sections = []
            separator = None
            for section in children(column):
                entry = groups[section]
                if entry.get("isSeparator") == "true":
                    separator = section
                elif entry.get("face") not in removed:
                    if history and pending_title:
                        # Standalone heading rows can overlap a line chart in
                        # Plasma's default window. Use its own heading instead.
                        face = groups[(entry["face"], "Appearance")]
                        face["showTitle"] = "true"
                        face.update({k: v for k, v in groups[pending_title].items()
                                     if k.startswith("Title")})
                        face["Title"] = face.pop("title", face["Title"])
                    if sections and separator:
                        sections.append(separator)
                    sections.append(section)
                    separator = None
            if sections:
                columns.extend([column, *sections])
        if columns:
            if pending_title and not history:
                yield pending_title
            yield row
            yield from columns
        # A provider that disappeared must not give its heading to the
        # next unlabelled row. This also scopes History translations.
        pending_title = None


def adapt(source, sensors):
    """Only transform the versioned KDE templates shipped with Workstation."""
    config = configparser.RawConfigParser(delimiters=("=",))
    config.optionxform = str
    config.read_string(source)
    groups = {tuple(key.split("][")): dict(config[key]) for key in config.sections()}
    if groups[("page",)].get("version") != "1":
        raise ValueError("Unknown System Monitor page format")

    removed = set()
    changed = process_tables(groups)
    for path, options in list(groups.items()):
        if path[-1] != "Sensors":
            continue
        for key in SENSOR_KEYS:
            if key not in options:
                continue
            # KConfig escapes the backslashes of the embedded JSON regexes.
            selectors = json.loads(options[key].replace("\\\\", "\\"))
            if not isinstance(selectors, list) or not all(isinstance(s, str) for s in selectors):
                raise ValueError("Unknown System Monitor sensor list")
            # The FreeBSD provider can report all physical memory as used
            # even with gigabytes free. Only replace the stock RAM charts.
            if key == "highPrioritySensorIds" and selectors in (
                    ["memory/physical/used"], ["memory/physical/used", "memory/swap/used"]):
                groups[(path[0], "Appearance")]["chartFace"] = MEMORY
                options[key] = json.dumps(available(selectors[1:], sensors))
                options["totalSensors"] = "[]"
                changed = True
                break
            kept = available(selectors, sensors)
            if kept == selectors:
                continue
            changed = True
            if selectors == ["disk/(?!all).*/used"]:
                kept = disk_activity(groups, path[0], sensors)
            if key == "highPrioritySensorIds" and not kept:
                removed.add(path[0])
            options[key] = json.dumps(kept, separators=(",", ":")).replace("\\", "\\\\")
    if groups[("page",)].get("Title") == "History":
        groups[("page",)]["margin"] = "1"
    elif not changed:
        return source

    # Keep the attribution, translations, priorities and native chart settings.
    lines = [source.split("[", 1)[0].rstrip(), ""]
    paths = [path for path in groups if path[0] not in removed and path[0] != "page"]
    paths.append(("page",))
    paths.extend(layout(groups, removed))
    for path in paths:
        if groups[path].get("groupByTotal") == "true":
            totals = groups[(path[0], "Sensors")].get("totalSensors")
            if totals == "[]":
                groups[path]["groupByTotal"] = "false"
        lines.append("[" + "][".join(path) + "]")
        lines.extend(key + "=" + value for key, value in groups[path].items())
        lines.append("")
    return "\n".join(lines)


def stamped(contents):
    digest = hashlib.sha256(contents).hexdigest().encode()
    return b"# Adamantium sensor defaults " + digest + b"\n" + contents


def refresh(stock, destination, sensors):
    """Leave package files, custom pages and user edits to our defaults alone."""
    if destination.is_symlink() or (destination.exists() and not destination.is_file()):
        return
    original = stock.read_bytes()
    existing = destination.read_bytes() if destination.is_file() else None
    if existing is not None and existing != original:
        if existing != stamped(existing.partition(b"\n")[2]):
            return
    page = adapt(original.decode(), sensors).encode()
    if page == original:
        if existing is not None and existing != original and destination.read_bytes() == existing:
            destination.unlink()
        return
    contents = stamped(page)
    if existing == contents:
        return
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=destination.parent)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(contents)
        if existing is None:
            try:
                os.link(name, destination)
            except FileExistsError:
                # A parallel login or the editor published this page first.
                return
        elif destination.read_bytes() == existing:
            os.replace(name, destination)
    finally:
        Path(name).unlink(missing_ok=True)


def main():
    directory = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    if not directory.is_absolute() or not PAGES.is_dir():
        return
    for attempt in range(3):
        if attempt:
            time.sleep(1)
        try:
            sensors = inventory()
        except (OSError, subprocess.SubprocessError):
            continue
        if {"cpu/all/usage", "memory/physical/used"} <= sensors:
            break
    else:
        # Never save empty charts on a transient D-Bus or daemon failure.
        sys.exit("System Monitor could not read the CPU and memory sensor inventory.")
    for name in ("overview.page", "history.page", "applications.page", "processes.page"):
        try:
            if (PAGES / name).is_file():
                refresh(PAGES / name, directory / PAGES.name / name, sensors)
        except (OSError, configparser.Error, KeyError, ValueError, re.error) as exc:
            print(f"System Monitor left {name} unchanged. {exc}", file=sys.stderr)


if __name__ == "__main__":
    main()
