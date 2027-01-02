# SPDX-License-Identifier: BSD-2-Clause
"""Check workstation guide links and examples without executing commands."""

import json
from pathlib import Path
import re
from statistics import median
import subprocess
import unittest
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET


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

    def test_migration_results(self):
        """Keep the landing page and README tied to the two published series."""
        report = (ROOT / "docs/VIRTUALIZATION.md").read_text()
        readme = (ROOT / "README.md").read_text().split("## Live migration and snapshots\n", 1)[1].split("\n## ", 1)[0]
        website = (ROOT / "docs/index.html").read_text().split('id="migration"', 1)[1].split("</section>", 1)[0]
        table = ET.fromstring(re.search(r"<table\b.*?</table>", website, re.S)[0])
        runs = table.findall("tbody/tr")
        self.assertEqual(len(runs), 5)
        total = 0
        for column, (heading, gap, writes) in enumerate((
                ("Five trials with a strict one-second limit", 4, 5),
                ("Timing the receiver", 5, 6))):
            section = report.split(f"### {heading}\n", 1)[1].split("\n### ", 1)[0]
            data = [[cell.strip() for cell in row.split("|")]
                    for row in re.findall(r"^\| (\d+ \| .*)\|$", section, re.M)]
            self.assertEqual(len(data), len(runs))
            gaps, records = [], 0
            for idx, (row, tr) in enumerate(zip(data, runs), 1):
                self.assertEqual(row[0], str(idx))
                self.assertEqual(tr.findtext("th"), row[0])
                ms = int(row[gap].split()[0])
                count = int(row[writes])
                cell = tr.findall("td")[column]
                self.assertEqual(cell.findtext("span[@class='gap']"), f"{ms:,} ms")
                self.assertEqual(cell.findtext("span[@class='writes']"), f"{count} writes")
                gaps.append(ms)
                records += count
            total += records
            passed = sum(ms < 1000 for ms in gaps)
            self.assertIn(f"| 5/5 | {records} | {median(gaps):,} ms | {passed}/5 |", readme)
            self.assertIn(f"{median(gaps):,} ms", website)
        for source in (readme, website):
            self.assertIn(f"all {total} writes", source)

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
