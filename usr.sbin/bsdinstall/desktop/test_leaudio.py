# SPDX-License-Identifier: BSD-2-Clause
import fcntl
import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

import leaudio


class FakeASCS:
    def __init__(self, events, direction, wrong_qos=False):
        self.events = events
        self.direction = direction
        self.wrong_qos = wrong_qos
        self.ready = True
        self.handle = 12
        roles = {"playback": ("sink",), "capture": ("source",), "duplex": ("sink", "source")}[direction]
        self.endpoints = dict(enumerate(roles, 1))
        self.states = {ase: leaudio.IDLE for ase in self.endpoints}
        self.contexts = {role: 7 for role in roles}
        self.capabilities = {role: [(0x80, 3, 1, 75, 100, 1)] for role in roles}
        self.locations = {}
        if direction == "duplex":
            self.capabilities["sink"] = [(0x80, 3, 3, 75, 100, 2)]
            self.locations["sink"] = 3
        self.preferences = {
            ase: {"framing": 0, "phy": 3, "rtn": 5, "latency": 20,
                  "delay-min": 20000, "delay-max": 60000,
                  "preferred-min": 30000, "preferred-max": 50000}
            for ase in self.endpoints
        }
        self.qos = {}
        self.process = Mock()
        self.process.poll.return_value = None

    def wait(self, predicate, description):
        if not predicate():
            raise AssertionError(description)

    def command(self, name, opcode, ase, *args):
        self.events.append(("ascs", name, ase, *args))
        if name == "codec":
            self.states[ase] = leaudio.CODEC
        elif name == "qos":
            self.states[ase] = leaudio.QOS
            keys = ("cig", "cis", "interval", "framing", "phy", "sdu", "rtn", "latency", "delay")
            self.qos[ase] = dict(zip(keys, args))
            if self.wrong_qos:
                self.qos[ase]["sdu"] += 1
        elif name == "enable":
            self.states[ase] = leaudio.ENABLING
        elif name == "start":
            self.states[ase] = leaudio.STREAMING
        elif name == "disable":
            self.states[ase] = leaudio.QOS if self.endpoints[ase] == "sink" else leaudio.DISABLING
        elif name == "stop":
            self.states[ase] = leaudio.QOS

    def close(self):
        self.events.append(("ascs", "close"))


