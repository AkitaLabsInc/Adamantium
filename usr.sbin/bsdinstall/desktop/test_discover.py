# SPDX-License-Identifier: BSD-2-Clause
"""Workstation update routing, package search and launchers."""

import xml.etree.ElementTree as ET
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import releasecheck as releases


HERE = Path(__file__).resolve().parent


def published(version="0.1.0-dev.24", arch="amd64"):
    return {"tag_name": "adamantium/v" + version, "draft": False,
            "html_url": "https://example.org/",
            "assets": [{"name": f"Adamantium-{version}-{arch}-workstation.iso.sha256",
                        "state": "uploaded"}]}


class ReleaseTests(unittest.TestCase):
    def latest(self, *rows):
        return releases.latest(list(rows), "0.1.0-dev.9", "preview", "amd64")

    def test_published_workstation_on_installed_channel(self):
        result = self.latest(published("0.1.0-dev.11"), published("0.1.0-dev.10"),
                             published("0.1.0-dev.9"), published("0.1.0-dev.2"))
        self.assertEqual(result["version"], "0.1.0-dev.11")
        self.assertEqual(result["url"], "https://github.com/AkitaLabsInc/Adamantium/releases/tag/"
                         "adamantium%2Fv0.1.0-dev.11")
        for version in ("0.2.0", "0.2.0-rc.2"):
            channel = releases.parse_version(version)[0]
            self.assertIsNone(releases.latest([published("1.0.0-dev.4")], version, channel, "amd64"))

    def test_no_cross_channel_drafts_or_wrong_arch(self):
        self.assertIsNone(self.latest(published("0.1.0-dev.8"), published("0.1.0-dev.9"),
                                      published("0.1.0-rc.1"), published("1.0.0"), published(arch="arm64"),
                                      dict(published(), draft=True), dict(published(), assets=[]),
                                      dict(published(), tag_name="FreeBSD/v16.0"),
                                      dict(published(), tag_name="adamantium/v../unsafe")))
        self.assertIsNone(self.latest())
        with self.assertRaises(ValueError):
            releases.latest({}, "0.1.0", "stable", "amd64")

    def test_next_page_stays_on_project_and_errors_do_not_report_current(self):
        with patch.object(releases.http.client, "HTTPSConnection") as connection:
            client = connection.return_value
            response = client.getresponse.return_value
            response.status = 200
            response.getheader.side_effect = ['<https://other.invalid/>; rel="next"', ""]
            response.read.side_effect = [b"[]", json.dumps([published()]).encode()]
            self.assertEqual(releases.published(), [published()])
            self.assertEqual(client.request.call_args.args,
                             ("GET", "/repos/AkitaLabsInc/Adamantium/releases?per_page=100&page=2"))
            self.assertEqual(client.close.call_count, 2)
            response.read.side_effect = [b"[]", b"{}"]
            response.getheader.side_effect = ['<unused>; rel="next"']
            with self.assertRaises(ValueError):
                releases.published()

    def test_no_fallback_on_unidentified_system_or_network_failure(self):
        with patch.object(releases.platform, "freedesktop_os_release", return_value={"ID": "freebsd"}), \
                patch.object(releases, "published") as get:
            with self.assertRaises(ValueError):
                releases.check()
            get.assert_not_called()
        with patch.object(releases.http.client, "HTTPSConnection") as connection:
            response = connection.return_value.getresponse.return_value
            response.status = 302
            with self.assertRaises(ValueError):
                releases.published()
            connection.assert_called_once_with("api.github.com", timeout=8)
            self.assertEqual(connection.return_value.request.call_args.args,
                             ("GET", "/repos/AkitaLabsInc/Adamantium/releases?per_page=100"))
            response.status = 200
            response.read.return_value = b"x" * (releases.LIMIT + 1)
            with self.assertRaises(ValueError):
                releases.published()

    def test_authorization(self):
        policy = ET.parse(HERE / "org.adamantium.software.policy").getroot()
        self.assertEqual(policy.findtext("action/annotate"), "/usr/local/libexec/freebsd-desktop/portsapps.py")
        self.assertEqual(policy.findtext("action/defaults/allow_any"), "no")
        for session in ("active", "inactive"):
            self.assertEqual(policy.findtext(f"action/defaults/allow_{session}"), "auth_admin")


