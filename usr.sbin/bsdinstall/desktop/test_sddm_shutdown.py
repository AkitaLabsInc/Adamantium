# SPDX-License-Identifier: BSD-2-Clause
"""Exercise the SDDM shutdown hook on synthetic process tables only."""

from pathlib import Path
import subprocess
import unittest


HOOK = Path(__file__).with_name("sddm-shutdown.sh")
PROCESSES = """7303 7302 1001 0 plasmashell
7301 7201 1001 0 startplasma-x11
7302 7301 1001 0 plasma_session"""
PATHS = """ PID COMM OSREL PATH
7302 plasma_session 1600033 /usr/local/bin/plasma_session
7301 startplasma-x11 1600033 /usr/local/bin/startplasma-x11
7303 plasmashell 1600033 /usr/local/bin/plasmashell"""
MIGRATION = """
7304 7302 1001 0 kded6
7305 7304 1001 0 kconf_update"""
MIGRATION_PATHS = """
7304 kded6 1600033 /usr/local/bin/kded6
7305 kconf_update 1600033 /usr/local/lib/libexec/kf6/kconf_update"""
AGENT = "\n7306 7302 1001 0 polkit-kde-authenti"
AGENT_PATH = ("\n7306 polkit-kde-authenti 1600033 "
              "/usr/local/lib/libexec/polkit-kde-authentication-agent-1")
RECOVERED = PROCESSES.replace("7303 7302", "7303 1")
SESSION = """ PID COMM ENVIRONMENT
7302 plasma_session DISPLAY=:0 DBUS_SESSION_BUS_ADDRESS=unix:path=/tmp/test
7303 plasmashell DBUS_SESSION_BUS_ADDRESS=unix:path=/tmp/test DISPLAY=:0"""


def simulate(processes=PROCESSES, paths=PATHS, shutdown="reboot", previous="", wait="0",
             session=""):
    # The hook redirects kill diagnostics to /dev/null. Record deliveries on
    # a separate descriptor without signalling any actual system process.
    script = '''
    exec 3>&1
    ps() {
        # FreeBSD ps treats everything after an equals sign as a heading.
        [ "$*" = "-ax -o pid,ppid,uid,jid,ucomm" ] || return 1
        printf '%s\\n' 'PID PPID UID JID UCOMM' "$PROCESSES"
    }
    procstat() {
        case "$1" in
        -b) printf '%s\\n' "$PATHS" ;;
        -e) [ "$*" = "-e 7303 7302" ] && printf '%s\\n' "$SESSION" ;;
        esac
    }
    kill() { echo "Signal $*" >&3; }
    pwait() { echo "Wait $*"; return "$WAIT"; }
    rc_shutdown=$MODE
    stop_precmd=$PREVIOUS
    . "$1"
    echo "Hook $stop_precmd"
    if [ "$stop_precmd" = adamantium_plasma_shutdown ]; then
        adamantium_plasma_shutdown
    fi
    '''
    return subprocess.run(["/bin/sh", "-c", script, "test", str(HOOK)],
                          env=dict(PATH="/bin:/usr/bin", PROCESSES=processes, PATHS=paths,
                                   MODE=shutdown, PREVIOUS=previous, WAIT=wait, SESSION=session),
                          text=True, capture_output=True, check=True).stdout.splitlines()


