# SPDX-License-Identifier: BSD-2-Clause
"""Offline release catalogue and staging regressions."""

import importlib.util
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[3] / "release/tools"


def module(name, file):
    spec = importlib.util.spec_from_file_location(name, ROOT / file)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


fetch = module("fetch_desktop", "fetch-desktop-firmware.py")
stage = module("stage_desktop", "stage-desktop-firmware.py")


class ReleasePackages(unittest.TestCase):
    def test_dependency_versions_are_pinned(self):
        catalogue = {
            "app": {"version": "1", "deps": {"lib": {"version": "2"}}},
            "lib": {"version": "2", "deps": {"runtime": {"version": "3"}}},
            "runtime": {"version": "3"},
        }
        self.assertEqual(fetch.dependency_closure(catalogue, {"app"}),
                         {"app", "lib", "runtime"})
        catalogue["lib"]["version"] = "1"
        with self.assertRaisesRegex(ValueError, "Unresolved dependency"):
            fetch.dependency_closure(catalogue, {"app"})
        with self.assertRaisesRegex(ValueError, "missing"):
            fetch.dependency_closure(catalogue, {"absent"})

    def test_package_paths_and_digest(self):
        self.assertEqual(fetch.package_path({"path": "All/Hashed/test-1~2$abcd.pkg"}),
                         "All/Hashed/test-1~2$abcd.pkg")
        for path in ("../test.pkg", "All/../test.pkg", "All/https://example.org/a.pkg",
                     "All/invalid name.pkg", "All/manifest.json"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                fetch.package_path({"path": path})
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "package"
            data = b"example"
            path.write_bytes(data)
            self.assertTrue(fetch.archive_matches(path, hashlib.sha256(data).hexdigest()))
            self.assertFalse(fetch.archive_matches(path, "0" * 64))

    def test_plasma_profiles_do_not_mix_incompatible_dependencies(self):
        groups = ("desktop python3\nlatest plasma6-desktop dolphin\n"
                  "lts plasma6lts-desktop krusader\npython pyside6\n")
        catalogue = {
            name: {"version": "1"} for name in
            ("python3", "python312", "py312-pyside6", "plasma6-desktop",
             "plasma6lts-desktop", "dolphin", "krusader")
        }
        catalogue["python3"]["deps"] = {"python312": {"version": "1"}}
        catalogue["dolphin"]["deps"] = {"plasma6-desktop": {"version": "1"}}
        with patch.object(Path, "read_text", return_value=groups):
            self.assertEqual(fetch.desktop_selection(catalogue), set(catalogue))
            catalogue["krusader"]["deps"] = {"plasma6-desktop": {"version": "1"}}
            with self.assertRaisesRegex(ValueError, "Plasma lts profile"):
                fetch.desktop_selection(catalogue)

    def test_offline_catalogue_staging_rejects_invalid_payload(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            repo, disc = root / "repo", root / "disc"
            repo.mkdir()
            disc.mkdir()
            (disc / "METALOG").write_text("")
            records = []
            for name in ("meta.conf", "data.pkg", "packagesite.pkg", "All/Hashed/test.pkg"):
                path = repo / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(name.encode())
                records.append({"file": name, "sha256": hashlib.sha256(name.encode()).hexdigest()})
            manifest = {"abi": "FreeBSD:16:amd64", "version": 1, "files": records}
            (repo / "bundle.json").write_text(json.dumps(manifest))
            target = stage.Disc(disc)
            stage.stage_desktop(target, repo, manifest["abi"])
            target.finish()
            self.assertEqual((disc / "usr/freebsd-desktop/All/Hashed/test.pkg").read_bytes(),
                             b"All/Hashed/test.pkg")
            for name in ("meta.conf", "data.pkg", "packagesite.pkg", "All/Hashed/test.pkg",
                         "bundle.json"):
                self.assertIn("./usr/freebsd-desktop/" + name + " type=file",
                              (disc / "METALOG").read_text())
            (repo / "All/Hashed/test.pkg").write_bytes(b"damaged")
            with self.assertRaisesRegex(ValueError, "checksum failed"):
                stage.stage_desktop(stage.Disc(disc), repo, manifest["abi"])
            records[0]["file"] = "../outside"
            (repo / "bundle.json").write_text(json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, "Invalid desktop bundle filename"):
                stage.stage_desktop(stage.Disc(disc), repo, manifest["abi"])
