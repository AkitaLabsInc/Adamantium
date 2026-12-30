# SPDX-License-Identifier: BSD-2-Clause
"""Native Akita Labs discovery, uninstall safety and desktop integration."""

from contextlib import contextmanager
import importlib.util
import io
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent

_spec = importlib.util.spec_from_file_location("akitalabs_subject", ROOT / "akitalabs.py")
akita = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(akita)


def script(path, text="#!/bin/sh\nexit 0\n"):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)
    return path


@contextmanager
def sandbox(home):
    with patch.dict(os.environ, {"HOME": str(home)}, clear=False):
        for name in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME"):
            os.environ.pop(name, None)
        with patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}, clear=False):
            yield


class NativeExecutables(unittest.TestCase):
    def test_script_interpreters(self):
        self.assertTrue(akita._script_native(b"#!/bin/sh\n"))
        self.assertTrue(akita._script_native(b"#!/usr/bin/env python3\n"))
        self.assertFalse(akita._script_native(b"#!/compat/linux/bin/sh\n"))
        self.assertFalse(akita._script_native(b"#!/usr/bin/env -S linuxpython\n"))
        self.assertFalse(akita._script_native(b"#!/usr/bin/env python3.linux\n"))
        self.assertFalse(akita._script_native(b"#!/usr/bin/env -S python3\n"))
        self.assertFalse(akita._script_native(b"#!/usr/bin/env\n"))
        self.assertTrue(akita._script_native(b"#!/usr/bin/python3\n"))

    def test_elf_osabi_and_interpreter(self):
        def elf(osabi, interp=None):
            header = bytearray(64)
            header[:4] = b"\x7fELF"
            header[4] = 2
            header[5] = 1
            header[7] = osabi
            header[16:18] = (2).to_bytes(2, "little")
            header[32:40] = (64).to_bytes(8, "little")
            header[54:56] = (56).to_bytes(2, "little")
            header[56:58] = (1).to_bytes(2, "little")
            body = bytearray(56)
            if interp is not None:
                body[0:4] = (3).to_bytes(4, "little")
                offset = 120
                body[8:16] = offset.to_bytes(8, "little")
                body[32:40] = len(interp).to_bytes(8, "little")
                data = bytes(header) + bytes(body) + interp
            else:
                data = bytes(header) + bytes(body)
            return io.BytesIO(data), len(data)

        fileobj, length = elf(9)
        self.assertTrue(akita._elf_native(fileobj, length))
        fileobj, length = elf(9, b"/libexec/ld-elf.so.1\0")
        self.assertTrue(akita._elf_native(fileobj, length))
        fileobj, length = elf(3)
        self.assertFalse(akita._elf_native(fileobj, length))
        fileobj, length = elf(9, b"/lib/ld-linux-x86-64.so.2\0")
        self.assertFalse(akita._elf_native(fileobj, length))

    def test_native_executable_requires_absolute_and_executable(self):
        with tempfile.TemporaryDirectory() as temp:
            target = script(Path(temp) / "native")
            self.assertTrue(akita.native_executable(target))
            self.assertFalse(akita.native_executable(Path("native")))
            Path(target).chmod(0o644)
            self.assertFalse(akita.native_executable(target))