class AudioRouteTests(unittest.TestCase):
    def args(self, direction="playback"):
        return SimpleNamespace(node="ubt0hci", address="01:23:45:67:89:ab", direction=direction,
                               timeout=30, random=False, just_works=False, context=None)

    def test_presets_and_preferences(self):
        preset = leaudio.select_preset([(0x80, 3, 1, 75, 100, 1)])
        self.assertEqual((preset.rate, preset.duration, preset.octets), (48000, 7500, 90))
        preset = leaudio.select_preset([(4, 2, 1, 40, 40, 1)])
        self.assertEqual((preset.rate, preset.duration, preset.octets), (16000, 10000, 40))
        with self.assertRaises(leaudio.AudioError):
            leaudio.select_preset([(0x80, 3, 2, 75, 100, 1)])
        stereo = leaudio.select_preset([(0x80, 3, 2, 75, 100, 2)], 2)
        self.assertEqual(stereo.octets, 90)
        stereo = leaudio.select_preset([(0x80, 3, 2, 75, 100, 0)], 2)
        self.assertEqual(stereo.octets, 90)
        preferences = {"framing": 0, "phy": 2, "rtn": 1, "latency": 15,
                       "delay-min": 50000, "delay-max": 60000,
                       "preferred-min": 51000, "preferred-max": 55000}
        qos = leaudio.select_qos(preset, preferences, 3)
        self.assertEqual((qos["phy"], qos["rtn"], qos["delay"]), (2, 1, 51000))
        for remote, local, expected in ((4, 7, 4), (7, 3, 2), (1, 7, 1), (0, 7, 2), (0, 4, 4)):
            qos = leaudio.select_qos(preset, {**preferences, "phy": remote}, local)
            self.assertEqual(qos["phy"], expected)
        for remote, local in ((8, 7), (4, 3), (2, 0)):
            with self.assertRaises(leaudio.AudioError):
                leaudio.select_qos(preset, {**preferences, "phy": remote}, local)

    def test_wireplumber_endpoint_properties(self):
        name, media_class, command = leaudio.pipewire_command(
            self.args(), {"rate": 48000, "duration": 7500})
        properties = json.loads(command[command.index("--properties") + 1])
        self.assertEqual(media_class, "Audio/Sink")
        self.assertEqual(properties["node.name"], name)
        self.assertEqual(properties["media.class"], media_class)
        self.assertIn("--record", command)
        self.assertIn("--target=0", command)
        _, media_class, command = leaudio.pipewire_command(
            self.args("capture"), {"rate": 16000, "duration": 10000})
        self.assertEqual(media_class, "Audio/Source")
        self.assertIn("--playback", command)
        name, media_class, command = leaudio.pipewire_command(
            self.args("duplex"), {"rate": 48000, "duration": 7500, "channels": 2}, "playback")
        self.assertEqual(media_class, "Audio/Sink")
        self.assertIn("--channels=2", command)
        self.assertIn("--channel-map=FL,FR", command)

    @patch.object(leaudio, "checked_command")
    @patch.object(leaudio, "find_node", return_value=8)
    @patch.object(leaudio, "configured_route")
    def test_restore_preserves_manual_choice(self, preference, node, command):
        routes = leaudio.DefaultRoutes()
        preference.side_effect = [{"name": "speakers"}, None, {"name": "manual"}, {"name": "headset"}]
        routes.select("headset", "Audio/Sink", 8)
        routes.select("mic", "Audio/Source", 8)
        routes.restore()
        self.assertEqual(command.call_count, 3)
        command.assert_called_with("pw-metadata", "-n", "default", "0", "default.configured.audio.sink",
                                   '{"name": "speakers"}', "Spa:String:JSON", timeout=5)
        routes.select("mic", "Audio/Source", 8)
        routes.restore()
        self.assertEqual(command.call_count, 3)

    @patch.object(leaudio, "checked_command")
    @patch.object(leaudio, "find_node", side_effect=(8, 10))
    @patch.object(leaudio, "configured_route", side_effect=(None, None, {"name": "headset"}))
    def test_failed_duplex_setup(self, preference, node, command):
        routes = leaudio.DefaultRoutes()
        routes.select("headset", "Audio/Sink", 8)
        with self.assertRaises(leaudio.AudioError):
            routes.select("mic", "Audio/Source", 9)
        routes.restore()
        command.assert_called_with("pw-metadata", "-n", "default", "-d", "0",
                                   "default.configured.audio.sink", timeout=5)

    @patch.object(leaudio, "checked_command")
    def test_restore_after_snapshot_timeout(self, command):
        key = "default.configured.audio.sink"
        graph = [{"type": "PipeWire:Interface:Metadata", "props": {"metadata.name": "default"},
                  "metadata": [{"subject": 0, "key": key, "value": {"name": "other"}}]}]
        command.side_effect = [subprocess.TimeoutExpired("pw-dump", 5), json.dumps(graph)]
        routes = leaudio.DefaultRoutes()
        routes.saved[key] = "headset", None
        routes.restore()
        self.assertEqual(command.call_count, 2)
        command.assert_called_with("pw-dump", timeout=2)
        self.assertIn(key, routes.overridden)

    @patch.object(leaudio, "checked_command", side_effect=subprocess.TimeoutExpired("pw-dump", 5))
    def test_snapshot_retry_is_bounded(self, command):
        with self.assertRaises(subprocess.TimeoutExpired):
            leaudio.read_graph()
        self.assertEqual(command.call_count, 2)

    def exercise_route(self, direction, wrong_qos=False,
                       features="LE Features: 00 0x1 00 0x10 00 00 00 00\n",
                       remote_phy=3, expected_phy=2, expected_target_phy=2):
        events = []
        session = FakeASCS(events, direction, wrong_qos)
        for preferences in session.preferences.values():
            preferences["phy"] = remote_phy
        stream = Mock()
        route = leaudio.ControllerRoute(self.args(direction), stream)

        def hci(command, *values):
            events.append(("hci", command, *values))
            if command == "le_read_local_supported_features":
                return features
            if command == "le_set_cig_parameters":
                self.assertEqual(values[0], 2)
                return "CIG 2 CIS 0 handle 0x60\n"
            if command == "le_setup_iso_path" and values[-1] == "tx":
                session.states[1] = leaudio.STREAMING
            return ""

        route.hci = hci
        iso = Mock()
        iso.poll.return_value = 0
        iso.returncode = 0
        with patch.object(leaudio, "ASCS", return_value=session), \
             patch.object(leaudio, "checked_command", return_value="0\n1\n"), \
             patch.object(leaudio.subprocess, "Popen", return_value=iso) as launch:
            if wrong_qos:
                with self.assertRaises(leaudio.AudioError):
                    route.run()
            else:
                route.run()
                stream.sendall.assert_called_once()
                negotiated = json.loads(stream.sendall.call_args.args[0])
                if direction == "duplex":
                    self.assertEqual(negotiated["playback"]["channels"], 2)
                    self.assertEqual(negotiated["capture"]["channels"], 1)
                    self.assertEqual(session.qos[1]["sdu"], 180)
                    self.assertEqual(session.qos[2]["sdu"], 90)
                    self.assertEqual(launch.call_args.args[0][3:],
                                     ["duplex", "48000", "7500", "90", "2",
                                      "48000", "7500", "90", "1"])
                else:
                    self.assertEqual(negotiated["rate"], 48000)
            route.close()
        self.assertIn(("hci", "le_remove_cig", 2), events)
        if wrong_qos:
            self.assertFalse(any(event[1] == "le_create_cis" for event in events))
            stream.sendall.assert_not_called()
        else:
            if direction in ("duplex", "playback"):
                self.assertIn(("hci", "le_remove_iso_path", 96, "tx"), events)
            if direction in ("duplex", "capture"):
                self.assertIn(("hci", "le_remove_iso_path", 96, "rx"), events)
            self.assertIn(("hci", "disconnect", 96, 19), events)
            self.assertEqual(any(event[1] == "start" for event in events), direction != "playback")
            self.assertEqual(any(event[1] == "stop" for event in events), direction != "playback")
            codec = [event for event in events if event[1] == "codec"]
            self.assertTrue(codec and all(event[6] == expected_target_phy for event in codec))
            qos = [event for event in events if event[1] == "qos"]
            self.assertTrue(qos and all(event[7] == expected_phy for event in qos))
            cig = [event for event in events if event[1] == "le_set_cig_parameters"]
            self.assertTrue(cig)
            self.assertEqual((cig[0][13], cig[0][14]), (expected_phy, expected_phy))
        self.assertEqual(events[-1], ("ascs", "close"))

    def test_playback_and_capture_negotiation(self):
        self.exercise_route("playback")
        self.exercise_route("capture")
        self.exercise_route("duplex")

    def test_coded_phy_negotiation(self):
        self.exercise_route("playback",
                            features="LE Features: 00 0x9 00 0x10 00 00 00 00\n",
                            remote_phy=4, expected_phy=4, expected_target_phy=3)

    def test_combined_phy_negotiation(self):
        self.exercise_route("playback", remote_phy=7, expected_phy=2,
                            expected_target_phy=2)

    def test_no_phy_preference(self):
        self.exercise_route("playback", remote_phy=0, expected_phy=2,
                            expected_target_phy=2)

    def test_rejects_changed_remote_qos(self):
        self.exercise_route("playback", wrong_qos=True)

    def test_rediscover_private_bond(self):
        args = self.args()
        args.random = True
        args.bond_id = "112233445566-1-aabbccddeeff"
        reports = ("    BD_ADDR 00:11:22:33:44:55\n"
                   "    Address type: Public Device Address\n"
                   "    BD_ADDR 41:11:22:33:44:55\n"
                   "    Address type: Random Device Address\n")
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(leaudio, "SCAN_DIR", Path(tmp) / "ble"), \
             patch.object(leaudio, "checked_command", side_effect=["LE enabled", reports]) as command, \
             patch.object(leaudio, "resolve_bond", side_effect=[None, args.bond_id]) as resolve:
            leaudio.rediscover_peer(args)
        self.assertEqual(command.call_args_list, [
            call(leaudio.HCCONTROL, "-n", args.node, "le_enable", "enable", timeout=15),
            call(leaudio.HCCONTROL, "-N", "-n", args.node, "le_scan", "-A",
                 "-n", "0", "-t", "5", timeout=15)])
        self.assertEqual(args.address, "41:11:22:33:44:55")
        self.assertTrue(args.random)
        self.assertEqual(resolve.call_count, 2)

    def test_rediscovery_shares_the_desktop_scan_lock(self):
        args = self.args()
        args.random = True
        args.bond_id = "112233445566-1-aabbccddeeff"
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(leaudio, "SCAN_DIR", Path(tmp)), \
             patch.object(leaudio, "checked_command", side_effect=leaudio.AudioError("no LE events")) as command:
            with (Path(tmp) / "ubt0hci.lock").open("w") as desktop:
                fcntl.flock(desktop, fcntl.LOCK_EX)
                with self.assertRaisesRegex(leaudio.AudioError, "already running on ubt0hci"):
                    leaudio.rediscover_peer(args)
                command.assert_not_called()
            with self.assertRaisesRegex(leaudio.AudioError, "no LE events"):
                leaudio.rediscover_peer(args)
            command.assert_called_once_with(leaudio.HCCONTROL, "-n", "ubt0hci",
                                            "le_enable", "enable", timeout=15)
            # A failed enable must leave the next desktop scan free to start.
            with (Path(tmp) / "ubt0hci.lock").open("w") as desktop:
                fcntl.flock(desktop, fcntl.LOCK_EX | fcntl.LOCK_NB)


if __name__ == "__main__":
    unittest.main()