class DiscoverIntegration(unittest.TestCase):
    def test_maintain_kde_entries_and_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            share = root / "usr/local/share"
            stamp = root / "usr/share/misc/adamantium-release"
            stamp.parent.mkdir(parents=True)
            stamp.write_text("0.1.0-dev.23 preview R23 16.0-CURRENT 1600033 amd64 main latest " + "1"*40 + "\n")
            vendor = share / "applications"
            vendor.mkdir(parents=True)
            for name, code in (("org.kde.discover", "%F"), ("org.kde.discover.urlhandler", "%U")):
                (vendor / f"{name}.desktop").write_text(
                    "[Desktop Entry]\nName=Discover\nName[de]=Discover\nType=Application\n"
                    f"Exec=plasma-discover {code}\nActions=Updates;\n[Desktop Action Updates]\n"
                    "Name=Updates\nExec=plasma-discover --mode update\n")
            for _ in range(2):
                subprocess.run(["sh", HERE / "install-discover.sh", tmp], check=True)
            for name, code in (("org.kde.discover", "%F"), ("org.kde.discover.urlhandler", "%U")):
                self.assertIn("Exec=plasma-discover", (vendor / f"{name}.desktop").read_text())
                desktop = (share / f"adamantium/applications/{name}.desktop").read_text()
                self.assertIn("Name[de]=Discover", desktop)
                self.assertIn(f"Exec=/usr/local/bin/adamantium-discover {code}", desktop)
                self.assertIn("Exec=/usr/local/bin/adamantium-discover --updates", desktop)
                self.assertEqual(desktop.count("[Desktop Action Addons]"), 1)
            updates = (vendor / "freebsd-updates.desktop").read_text()
            self.assertIn("Exec=/usr/local/bin/adamantium-discover --updates", updates)
            self.assertNotIn("sudo", updates)
            self.assertIn("Hidden=true", (share / "adamantium/xdg/autostart/org.kde.discover.notifier.desktop").read_text())
            sources = (HERE.parent / "Makefile").read_text().split()
            for name in ("install-package-policy.sh", "install-discover.sh", "adamantium-packages.rules",
                         "discover.py", "portsapps.py", "releasecheck.py", "org.adamantium.software.policy"):
                self.assertIn("desktop/" + name, sources)

    def test_opening_and_search_are_unprivileged(self):
        try:
            import discover
        except ImportError:
            self.skipTest("Qt unavailable")
        app = discover.QApplication.instance() or discover.QApplication([])
        with patch.object(discover.QProcess, "start") as start:
            window = discover.Discover()
            commands = [c.args[-2:] for c in start.call_args_list]
            self.assertEqual(commands, [(discover.CHECK, []), (discover.PORTS, ["list"])])
            rows = [dict(name=name, comment="Text editor", origin="editors/" + name, installed=False,
                         version="10") for name in ("vim-enhanced", "vim")]
            with patch.object(window.job, "readAllStandardOutput", return_value=json.dumps(rows).encode()):
                window.job_done(0, discover.QProcess.ExitStatus.NormalExit)
            window.search.setText("VIM")
            window.filter()
            self.assertEqual(window.listing.topLevelItem(0).text(0), "vim")
            self.assertTrue(window.install.isEnabled())
            for bad in (b"", b"[]", b'[{"name":"broken"}]'):
                window.run("list")
                with patch.object(window.job, "readAllStandardOutput", return_value=bad):
                    window.job_done(0, discover.QProcess.ExitStatus.NormalExit)
                self.assertIn("previous catalog", window.detail.text())
                self.assertEqual(window.listing.topLevelItem(0).text(0), "vim")
                self.assertTrue(window.refresh.isEnabled())
            with patch.object(window.checker, "readAllStandardOutput", return_value=b'{"update":{}}'):
                window.release_ready(0, discover.QProcess.ExitStatus.NormalExit)
            self.assertIsNone(window.release)
            self.assertTrue(window.check.isEnabled())
            self.assertTrue(window.review.isHidden())
            window.search.setText("FreeBSD-kernel")
            window.filter()
            self.assertFalse(window.install.isEnabled())
            self.assertEqual([c.args[-2:] for c in start.call_args_list[2:]],
                             [(discover.PORTS, ["list"])] * 3)
            window.run("refresh")
            self.assertEqual(start.call_args.args[1], ["--disable-internal-agent", discover.PORTS, "refresh"])
            window.job_done(126, discover.QProcess.ExitStatus.NormalExit)
            self.assertIn("cancelled", window.detail.text())
            window.close()
            window.deleteLater()
            app.processEvents()


if __name__ == "__main__":
    unittest.main()
