# SPDX-License-Identifier: BSD-2-Clause
"""Exercise desktop radio transactions with isolated profiles and fake radios."""

from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent


class RadioTransactions(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name)
        (self.work / "saved").mkdir()
        (self.work / "live").mkdir()
        self.log = self.work / "log"
        self.log.touch()

    def run_radio(self, filename, *args, case, data=""):
        script = (ROOT / filename).read_text()
        script = script.replace("/etc/desktop-wifi", "./saved")
        script = script.replace("/var/run/desktop-wifi", "./live")
        script = script.replace("/var/run/freebsd-desktop-ble", "./ble")
        script = script.replace("/usr/libexec/bsdinstall/wlanconfig.subr", '"$HELPER"')
        script = script.replace("exec hccontrol ", "exec sh ./hccontrol ")
        fixture = r"""
        id() { echo 0; }
        uname() { echo FreeBSD; }
        timeout() { shift; "$@"; }
        hccontrol() { sh ./hccontrol "$@"; }
        sysrc() { :; }
        install() {
            if [ "$1" = -S ]; then shift; fi
            command install "$@"
        }
        lockf() { echo "lock $*" >>log; [ "$CASE" != busy ]; }
        jot() { awk -v n="$1" 'BEGIN {for (i = 1; i <= n; i++) print i}'; }
        elapsed=0
        sleep() { elapsed=$((elapsed + 1)); }
        service() {
            if (: >&9) 2>/dev/null; then echo "inherited lock" >>log; fi
            echo "service $*" >>log
        }
        ifconfig() {
            if [ "$1" = -g ]; then echo wlan0; return 0; fi
            [ "$CASE" != removed ] && [ "$CASE" != recreated ] || return 1
            echo "media: IEEE 802.11 Wireless Ethernet autoselect"
        }
        wpa_cli() {
            echo "$3 $elapsed" >>log
            case "$3" in
            ping) echo PONG ;;
            reconfigure|reassociate) echo OK ;;
            status)
                case "$CASE" in
                initial) echo wpa_state=AUTHENTICATING; return ;;
                recovered|recreated)
                    if [ ! -e queried ]; then touch queried; return 1; fi
                    echo wpa_state=COMPLETED; return ;;
                esac
                if [ "$elapsed" -lt 30 ]; then echo wpa_state=SCANNING; return; fi
                printf 'ssid=AB\nid_str=desktop_4142\nfreq=5180\nwpa_state=COMPLETED\nkey_mgmt=NONE\n'
                [ "$CASE" != timeout ] || return 124 ;;
            *) return 1 ;;
            esac
        }
        """
        (self.work / "hccontrol").write_text('echo "$*" >>log\n[ "$CASE" != disabled ]\n')
        return subprocess.run(["sh", "-c", fixture + script, "sh", *args], cwd=self.work,
                              env={"HELPER": str(ROOT.parent / "scripts/wlanconfig.subr"), "CASE": case},
                              input=data, capture_output=True, text=True, timeout=10)

    def test_join_checks_final_status_and_rolls_back_a_timed_out_reply(self):
        saved = self.work / "saved/wlan0.conf"
        live = self.work / "live/wlan0.conf"
        original = "# desktop 4344 open\nnetwork={\n\tssid=4344\n\tpriority=10\n}\n"
        for case in ("timeout", "joined"):
            with self.subTest(case=case):
                saved.write_text(original)
                live.write_text(original)
                self.log.write_text("")
                result = self.run_radio("wifi-profiles.sh", "join", "wlan0",
                                        data="4142 open 0\n\n", case=case)
                self.assertIn("status 30", self.log.read_text())
                self.assertEqual(live.read_text(), saved.read_text())
                self.assertFalse(list(live.parent.glob("trial.*")))
                if case == "timeout":
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("Check the wireless service", result.stderr)
                    self.assertEqual(saved.read_text(), original)
                    self.assertEqual(self.log.read_text().count("reconfigure"), 2)
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn("desktop_4142", saved.read_text())

    def test_recovery_preserves_handshakes_and_newly_restored_associations(self):
        for case in ("initial", "recovered", "recreated"):
            with self.subTest(case=case):
                self.log.write_text("")
                (self.work / "queried").unlink(missing_ok=True)
                result = self.run_radio("desktopctl.sh", "wifi", "recover", "wlan0", case=case)
                self.assertEqual(result.returncode, 0, result.stderr)
                calls = self.log.read_text()
                self.assertEqual(calls.count("status "), 1 if case == "initial" else 2)
                self.assertEqual(calls.count("service netif start"), 0 if case == "initial" else 1)
                self.assertNotIn("reconfigure", calls)
                self.assertNotIn("reassociate", calls)
                self.assertNotIn("inherited lock", calls)

    def test_live_profile_trial_blocks_recovery(self):
        for action in ("recover", "reconnect"):
            with self.subTest(action=action):
                self.log.write_text("")
                result = self.run_radio("desktopctl.sh", "wifi", action, "wlan0", case="busy")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("operation is running", result.stderr)
                self.assertEqual(self.log.read_text().strip(), "lock -t 0 9")

    def test_disappearing_interface_does_not_start_services(self):
        result = self.run_radio("wifi-profiles.sh", "nearby", "wlan0", case="removed")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Could not read the wireless interface", result.stderr)
        self.assertNotIn("ping", self.log.read_text())
        self.assertNotIn("service", self.log.read_text())

    def test_invalid_scan_timing_does_not_change_controller(self):
        for mode, interval, window in (("legacy", "16385", "40"), ("auto", "10:20", "10"),
                                       ("auto", "60", "61"), ("coded", "50", "0")):
            result = self.run_radio("desktopctl.sh", "ble-scan", "ubt1hci", mode, interval, window, case="enabled")
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(self.log.read_text(), "")

    def test_scan_requires_le_events_and_numeric_addresses(self):
        for case in ("disabled", "enabled"):
            with self.subTest(case=case):
                self.log.write_text("")
                result = self.run_radio("desktopctl.sh", "ble-scan", "ubt0hci", "auto", case=case)
                if case == "disabled":
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("Could not enable LE events", result.stderr)
                    self.assertNotIn("le_scan", self.log.read_text())
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn("-N -n ubt0hci le_scan", self.log.read_text())
