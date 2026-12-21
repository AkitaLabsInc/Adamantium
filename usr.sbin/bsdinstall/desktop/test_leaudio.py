# SPDX-License-Identifier: BSD-2-Clause
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import leaudio


class FakeASCS:
    def __init__(self, events, direction, wrong_qos=False):
        self.events = events
        self.direction = direction
        self.wrong_qos = wrong_qos
        self.ready = True
        self.handle = 12
        role = "sink" if direction == "playback" else "source"
        self.endpoints = {1: role}
        self.states = {1: leaudio.IDLE}
        self.contexts = {role: 7}
        self.capabilities = {role: [(0x80, 3, 1, 75, 100, 1)]}
        self.preferences = {1: {"framing": 0, "phy": 3, "rtn": 5, "latency": 20,
                                "delay-min": 20000, "delay-max": 60000,
                                "preferred-min": 30000, "preferred-max": 50000}}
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
            self.states[ase] = leaudio.QOS if self.direction == "playback" else leaudio.DISABLING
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
        qos = leaudio.select_qos(preset, {"framing": 0, "phy": 2, "rtn": 1, "latency": 15,
                                        "delay-min": 50000, "delay-max": 60000,
                                        "preferred-min": 51000, "preferred-max": 55000}, 3)
        self.assertEqual((qos["phy"], qos["rtn"], qos["delay"]), (2, 1, 51000))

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

    def exercise_route(self, direction, wrong_qos=False):
        events = []
        session = FakeASCS(events, direction, wrong_qos)
        stream = Mock()
        route = leaudio.ControllerRoute(self.args(direction), stream)

        def hci(command, *values):
            events.append(("hci", command, *values))
            if command == "le_read_local_supported_features":
                return "LE Features: 00 0x1 00 0x10 00 00 00 00\n"
            if command == "le_set_cig_parameters":
                self.assertEqual(values[0], 2)
                return "CIG 2 CIS 0 handle 0x60\n"
            if command == "le_setup_iso_path" and direction == "playback":
                session.states[1] = leaudio.STREAMING
            return ""

        route.hci = hci
        iso = Mock()
        iso.poll.return_value = 0
        iso.returncode = 0
        with patch.object(leaudio, "ASCS", return_value=session), \
             patch.object(leaudio, "checked_command", return_value="0\n1\n"), \
             patch.object(leaudio.subprocess, "Popen", return_value=iso):
            if wrong_qos:
                with self.assertRaises(leaudio.AudioError):
                    route.run()
            else:
                route.run()
                stream.sendall.assert_called_once()
                self.assertEqual(json.loads(stream.sendall.call_args.args[0])["rate"], 48000)
            route.close()
        self.assertIn(("hci", "le_remove_cig", 2), events)
        if wrong_qos:
            self.assertFalse(any(event[1] == "le_create_cis" for event in events))
            stream.sendall.assert_not_called()
        else:
            self.assertIn(("hci", "le_remove_iso_path", 96, "tx" if direction == "playback" else "rx"), events)
            self.assertIn(("hci", "disconnect", 96, 19), events)
            self.assertEqual(any(event[1] == "start" for event in events), direction == "capture")
            self.assertEqual(any(event[1] == "stop" for event in events), direction == "capture")
        self.assertEqual(events[-1], ("ascs", "close"))

    def test_playback_and_capture_negotiation(self):
        self.exercise_route("playback")
        self.exercise_route("capture")

    def test_rejects_changed_remote_qos(self):
        self.exercise_route("playback", wrong_qos=True)


if __name__ == "__main__":
    unittest.main()
