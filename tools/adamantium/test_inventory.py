# SPDX-License-Identifier: BSD-2-Clause
"""Fixtures for P0.01 discovery without modifying the supplied checkout."""

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import inventory


class RepositoryInventory(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.source = self.base / "source"
        self.source.mkdir()
        self.command("init", "-q")
        for key, value in (("user.name", "Fixture"), ("user.email", "fixture@example.invalid")):
            self.command("config", key, value)
        for name in inventory.SOURCE_REQUIRED:
            path = self.source / name
            if name == "usr.sbin/bhyve":
                path = path / "Makefile"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('REVISION="16.0"\nBRANCH="CURRENT"\n')
        self.command("add", ".")
        self.command("commit", "-qm", "Fixture")
        self.head = self.command("rev-parse", "HEAD").strip()
        self.command("update-ref", inventory.UPSTREAM, self.head)
        self.command("update-ref", inventory.CANDIDATE, self.head)
        self.command("remote", "add", "upstream", "https://github.com/freebsd/freebsd-src.git")
        self.command("remote", "add", "origin",
                     "https://user:fixture-password@github.com/sh4un-dot-com/freebsd-src.git?token=fixture")

    def command(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.source, text=True,
                                       stderr=subprocess.DEVNULL)

    def test_clean_and_dirty_without_index_or_content_changes(self):
        index = self.source / ".git/index"
        initial_index = index.read_bytes()
        initial_mtime = index.stat().st_mtime_ns
        clean = inventory.repository(self.source, inventory.SOURCE_REQUIRED, inventory.UPSTREAM)
        self.assertTrue(clean["available"])
        self.assertEqual(clean["dirty"], [])
        self.assertEqual(clean["head"], self.head)
        self.assertEqual(clean["upstream"]["merge_base"], self.head)
        self.assertEqual(clean["origin"], "github.com/sh4un-dot-com/freebsd-src")
        self.assertEqual(
            inventory.public_remote("https://github.com/AkitaLabsInc/Adamantium.git"),
            "github.com/AkitaLabsInc/Adamantium")
        self.assertEqual(index.read_bytes(), initial_index)
        self.assertEqual(index.stat().st_mtime_ns, initial_mtime)

        changed = self.source / "Makefile"
        changed.write_text("staged content\n")
        self.command("add", "Makefile")
        changed.write_text("working content\n")
        untracked = self.source / "new file.txt"
        untracked.write_text("fixture only\n")
        index_bytes = index.read_bytes()
        mtime = index.stat().st_mtime_ns
        dirty = inventory.repository(self.source, inventory.SOURCE_REQUIRED, inventory.UPSTREAM)
        entries = {row["path"]: row for row in dirty["dirty"]}
        self.assertEqual(set(entries), {"Makefile", "new file.txt"})
        self.assertEqual(entries["Makefile"]["status"], "MM")
        self.assertEqual(entries["new file.txt"]["status"], "??")
        self.assertEqual(index.read_bytes(), index_bytes)
        self.assertEqual(index.stat().st_mtime_ns, mtime)
        self.assertEqual(changed.read_text(), "working content\n")
        self.assertNotIn("fixture-password", json.dumps(dirty))
        untracked.write_text("modified fixture\n")
        another = inventory.repository(self.source, inventory.SOURCE_REQUIRED, inventory.UPSTREAM)
        self.assertNotEqual(dirty["working_tree_sha256"], another["working_tree_sha256"])

    @patch.object(inventory, "build_host", return_value={"system": "fixture"})
    def test_missing_inputs_and_candidate(self, _):
        report = inventory.collect(self.source, self.base / "manager")
        self.assertEqual(report["status"], "collected")
        self.assertEqual(report["source"]["candidate"]["commit"], self.head)
        self.assertFalse(report["kit"]["available"])
        self.assertIn("vm-bhyve checkout", report["unresolved_inputs"])
        missing = inventory.collect(self.base / "absent", self.base / "manager")
        self.assertEqual(missing["status"], "incomplete")
        self.assertIn("FreeBSD source checkout", missing["unresolved_inputs"])
        self.assertEqual(missing["artwork"]["status"], "missing")

    def test_cli_reports_missing_checkout(self):
        result = subprocess.run([sys.executable, "-B", inventory.__file__, "--source",
                                 str(self.base / "absent")], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn(str(self.base), result.stdout)
        self.assertFalse(json.loads(result.stdout)["source"]["available"])

    def test_remote_redaction(self):
        self.assertEqual(inventory.public_remote("git@github.com:freebsd/freebsd-src.git"),
                         "github.com/freebsd/freebsd-src")
        for url in ("/private/path", "https://user:password@internal.invalid/private",
                    "ssh://root@private.invalid/secret", "https://[malformed"):
            self.assertEqual(inventory.public_remote(url), "configured (redacted)")


class ArchiveInventory(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "fixture.zip"

    def write_archive(self, extra=None, altered=False):
        data = b"known asset"
        with ZipFile(self.path, "w") as archive:
            archive.writestr("kit/asset.txt", b"changed" if altered else data)
            archive.writestr("kit/SHA256SUMS", hashlib.sha256(data).hexdigest() + "  asset.txt\n")
            if extra:
                archive.writestr(extra, b"fixture")

    def test_checksum_and_coverage(self):
        self.write_archive()
        self.assertEqual(inventory.archive_check(self.path)["checksums"], "matched")
        self.write_archive(altered=True)
        with self.assertRaisesRegex(ValueError, "checksum mismatch"):
            inventory.archive_check(self.path)
        self.write_archive(extra="kit/extra.txt")
        with self.assertRaisesRegex(ValueError, "coverage"):
            inventory.archive_check(self.path)

    def test_traversal(self):
        self.write_archive(extra="kit/../../escape")
        with self.assertRaisesRegex(ValueError, "asset path"):
            inventory.archive_check(self.path)

    def test_tampered_top_level_asset(self):
        root = self.path.parent
        logos = root / "logos"
        logos.mkdir()
        for name in inventory.BRAND_ASSETS | {"SHA256SUMS"}:
            shutil.copyfile(inventory.ROOT / "logos" / name, logos / name)
        self.assertEqual(inventory.artwork(root)["status"], "matched")
        (logos / "Adamantium-Boot.txt").write_text("changed fixture")
        report = inventory.artwork(root)
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["errors"][0]["path"], "Adamantium-Boot.txt")


if __name__ == "__main__":
    unittest.main()