class SddmShutdownTests(unittest.TestCase):
    def test_recovered_shell_on_the_same_session_bus_and_display(self):
        self.assertEqual(simulate(RECOVERED, session=SESSION), simulate())
        self.assertCountEqual(simulate(RECOVERED + AGENT, PATHS + AGENT_PATH, session=SESSION)[1:3],
                              ["Signal -TERM 7303", "Signal -TERM 7306"])

    def test_no_signal_when_detached_session_cannot_be_confirmed(self):
        for session in ("", SESSION.splitlines()[-1], SESSION + " DISPLAY=:0",
                        SESSION + " DBUS_SESSION_BUS_ADDRESS=unix:path=/tmp/other",
                        SESSION.replace(":0", ":1", 1), SESSION.replace("/test", "/other", 1),
                        SESSION.replace("unix:", "tcp:"), SESSION.replace(":0", "remote:0"),
                        SESSION.replace("7302 ", "8002 "), SESSION.replace("plasmashell", "other")):
            with self.subTest(session=session):
                self.assertEqual(simulate(RECOVERED, session=session),
                                 ["Hook adamantium_plasma_shutdown"])

    def test_recovery_requires_one_verified_x11_session_of_same_user(self):
        for table in (RECOVERED + "\n8301 8201 1001 0 startplasma-x11\n8302 8301 1001 0 plasma_session",
                      RECOVERED.replace("1001", "1002", 1), RECOVERED.replace("1001", "0"),
                      RECOVERED.replace("1001 0", "1001 1", 1), RECOVERED.replace("7303 1 ", "7303 5 "),
                      RECOVERED.replace("startplasma-x11", "startplasma-wayland")):
            self.assertEqual(simulate(table, session=SESSION), ["Hook adamantium_plasma_shutdown"])
        for name in ("plasmashell", "plasma_session", "startplasma-x11"):
            paths = PATHS.replace("/usr/local/bin/" + name, "/tmp/" + name)
            self.assertEqual(simulate(RECOVERED, paths, session=SESSION),
                             ["Hook adamantium_plasma_shutdown"])

    def test_direct_poweroff_gracefully_stops_shell_only(self):
        self.assertEqual(simulate(), [
            "Hook adamantium_plasma_shutdown", "Signal -TERM 7303",
            "Stopping Plasma before SDDM.", "Wait -t 4 7303"])

    def test_one_bounded_wait_and_no_forced_kill(self):
        result = simulate(PROCESSES + "\n" + PROCESSES.replace("73", "83"),
                          PATHS + "\n" + PATHS.replace("73", "83"), wait="124")
        self.assertCountEqual(result[1:3], ["Signal -TERM 7303", "Signal -TERM 8303"])
        self.assertEqual(result[3], "Stopping Plasma before SDDM.")
        self.assertEqual(result[4].split()[:3], ["Wait", "-t", "4"])
        self.assertCountEqual(result[4].split()[3:], ["7303", "8303"])
        self.assertEqual(len(result), 5)

    def test_does_not_interfere_with_service_stop_or_other_hooks(self):
        for mode in ("", "single", "unspecified"):
            self.assertEqual(simulate(shutdown=mode), ["Hook "])
        self.assertEqual(simulate(previous="local_admin_hook"), ["Hook local_admin_hook"])

    def test_authorization_agent_shares_the_same_grace_period(self):
        result = simulate(PROCESSES + MIGRATION + AGENT,
                          PATHS + MIGRATION_PATHS + AGENT_PATH, wait="124")
        self.assertCountEqual(result[1:3], ["Signal -TERM 7303", "Signal -TERM 7306"])
        self.assertEqual(result[3], "Stopping Plasma before SDDM.")
        self.assertEqual(result[4].split()[:3], ["Wait", "-t", "4"])
        self.assertCountEqual(result[4].split()[3:], ["7303", "7305", "7306"])
        self.assertEqual(len(result), 5)

    def test_agent_must_be_the_exact_binary_in_the_same_session_tree(self):
        expected = simulate()
        for table in (AGENT.replace("7302", "1"), AGENT.replace("7302", "7301"),
                      AGENT.replace("1001", "1002"), AGENT.replace("1001 0", "1001 9"),
                      AGENT.replace("polkit-kde-authenti", "plasmashell")):
            self.assertEqual(simulate(PROCESSES + table, PATHS + AGENT_PATH), expected)
        for path in ("", AGENT_PATH.replace("agent-1", "agent-2"),
                     AGENT_PATH.replace("/usr/local", "/tmp")):
            self.assertEqual(simulate(PROCESSES + AGENT, PATHS + path), expected)

    def test_grace_period_includes_migrations_without_signalling_them(self):
        result = simulate(PROCESSES + MIGRATION, PATHS + MIGRATION_PATHS, wait="124")
        self.assertEqual(result[:-1], ["Hook adamantium_plasma_shutdown",
                                       "Signal -TERM 7303", "Stopping Plasma before SDDM."])
        self.assertEqual(result[-1].split()[:3], ["Wait", "-t", "4"])
        self.assertCountEqual(result[-1].split()[3:], ["7303", "7305"])

    def test_unrelated_or_finished_updates_add_no_wait(self):
        expected = simulate()
        for table in (MIGRATION.replace("7304 7302", "7304 1"),
                      MIGRATION.replace("1001", "1002", 1),
                      MIGRATION.replace("1001 0", "1001 8"),
                      MIGRATION.replace("kded6", "other")):
            self.assertEqual(simulate(PROCESSES + table, PATHS + MIGRATION_PATHS), expected)
        for paths in ("", MIGRATION_PATHS.replace("/kf6/", "/kf5/"),
                      MIGRATION_PATHS.replace("/usr/local/bin/kded6", "/tmp/kded6")):
            self.assertEqual(simulate(PROCESSES + MIGRATION, PATHS + paths), expected)

    def test_skip_unrelated_or_incomplete_trees(self):
        for table in ("", PROCESSES.replace("1001", "0"),
                      PROCESSES.replace("1001", "1002", 1),
                      PROCESSES.replace("1001 0", "1001 8"),
                      PROCESSES.replace("startplasma-x11", "startplasma-wayland"),
                      PROCESSES.replace("7303 7302", "7303 1")):
            with self.subTest(processes=table):
                self.assertEqual(simulate(processes=table), ["Hook adamantium_plasma_shutdown"])

    def test_confirm_binary_identity_for_every_part_of_tree(self):
        for name in ("plasmashell", "plasma_session", "startplasma-x11"):
            paths = PATHS.replace("/usr/local/bin/" + name, "/tmp/" + name)
            self.assertEqual(simulate(paths=paths), ["Hook adamantium_plasma_shutdown"])
        self.assertEqual(simulate(paths=""), ["Hook adamantium_plasma_shutdown"])


if __name__ == "__main__":
    unittest.main()
