# SPDX-License-Identifier: BSD-2-Clause
"""Unprivileged LinuxBox library, launch and integration tests."""

from concurrent.futures import ThreadPoolExecutor
import argparse
import errno
import hashlib
import io
import json
import os
from pathlib import Path
import shlex
import socket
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

    def test_exported_icons_follow_the_theme_in_plasma_and_quick_launch(self):
        index = self.root / "app-icons"
        index.write_text("freecad FreeCAD|FreeCAD|Design\n"
                         "spotify com.spotify.Client|Spotify|Media\n"
                         "vscode code|Visual Studio Code|Development\n")
        self.enterContext(patch.object(apps, "ICON_CATALOG", index))
        image = self.source.rename(self.root / "FreeCAD-1.0-x86_64.AppImage")
        self.cli("appimage", str(image), "--launcher", "cad", "--title", "Draw")
        self.cli("export", "Studio", "editor", "Edit", "/usr/bin/code", "--new-window")
        self.cli("export", "Studio", "other", "FreeCAD", "/usr/bin/unrelated")
        with patch("subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, "com.spotify.Client\tMusic\n")
            self.cli("flatpak", "Studio", "com.spotify.Client", "--launcher", "music")
        expected = {"cad": "freecad", "editor": "vscode", "music": "spotify", "other": "adamantium"}
        self.assertEqual({app.name: app.icon for app in applications()}, expected)
        for name, icon in expected.items():
            entry = (box.DATA / f"applications/linuxbox-{name}.desktop").read_text()
            self.assertIn(f"Icon={icon}\n", entry)
            flag = "--desktop " if name in ("cad", "music") else ""
            self.assertIn(f"Exec=/usr/local/bin/linuxbox launch {flag}{name}\n", entry)
        self.assertFalse((box.DATA / "linuxbox/icons").exists())

    def test_legacy_or_invalid_icon_names_keep_the_fallback(self):
        index = self.root / "app-icons"
        self.enterContext(patch.object(apps, "ICON_CATALOG", index))
        self.assertFalse(apps.themed_icon("code"))
        index.write_text("../outside code|Editor|Development\n")
        self.assertFalse(apps.themed_icon("code"))
        self.cli("export", "Studio", "editor", "Edit", "code")
        launch = box.CONFIG / "launchers/editor.json"
        launch.write_text(json.dumps(dict(json.loads(launch.read_text()), theme_icon="/tmp/image.svg")))
        self.assertEqual(next(applications()).icon, "adamantium")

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

    @unittest.skipUnless(os.uname().sysname == "Linux", "requires the Linux eventfd and tty interfaces")
    def test_linux_diagnostics_before_python_311(self):
        with (patch.object(os, "eventfd", None, create=True),
              patch.object(diagnostics.termios, "tcsetwinsize", None, create=True)):
            self.assertTrue(diagnostics.epoll())
            self.assertTrue(diagnostics.terminal())
            with patch.object(diagnostics.c, "CDLL") as library, \
                    patch.object(diagnostics.c, "get_errno", return_value=errno.ENOSYS):
                library.return_value.eventfd.return_value = -1
                with self.assertRaises(OSError) as error:
                    diagnostics.epoll()
                self.assertEqual(error.exception.errno, errno.ENOSYS)

    def test_namespace_diagnostic_without_python_unshare(self):
        with patch.object(os, "unshare", None, create=True), \
                patch.object(diagnostics, "_namespace_id", side_effect=[(1, 2), (1, 3)]), \
                patch.object(diagnostics.c, "CDLL") as library:
            library.return_value.unshare.return_value = 0
            self.assertTrue(diagnostics.user_namespace())
            library.return_value.unshare.return_value = -1
            with patch.object(diagnostics.c, "get_errno", return_value=errno.EPERM):
                with self.assertRaises(PermissionError):
                    diagnostics.user_namespace()

    def test_user_namespace_requires_observable_isolation(self):
        for original in ((1, 2), FileNotFoundError()):
            with (self.subTest(original=original), patch.object(diagnostics, "_unshare") as unshare,
                  patch.object(diagnostics, "_namespace_id", side_effect=[original, (1, 2)]),
                  patch.object(diagnostics, "_child_check", lambda check: check())):
                self.assertFalse(diagnostics.user_namespace())
                unshare.assert_called_once_with(0x10000000)
        with (patch.object(diagnostics, "_unshare", side_effect=OSError(errno.ENOSYS, "unavailable")),
              patch.object(diagnostics, "_namespace_id", side_effect=FileNotFoundError()),
              self.assertRaises(OSError) as error):
            diagnostics.user_namespace()
        self.assertEqual(error.exception.errno, errno.ENOSYS)

    def test_vulkan_checks_distinguish_gpu_graphics_from_cpu_or_compute(self):
        cpu = {"name": "llvmpipe", "type": "cpu", "api": "1.3.0", "graphics_queue": True}
        card = {"name": "Guest GPU", "type": "discrete", "api": "1.4.0", "graphics_queue": True}
        for devices, gpu in (([], False), ([cpu], False), ([dict(card, type="other")], False),
                             ([dict(card, graphics_queue=False)], False), ([cpu, card], True),
                             ([dict(card, type="virtual")], True), ([dict(card, type="integrated")], True)):
            checks = {}
            with self.subTest(devices=devices), patch.object(diagnostics, "vulkan_devices", return_value=devices):
                self.assertEqual(diagnostics.vulkan_checks(checks), devices)
                self.assertEqual(checks["vulkan_device"], "ok" if devices else "unavailable")
                self.assertEqual(checks["vulkan_gpu"], "ok" if gpu else "unavailable")
        with patch.object(diagnostics, "vulkan_devices", side_effect=OSError("loader missing")):
            self.assertEqual(diagnostics.vulkan_checks(checks), [])
        self.assertIn("loader missing", checks["vulkan_device"])
        self.assertEqual(checks["vulkan_gpu"], "unavailable")

    def test_vulkan_uses_full_driver_handles_and_cleans_up_on_error(self):
        addresses = (0x123456789, 0x123456790) if diagnostics.c.sizeof(diagnostics.c.c_void_p) == 8 else (1, 2)

        def enumerate_devices(instance, count, output):
            count._obj.value = len(addresses)
            if output is not None:
                output[:] = addresses
            return 0

        def properties(device, output):
            cpu = addresses.index(device.value) == 0
            output._obj.kind = 4 if cpu else 3
            output._obj.name = b"CPU" if cpu else b"Virtual GPU"
            output._obj.api = (1 << 22) | (3 << 12) | 12

        def queues(device, count, output):
            count._obj.value = 2
            if output is not None:
                output[0].flags = 2
                output[0].count = 1
                output[1].flags = 1
                output[1].count = int(device.value == addresses[1])

        with patch.object(diagnostics.c, "CDLL") as library:
            vk = library.return_value
            vk.vkCreateInstance.return_value = 0
            vk.vkEnumeratePhysicalDevices.side_effect = enumerate_devices
            vk.vkGetPhysicalDeviceProperties.side_effect = properties
            vk.vkGetPhysicalDeviceQueueFamilyProperties.side_effect = queues
            self.assertEqual(diagnostics.vulkan_devices(), [
                {"name": "CPU", "type": "cpu", "api": "1.3.12", "graphics_queue": False},
                {"name": "Virtual GPU", "type": "virtual", "api": "1.3.12", "graphics_queue": True}])
            vk.vkDestroyInstance.assert_called_once()
            vk.vkDestroyInstance.reset_mock()
            vk.vkEnumeratePhysicalDevices.side_effect = lambda *args: -3
            with self.assertRaisesRegex(ValueError, "vkEnumeratePhysicalDevices returned -3"):
                diagnostics.vulkan_devices()
            vk.vkDestroyInstance.assert_called_once()

    def test_doctor_reports_linux_backend_and_driver_data(self):
        cpu = {"name": "llvmpipe\n", "type": "cpu", "api": "1.3.12", "graphics_queue": True}
        report = {"uid": 1200, "kernel": "7.3", "backend": "native", "vulkan_devices": [cpu],
                  "checks": {"vulkan_device": "ok", "vulkan_gpu": "unavailable"}}
        with (patch.object(box, "ensure_vm"), patch.object(subprocess, "run") as run,
              patch("sys.stdout", new_callable=io.StringIO) as out):
            run.return_value.stdout = json.dumps(report)
            box.diagnose("Studio", ["vulkan_device"], True)
            self.assertEqual(json.loads(out.getvalue())["backend"], "vm")
            with self.assertRaisesRegex(ValueError, "Missing Linux features vulkan_gpu"):
                box.diagnose("Studio", ["vulkan_gpu"], False)
            self.assertIn("Linux VM", out.getvalue())
            self.assertIn("CPU software renderer", out.getvalue())
            self.assertNotIn("llvmpipe\n", out.getvalue())
            for invalid in ("bad", None, [{}], [dict(cpu, graphics_queue=1)], [dict(cpu, api="1.2")]):
                run.return_value.stdout = json.dumps(dict(report, vulkan_devices=invalid))
                with self.assertRaisesRegex(ValueError, "Invalid LinuxBox Vulkan"):
                    box.diagnose("Studio", [], False)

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
            run.assert_called_once()
            cmd = run.call_args.args[0]
            for item in ("-x", "ForwardAgent=no", "ControlPath=none", "BatchMode=yes",
                         "ClearAllForwardings=yes", "tester@work"):
                self.assertIn(item, cmd)
            self.assertEqual(shlex.split(cmd[-1]), ["/bin/sh", "-c", box.FLATPAK_CHECK, "linuxbox",
                                                    "org.demo.App", box.FLATPAK_PORTAL, "check"])
            self.assertEqual(run.call_args.kwargs["stdin"], subprocess.DEVNULL)
            self.assertFalse(list(applications()))
            for status, reason in [(1, "sandbox"), (10, "not installed"), (11, "sandbox"), (12, "session bus"),
                                   (127, "Install Flatpak"), (255, "SSH")]:
                run.reset_mock()
                run.return_value = subprocess.CompletedProcess([], status)
                with self.assertRaisesRegex(ValueError, reason):
                    self.cli("flatpak-check", "Studio", "org.demo.App")
            for status, reason in [(14, "portal unavailable"), (15, "Portal unverified")]:
                run.return_value = subprocess.CompletedProcess([], status)
                with patch("sys.stdout", new_callable=io.StringIO) as output:
                    box.check_flatpak("Studio", "org.demo.App")
                self.assertIn(reason, output.getvalue())
                with self.assertRaisesRegex(ValueError, reason):
                    self.cli("flatpak-check", "Studio", "org.demo.App", "--require-portal")
            run.side_effect = subprocess.TimeoutExpired(cmd, 30)
            with self.assertRaisesRegex(ValueError, "too long"):
                self.cli("flatpak-check", "Studio", "org.demo.App")

    def test_flatpak_probe_executes_both_checks_before_export(self):
        # Run the exact remote shell payload with stand-ins for the guest
        # Flatpak and gdbus commands. No desktop, SSH or live bus needed.
        with tempfile.TemporaryDirectory() as directory, socket.socket(socket.AF_UNIX) as bus:
            tools = Path(directory)
            guest = tools / "flatpak"
            guest.write_text("""#!/bin/sh
case "$*" in
    'run --sandbox --command=/usr/bin/test org.demo.App -r /.flatpak-info')
        echo 'org.demo.Other'
        exit "$SANDBOX_RC" ;;
    'run --command=/bin/sh org.demo.App -c '*) exec /bin/sh -c "$5" ;;
    'list --app --columns=application,name') printf 'org.demo.App\\tEditor\\n' ;;
    'info --show-ref org.demo.App') exit 0 ;;
    *) exit 1 ;;
esac
""")
            guest.chmod(0o700)
            dbus = tools / "gdbus"
            dbus.write_text("""#!/bin/sh
case "$0" in
  */gdbus)
    expected='call --session --timeout 5 --dest org.freedesktop.portal.Desktop'
    expected="$expected --object-path /org/freedesktop/portal/desktop --method org.freedesktop.DBus.Properties.Get"
    expected="$expected org.freedesktop.portal.OpenURI version" ;;
  */dbus-send)
    expected='--session --print-reply --reply-timeout=5000 --dest=org.freedesktop.portal.Desktop'
    expected="$expected /org/freedesktop/portal/desktop org.freedesktop.DBus.Properties.Get"
    expected="$expected string:org.freedesktop.portal.OpenURI string:version" ;;
esac
test "$*" = "$expected" || exit 1
exit "$PORTAL_RC"
""")
            dbus.chmod(0o700)
            env = dict(PATH=directory, XDG_RUNTIME_DIR=directory, SANDBOX_RC="0", PORTAL_RC="0")
            inner = box.FLATPAK_PORTAL.replace("/usr/bin/", "./")

            def invoke(mode="check"):
                return subprocess.run(["/bin/sh", "-c", box.FLATPAK_CHECK, "linuxbox", "org.demo.App",
                                       box.FLATPAK_BUS if mode == "add" else inner, mode],
                                      cwd=directory, env=env, text=True, capture_output=True, timeout=5)

            self.assertEqual(invoke().returncode, 12)
            bus.bind(str(tools / "bus"))
            self.assertEqual(invoke().returncode, 0)
            env["PORTAL_RC"] = "1"
            self.assertEqual(invoke().returncode, 14)
            fallback = dbus.rename(tools / "dbus-send")
            self.assertEqual(invoke().returncode, 14)
            env["PORTAL_RC"] = "0"
            self.assertEqual(invoke().returncode, 0)
            fallback.unlink()
            self.assertEqual(invoke().returncode, 15)
            result = invoke("add")
            self.assertEqual(result.returncode, 0)
            self.assertEqual(result.stdout, "org.demo.App\tEditor\n")
            env["SANDBOX_RC"] = "1"
            self.assertEqual(invoke("add").returncode, 11)

    def test_flatpak_headless_profile_cannot_register_or_launch_a_window(self):
        box.save_profile("Server", dict(self.profile, display="none", start_guest="test"))
        with patch.object(box, "ensure_vm") as boot, patch.object(os, "execv") as launch:
            with self.assertRaisesRegex(ValueError, "X11"):
                self.cli("flatpak", "Server", "org.demo.App", "--install-from", "lab")
            with self.assertRaisesRegex(ValueError, "X11"):
                box.run_application("Server", ["flatpak"], flatpak="org.demo.App")
            boot.assert_not_called()
            launch.assert_not_called()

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
            run.reset_mock()
            self.cli("flatpak", "Studio", "org.demo.App", "--install-from", "lab")
            self.assertEqual(run.call_count, 2)
            self.assertEqual(run.call_args_list[0].args[0][-1],
                             "flatpak install --user lab org.demo.App")
            self.assertEqual(shlex.split(run.call_args.args[0][-1])[-3:], ["org.demo.App", box.FLATPAK_BUS, "add"])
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
