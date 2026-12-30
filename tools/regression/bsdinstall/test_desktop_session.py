# SPDX-License-Identifier: BSD-2-Clause
"""Check the Plasma X11 hooks without touching the real session or bus."""

from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import appearance_page
import desktop_launchers
import desktop_profile


DESKTOP = Path(__file__).resolve().parents[3] / "usr.sbin/bsdinstall/desktop"
AGENT = "polkit-kde-authentication-agent-1"
BINARY = "/usr/local/lib/libexec/" + AGENT


class SessionHooks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.env = {"HOME": tmp.name, "PATH": "/bin:/usr/bin", "USER_ID": "1001",
                    "XDG_SESSION_TYPE": "x11", "DBUS_SESSION_BUS_ADDRESS": "fixture"}

    def make_payload(self, args):
        with (patch.object(subprocess, "run"),
              patch.object(desktop_profile, "password_hash", return_value="user-fixture") as hashed):
            desktop_profile.make_payload(args, "root-fixture")
        hashed.assert_called_once_with("password")

    def test_password_is_only_for_the_disposable_desktop_user(self):
        self.make_payload(SimpleNamespace(output=self.home, filesystem="zfs", early_logout=False))
        payload = self.home / "payload"
        account = (payload / "account.sh").read_text()
        self.assertIn("root-fixture | pw usermod root -H 0", account)
        self.assertEqual(account.count("root-fixture"), 1)
        self.assertIn("user-fixture | pw usermod desktoptest -H 0", account)
        self.assertIn("user-fixture | pw useradd -n desktoptest", account)
        self.assertNotIn("password", account)
        self.assertNotIn("desktoptest", (payload / "install.conf").read_text())

    def test_interactive_default_and_profile_cancellation(self):
        source = (DESKTOP.parent / "scripts/auto").read_text()
        start = source.index("# The desktop profile is the default")
        end = source.index("export BSDINSTALL_DESKTOP_PROFILE BSDINSTALL_PLASMA_FLAVOR", start)
        script = """
            uname() { echo amd64; }
            error() { exit 64; }
            bsddialog() {
                test "$DIALOG_RESULT" = cancel && return 1
                while [ "$#" -gt 1 ]; do
                    if [ "$1" = --default-item ]; then echo "$2" >&2; return 0; fi
                    shift
                done
                exit 1
            }
        """ + source[start:end] + 'echo "$BSDINSTALL_DESKTOP_PROFILE"'
        for preset, result, expected in (("", "ok", "desktop"), ("core", "ok", "core"),
                                        ("base", "ok", "base"), ("", "cancel", None)):
            with self.subTest(preset=preset, result=result):
                env = dict(self.env, BSDINSTALL_DESKTOP_PROFILE=preset, DIALOG_RESULT=result)
                test = subprocess.run(["sh", "-c", script], text=True, env=env, capture_output=True)
                self.assertEqual(test.returncode, 64 if expected is None else 0)
                self.assertEqual(test.stdout.strip(), expected or "")

    def test_recommended_profile_uses_automatic_plasma_selection(self):
        args = SimpleNamespace(output=self.home, filesystem="zfs", default_workstation=True,
                               check_appearance=True, early_logout=False)
        self.make_payload(args)
        payload = self.home / "payload"
        script = (payload / "install.conf").read_text()
        self.assertIn("export BSDINSTALL_DESKTOP_PROFILE=desktop\n", script)
        self.assertNotIn("BSDINSTALL_PLASMA_SESSION", script)
        self.assertIn("\n#!/bin/sh\n", script)
        self.assertTrue((payload / "appearance_page.py").is_file())
        self.assertIn("/mnt/appearance_page.py", (payload / "account.sh").read_text())

    def test_appearance_compares_panels_widgets_and_pins_by_id(self):
        config = """[Containments][24]
plugin=org.kde.panel
formfactor=2
location=4
lastScreen=0
[Containments][24][General]
AppletOrder=25;26
[Containments][24][Applets][25]
plugin=org.kde.plasma.folder
[Containments][24][Applets][26]
plugin=org.kde.plasma.icontasks
[Containments][24][Applets][26][Configuration][General]
launchers=applications:files.desktop,applications:falkon.desktop
"""
        saved = appearance_page.layout(config)
        extra = """[Containments][24][Applets][25][Configuration]
plugin=org.kde.plasma.folder
location=0
formfactor=0
[Containments][2][Applets][10][Applets][28]
plugin=org.kde.plasma.brightness
"""
        self.assertEqual(appearance_page.layout(config + extra), saved)
        for before, after in (("location=4", "location=3"), ("lastScreen=0", "lastScreen=-1"),
                              ("25;26", "26;25"), ("folder", "pager"),
                              ("[Applets][25]", "[Applets][27]"), ("falkon", "konsole")):
            with self.subTest(before=before):
                self.assertNotEqual(appearance_page.layout(config.replace(before, after)), saved)

    def test_pulse_waits_for_the_whole_dock(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow unavailable")
        path = self.home / "panel.png"
        for slots in (5, 6, 7):
            with self.subTest(slots=slots):
                panel = Image.new("RGB", (800, 128))
                panel.paste("cyan", (10, 6, 30, 26))
                for i in range(slots):
                    x = 400 + (2 * i - slots + 1) * 40
                    # Two colored strokes separated by a gap within the icon.
                    panel.paste("cyan", (x - 18, 84, x - 4, 108))
                    panel.paste("cyan", (x + 4, 84, x + 18, 108))
                panel.save(path)
                self.assertTrue(desktop_profile.pulse_in_panels(path, slots))
                self.assertFalse(desktop_profile.pulse_in_panels(path, slots + 1))
                panel.paste("black", (0, 0, 800, 32))
                panel.save(path)
                self.assertFalse(desktop_profile.pulse_in_panels(path, slots))

    def test_optional_apps_are_explicit(self):
        for index, selection in enumerate((None, [], ["supermodem", "wais"])):
            out = self.home / str(index)
            out.mkdir()
            args = SimpleNamespace(output=out, filesystem="zfs", early_logout=False,
                                   akita_apps=selection)
            self.make_payload(args)
            config = (out / "payload/install.conf").read_text()
            if selection is None:
                self.assertNotIn("BSDINSTALL_AKITA_APPS", config)
            else:
                self.assertIn("export BSDINSTALL_AKITA_APPS='" + " ".join(selection) + "'", config)

    def test_akita_installer_validation(self):
        for installer in ("script", "auto"):
            source = (DESKTOP.parent / "scripts" / installer).read_text()
            start = source.index('if [ -n "${BSDINSTALL_AKITA_APPS:-}" ]; then')
            end = source.index("\nfi\n", start)
            code = source[start:end+4].replace("/usr/freebsd-akita/manifest.json", "./media")
            code = 'error() { exit 64; }\n' + code
            (self.home / "media").touch(exist_ok=True)
            for profile, value, expected in (("base", "", 0), ("core", "t150", 64),
                                             ("desktop", "wais\nospreyvr", 0),
                                             ("desktop", "supermodem decepticon t150", 0),
                                             ("desktop", "wais *", 64), ("desktop", "other", 64)):
                with self.subTest(installer=installer, profile=profile, apps=value):
                    env = dict(self.env, BSDINSTALL_DESKTOP_PROFILE=profile,
                               BSDINSTALL_AKITA_APPS=value)
                    result = subprocess.run(["/bin/sh", "-c", code], cwd=self.home, env=env)
                    self.assertEqual(result.returncode, expected)

    def test_profile_logout_modes(self):
        for early, timing in ((True, "early"), (False, "settled")):
            out = self.home / timing
            out.mkdir()
            args = SimpleNamespace(output=out, filesystem="zfs", early_logout=early)
            self.make_payload(args)
            entry = (out / "payload/probe.desktop").read_text()
            self.assertIn(f"Exec=/usr/local/libexec/desktop-profile-test {timing}\n", entry)
            self.assertEqual((out / "payload/desktop_launchers.py").read_bytes(),
                             Path(desktop_launchers.__file__).read_bytes())
            self.assertFalse((out / "payload/kernel").exists())
            self.assertNotIn("/boot/kernel/", (out / "payload/account.sh").read_text())
            for script in ("profile-session", "account.sh"):
                subprocess.run(["sh", "-n", out / "payload" / script], check=True)

    def test_launcher_check_reaches_desktop_actions_and_nested_programs(self):
        path = self.home / "example.desktop"
        path.write_text("[Desktop Entry]\nExec=vmcenter --manager\nActions=Pair;\n"
                        "[Desktop Action Pair]\nExec=konsole --hold -e sudo bluetooth-config scan\n")
        with patch.object(shutil, "which", side_effect=lambda name: name):
            self.assertEqual(list(desktop_launchers.commands(path)),
                             [["vmcenter", "--manager"], ["bluetooth-config", "scan"]])
        for missing in ("vmcenter", "konsole", "sudo", "bluetooth-config"):
            with self.subTest(missing=missing), patch.object(shutil, "which", side_effect=lambda n: n != missing):
                with self.assertRaisesRegex(ValueError, missing):
                    list(desktop_launchers.commands(path))
        path.write_text("[Desktop Entry]\nExec=vmcenter --manager\nActions=Unknown;\n")
        with patch.object(shutil, "which", return_value=True), self.assertRaisesRegex(ValueError, "Unknown"):
            list(desktop_launchers.commands(path))

    def test_kernel_override_requires_installed_overlay(self):
        kernel = self.home / "candidate"
        kernel.write_bytes(b"test kernel")
        with (patch("sys.argv", ["desktop_profile.py", "iso", str(self.home / "out"),
                                 "--test-kernel", str(kernel)]),
              patch("sys.stderr") as stderr, self.assertRaises(SystemExit) as error):
            desktop_profile.main()
        self.assertEqual(error.exception.code, 2)
        self.assertIn("--test-kernel needs a disposable", str(stderr.write.call_args))
        args = SimpleNamespace(output=self.home, filesystem="zfs", early_logout=False,
                               test_kernel=kernel)
        self.make_payload(args)
        self.assertEqual((self.home / "payload/kernel").read_bytes(), kernel.read_bytes())
        script = self.home / "payload/account.sh"
        subprocess.run(["sh", "-n", script], check=True)
        self.assertLess(script.read_text().index("kern.vm_guest"), script.read_text().index("/boot/kernel/"))

    def test_appimage_window_probe_runs_as_desktop_user(self):
        image = self.home / "probe"
        image.write_bytes(b"fixture")
        args = SimpleNamespace(output=self.home, filesystem="zfs", early_logout=False,
                               appimage_window=image)
        self.make_payload(args)
        payload = self.home / "payload"
        self.assertEqual((payload / "Window.AppImage").read_bytes(), image.read_bytes())
        account = (payload / "account.sh").read_text()
        self.assertIn("pkg info -e linux-rl9-xorg-libs", account)
        self.assertIn("install -m 0444 /mnt/Window.AppImage", account)
        self.assertNotIn("linuxbox appimage", account)
        commands = []
        console = SimpleNamespace(command=lambda line, *args: commands.append(line))
        with (patch.object(desktop_profile.time, "sleep"), patch.object(desktop_profile, "keys") as keys,
              patch.object(desktop_profile, "snapshot"), patch("builtins.print")):
            desktop_profile.check_appimage(console, None, self.home)
        launches = [line for line in commands if "vmcenter --quick" in line]
        self.assertEqual(len(launches), 2)
        self.assertEqual(launches[0].replace("window-cold", "window-warm"), launches[1])
        self.assertEqual([call.args[1] for call in keys.call_args_list],
                         [list(map(ord, "windowtest")) + [0xff0d], [ord("b")]] * 2)
        for line in commands:
            if "linuxbox appimage" in line or "vmcenter --quick" in line or "stat -f" in line:
                self.assertTrue(line.startswith("su - desktoptest -c "))
            subprocess.run(["sh", "-n", "-c", line], check=True)

    def test_paired_key_timing_uses_one_complete_set(self):
        log = "PAIR_KEY_FRAME_US Atlas 3\n"
        for vm in ("Atlas", "Boreal"):
            log += f"PAIR_KEY_FRAME_US {vm} 30 10 40 20\nPAIR_WORST_US {vm} 4 40 29 8 2\n"
        report = desktop_profile.display_latencies(log * 2, 4)
        self.assertEqual(report["Atlas"]["samples_us"], [30, 10, 40, 20])
        self.assertEqual(report["Boreal"]["summary_us"],
                         {"p50": 20, "p95": 40, "p99": 40, "max": 40})
        self.assertEqual(report["Boreal"]["worst_us"]["reader_to_canvas"], 2)
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            desktop_profile.display_latencies(log, 5)
        with self.assertRaisesRegex(ValueError, "Inconsistent"):
            desktop_profile.display_latencies(log.replace("4 40", "3 40"), 4)
        old = "PAIR_KEY_FRAME_US Atlas 10\nPAIR_KEY_FRAME_US Boreal 15\n"
        self.assertNotIn("worst_us", desktop_profile.display_latencies(old, 1)["Atlas"])

    def test_dispatch_preserves_unmeasured_samples(self):
        log = "".join(f"PAIR_KEY_FRAME_US {vm} 30 20 40\n"
                      f"PAIR_WORST_US {vm} 3 40 29 8 2\n"
                      f"PAIR_DISPATCH_US {vm} 4/25 -1/18 2/29\n"
                      for vm in ("Atlas", "Boreal"))
        report = desktop_profile.display_latencies(log * 2, 3)
        for data in report.values():
            self.assertEqual(data["input_to_send"]["samples_us"], [4, None, 2])
            self.assertEqual(data["send_to_scanout"]["samples_us"], [21, None, 27])
            self.assertEqual(data["send_to_scanout"]["count"], 2)
            self.assertEqual(data["send_to_scanout"]["summary_us"]["max"], 27)
        for invalid in ("", "19/18", "-2/18", "1/21"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                desktop_profile.display_latencies(log.replace("-1/18", invalid), 3)

    def test_optional_pair_affinity(self):
        kit = self.home / "kit"
        for pinned in (True, False):
            out = self.home / str(pinned)
            out.mkdir()
            firmware = out / "firmware"
            firmware.touch()
            args = SimpleNamespace(output=out, filesystem="zfs", early_logout=False, display_samples=32,
                                   display_pair=(None, firmware), display_pin_vcpus=pinned,
                                   display_bhyve=firmware if pinned else None)
            self.make_payload(args)
            self.assertEqual((out / "payload/display-pin-vcpus").exists(), pinned)
            subprocess.run(["sh", "-n", out / "payload/display_pair.sh"], check=True)
            # Exercise only the test-kit installation, including reusing a
            # snapshot whose previous run enabled different flags.
            account = (out / "payload/account.sh").read_text()
            setup = account[account.index("kit="):].replace(desktop_profile.DISPLAY_KIT, str(kit))
            self.assertNotIn("/usr/local", setup)
            subprocess.run(["sh", "-ec", setup.replace("/mnt/", str(out / "payload") + "/")],
                           check=True)
            self.assertEqual((kit / "display-pin-vcpus").exists(), pinned)
            self.assertEqual((kit / "bhyve").exists(), pinned)
            if pinned:
                self.assertEqual((kit / "bhyve").stat().st_mode & 0o777, 0o500)
            self.assertEqual((kit / "display-samples").read_text(), "32\n")
            self.assertFalse((kit / "account.sh").exists())
            for script, mode in (("display_pair.sh", 0o400), ("display_pair.py", 0o444)):
                self.assertEqual((kit / script).stat().st_mode & 0o777, mode)
                self.assertNotIn("/mnt/", (kit / script).read_text())

    def test_display_failure_does_not_leave_a_payload_cd_mounted(self):
        commands = []

        def run(command, timeout=None):
            commands.append(command)
            if command.endswith("display_pair.sh stop"):
                raise desktop_profile.GuestCommandError("shutdown failed")

        with patch.object(desktop_profile, "snapshot"), self.assertRaisesRegex(
                desktop_profile.GuestCommandError, "shutdown failed"):
            desktop_profile.check_displays(SimpleNamespace(command=run), None, self.home)
        self.assertIn("display_pair.sh status", commands[-1])
        self.assertNotIn("/mnt", "\n".join(commands))
        self.assertNotIn("mount ", "\n".join(commands))

    def test_failed_shutdown_retains_the_console_diagnostic(self):
        args = SimpleNamespace(output=self.home, cpu="host", vars=self.home / "vars",
                               code=self.home / "code")
        args.vars.touch()
        with (patch.object(subprocess, "Popen") as qemu,
              patch.object(desktop_profile, "Console") as console):
            qemu.return_value.__enter__.return_value.poll.return_value = None

            def halt(timeout):
                (self.home / "installed.log").write_text("lock order reversal:\n")

            console.return_value.wait_for_exit.side_effect = halt
            with self.assertRaisesRegex(desktop_profile.GuestCommandError, "missing exit") as error:
                with desktop_profile.machine(args, self.home / "disk"):
                    raise desktop_profile.GuestCommandError("missing exit")
            self.assertIn("lock order reversal", str(error.exception.__cause__))

    @unittest.skipUnless(shutil.which("bash"), "CachyOS uses bash")
    def test_guest_watchdog_renews_only_on_progress(self):
        source = Path(desktop_profile.__file__).with_name("cachyos") / "accept.sh"
        script = source.read_text()
        setup = script[script.index("mkfifo -m"):script.index("for mode in")]
        wait = script[script.index("while IFS= read"):]
        # Queue several completed paints. Each one must restart the same
        # idle timeout and the test must still fail when progress stops.
        probe = ("set -eu\n" + setup + "idle=0.05\nprintf '%s' \"$1\" >&4\n" +
                 "test() { echo heard; builtin test \"$@\"; }\n" + wait)
        for events in ("", "...", ".x."):
            with self.subTest(events=events):
                result = subprocess.run(["bash", "-c", probe, "probe", events],
                                        cwd=self.home, text=True, capture_output=True, timeout=3)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout.count("heard"), 2 if "x" in events else len(events))
                self.assertEqual("CACHY_WATCHDOG" in result.stdout, "x" not in events)

    def test_pair_shutdown_records_both_guests_and_preserves_failures(self):
        source = Path(desktop_profile.__file__).with_name("cachyos") / "display_pair.sh"
        # Keep all device operations in shell fixtures, even on a FreeBSD host.
        stop = source.read_text().split("\nstop)\n", 1)[1].split("\n    ;;", 1)[0]
        stop = stop.replace("/usr/local/libexec/freebsd-desktop/vmagent.py", "agent")
        fixtures = """
            set -eu
            root=$PWD
            jot() { echo 1 2; }
            sleep() {
                if [ "$1" = .1 ] && [ "$WATCHDOG" = late ]; then
                    echo "CACHY_WATCHDOG idle=90" >> "$root/Atlas/serial.log"
                    echo 0 > "$root/Atlas/serial.done"
                fi
            }
            bhyvectl() { echo "DESTROY $1"; }
            ifconfig() { :; }
            retire_guest() { :; }
            agent() {
                if [ "$1" = Atlas ]; then
                    # The second request must start before the first has
                    # completed, even if the first agent is unresponsive.
                    for i in 1 2 3 4 5 6 7 8 9 10; do
                        if [ -s "$root/Boreal/exit" ]; then break; fi
                        command sleep .05
                    done
                    if [ ! -s "$root/Boreal/exit" ]; then return 2; fi
                    if [ "$WATCHDOG" = yes ]; then
                        echo "CACHY_FAILURE line=124" >> "$root/Atlas/serial.log"
                    fi
                    case "$WATCHDOG" in
                        late|incomplete) ;;
                        *) echo 0 > "$root/Atlas/serial.done" ;;
                    esac
                    if [ "$RESULT" != missing ]; then echo "$RESULT" > "$root/Atlas/exit"; fi
                    return "$AGENT"
                fi
                echo 0 > "$root/Boreal/serial.done"
                echo 1 > "$root/Boreal/exit"
            }
        """
        for guest in ("Atlas", "Boreal"):
            (self.home / guest).mkdir()
        cases = [("1", "1", "no"), ("0", "missing", "no"), ("0", "3", "no"),
                 ("0", "1", "yes"), ("0", "1", "late"), ("0", "1", "incomplete"),
                 ("0", "1", "no")]
        for agent, result, watchdog in cases:
            with self.subTest(agent=agent, result=result, watchdog=watchdog):
                for guest in ("Atlas", "Boreal"):
                    (self.home / guest / "serial.log").write_text("CACHY_COMPLETE\n")
                    (self.home / guest / "exit").unlink(missing_ok=True)
                    (self.home / guest / "serial.done").unlink(missing_ok=True)
                child = subprocess.run(["sh", "-c", fixtures + stop], cwd=self.home,
                                       env=dict(self.env, AGENT=agent, RESULT=result, WATCHDOG=watchdog),
                                       text=True, capture_output=True)
                self.assertIn(f"GUEST_SHUTDOWN_AGENT_RC Atlas {agent}", child.stdout)
                self.assertIn("GUEST_SHUTDOWN_AGENT_RC Boreal 0", child.stdout)
                self.assertIn(f"GUEST_SHUTDOWN_EXIT Atlas {result}", child.stdout)
                self.assertIn("GUEST_SHUTDOWN_EXIT Boreal 1", child.stdout)
                self.assertEqual("GUEST_SHUTDOWN_FAILURE Atlas" in child.stdout,
                                 watchdog in ("yes", "late"))
                self.assertEqual("GUEST_SHUTDOWN_SERIAL_INCOMPLETE Atlas" in child.stdout,
                                 watchdog == "incomplete")
                success = agent == "0" and result == "1" and watchdog == "no"
                self.assertEqual(child.returncode == 0, success, child.stderr)
                self.assertEqual(child.stdout.count("DESTROY "), 2 if success else 0)

    def test_x11_activation(self):
        system = self.home / "xdg"
        private = self.home / "private/xdg"
        entry = Path("autostart") / (AGENT + ".desktop")
        stop = private / "plasma-workspace/shutdown/freebsd-agent.sh"
        for path in (system / entry, private / entry, private / "agent.original", stop):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("desktop entry")
        stop.chmod(0o755)
        script = (DESKTOP / "plasma-x11.sh").read_text()
        script = script.replace("/usr/local/share/freebsd-desktop", str(private.parent))
        script = script.replace("/usr/local/etc/xdg", str(system))

        def activate(command="/usr/local/bin/startplasma-x11", **env):
            program = 'id() { echo "$USER_ID"; }\n' + script + '\necho "$XDG_CONFIG_DIRS"'
            return subprocess.check_output(
                ["sh", "-c", program, "session", command],
                env={**self.env, **env}, text=True).strip()

        expected = f"{private}:{system}:/etc/xdg"
        self.assertEqual(activate(), expected)
        self.assertEqual(activate(XDG_CONFIG_DIRS=expected), expected)
        self.assertEqual(activate(XDG_SESSION_TYPE="wayland"), "")
        self.assertEqual(activate("/bin/sh"), "")
        self.assertEqual(activate(USER_ID="0"), "")
        override = self.home / ".config" / entry
        override.parent.mkdir(parents=True)
        override.touch()
        self.assertEqual(activate(), "")
        custom = f"{override.parent.parent}:{system}"
        self.assertEqual(activate(XDG_CONFIG_HOME=str(system.parent),
                                  XDG_CONFIG_DIRS=custom), custom)
        override.unlink()
        (system / entry).write_text("updated vendor entry")
        self.assertEqual(activate(), "")

    def test_logout_only_signals_the_session_agent(self):
        # Replace the signal command before running any script, even if a
        # fixture PID happens to exist on the test machine.
        script = (DESKTOP / "plasma-agent-stop.sh").read_text()
        self.assertIn('kill -TERM "$pid"', script)
        program = """
id() { echo "$USER_ID"; }
timeout() { echo "uint32 $BUS_PID"; }
ps() { echo "$PROCESS_UID"; }
procstat() { echo "$PROCESS_PID polkit-kde 123 $PROCESS_PATH"; }
""" + script.replace('kill -TERM "$pid"', 'echo "TERM $pid"')
        env = dict(self.env, BUS_PID="42", PROCESS_UID="1001",
                   PROCESS_PID="42", PROCESS_PATH=BINARY)

        def logout(**changes):
            return subprocess.check_output(["sh", "-c", program],
                                           env={**env, **changes}, text=True).strip()

        self.assertEqual(logout(), "TERM 42")
        for changes in ({"USER_ID": "0", "PROCESS_UID": "0"},
                        {"XDG_SESSION_TYPE": "wayland"}, {"DBUS_SESSION_BUS_ADDRESS": ""},
                        {"PROCESS_UID": "1002"}, {"PROCESS_PID": "43"},
                        {"PROCESS_PATH": BINARY + "-other"},
                        {"BUS_PID": ""}, {"BUS_PID": "0"}, {"BUS_PID": "-1"},
                        {"BUS_PID": "42\nuint32 43"}):
            with self.subTest(changes=changes):
                self.assertEqual(logout(**changes), "")


if __name__ == "__main__":
    unittest.main()
