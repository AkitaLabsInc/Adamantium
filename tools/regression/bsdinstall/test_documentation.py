# SPDX-License-Identifier: BSD-2-Clause
"""Check workstation guide links and examples without executing commands."""

import json
from pathlib import Path
import re
import subprocess
import unittest
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[3]
GUIDES = [ROOT / "README.md", ROOT / "ADAMANTIUM.md", ROOT / "share/examples/bhyve/README.profile"]
for directory in ("docs", "usr.sbin/bsdinstall/desktop", "usr.sbin/bsdinstall/desktop/manuals",
                  "tools/regression/bsdinstall",
                  "tools/adamantium", "logos", "logos/loader",
                  "tools/tools/nvidia-witness",
                  "tools/regression/vmm/linux-smoke"):
    GUIDES.extend(sorted((ROOT / directory).glob("*.md")))


def anchors(text):
    for heading in re.findall(r"^#+ (.*)$", text, re.M):
        yield re.sub(r"[^\w -]", "", heading.lower()).replace(" ", "-")


class WorkstationDocs(unittest.TestCase):
    def test_source_commands_exist(self):
        scripts = re.compile(r"(?:tools/regression|release/tools|usr\.sbin/bsdinstall/desktop|"
                             r"share/examples/bhyve)/[\w./-]+\.(?:py|sh|c)\b")
        for guide in GUIDES:
            for path in scripts.findall(guide.read_text()):
                with self.subTest(guide=guide.relative_to(ROOT), example=path):
                    self.assertTrue((ROOT / path).is_file(), f"Missing script {path}")

    def test_relative_links(self):
        for guide in GUIDES:
            for link in re.findall(r"\]\(([^)\s]+)\)", guide.read_text()):
                url = urlsplit(link)
                if url.scheme or url.netloc:
                    continue
                with self.subTest(guide=guide.relative_to(ROOT), link=link):
                    path = guide.parent / unquote(url.path) if url.path else guide
                    self.assertTrue(path.exists(), f"Missing link target {path}")
                    if url.fragment:
                        self.assertIn(unquote(url.fragment), set(anchors(path.read_text())))

    def test_examples(self):
        for guide in GUIDES:
            lines = guide.read_text().splitlines(keepends=True)
            language = None
            for index, line in enumerate(lines):
                if not line.startswith("```"):
                    continue
                if language is None:
                    language = line[3:].strip()
                    start = index + 1
                    continue
                with self.subTest(guide=guide.relative_to(ROOT), line=start):
                    self.assertEqual(line.strip(), "```")
                    example = "".join(lines[start:index])
                    if language == "json":
                        json.loads(example)
                    if language in ("sh", "bash"):
                        check = subprocess.run([language, "-n"], input=example,
                                               text=True, capture_output=True)
                        self.assertEqual(check.returncode, 0, check.stderr)
                language = None
            self.assertIsNone(language, f"Unclosed code block in {guide}")


if __name__ == "__main__":
    unittest.main()
