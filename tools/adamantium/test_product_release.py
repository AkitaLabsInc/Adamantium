# SPDX-License-Identifier: BSD-2-Clause
"""Exercise forward/reverse mapping, package boundaries and installed identity."""

from contextlib import redirect_stderr, redirect_stdout
from datetime import date
import io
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
            root = Path(folder)
            for name in self.row["bundles"]:
                bundle = root if name == "base" else root / name
                bundle.mkdir(exist_ok=True)
                (bundle / "bundle.json").write_text("invalid JSON")
            with self.assertRaisesRegex(ValueError, "manifest differs"):
                release.package_plan(release.ROOT, root, self.row)

    def test_upstream_pin_and_changed_paths(self):
        values = ["a" * 40, "", 'REVISION="16.1"\nBRANCH="CURRENT"\n',
                  "#define __FreeBSD_version 1601000\n",
                  "stand/a.lua\0sys/sys/param.h\0etc/pkg/p.conf\0", "stand/a.lua\0", "", "2"]
        with patch.object(release, "git", side_effect=values):
            report = release.review(release.ROOT, self.row, "upstream/main")
        self.assertTrue(report["remap_required"])
        self.assertTrue(report["requires_review"])
        self.assertEqual(report["protected_paths"], 3)
        self.assertEqual(report["review"]["local_changes"], ["stand/a.lua"])
        self.assertIn("stand/a.lua", report["review"]["public"])
        self.assertIn("etc/pkg/p.conf", report["review"]["packages"])
        with patch.object(release, "git", side_effect=["a" * 40, "b" * 40]):
            with self.assertRaisesRegex(ValueError, "integrated upstream"):
                release.check_integration(release.ROOT, self.row, "upstream/main")

    def os_release(self, edition=None, *, stamp=None, userland=None, override=None):
        script = (release.ROOT / "libexec/rc/rc.d/os-release").read_text()
        function = script[script.index(": ${osrelease_file"):script.index("# doesn't make sense")]
        function = function.replace("/usr/share/misc/adamantium-release", "stamp")
        function = function.replace("/usr/local/etc/adamantium/edition", "edition")
        defaults = (release.ROOT / "libexec/rc/rc.conf").read_text()
        settings = [line for line in defaults.splitlines() if line.startswith("osrelease_")]
        if override:
            settings.append('osrelease_home_url="$OVERRIDE"')
        shell = """
set -e
startmsg() { :; }
uname() { case "$1" in -U) echo "$USERLAND";; -p) echo amd64;; esac; }
install() { cat "$t"; }
mktemp() { command mktemp; }
osrelease_start
"""
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder)
            if edition is not None:
                (p / "edition").write_text(edition + "\n")
            (p / "stamp").write_text(release.stamp(self.row) if stamp is None else stamp)
            version = p / "freebsd-version"
            version.write_text("#!/bin/sh\necho " + self.row["upstream"] + "\n")
            version.chmod(0o755)
            if userland is None:
                userland = self.row["osreldate"]
            result = subprocess.check_output(
                ["sh", "-c", "\n".join(settings + [function, shell])], cwd=p, text=True,
                env={"PATH": str(p) + ":/bin:/usr/bin", "USERLAND": str(userland),
                     "OVERRIDE": override or ""})
        return {key: value.strip('"') for key, value in
                (line.split("=", 1) for line in result.splitlines())}

    def test_installed_identity_and_partial_upgrade(self):
        for edition in ("workstation", "core", None, "invalid"):
            with self.subTest(edition=edition):
                info = self.os_release(edition)
                self.assertEqual(info["ID"], "freebsd")
                self.assertEqual(info["FREEBSD_VERSION"], self.row["upstream"])
                abi_version = self.row["upstream"].split("-")[0]
                self.assertEqual(info["VERSION_ID"], abi_version)
                self.assertEqual(info["CPE_NAME"], "cpe:/o:freebsd:freebsd:" + abi_version)
                self.assertEqual(info["VERSION"], self.row["version"])
                self.assertEqual(info["ADAMANTIUM_VERSION"], self.row["version"])
                self.assertEqual(info["PRETTY_NAME"], "Adamantium " + self.row["version"])
                self.assertEqual(info["BUILD_ID"], self.row["revision"])
                self.assertEqual(info["ADAMANTIUM_CHANNEL"], self.row["channel"])
                channel = self.row["channel"].title() + " channel"
                if edition in ("workstation", "core"):
                    self.assertEqual(info["VARIANT_ID"], edition)
                    self.assertEqual(info["VARIANT"], edition.title() + " · " + channel)
                else:
                    self.assertNotIn("VARIANT_ID", info)
                    self.assertEqual(info["VARIANT"], channel)

        stamp = release.stamp(self.row)
        for options in (dict(userland=0), dict(stamp=""),
                        dict(stamp=stamp.replace(self.row["channel"], "other")),
                        dict(stamp=stamp.replace(self.row["revision"], 'R1"'))):
            with self.subTest(options=options):
                info = self.os_release("workstation", **options)
                self.assertEqual(info["PRETTY_NAME"], "Adamantium")
                self.assertEqual(info["FREEBSD_VERSION"], self.row["upstream"])
                self.assertEqual(info["VARIANT"], "Workstation")
                for key in ("VERSION", "BUILD_ID", "ADAMANTIUM_VERSION", "ADAMANTIUM_CHANNEL"):
                    self.assertNotIn(key, info)

    def test_product_links_and_local_override(self):
        info = self.os_release()
        for key in ("HOME_URL", "DOCUMENTATION_URL", "SUPPORT_URL", "BUG_REPORT_URL"):
            self.assertIn("/Adamantium/", info[key])
        local = "https://example.org/desktop"
        self.assertEqual(self.os_release(override=local)["HOME_URL"], local)

    def test_candidate_and_stable_identity(self):
        candidate, = release.lookup(self.rows, "0.1.0-rc.1")
        for version, channel in (("0.1.0-rc.1", "candidate"), ("0.1.0", "stable")):
            with self.subTest(channel=channel):
                self.row = dict(candidate, revision="R1", channel=channel, version=version)
                info = self.os_release("core")
                self.assertEqual(info["VERSION"], version)
                self.assertEqual(info["VARIANT"], f"Core · {channel.title()} channel")
                wrong_ports = dict(self.row, ports="main", packages="latest")
                info = self.os_release("core", stamp=release.stamp(wrong_ports))
                self.assertNotIn("ADAMANTIUM_VERSION", info)


