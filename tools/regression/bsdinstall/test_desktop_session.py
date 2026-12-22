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