class DecepticonUninstall(unittest.TestCase):
    def test_flat_user_executable_removes_only_executable(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            executable = script(home / ".local" / "bin" / "AreiosDecepticon")
            sibling = home / ".local" / "bin" / "unrelated"
            sibling.write_text("keep")
            state = home / ".local" / "state" / "AreiosDecepticon"
            state.mkdir(parents=True)
            (state / "installation.bin").write_text("identity")
            with sandbox(home):
                discovered = akita._discover_decepticon()
                self.assertEqual(discovered, executable)
                self.assertEqual(akita._uninstall_plan("decepticon", discovered),
                                 (True, False))
                message = akita.uninstall_app("decepticon")
            self.assertIn("Licensing state", message)
            self.assertFalse(executable.exists())
            self.assertTrue(sibling.exists())
            self.assertTrue((state / "installation.bin").exists())

    def test_dedicated_user_directory_removed_and_state_preserved(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            directory = home / "Applications" / "AreiosDecepticon"
            executable = script(directory / "AreiosDecepticon")
            (directory / "README").write_text("docs")
            state = home / ".local" / "state" / "AreiosDecepticon"
            state.mkdir(parents=True)
            (state / "license.adlic").write_text("license")
            with sandbox(home):
                discovered = akita._discover_decepticon()
                self.assertEqual(discovered, executable)
                self.assertEqual(akita._uninstall_plan("decepticon", discovered),
                                 (True, False))
                akita.uninstall_app("decepticon")
            self.assertFalse(directory.exists())
            self.assertTrue((state / "license.adlic").exists())

    def test_symlinked_application_directory_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            home = base / "home"
            home.mkdir()
            target = base / "outside"
            script(target / "AreiosDecepticon")
            applications = home / "Applications"
            applications.mkdir()
            link = applications / "AreiosDecepticon"
            link.symlink_to(target, target_is_directory=True)
            with sandbox(home):
                poisoned = link / "AreiosDecepticon"
                self.assertEqual(akita._uninstall_plan("decepticon", poisoned),
                                 (False, False))
                with self.assertRaises(ValueError):
                    akita._uninstall_decepticon_local(poisoned)
            self.assertTrue((target / "AreiosDecepticon").exists())

    def test_local_bin_symlink_removes_dedicated_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            directory = home / "Applications" / "AreiosDecepticon"
            executable = script(directory / "AreiosDecepticon")
            (directory / "README").write_text("docs")
            link = home / ".local" / "bin" / "AreiosDecepticon"
            link.parent.mkdir(parents=True)
            link.symlink_to(executable)
            state = home / ".local" / "state" / "AreiosDecepticon"
            state.mkdir(parents=True)
            (state / "installation.bin").write_text("identity")
            with sandbox(home):
                discovered = akita._discover_decepticon()
                self.assertEqual(discovered, link)
                self.assertEqual(akita._uninstall_plan("decepticon", discovered),
                                 (True, False))
                akita.uninstall_app("decepticon")
            self.assertFalse(os.path.lexists(link))
            self.assertFalse(directory.exists())
            self.assertTrue((state / "installation.bin").exists())

    def test_system_symlink_removed_before_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            home = base / "home"
            home.mkdir()
            share = base / "share" / "AreiosDecepticon"
            executable = script(share / "AreiosDecepticon")
            bin_dir = base / "bin"
            bin_dir.mkdir()
            link = bin_dir / "AreiosDecepticon"
            link.symlink_to(executable)
            state = home / ".local" / "state" / "AreiosDecepticon"
            state.mkdir(parents=True)
            (state / "installation.bin").write_text("identity")
            with sandbox(home), \
                    patch.object(akita, "DECEPTICON_SYSTEM_DIR", share), \
                    patch.object(akita, "SYSTEM_BIN_DIRS", (bin_dir,)), \
                    patch.object(akita, "_require_root_freebsd", lambda: None):
                akita._uninstall_decepticon_system()
            self.assertFalse(os.path.lexists(link))
            self.assertFalse(share.exists())
            self.assertTrue((state / "installation.bin").exists())

    def test_system_and_unknown_locations(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            with sandbox(home):
                self.assertEqual(
                    akita._uninstall_plan(
                        "decepticon", Path("/usr/local/share/AreiosDecepticon/AreiosDecepticon")),
                    (True, True))
                self.assertEqual(
                    akita._uninstall_plan(
                        "decepticon", Path("/usr/local/bin/AreiosDecepticon")),
                    (True, True))
                self.assertEqual(
                    akita._uninstall_plan(
                        "decepticon", Path("/opt/vendor/AreiosDecepticon")),
                    (False, False))
                self.assertEqual(
                    akita._uninstall_plan(
                        "decepticon", home / ".local" / "bin" / "unrelated"),
                    (False, False))


class OtherApplicationUninstall(unittest.TestCase):
    def test_ospreyvr_removes_files_and_preserves_settings(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            prefix = home / "ospreyvr"
            launcher = script(prefix / "bin" / "ospreyvr-desktop", "#!/bin/sh\n")
            script(prefix / "bin" / "ospreyvr")
            script(prefix / "bin" / "vrlinux")
            script(prefix / "bin" / "vrlinux-desktop")
            share = prefix / "share" / "ospreyvr"
            share.mkdir(parents=True)
            (share / "ospreyvr-app.py").write_text("# app\n")
            desktop = prefix / "share" / "applications" / "ospreyvr.desktop"
            desktop.parent.mkdir(parents=True)
            desktop.write_text("[Desktop Entry]\nName=OspreyVR\n")
            autostart = home / ".config" / "autostart" / "ospreyvr.desktop"
            autostart.parent.mkdir(parents=True)
            autostart.write_text("# ospreyvr-installer\n")
            config = home / ".config" / "ospreyvr" / "config.toml"
            config.parent.mkdir(parents=True)
            config.write_text("pairing = keep\n")
            with patch.dict(os.environ, {
                    "HOME": str(home),
                    "PATH": str(prefix / "bin") + ":/usr/bin:/bin"}, clear=False):
                os.environ.pop("XDG_CONFIG_HOME", None)
                discovered = akita._discover_ospreyvr()
                self.assertEqual(discovered, launcher)
                self.assertEqual(akita._uninstall_plan("ospreyvr", discovered),
                                 (True, False))
                akita.uninstall_app("ospreyvr")
            self.assertFalse(launcher.exists())
            self.assertFalse(desktop.exists())
            self.assertFalse(share.exists())
            self.assertFalse(autostart.exists())
            self.assertTrue(config.exists())

    def test_ospreyvr_outside_user_and_system_is_not_uninstallable(self):
        self.assertEqual(
            akita._uninstall_plan("ospreyvr", Path("/opt/ospreyvr/bin/ospreyvr")),
            (False, False))

    def test_supermodem_removes_venv_and_preserves_data(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            base = home / ".local" / "share" / "akita-supermodem"
            venv = base / "venv"
            executable = script(venv / "bin" / "akita-supermodem")
            (venv / "pyvenv.cfg").write_text("home = /usr/local/bin\n")
            package = venv / "lib" / "python3.12" / "site-packages" / "akita_supermodem"
            package.mkdir(parents=True)
            (package / "__init__.py").write_text("")
            received = base / "received" / "message.txt"
            received.parent.mkdir(parents=True)
            received.write_text("keep")
            with sandbox(home):
                discovered = akita._discover_supermodem()
                self.assertEqual(discovered, executable)
                self.assertEqual(akita._uninstall_plan("supermodem", discovered),
                                 (True, False))
                akita.uninstall_app("supermodem")
            self.assertFalse(venv.exists())
            self.assertTrue(received.exists())

    def test_supermodem_system_venv_discovered_and_removed(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            home = base / "home"
            home.mkdir()
            root = base / "opt" / "akita-supermodem"
            venv = root / "venv"
            executable = script(venv / "bin" / "akita-supermodem")
            (venv / "pyvenv.cfg").write_text("home = /usr/local/bin\n")
            package = venv / "lib" / "python3.12" / "site-packages" / "akita_supermodem"
            package.mkdir(parents=True)
            (package / "__init__.py").write_text("")
            received = root / "received" / "message.txt"
            received.parent.mkdir(parents=True)
            received.write_text("keep")
            with sandbox(home), \
                    patch.object(akita, "SUPERMODEM_SYSTEM_VENVS", (venv.resolve(),)), \
                    patch.object(akita, "_require_root_freebsd", lambda: None):
                discovered = akita._discover_supermodem()
                self.assertEqual(discovered, executable)
                self.assertEqual(akita._uninstall_plan("supermodem", discovered),
                                 (True, True))
                akita.uninstall_app("supermodem", system=True)
            self.assertFalse(venv.exists())
            self.assertTrue(received.exists())

    def test_supermodem_symlink_wrapper_uses_target_venv(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            home = base / "home"
            home.mkdir()
            venv = base / "opt" / "akita-supermodem" / "venv"
            executable = script(venv / "bin" / "akita-supermodem")
            (venv / "pyvenv.cfg").write_text("home = /usr/local/bin\n")
            package = venv / "lib" / "python3.12" / "site-packages" / "akita_supermodem"
            package.mkdir(parents=True)
            (package / "__init__.py").write_text("")
            bin_dir = base / "bin"
            bin_dir.mkdir()
            wrapper = bin_dir / "akita-supermodem"
            wrapper.symlink_to(executable)
            with sandbox(home), \
                    patch.object(akita, "SUPERMODEM_SYSTEM_VENVS", (venv.resolve(),)), \
                    patch.dict(os.environ, {"PATH": str(bin_dir) + ":/usr/bin:/bin"}):
                discovered = akita._discover_supermodem()
                self.assertEqual(discovered, wrapper)
                self.assertEqual(akita._supermodem_prefix(discovered), venv.resolve())
                self.assertEqual(akita._uninstall_plan("supermodem", discovered),
                                 (True, True))

    def test_ospreyvr_raw_host_is_not_a_desktop_launcher(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            prefix = home / "prefix"
            script(prefix / "bin" / "ospreyvr")
            with sandbox(home), \
                    patch.dict(os.environ, {"PATH": str(prefix / "bin") + ":/usr/bin:/bin"}):
                self.assertIsNone(akita._discover_ospreyvr())

    def test_t150_uninstall_uses_correct_sysrc_entry(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            module = base / "ht150.ko"
            module.write_bytes(b"")
            ctl = script(base / "sbin" / "ht150ctl")
            devd = base / "devd" / "ht150.conf"
            devd.parent.mkdir(parents=True)
            devd.write_text("notify 100 { match \"system\" \"USB\"; };\n")
            calls = []

            def fake_run(argv, timeout=None, env=None):
                calls.append(list(argv))
                return 0, ""

            with patch.object(akita, "T150_MODULE", module), \
                    patch.object(akita, "HT150CTL", ctl), \
                    patch.object(akita, "T150_DEVD", devd), \
                    patch.object(akita, "_require_root_freebsd", lambda: None), \
                    patch.object(akita, "run_command", fake_run):
                akita._uninstall_t150_system()
            sysrc = [call for call in calls if call[0] == "/usr/sbin/sysrc"]
            self.assertEqual(sysrc, [["/usr/sbin/sysrc", "kld_list-=ht150"]])
            devd_restart = [call for call in calls
                            if call[:2] == ["/usr/sbin/service", "devd"]]
            self.assertEqual(devd_restart, [["/usr/sbin/service", "devd", "restart"]])
            self.assertFalse(module.exists())
            self.assertFalse(ctl.exists())
            self.assertFalse(devd.exists())

    def test_wais_and_t150_path_validation(self):
        self.assertEqual(akita._uninstall_plan("wais", Path("/tmp/akita-wais-setup")),
                         (False, True))
        self.assertEqual(akita._uninstall_plan("t150", Path("/tmp/ht150ctl")),
                         (False, True))
        self.assertFalse(akita.launch_app("wais")[0])
        self.assertFalse(akita.launch_app("t150")[0])
        with self.assertRaises(ValueError):
            akita.validate_t150_test("invalid")
        self.assertEqual(akita.wais_status()["url"], "http://127.0.0.1:5000/")


class DesktopIntegration(unittest.TestCase):
    def test_akita_icons_are_installed_and_referenced(self):
        appearance = ROOT / "appearance"
        logo = (appearance / "Akita-Logo.png").read_bytes()
        self.assertTrue(logo.startswith(b"\x89PNG\r\n\x1a\n"))
        for source in ("logos/Akita-Logo.png", "docs/images/Akita-Logo.png"):
            self.assertEqual(logo, (ROOT.parents[2] / source).read_bytes())
        wais_logo = (appearance / "akita-wais.svg").read_text()
        self.assertIn('viewBox="0 0 177 64"', wais_logo)
        self.assertIn('id="wordmark"', wais_logo)
        icons = {
            "akita-labs.desktop": ["Akita-Logo.png"],
            "akita-wais.desktop": ["akita-wais.svg"],
            "akita-ospreyvr.desktop": ["akita-ospreyvr.svg"],
            "akita-decepticon.desktop": ["akita-decepticon.svg"],
            "akita-supermodem.desktop": ["akita-supermodem.png"],
            "akita-t150.desktop": [f"akita-t150-{size}.png" for size in (24, 48, 128)],
        }
        for desktop, assets in icons.items():
            text = (ROOT / desktop).read_text()
            icon = next(line.split("=", 1)[1] for line in text.splitlines()
                        if line.startswith("Icon="))
            self.assertTrue(icon.startswith("akita-"), (desktop, icon))
            for asset in assets:
                self.assertTrue((appearance / asset).is_file(), asset)
        self.assertEqual(
            next(line.split("=", 1)[1] for line in
                 (ROOT / "akita-labs.directory").read_text().splitlines()
                 if line.startswith("Icon=")),
            "akita-labs-inc")
        for entry in ("akita-labs.desktop", "host-settings.desktop"):
            self.assertIn("Icon=akita-labs-inc\n", (ROOT / entry).read_text())
        t150 = (ROOT / "akita-t150.desktop").read_text()
        self.assertIn("Categories=Game;X-Akita-Labs;", t150)
        menu = (ROOT / "akita-labs.menu").read_text()
        self.assertIn("X-Akita-Labs", menu)
        self.assertIn("akita-labs.directory", menu)
        install = (appearance / "install.sh").read_text()
        self.assertIn("akita-decepticon akita-ospreyvr akita-wais", install)
        makefile = (ROOT.parent / "Makefile").read_text()
        self.assertIn("desktop/appearance/Akita-Logo.png", makefile)
        verify = (ROOT.parents[2] / "release/tools/verify-desktop-iso.py").read_text()
        self.assertIn("Akita-Logo.png", verify)
        platform = (ROOT / "platformfiles.py").read_text()
        self.assertIn("icons/hicolor/256x256/apps/akita-labs-inc.png", platform)

    def test_workstation_settings_use_akita_branding(self):
        source = (ROOT / "hostsettings.py").read_text()
        self.assertIn('("Akita Labs", "akita-labs", self.akita_page)', source)
        self.assertIn("akita_brand_row()", source)
        self.assertIn("akita_brand_row(46)", source)
        self.assertIn("akita-labs-inc.png", source)
        self.assertNotIn("_internal directory", source)
        self.assertIn("open_akita_wais", source)
        self.assertIn("Open web console", source)
        self.assertNotIn("_internal directory", (ROOT / "akitalabs.py").read_text())


if __name__ == "__main__":
    unittest.main()