class UpstreamReview(unittest.TestCase):
    """Exercise the gate against real commits, index entries and worktree files."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.git("init", "-q")
        self.write("sys/conf/newvers.sh", 'REVISION="16.0"\nBRANCH="CURRENT"\n')
        self.write("sys/sys/param.h", "#define __FreeBSD_version 1600033\n")
        self.write("tools/adamantium/public_name.json", release.public_name.POLICY_PATH.read_text())
        self.write(".gitignore", "ignored/\n")
        self.write("stand/old.lua")
        self.write("examples/edited")
        self.write("examples/staged")
        self.write("examples/deleted")
        self.commit()
        self.row = {"commit": self.git("rev-parse", "HEAD"), "upstream": "16.0-CURRENT",
                    "osreldate": 1600033}
        self.git("checkout", "-qb", "incoming")

    def git(self, *args):
        return release.git(self.root, "-c", "user.name=Test", "-c", "user.email=test@example.org",
                           "-c", "commit.gpgsign=false", *args).strip()

    def write(self, name, text="base\n"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def commit(self):
        self.git("add", "-f", ".")
        self.git("commit", "-qm", "fixture")

    def checkout_downstream(self):
        self.commit()
        self.git("checkout", "-qb", "downstream", self.row["commit"])

    def run_review(self, strict):
        argv = ["product_release.py", "review", "--to", "incoming"]
        if strict:
            argv.append("--fail-on-protected")
        out, err = io.StringIO(), io.StringIO()
        with patch.object(release, "ROOT", self.root), patch("sys.argv", argv), \
                patch.object(release, "catalogue", return_value=(self.row, [])), \
                redirect_stdout(out), redirect_stderr(err):
            status = release.main()
        if status:
            self.assertIn("manual review", err.getvalue())
        return status, json.loads(out.getvalue())

    def test_new_protected_files_and_rename_out_of_boot(self):
        selected = {
            "desktop": "usr.sbin/bsdinstall/desktop/appearance/new plasma.qml",
            "wifi": "sys/compat/linuxkpi/common/src/linux_80211.c",
            "bhyve": "sys/amd64/vmm/io/new.c",
            "zfs": "sys/contrib/openzfs/module/zfs/new.c",
            "kernel": "sys/kern/new.c",
            "base": "lib/libc/new.c",
            "packages": "packages/new/Makefile",
            "installer": "usr.sbin/bsdinstall/scripts/new",
            "identity": "tools/adamantium/new.json",
        }
        for path in selected.values():
            self.write(path)
        self.git("mv", "stand/old.lua", "examples/moved.lua")
        self.checkout_downstream()
        status, report = self.run_review(strict=True)
        self.assertEqual(status, 1)
        self.assertTrue(report["requires_review"])
        self.assertEqual(report["protected_paths"], len(selected) + 1)
        groups = report["review"]
        for group, path in selected.items():
            self.assertIn(path, groups[group])
        self.assertIn("stand/old.lua", groups["boot"])
        self.assertEqual(groups["other"], ["examples/moved.lua"])
        self.assertEqual(self.run_review(strict=False), (0, report))

    def test_overlap_with_private_files_and_directory_replacements(self):
        committed = ["examples/custom", "examples/parent/child", "examples/replaced"]
        working = ["examples/staged", "examples/edited", "examples/deleted",
                   "examples/untracked\r\nfile", "ignored/new"]
        for path in committed + working:
            self.write(path, "incoming\n")
        self.checkout_downstream()
        self.write("examples/custom")
        self.write("examples/parent")
        self.write("examples/replaced/local")
        self.commit()
        self.write("examples/staged", "staged\n")
        self.git("add", "examples/staged")
        self.write("examples/staged")
        self.write("examples/edited", "edited\n")
        (self.root / "examples/deleted").unlink()
        self.write("examples/untracked\r\nfile")
        self.write("ignored/new")
        head = self.git("rev-parse", "HEAD")
        index = (self.root / ".git/index").read_bytes()
        status, report = self.run_review(strict=True)
        self.assertEqual(status, 1)
        self.assertCountEqual(report["review"]["local_changes"], committed)
        self.assertCountEqual(report["review"]["working_changes"], working)
        self.assertEqual(report["review"]["other"], [])
        self.assertEqual(head, self.git("rev-parse", "HEAD"))
        self.assertEqual(index, (self.root / ".git/index").read_bytes())
        self.assertEqual((self.root / "examples/edited").read_text(), "edited\n")

    def test_non_overlapping_example_and_similar_prefix_are_report_only(self):
        self.write("standalone/example")
        self.write("examples/new")
        self.checkout_downstream()
        self.write("examples/newer")
        status, report = self.run_review(strict=True)
        self.assertEqual(status, 0)
        self.assertFalse(report["requires_review"])
        self.assertEqual(report["review"]["other"], ["examples/new", "standalone/example"])
