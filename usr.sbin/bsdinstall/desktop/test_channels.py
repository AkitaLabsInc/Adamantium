# SPDX-License-Identifier: BSD-2-Clause
"""Official release commands cannot reach a Ports transaction or an upstream updater."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import adamantium as cli
import releasecheck as releases


class Channels(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.edition = Path(directory.name) / "edition"
        self.edition.write_text("workstation\n")
        self.enterContext(patch.object(releases, "EDITION", self.edition))
        self.os = {"ADAMANTIUM_VERSION": "0.1.0-dev.23", "ADAMANTIUM_CHANNEL": "preview"}
        self.enterContext(patch.object(releases.platform, "freedesktop_os_release", return_value=self.os))
        self.enterContext(patch.object(releases.platform, "machine", return_value="amd64"))
        self.published = self.enterContext(patch.object(releases, "published", return_value=[]))
        self.call = self.enterContext(patch.object(cli.subprocess, "call"))
        self.stage = self.enterContext(patch.object(cli.beupdate, "update"))

    def command(self, *args, program="adam"):
        out, err = io.StringIO(), io.StringIO()
        with patch("sys.argv", [program, *args]), redirect_stdout(out), redirect_stderr(err):
            code = cli.main()
        return code, out.getvalue(), err.getvalue()

    @staticmethod
    def release(edition):
        return {"draft": False, "tag_name": "adamantium/v0.1.0-dev.24",
                "html_url": "https://example.org/wrong-project",
                "assets": [{"state": "uploaded", "name": f"Adamantium-0.1.0-dev.24-amd64-{edition}.iso.sha256"}]}

    def test_branded_version_and_machine_readable_compatibility(self):
        self.os.update(BUILD_ID="R23", VERSION_ID="16.0", FREEBSD_VERSION="16.0-CURRENT",
                       ADAMANTIUM_UPSTREAM_COMMIT="a" * 40, ADAMANTIUM_PORTS="main",
                       ADAMANTIUM_PACKAGES="latest")
        for edition in ("core", "workstation"):
            self.edition.write_text(edition + "\n")
            code, out, err = self.command("version")
            self.assertEqual((code, err), (0, ""))
            self.assertEqual(out.strip(), f"Adamantium {edition.title()} 0.1.0-dev.23  ·  Preview channel  ·  Build R23")
            self.assertEqual(self.command("version", program="adamantium"), (code, out, err))
        details = json.loads(self.command("--json", "version")[1])
        self.assertTrue(details["abi"].startswith("FreeBSD:16:"))
        self.assertEqual(details["upstream"], "16.0-CURRENT")
        self.published.assert_not_called()
        self.call.assert_not_called()

    def test_only_project_release_notices(self):
        self.published.return_value = [self.release("workstation")]
        for args in (("update",), ("upgrade",), ("system", "update"), ("system", "upgrade")):
            code, out, err = self.command(*args)
            self.assertEqual((code, err), (0, ""))
            self.assertIn("Adamantium Workstation 0.1.0-dev.23", out)
            self.assertIn("https://github.com/AkitaLabsInc/Adamantium/releases/tag/", out)
            self.assertNotIn("wrong-project", out)
            self.assertEqual("No changes made" in out, args[-1] == "upgrade")
        self.call.assert_not_called()
        self.stage.assert_not_called()

    def test_command_names_share_release_and_app_policy(self):
        with patch("sys.platform", "freebsd16"), patch("os.geteuid", return_value=0):
            self.call.return_value = 0
            for program in ("adam", "adamantium"):
                with self.subTest(program=program):
                    self.assertEqual(self.command("update", program=program)[0], 0)
                    self.assertEqual(self.command("apps", "upgrade", program=program)[0], 0)
                    self.call.assert_called_once_with(["/usr/local/sbin/desktopctl", "upgrade"])
                    self.call.reset_mock()
                    with self.assertRaises(SystemExit):
                        self.command("update", "stage", program=program)
        self.stage.assert_not_called()
        self.stage.return_value = {}
        self.assertEqual(self.command("--json", "update", "status", program="adamantiumctl")[0], 0)
        self.stage.assert_called_once_with("status", None)
        self.assertEqual(self.published.call_count, 2)

    def test_edition_must_match_and_no_cross_channel(self):
        self.edition.write_text("core\n")
        self.published.return_value = [self.release("workstation")]
        self.assertIn("No newer", self.command("update")[1])
        self.published.return_value = [self.release("core")]
        result = json.loads(self.command("--json", "system", "upgrade")[1])
        self.assertEqual(result["edition"], "core")
        self.assertEqual(result["update"]["version"], "0.1.0-dev.24")
        self.assertTrue(result["manual_upgrade"])
        self.os["VARIANT_ID"] = "workstation"
        self.assertEqual(self.command("update")[0], 1)
        self.edition.write_text("test")
        self.assertEqual(self.command("upgrade")[0], 1)
        self.edition.unlink()
        self.assertEqual(self.command("update")[0], 1)
        self.assertEqual(self.published.call_count, 2)
        self.call.assert_not_called()
        self.stage.assert_not_called()

    def test_app_trial_commands_reuse_the_guarded_backend(self):
        self.stage.return_value = dict(active="old", default="old", trial=None, entries={})
        for action in ("status", "trial", "confirm", "rollback"):
            names = [] if action == "status" else ["candidate"]
            code, out, err = self.command("apps", action, *names)
            self.assertEqual((code, err), (0, ""))
            self.assertIn("Running old", out)
            self.stage.assert_called_with(action, names[0] if names else None)
        self.stage.reset_mock()
        for args in (("trial",), ("status", "foo"), ("rollback", "a", "b")):
            with self.assertRaises(SystemExit):
                self.command("apps", *args)
        self.stage.assert_not_called()
        self.published.assert_not_called()

    def test_automatic_stage_only_treats_empty_preview_as_success(self):
        def control(*args):
            return self.command(*args, program="adamantiumctl")

        self.stage.side_effect = cli.beupdate.NoAppUpdates("no eligible applications to stage")
        self.assertEqual(control("update", "stage"), (0, "", ""))
        self.assertEqual(control("update", "stage", "candidate")[0], 1)
        self.assertEqual(control("--json", "update", "stage")[0], 1)
        self.stage.side_effect = ValueError("catalog unavailable")
        code, out, err = control("update", "stage")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("catalog unavailable", err)

    def test_offline_is_not_a_clean_update_result(self):
        self.published.side_effect = OSError("offline")
        for args in (("update",), ("system", "upgrade")):
            code, out, err = self.command(*args)
            self.assertEqual((code, out), (1, ""))
            self.assertIn("offline", err)
        self.call.assert_not_called()
        self.stage.assert_not_called()

    def test_application_actions_do_not_use_the_system_channel(self):
        self.call.return_value = 0
        with patch("sys.platform", "freebsd16"), patch("os.geteuid", return_value=0):
            for action, tool in (("update", "updates"), ("upgrade", "upgrade")):
                self.assertEqual(self.command("apps", action)[0], 0)
                self.call.assert_called_with(["/usr/local/sbin/desktopctl", tool])
            self.assertEqual(self.command("apps", "install", "sl", "qemu-tools")[0], 0)
            self.call.assert_called_with(["/usr/local/libexec/freebsd-desktop/portsapps.py", "install", "qemu-tools"])
            self.call.reset_mock()
            self.assertEqual(self.command("apps", "install", "sl", "FreeBSD-kernel")[0], 1)
        with patch("os.geteuid", return_value=555):
            self.assertEqual(self.command("apps", "install", "sl")[0], 1)
        for args in (("apps", "upgrade", "kernel"), ("update", "stage"), ("system", "install"),
                     ("upgrade", "--repo", "FreeBSD-base")):
            with self.subTest(args=args), self.assertRaises(SystemExit):
                self.command(*args)
        self.call.assert_not_called()
        self.published.assert_not_called()
        self.stage.assert_not_called()


class CommandInstall(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.bin = self.root / "usr/local/bin"
        self.bin.mkdir(parents=True)
        target = self.root / "usr/local/libexec/freebsd-desktop/adamantium.py"
        target.parent.mkdir(parents=True)
        target.symlink_to(Path(cli.__file__).resolve())
        setup = Path(cli.__file__).with_name("setup.sh").read_text()
        self.function = setup[setup.index("public_commands()"):setup.index("\npublic_commands check")]

    def invoke(self, action):
        script = 'set -eu\ntarget=$1\nfail() { exit 1; }\n' + self.function + '\npublic_commands "$2"'
        return subprocess.run(["sh", "-c", script, "test", self.root, action], capture_output=True)

    def test_fresh_install_and_reapplication(self):
        self.invoke("check").check_returncode()
        self.assertFalse(list(self.bin.iterdir()))
        for name in ("adam", "adamantium"):
            self.invoke("install").check_returncode()
            command = self.bin / name
            self.assertTrue(command.samefile(cli.__file__))
            result = subprocess.run([sys.executable, "-BI", command, "update", "--help"],
                                    check=True, text=True, capture_output=True)
            self.assertIn(name + " update", result.stdout)
            self.assertNotIn("stage", result.stdout)

    def test_preserve_local_commands_and_unrelated_links(self):
        for name in ("adam", "adamantium"):
            command = self.bin / name
            for link in (True, False):
                if link:
                    command.symlink_to("missing")
                else:
                    command.write_text("local")
                for action in ("check", "install"):
                    self.assertNotEqual(self.invoke(action).returncode, 0)
                    self.assertEqual(list(self.bin.iterdir()), [command])
                    self.assertEqual(str(command.readlink()) if link else command.read_text(),
                                     "missing" if link else "local")
                command.unlink()
