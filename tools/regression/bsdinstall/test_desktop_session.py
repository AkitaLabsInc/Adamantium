# SPDX-License-Identifier: BSD-2-Clause
"""Check the Plasma X11 hooks without touching the real session or bus."""

from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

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

    def test_profile_logout_modes(self):
        for early, timing in ((True, "early"), (False, "settled")):
            out = self.home / timing
            out.mkdir()
            args = SimpleNamespace(output=out, filesystem="zfs", early_logout=early)
            with patch.object(subprocess, "run"):
                desktop_profile.make_payload(args, "fixture")
            entry = (out / "payload/probe.desktop").read_text()
            self.assertIn(f"Exec=/usr/local/libexec/desktop-profile-test {timing}\n", entry)
            for script in ("profile-session", "account.sh"):
                subprocess.run(["sh", "-n", out / "payload" / script], check=True)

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
        for pinned in (False, True):
            out = self.home / str(pinned)
            out.mkdir()
            firmware = out / "firmware"
            firmware.touch()
            args = SimpleNamespace(output=out, filesystem="zfs", early_logout=False, display_samples=32,
                                   display_pair=(None, firmware), display_pin_vcpus=pinned)
            with patch.object(subprocess, "run"):
                desktop_profile.make_payload(args, "fixture")
            self.assertEqual((out / "payload/display-pin-vcpus").exists(), pinned)
            subprocess.run(["sh", "-n", out / "payload/display_pair.sh"], check=True)

    def test_pair_shutdown_records_both_guests_and_preserves_failures(self):
        source = Path(desktop_profile.__file__).with_name("cachyos") / "display_pair.sh"
        # Keep all device operations in shell fixtures, even on a FreeBSD host.
        stop = source.read_text().split("\nstop)\n", 1)[1].split("\n    ;;", 1)[0]
        stop = stop.replace("/usr/local/libexec/freebsd-desktop/vmagent.py", "agent")
        fixtures = """
            set -eu
            root=$PWD
            jot() { echo 1; }
            sleep() { :; }
            bhyvectl() { echo "DESTROY $1"; }
            ifconfig() { :; }
            retire_guest() { :; }
            agent() {
                if [ "$1" = Atlas ]; then
                    if [ "$WATCHDOG" = yes ]; then
                        echo "CACHY_FAILURE line=124" >> "$root/Atlas/serial.log"
                    fi
                    if [ "$RESULT" != missing ]; then echo "$RESULT" > "$root/Atlas/exit"; fi
                    return "$AGENT"
                fi
                echo 1 > "$root/Boreal/exit"
            }
        """
        for guest in ("Atlas", "Boreal"):
            (self.home / guest).mkdir()
        cases = [("1", "1", "no"), ("0", "missing", "no"), ("0", "3", "no"),
                 ("0", "1", "yes"), ("0", "1", "no")]
        for agent, result, watchdog in cases:
            with self.subTest(agent=agent, result=result, watchdog=watchdog):
                for guest in ("Atlas", "Boreal"):
                    (self.home / guest / "serial.log").write_text("CACHY_COMPLETE\n")
                    (self.home / guest / "exit").unlink(missing_ok=True)
                child = subprocess.run(["sh", "-c", fixtures + stop], cwd=self.home,
                                       env=dict(self.env, AGENT=agent, RESULT=result, WATCHDOG=watchdog),
                                       text=True, capture_output=True)
                self.assertIn(f"GUEST_SHUTDOWN_AGENT_RC Atlas {agent}", child.stdout)
                self.assertIn("GUEST_SHUTDOWN_AGENT_RC Boreal 0", child.stdout)
                self.assertIn(f"GUEST_SHUTDOWN_EXIT Atlas {result}", child.stdout)
                self.assertIn("GUEST_SHUTDOWN_EXIT Boreal 1", child.stdout)
                self.assertEqual("GUEST_SHUTDOWN_FAILURE Atlas" in child.stdout, watchdog == "yes")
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
