# SPDX-License-Identifier: BSD-2-Clause
"""Exercise forward/reverse mapping, package boundaries and installed identity."""

from datetime import date
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import product_release as release


class Mapping(unittest.TestCase):
    def setUp(self):
        self.row, self.rows = release.catalogue()

    def test_selected_checkout(self):
        release.check_tree(release.ROOT, self.row)
        self.assertIn(self.row, release.lookup(self.rows, self.row["abi"]))
        self.assertEqual(release.lookup(self.rows, self.row["image"]), [self.row])
        self.assertEqual(release.lookup(self.rows, self.row["version"]), [self.row])
        self.assertEqual(release.lookup(self.rows, self.row["revision"]), [self.row])

    def test_legacy_and_reverse_lookup(self):
        results = release.lookup(self.rows, "16.0-CURRENT")
        self.assertTrue({"R12", "R13", "R14", "R15", "R16", "R17", "R18", "R19"}
                        <= {r["revision"] for r in results})
        self.assertNotIn("version", release.lookup(self.rows, "R13")[0])
        with self.assertRaisesRegex(ValueError, "no release"):
            release.lookup(self.rows, "0.999.1")

    def test_candidate_comes_from_input_lock(self):
        row, = release.lookup(self.rows, "0.1.0-rc.1")
        self.assertTrue(row["planned"])
        self.assertEqual(row["abi"], "FreeBSD:15:amd64")
        self.assertEqual(row["kmods"], "kmods_quarterly_2")
        self.assertNotIn("image", row)

    def test_reject_version_or_channel_drift(self):
        for changes in ({"version": "00.1.0"}, {"version": "1.0.0"},
                        {"channel": "stable"}, {"packages": "quarterly"},
                        {"osreldate": 1502000}, {"commit": "main"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                release.expand(self.row | changes, release.ROOT)

    def test_duplicate_release_not_selected(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp) / "tools/adamantium"
            p.mkdir(parents=True)
            data = {"schema": 1, "releases": [self.row, self.row],
                    "current": self.row["version"], "legacy": []}
            (p / "releases.json").write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, "duplicate"):
                release.catalogue(Path(temp))

    def test_calendar_across_year_boundary(self):
        days = {e["date"]: e["events"] for e in release.schedule(date(2026, 12, 26), 21)}
        self.assertIn("quarterly Ports and base review", days["2027-01-04"])
        self.assertEqual(days["2026-12-30"], ["preview build"])
        self.assertEqual(days["2027-01-12"], ["maintenance decision"])
        with self.assertRaises(ValueError):
            list(release.schedule(date.today(), 0))

    def test_pinned_catalogue_and_kernel(self):
        entry = {"name": "graphics-kmod", "version": "2", "file": "All/graphics.pkg"}
        package = {"version": "2", "path": entry["file"], "abi": self.row["abi"],
                   "origin": "graphics/test-kmod", "annotations": {
                       "FreeBSD_version": str(self.row["osreldate"]), "ports_top_git_hash": "a" * 40}}
        self.assertEqual(release.check_package(self.row, entry, package), "a" * 40)
        for changed in ({"abi": "FreeBSD:15:amd64"}, {"version": "1"}, {"path": "All/other.pkg"},
                        {"annotations": {"FreeBSD_version": str(self.row["osreldate"] - 1)}}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                release.check_package(self.row, entry, package | changed)

    def test_modified_catalogue_rejected_before_reading(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder)
            (p / "portal-update").mkdir()
            (p / "bundle.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "manifest differs"):
                release.package_plan(release.ROOT, p, self.row)

    def test_upstream_pin_and_changed_paths(self):
        values = ["a" * 40, "", 'REVISION="16.1"\nBRANCH="CURRENT"\n',
                  "#define __FreeBSD_version 1601000\n",
                  "stand/a.lua\0sys/sys/param.h\0etc/pkg/p.conf\0", "stand/a.lua\0", "2"]
        with patch.object(release, "git", side_effect=values):
            report = release.review(release.ROOT, self.row, "upstream/main")
        self.assertTrue(report["remap_required"])
        self.assertEqual(report["review"]["local_changes"], ["stand/a.lua"])
        self.assertIn("stand/a.lua", report["review"]["public"])
        self.assertIn("etc/pkg/p.conf", report["review"]["packages"])
        with patch.object(release, "git", side_effect=["a" * 40, "b" * 40]):
            with self.assertRaisesRegex(ValueError, "integrated upstream"):
                release.check_integration(release.ROOT, self.row, "upstream/main")

    def test_installed_identity_and_partial_upgrade(self):
        script = (release.ROOT / "libexec/rc/rc.d/os-release").read_text()
        function = script[script.index("osrelease_start()"):script.index("# doesn't make sense")]
        function = function.replace("/usr/share/misc/adamantium-release", "$1")
        shell = """
set -e
startmsg() { :; }
uname() { case "$1" in -U) echo "$USERLAND";; -p) echo amd64;; esac; }
install() { cat "$t"; }
mktemp() { command mktemp; }
osrelease_start "$1"
"""
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder)
            (p / "stamp").write_text(release.stamp(self.row))
            version = p / "freebsd-version"
            version.write_text("#!/bin/sh\necho " + self.row["upstream"] + "\n")
            version.chmod(0o755)
            for matched in (True, False):
                userland = self.row["osreldate"] if matched else 0
                result = subprocess.check_output(
                    ["sh", "-c", function + shell, "test", "stamp"], cwd=p, text=True,
                    env={"PATH": str(p) + ":/bin:/usr/bin", "USERLAND": str(userland)})
                self.assertIn("ID=freebsd\n", result)
                self.assertIn('FREEBSD_VERSION="' + self.row["upstream"] + '"', result)
                self.assertEqual("ADAMANTIUM_VERSION=" in result, matched)
                visible = self.row["version"] if matched else self.row["upstream"]
                self.assertIn('PRETTY_NAME="Adamantium ' + visible + '"', result)
