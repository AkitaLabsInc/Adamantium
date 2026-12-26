# SPDX-License-Identifier: BSD-2-Clause
"""Check generated assets and reversible loader staging."""

import importlib.util
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
from zipfile import ZipFile

import inventory


ROOT = inventory.ROOT
LOGOS = ROOT / "logos"
LOADER = LOGOS / "loader"
SPEC = importlib.util.spec_from_file_location("branding", LOGOS / "build.py")
branding = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(branding)
SVG = "{http://www.w3.org/2000/svg}"


class Artwork(unittest.TestCase):
    def test_checksums_and_names(self):
        result = inventory.artwork(ROOT)
        self.assertEqual(result["status"], "matched", result)
        self.assertTrue(inventory.BRAND_ASSETS <= result["assets"].keys())
        for file in LOGOS.rglob("*"):
            self.assertNotRegex(file.name.lower(), r"adamani[_]?um")
        for path in LOGOS.glob("*.zip"):
            with ZipFile(path) as archive:
                for name in archive.namelist():
                    self.assertNotRegex(name.lower(), r"adamani[_]?um")

    def test_framebuffer_artwork_has_alpha_and_matches_kit(self):
        with ZipFile(LOGOS / "Adamantium-Loader.zip") as archive:
            for name, size in (("adamantium.png", (384, 240)), ("adamantium-hidpi.png", (768, 480))):
                data = (LOGOS / name).read_bytes()
                self.assertEqual(archive.read("Adamantium-Loader/boot/images/" + name), data)
                self.assertEqual(struct.unpack(">II", data[16:24]), size)
                self.assertEqual(data[24:26], bytes([8, 6]))  # Eight-bit RGBA for vt.

    def test_wordmarks_and_icon_sizes(self):
        identity = json.loads((ROOT / "tools/adamantium/identity.json").read_text())
        self.assertEqual(branding.NAME, identity["name"])
        self.assertEqual(branding.WORD, identity["wordmark"])
        self.assertEqual(len(branding.WORD), 10)
        with ZipFile(LOGOS / "Adamantium-Logo-Kit.zip") as archive:
            for name in archive.namelist():
                if name.endswith(".svg"):
                    vector = ET.fromstring(archive.read(name))
                    self.assertIn("Adamantium", vector.attrib["aria-label"])
                    if "-Symbol-" not in name:
                        letters = [p for p in vector.iter(SVG + "path") if "transform" in p.attrib]
                        self.assertEqual(len(letters), 10)
                        self.assertEqual(letters[6].attrib["d"], branding.GLYPHS["T"][1])
                if "/Icons/" in name:
                    png = archive.read(name)
                    size = int(re.search(r"-(\d+)\.png$", name)[1])
                    self.assertEqual(struct.unpack(">II", png[16:24]), (size, size))
            self.assertEqual(archive.read("Adamantium/SVG/Adamantium-Stacked-OnLight.svg"),
                             (LOGOS / "Adamantium-Logo.svg").read_bytes())
            self.assertEqual(archive.read("Adamantium/Console/Adamantium-Boot.txt"),
                             (LOGOS / "Adamantium-Boot.txt").read_bytes())

    def test_banner_fits_and_menu_title(self):
        stream = (LOGOS / "Adamantium-Boot-Screen.ans").read_text()
        cells = branding.terminal_cells(stream)
        self.assertEqual(len(cells), 25)
        self.assertTrue(all(len(row) == 80 for row in cells))
        self.assertTrue(all(len(row) == 74 for row in branding.BANNER))
        for index, row in enumerate(branding.BANNER):
            self.assertEqual("".join(c[0] for c in cells[index + 1][3:77]), row)
        frame = "".join(c[0] for c in cells[8][3:40])
        self.assertEqual(frame, "┌────── Welcome to Adamantium ──────┐")
        with ZipFile(LOGOS / "Adamantium-Loader.zip") as archive:
            for name in ("manage.sh", "README.md", "boot/lua/adamantium.lua",
                         "boot/lua/local.lua", "tests/check.lua"):
                self.assertEqual(archive.read("Adamantium-Loader/" + name),
                                 (LOADER / name).read_bytes())
            self.assertEqual(archive.read("Adamantium-Loader/Adamantium-UEFI.png"),
                             (LOGOS / "Adamantium-Boot-Screen.png").read_bytes())


class LoaderStaging(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.lua = self.root / "boot/lua"
        shutil.copytree(ROOT / "stand/lua", self.lua)
        self.theme = self.lua / "adamantium.lua"
        self.hook = self.lua / "local.lua"

    def run_helper(self, action, expected=0):
        result = subprocess.run(["sh", str(LOADER / "manage.sh"), action, str(self.root)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def test_fresh_idempotent_remove(self):
        native = {p.name: p.read_bytes() for p in self.lua.glob("*.lua")}
        self.run_helper("check")
        self.assertFalse(self.theme.exists())
        self.run_helper("install")
        self.run_helper("install")
        self.assertEqual(self.theme.read_bytes(), (LOADER / "boot/lua/adamantium.lua").read_bytes())
        self.assertEqual(self.hook.read_bytes(), (LOADER / "boot/lua/local.lua").read_bytes())
        self.run_helper("remove")
        self.assertEqual({p.name: p.read_bytes() for p in self.lua.glob("*.lua")}, native)

    def test_legacy_exact_hook_upgrade(self):
        old = ('-- Adamanium loader hook. Keep this block before any top-level return.\n'
               'do\n    local ok, err = pcall(try_include, "adamanium")\n'
               '    if not ok then\n        print("Adamanium theme skipped: " .. tostring(err))\n'
               '    end\nend\n')
        previous = self.lua / "adamanium.lua"
        previous.write_text("-- previous module fixture\n")
        self.hook.write_text(old)
        self.run_helper("check")
        self.assertEqual(self.hook.read_text(), old)
        self.run_helper("install")
        self.assertEqual(self.hook.read_bytes(), (LOADER / "boot/lua/local.lua").read_bytes())
        self.assertEqual(previous.read_text(), "-- previous module fixture\n")
        self.run_helper("remove")
        self.assertTrue(previous.is_file())
        self.assertFalse(self.hook.exists())

    def test_custom_hook_and_modified_theme_rejected(self):
        original = "return -- local customizations\n"
        self.hook.write_text(original)
        self.run_helper("install", expected=1)
        self.assertEqual(self.hook.read_text(), original)
        self.assertFalse(self.theme.exists())
        self.hook.unlink()
        self.run_helper("install")
        self.theme.write_text("-- custom theme\n")
        self.run_helper("remove", expected=1)
        self.assertTrue(self.hook.exists())
        self.assertEqual(self.theme.read_text(), "-- custom theme\n")

    def test_refuses_linked_hook(self):
        target = self.root / "outside.lua"
        target.write_text("return\n")
        self.hook.symlink_to(target)
        self.run_helper("install", expected=1)
        self.assertTrue(self.hook.is_symlink())
        self.assertEqual(target.read_text(), "return\n")


if __name__ == "__main__":
    unittest.main()
