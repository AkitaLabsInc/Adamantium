# SPDX-License-Identifier: BSD-2-Clause
"""Unprivileged LinuxBox library, launch and integration tests."""

from concurrent.futures import ThreadPoolExecutor
import argparse
import errno
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

import linuxbox as box
import linuxbox_apps as apps
import linuxbox_diagnostics as diagnostics
from vmworkspace import WorkspaceStore, applications, flatpak_profiles


class LinuxAppTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "test home"
        self.root.mkdir()
        self.enterContext(patch.dict(os.environ, {f"XDG_{part}_HOME": str(self.root / part)
                                    for part in ("CONFIG", "DATA", "STATE", "CACHE")}))
        self.enterContext(patch.object(box, "CONFIG", self.root / "CONFIG/linuxbox"))
        self.enterContext(patch.object(box, "DATA", self.root / "DATA"))
        # For root-run build tests, use the actual owner for the private directory check.
        if os.getuid() == 0:
            self.enterContext(patch.object(apps, "normal_user"))
        self.source = self.root / "My Sample.AppImage"
        self.source.write_bytes(b"\x7fELF\x02\x01\x01\0AI\x02" + bytes(7) + b"\x3e\0" + bytes(100))
        self.profile = {"backend": "vm", "user": "tester", "target": "work",
                        "display": "x11", "manager": "apt"}
        box.save_profile("Studio", self.profile)

    def cli(self, *args):
        with patch("sys.argv", ["linuxbox", *args]), patch("builtins.print"):
            box.main()

    def test_import_does_not_execute_and_shares_identical_images(self):
        duplicate = self.root / "other.AppImage"
        duplicate.write_bytes(self.source.read_bytes())
        mode = self.source.stat().st_mode
        with patch("subprocess.run") as run:
            self.cli("appimage", str(self.source), "--launcher", "first", "--title", "Good\nExec=bad")
            self.cli("appimage", str(duplicate), "--launcher", "second")
            run.assert_not_called()
        self.assertEqual(self.source.stat().st_mode, mode)
        library = list((box.DATA / "linuxbox/images").iterdir())
        self.assertEqual(len(library), 1)
        self.assertEqual(library[0].stat().st_mode & 0o777, 0o500)
        self.assertEqual([a.kind for a in applications()], ["AppImage", "AppImage"])
        entry = (box.DATA / "applications/linuxbox-first.desktop").read_text()
        self.assertNotIn("\nExec=bad", entry)
        self.assertIn("Exec=/usr/local/bin/linuxbox launch --desktop first", entry)
        icon = next(applications()).icon
        self.assertIn(f"Icon={icon}\n", entry)
        self.assertEqual(ElementTree.parse(icon).find("{*}text").text, "G")
        self.assertNotIn("Exec=bad", Path(icon).read_text())
        self.source.write_bytes(self.source.read_bytes() + b"update")
        self.cli("appimage", str(self.source), "--launcher", "second")
        self.assertEqual(len(list(library[0].parent.iterdir())), 2)

    def test_parallel_import_and_damaged_copy(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            identities = set(pool.map(lambda _: apps.import_image(box.DATA, self.source), range(8)))
        self.assertEqual(len(identities), 1)
        path = apps.image_path(box.DATA, identities.pop())
        self.assertEqual(list(path.parent.iterdir()), [path])
        self.assertEqual(path.read_bytes(), self.source.read_bytes())
        path.chmod(0o600)
        path.write_bytes(b"damaged")
        with self.assertRaisesRegex(ValueError, "Damaged"):
            apps.import_image(box.DATA, self.source)
        self.assertEqual(list(path.parent.iterdir()), [path])

    def test_duplicate_skips_staging_and_verifies_both_files(self):
        digest = apps.import_image(box.DATA, self.source)
        path = apps.image_path(box.DATA, digest)
        other = self.root / "another.AppImage"
        other.write_bytes(self.source.read_bytes())
        with patch.object(tempfile, "TemporaryDirectory", side_effect=AssertionError("staged duplicate")):
            self.assertEqual(apps.import_image(box.DATA, other), digest)
            original = path.read_bytes()
            path.chmod(0o600)
            path.write_bytes(original[:-1] + b"!")
            with self.assertRaisesRegex(ValueError, "Damaged"):
                apps.import_image(box.DATA, other)
        # Same size alone is insufficient for a cache hit.
        other.write_bytes(original[:-1] + b"?")
        second = apps.import_image(box.DATA, other)
        self.assertNotEqual(second, digest)
        self.assertEqual(apps.image_path(box.DATA, second).read_bytes(), other.read_bytes())

    def test_import_rejects_changing_content_but_ignores_link_removal(self):
        digest = apps.import_image(box.DATA, self.source)
        path = apps.image_path(box.DATA, digest)
        stage = self.root / "staging"
        os.link(path, stage)
        hash_file = hashlib.file_digest

        def unlink_staging(stream, algorithm):
            if os.path.samestat(os.fstat(stream.fileno()), path.stat()):
                stage.unlink()
            return hash_file(stream, algorithm)

        with patch.object(hashlib, "file_digest", side_effect=unlink_staging):
            self.assertEqual(apps.import_image(box.DATA, self.source), digest)
        self.assertFalse(stage.exists())

        def append_input(stream, algorithm):
            result = hash_file(stream, algorithm)
            with self.source.open("ab") as writer:
                writer.write(b"more")
            return result

        with patch.object(hashlib, "file_digest", side_effect=append_input), \
                self.assertRaisesRegex(ValueError, "changed"):
            apps.import_image(box.DATA, self.source)
        self.assertEqual(list(path.parent.iterdir()), [path])

    def test_cold_extraction_refuses_damaged_restored_bytes(self):
        digest = apps.import_image(box.DATA, self.source)
        path = apps.image_path(box.DATA, digest)
        path.chmod(0o700)
        path.write_bytes(path.read_bytes()[:-1] + b"!")
        with patch("subprocess.run") as extract, self.assertRaisesRegex(ValueError, "Damaged"):
            apps.prepare_image(box.DATA, digest)
        extract.assert_not_called()
        self.assertFalse((self.root / "CACHE/linuxbox/appimages" / digest).exists())

    def test_empty_extraction_recovers_without_destroying_a_partial_cache(self):
        digest = apps.import_image(box.DATA, self.source)
        target = self.root / "CACHE/linuxbox/appimages" / digest
        target.mkdir(parents=True)
        target.parent.chmod(0o700)
        leftover = target / "private"
        leftover.write_text("keep")
        with patch("subprocess.run") as run:
            with self.assertRaisesRegex(ValueError, "Incomplete"):
                apps.prepare_image(box.DATA, digest)
            self.assertEqual(leftover.read_text(), "keep")
            leftover.unlink()
            self.assertIsNone(apps.prepare_image(box.DATA, digest, cached_only=True))
            run.assert_not_called()

        def extract(argv, cwd, **kwargs):
            path = Path(cwd) / "squashfs-root"
            path.mkdir()
            (path / "AppRun").touch(mode=0o755)
            return subprocess.CompletedProcess(argv, 0)

        with patch("subprocess.run", side_effect=extract) as run:
            entry, _ = apps.prepare_image(box.DATA, digest)
            self.assertEqual(Path(entry), target / "AppRun")
            with patch.object(hashlib, "file_digest", side_effect=AssertionError("rehash on warm launch")):
                self.assertEqual(apps.prepare_image(box.DATA, digest, cached_only=True)[0], entry)
            run.assert_called_once()

    def test_menu_launch_shares_validation_without_parsing_unrelated_commands(self):
        for flags in ([], ["--desktop"]):
            with patch.object(argparse, "ArgumentParser", side_effect=AssertionError("unexpected parse")), \
                    patch.object(box, "launch_shortcut") as open_app:
                self.cli("launch", *flags, "demo")
                args, = open_app.call_args.args
                self.assertEqual((args.launcher, args.desktop), ("demo", bool(flags)))
        with self.assertRaisesRegex(ValueError, "Invalid name"):
            self.cli("launch", "../demo")
        with patch.object(box, "launch_shortcut") as open_app:
            self.cli("launch", "demo", "--desktop")
            self.assertTrue(open_app.call_args.args[0].desktop)
            with patch("sys.stderr"), self.assertRaises(SystemExit):
                self.cli("launch", "--desktop", "demo", "extra")
            open_app.assert_called_once()

    def test_fail_closed_on_wrong_format_or_digest(self):
        for header in (b"", b"\x7fELF", self.source.read_bytes().replace(b"AI\x02", b"AI\x01"),
                       self.source.read_bytes().replace(b"\x3e", b"\xb7")):
            self.source.write_bytes(header)
            with self.assertRaises(ValueError):
                apps.import_image(box.DATA, self.source)
        with self.assertRaises(ValueError):
            apps.prepare_image(box.DATA, "../bad")
        self.assertFalse(list(applications()))

    def test_shared_extraction_cold_warm_and_concurrent(self):
        self.cli("appimage", str(self.source))
        app, = applications()
        digest = json.loads((box.CONFIG / f"launchers/{app.name}.json").read_text())["image"]
        self.source.unlink()
        with patch("subprocess.run") as run, patch.object(os, "execve") as execute:
            app.open_cached_image(WorkspaceStore())
            run.assert_not_called()
            execute.assert_not_called()

        def extract(argv, cwd, **kwargs):
            self.assertEqual(argv[1:], ["--appimage-extract"])
            path = Path(cwd) / "squashfs-root"
            path.mkdir()
            (path / "AppRun").touch(mode=0o755)
            return subprocess.CompletedProcess(argv, 0)

        with patch("subprocess.run", side_effect=extract) as run:
            with ThreadPoolExecutor(max_workers=4) as pool:
                values = list(pool.map(lambda _: apps.prepare_image(box.DATA, digest), range(4)))
            self.assertEqual(len(set(path for path, env in values)), 1)
            entry, env = values[0]
            self.assertEqual(Path(entry).parent, Path(env["APPDIR"]))
            self.assertEqual(Path(env["APPIMAGE"]).stem, digest)
            with patch.object(os, "execve") as execute:
                app.open_cached_image(WorkspaceStore())
                execute.assert_called_once_with(entry, [entry], env)
                self.assertEqual(WorkspaceStore().read()["recent"], [app.key])
            if os.getuid():
                with patch.object(os, "execve", side_effect=SystemExit) as execute, self.assertRaises(SystemExit):
                    self.cli("launch", app.name)
                execute.assert_called_once_with(entry, [entry], env)
                self.assertEqual(WorkspaceStore().read()["recent"], [app.key])
            run.assert_called_once()
        (box.CONFIG / f"launchers/{app.name}.json").unlink()
        with patch.object(os, "execve") as execute:
            app.open_cached_image(WorkspaceStore())
            execute.assert_not_called()

    def test_apprun_shell_uses_linux_interpreter_without_evaluation(self):
        entry = self.root / "AppRun"
        for header, expected in ((b"#!/bin/bash", ["/compat/linux/bin/bash"]),
                                 (b"#!/usr/bin/env sh", ["/compat/linux/bin/sh"]),
                                 (b"#!/bin/sh -e", []), (b"\x7fELF", [])):
            entry.write_bytes(header + b"\n")
            self.assertEqual(apps.image_command(str(entry)), [*expected, str(entry)])

    def test_failed_or_escaping_appdir_is_not_published(self):
        digest = apps.import_image(box.DATA, self.source)
        target = self.root / "CACHE/linuxbox/appimages" / digest
        with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 1)):
            with self.assertRaisesRegex(ValueError, "extraction failed"):
                apps.prepare_image(box.DATA, digest)
        self.assertFalse(target.exists())

        def escape(argv, cwd, **kwargs):
            path = Path(cwd) / "squashfs-root"
            path.mkdir()
            (path / "AppRun").symlink_to("/bin/sh")
            return subprocess.CompletedProcess(argv, 0)

        with patch("subprocess.run", side_effect=escape), self.assertRaisesRegex(ValueError, "AppRun"):
            apps.prepare_image(box.DATA, digest)
        self.assertFalse(target.exists())

    def test_namespace_diagnostic_without_python_unshare(self):
        with patch.object(os, "unshare", None, create=True), \
                patch.object(diagnostics.c, "CDLL") as library:
            library.return_value.unshare.return_value = 0
            self.assertTrue(diagnostics.user_namespace())
            library.return_value.unshare.return_value = -1
            with patch.object(diagnostics.c, "get_errno", return_value=errno.EPERM):
                with self.assertRaises(PermissionError):
                    diagnostics.user_namespace()

    def test_sandbox_probe_requires_distinct_namespaces_and_pid_one(self):
        # Simulate an ABI accepting flags but leaving one namespace unchanged.
        for unchanged in (None, "user", "mnt", "ipc", "uts", "net", "pid", "pid-number"):
            with self.subTest(unchanged=unchanged):
                unshared = False

                def unshare(flags):
                    nonlocal unshared
                    unshared = flags == 0x7c020000

                def identity(name):
                    return 1 if not unshared or name == unchanged else 2

                with patch.object(diagnostics, "_unshare", unshare), \
                        patch.object(diagnostics, "_namespace_id", identity), \
                        patch.object(diagnostics, "_child_check", lambda check: check()), \
                        patch.object(os, "getpid", return_value=2 if unchanged == "pid-number" else 1):
                    self.assertEqual(diagnostics.sandbox_namespaces(), unchanged is None)

    def test_sandbox_probe_propagates_unshare_denial(self):
        with patch.object(diagnostics, "_namespace_id", return_value=(1, 2)), \
                patch.object(diagnostics, "_unshare", side_effect=PermissionError(errno.EPERM, "denied")):
            with self.assertRaises(PermissionError):
                diagnostics.sandbox_namespaces()

    def test_check_flatpak_is_explicit_restricted_and_noninteractive(self):
        box.save_profile("Jail", dict(self.profile, backend="jail"))
        with patch("subprocess.run") as run:
            for name, app in [("native", "org.demo.App"), ("Jail", "org.demo.App"),
                              ("Studio", "--command=other")]:
                with self.assertRaises(ValueError):
                    self.cli("flatpak-check", name, "--", app)
            run.assert_not_called()
            run.return_value = subprocess.CompletedProcess([], 0)
            self.cli("flatpak-check", "Studio", "org.demo.App")
            sandbox, portal = [call.args[0] for call in run.call_args_list]
            self.assertEqual(sandbox[-1], "flatpak run --sandbox --command=/usr/bin/test "
                                          "org.demo.App -r /.flatpak-info")
            self.assertEqual(portal[-1], 'flatpak run --command=/bin/sh org.demo.App '
                                         '-c \'test -S "$XDG_RUNTIME_DIR/bus"\'')
            for cmd in (sandbox, portal):
                for item in ("-x", "ForwardAgent=no", "ControlPath=none", "BatchMode=yes",
                             "ClearAllForwardings=yes", "tester@work"):
                    self.assertIn(item, cmd)
            self.assertEqual(run.call_args.kwargs["stdin"], subprocess.DEVNULL)
            self.assertFalse(list(applications()))
            for status, reason in [(1, "sandbox"), (255, "SSH")]:
                run.reset_mock()
                run.return_value = subprocess.CompletedProcess([], status)
                with self.assertRaisesRegex(ValueError, reason):
                    self.cli("flatpak-check", "Studio", "org.demo.App")
            run.reset_mock()
            run.side_effect = [subprocess.CompletedProcess([], 0),
                               subprocess.CompletedProcess([], 1)]
            with self.assertRaisesRegex(ValueError, "portal"):
                self.cli("flatpak-check", "Studio", "org.demo.App")
            run.side_effect = None
            run.side_effect = subprocess.TimeoutExpired(cmd, 30)
            with self.assertRaisesRegex(ValueError, "too long"):
                self.cli("flatpak-check", "Studio", "org.demo.App")

    def test_flatpak_profile_discovery_validation_and_launch(self):
        box.save_profile("NoDisplay", dict(self.profile, display="none"))
        box.save_profile("Jail", dict(self.profile, backend="jail"))
        self.assertEqual(list(flatpak_profiles()), ["Studio"])
        with patch("subprocess.run") as run:
            for profile, app in (("native", "org.demo.App"), ("Jail", "org.demo.App"),
                                 ("Studio", "--command=sh"), ("Studio", "org.test.foo;sh"),
                                 ("Studio", "org.demo.App/branch")):
                with self.assertRaises(ValueError):
                    self.cli("flatpak", profile, "--", app)
            run.assert_not_called()
            run.return_value = subprocess.CompletedProcess([], 0, "org.demo.App\tEditor\n")
            with self.assertRaisesRegex(ValueError, "not installed"):
                self.cli("flatpak", "Studio", "org.demo.Missing")
            self.cli("flatpak", "Studio", "org.demo.App", "--install-from", "lab")
            self.assertEqual(run.call_args_list[-4].args[0][-1],
                             "flatpak install --user lab org.demo.App")
            self.assertEqual(run.call_args_list[-3].args[0][-1],
                             "flatpak run --sandbox --command=/usr/bin/test "
                             "org.demo.App -r /.flatpak-info")
            self.assertEqual(run.call_args_list[-2].args[0][-1],
                             'flatpak run --command=/bin/sh org.demo.App '
                             '-c \'test -S "$XDG_RUNTIME_DIR/bus"\'')
            self.assertEqual(run.call_args.args[0][-1], "flatpak list --app --columns=application,name")
        item, = applications()
        self.assertEqual((item.title, item.kind), ("Editor", "Flatpak"))
        self.assertEqual(ElementTree.parse(item.icon).find("{*}text").text, "E")
        with patch.object(os, "execv") as execute:
            box.launch_application(argparse.Namespace(launcher=item.name))
        self.assertEqual(execute.call_args.args[1][-1], "flatpak run org.demo.App")
        self.assertEqual(WorkspaceStore().read()["recent"], [item.key])
        box.profile_path("Studio").write_text(json.dumps(dict(self.profile, backend="jail")))
        with self.assertRaisesRegex(ValueError, "Linux VM"):
            self.cli("launch", item.name)
