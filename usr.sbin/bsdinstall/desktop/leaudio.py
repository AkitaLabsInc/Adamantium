#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Negotiate a bonded LE Audio stream and publish its PipeWire endpoint."""

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import platform
import re
import selectors
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time


BTGATT = "/usr/sbin/btgatt"
BTISO = "/usr/sbin/btiso"
HCCONTROL = "/usr/sbin/hccontrol"
CONTROLLER = "/usr/local/bin/desktop-leaudio"
NODE = re.compile(r"[A-Za-z0-9_-]{1,31}\Z")
ADDRESS = re.compile(r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\Z")
CONTEXTS = {"unspecified": 1, "conversational": 2, "media": 4, "game": 8}
IDLE, CODEC, QOS, ENABLING, STREAMING, DISABLING, RELEASING = range(7)


class AudioError(RuntimeError):
    pass


@dataclass(frozen=True)
class Preset:
    code: int
    rate: int
    duration: int
    octets: int
    rtn: int
    latency: int


# BAP low-latency LC3 configurations supported by the native PCM bridge.
# Prefer the highest sample rate, short frames, then codec quality.
PRESETS = (
    Preset(8, 48000, 7500, 117, 5, 15), Preset(8, 48000, 7500, 90, 5, 15),
    Preset(8, 48000, 7500, 75, 5, 15), Preset(8, 48000, 10000, 155, 5, 20),
    Preset(8, 48000, 10000, 120, 5, 20), Preset(8, 48000, 10000, 100, 5, 20),
    Preset(6, 32000, 7500, 60, 2, 8), Preset(6, 32000, 10000, 80, 2, 10),
    Preset(5, 24000, 7500, 45, 2, 8), Preset(5, 24000, 10000, 60, 2, 10),
    Preset(3, 16000, 7500, 30, 2, 8), Preset(3, 16000, 10000, 40, 2, 10),
    Preset(1, 8000, 7500, 26, 2, 8), Preset(1, 8000, 10000, 30, 2, 10),
)


def select_preset(capabilities):
    for preset in PRESETS:
        for frequencies, durations, channels, minimum, maximum, frames in capabilities:
            duration = 1 if preset.duration == 7500 else 2
            if (frequencies & (1 << (preset.code - 1)) and durations & duration and
                    channels & 1 and minimum <= preset.octets <= maximum and frames >= 1):
                return preset
    raise AudioError("The endpoint has no compatible mono LC3 configuration")


def select_qos(preset, preferences, local_phys):
    framing = preferences["framing"]
    phys = preferences["phy"] & local_phys or local_phys
    phy = 2 if phys & 2 else 1 if phys & 1 else 3
    latency = min(preset.latency, preferences["latency"])
    minimum, maximum = preferences["delay-min"], preferences["delay-max"]
    if framing not in (0, 1) or not phys or latency < 5 or not 0 <= minimum <= maximum <= 0xffffff:
        raise AudioError("Invalid remote LE Audio QoS preferences")
    preferred_min = preferences["preferred-min"]
    preferred_max = preferences["preferred-max"]
    if minimum <= preferred_min <= preferred_max <= maximum and preferred_max != 0xffffff:
        minimum, maximum = preferred_min, preferred_max
    delay = max(minimum, min(40000, maximum))
    preferred_rtn = preferences["rtn"]
    rtn = min(preset.rtn, preferred_rtn) if preferred_rtn <= 15 else preset.rtn
    return {"interval": preset.duration, "framing": framing, "phy": phy,
            "sdu": preset.octets, "rtn": rtn, "latency": latency, "delay": delay}


def checked_command(*args, timeout=30):
    result = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=timeout)
    if result.returncode != 0:
        raise AudioError(f"{Path(args[0]).name}: {result.stderr.strip() or result.stdout.strip() or result.returncode}")
    return result.stdout


def stop_process(process, timeout=5):
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def fields(line):
    return {key: int(value, 0) for key, value in re.findall(r"([\w-]+)=(0x[0-9a-f]+|\d+)", line)}


class ASCS:
    def __init__(self, args):
        command = [BTGATT, "-b", "-n", args.node, "-t", str(args.timeout)]
        if args.random:
            command.append("-r")
        if args.just_works:
            command.append("-j")
        self.process = subprocess.Popen(command + [args.address, "audio-session"],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)
        self.selector = selectors.DefaultSelector()
        self.selector.register(self.process.stdout, selectors.EVENT_READ)
        self.buffer = bytearray()
        self.timeout = args.timeout
        self.capabilities = {"sink": [], "source": []}
        self.endpoints = {}
        self.states = {}
        self.preferences = {}
        self.qos = {}
        self.contexts = {}
        self.handle = None
        self.ready = False
        self.accepted = None

    def consume(self, line):
        if line.startswith("ACL handle="):
            self.handle = fields(line)["handle"]
        elif line.startswith("PACS contexts "):
            self.contexts = fields(line)
        elif match := re.fullmatch(r"(sink|source) codec=0x6 LC3 frequencies=(0x[0-9a-f]+|0) "
                                   r"durations=(0x[0-9a-f]+|0) channels=(0x[0-9a-f]+|0) "
                                   r"octets=(\d+)-(\d+) frames=(\d+)", line):
            self.capabilities[match[1]].append(tuple(int(value, 0) for value in match.groups()[1:]))
        elif match := re.fullmatch(r"ASE (\d+) (sink|source) state=(\d+) handle=0x[0-9a-f]+", line):
            ase = int(match[1])
            self.endpoints[ase] = match[2]
            self.states[ase] = int(match[3])
        elif match := re.match(r"ASE (\d+) (preferences|qos|state=)", line):
            ase = int(match[1])
            values = fields(line)
            if match[2] == "preferences":
                self.preferences[ase] = values
            elif match[2] == "qos":
                self.qos[ase] = values
            else:
                self.states[ase] = values["state"]
        elif match := re.fullmatch(r"ASCS opcode (0x[0-9a-f]+) ASE (\d+) accepted", line):
            self.accepted = int(match[1], 0), int(match[2])
        elif line.startswith("ASCS ready "):
            self.ready = True

    def poll(self, timeout):
        if not self.selector.select(timeout):
            return
        data = os.read(self.process.stdout.fileno(), 4096)
        if not data:
            raise AudioError("The encrypted LE Audio session closed")
        self.buffer.extend(data)
        while b"\n" in self.buffer:
            line, _, remainder = self.buffer.partition(b"\n")
            self.buffer = bytearray(remainder)
            self.consume(line.decode("ascii", errors="replace").strip())
        if len(self.buffer) > 4096:
            raise AudioError("Oversized ASCS response")

    def wait(self, predicate, description):
        deadline = time.monotonic() + self.timeout
        while not predicate():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AudioError(f"Timed out waiting for {description}")
            self.poll(min(1, remaining))

    def command(self, name, opcode, ase, *values):
        self.accepted = None
        self.process.stdin.write((" ".join(map(str, (name, ase, *values))) + "\n").encode())
        self.process.stdin.flush()
        self.wait(lambda: self.accepted == (opcode, ase), f"ASE {ase} {name}")

    def close(self):
        try:
            if self.process.poll() is None:
                try:
                    self.process.stdin.write(b"quit\n")
                    self.process.stdin.flush()
                    deadline = time.monotonic() + self.timeout + 5
                    while self.process.poll() is None and time.monotonic() < deadline:
                        try:
                            self.poll(.2)
                        except AudioError:
                            break
                    self.process.wait(timeout=max(1, deadline - time.monotonic()))
                except (OSError, subprocess.TimeoutExpired):
                    stop_process(self.process)
            if self.process.returncode:
                raise AudioError(f"ASCS session exited with status {self.process.returncode}")
        finally:
            self.selector.close()
            self.process.stdin.close()
            self.process.stdout.close()


class ControllerRoute:
    """Privileged side owns the GATT session, controller group and ISO path."""

    def __init__(self, args, stream):
        self.args = args
        self.stream = stream
        self.session = None
        self.ase = None
        self.cig = None
        self.cis = None
        self.cig_owned = self.cis_created = self.path = False
        self.iso = None
        self.tx = args.direction == "playback"
        self.direction = "tx" if self.tx else "rx"

    def hci(self, command, *values):
        return checked_command(HCCONTROL, "-n", self.args.node, command,
                               *map(str, values), timeout=self.args.timeout)

    def run(self):
        self.session = session = ASCS(self.args)
        session.wait(lambda: session.ready, "ASCS discovery")
        if session.handle is None or not 0 <= session.handle <= 0x0eff:
            raise AudioError("No authenticated ACL connection handle")
        role = "sink" if self.tx else "source"
        candidates = [ase for ase, direction in session.endpoints.items()
                      if direction == role and session.states[ase] in (IDLE, CODEC)]
        if not candidates:
            raise AudioError(f"No available {role} ASE")
        self.ase = ase = min(candidates, key=lambda item: (session.states[item], item))
        preset = select_preset(session.capabilities[role])
        context = CONTEXTS[self.args.context or ("media" if self.tx else "conversational")]
        available = session.contexts.get(role, 0)
        if not available & context:
            context = 1 if available & 1 else 0
        if not context:
            raise AudioError("The requested audio context is unavailable")
        features = self.hci("le_read_local_supported_features")
        match = re.search(r"^LE Features:[ \t]*([^\r\n]+)", features, re.MULTILINE)
        if match is None:
            raise AudioError("No local LE controller feature mask")
        octets = [int(value, 16) for value in match[1].split()]
        if len(octets) != 8 or any(not 0 <= value <= 255 for value in octets) or not octets[3] & 0x10:
            raise AudioError("The controller does not support central connected ISO streams")
        local_phys = 1 | (2 if octets[1] & 1 else 0) | (4 if octets[1] & 8 else 0)
        self.hci("le_iso_enable")
        session.command("codec", 1, ase, preset.code, int(preset.duration == 10000),
                        preset.octets, 2 if local_phys & 2 else 1)
        qos = select_qos(preset, session.preferences[ase], local_phys)
        allocated = checked_command(BTISO, "cigs", self.args.node, timeout=self.args.timeout)
        used = {int(line) for line in allocated.splitlines() if line.strip()}
        if any(not 0 <= value < 240 for value in used):
            raise AudioError("Invalid configured CIG inventory")
        self.cig = next((value for value in range(240) if value not in used), None)
        if self.cig is None:
            raise AudioError("All controller CIG IDs are in use")
        interval, latency, phy = qos["interval"], qos["latency"], qos["phy"]
        phy_mask = 1 << (phy - 1)
        # CIG/CIS are configured for one direction, with the unused SDU size zero.
        reply = self.hci("le_set_cig_parameters", self.cig, interval, interval, 0, 0,
                         qos["framing"], latency, latency, 0, preset.octets if self.tx else 0,
                         0 if self.tx else preset.octets, phy_mask, phy_mask,
                         qos["rtn"] if self.tx else 0, 0 if self.tx else qos["rtn"])
        self.cig_owned = True
        match = re.fullmatch(rf"CIG {self.cig} CIS 0 handle (0x[0-9a-f]+|0)\s*", reply)
        if match is None or not 0 <= int(match[1], 0) <= 0x0eff:
            raise AudioError("Invalid allocated CIS handle")
        self.cis = int(match[1], 0)
        session.command("qos", 2, ase, self.cig, 0, interval, qos["framing"], phy,
                        qos["sdu"], qos["rtn"], latency, qos["delay"])
        if session.qos.get(ase) != {"cig": self.cig, "cis": 0, **qos}:
            raise AudioError("Remote ASE QoS differs from the selected CIG")
        session.command("enable", 3, ase, context)
        self.hci("le_create_cis", self.cis, session.handle)
        self.cis_created = True
        self.hci("le_setup_iso_path", self.cis, self.direction)
        self.path = True
        if not self.tx:
            session.command("start", 4, ase)
        session.wait(lambda: session.states.get(ase) == STREAMING, "streaming endpoint")
        self.stream.sendall((json.dumps({"rate": preset.rate, "duration": preset.duration,
                                       "octets": preset.octets, "direction": self.args.direction}) + "\n").encode())
        self.iso = subprocess.Popen([BTISO, self.args.node, str(self.cis), self.direction,
                                     str(preset.rate), str(preset.duration), str(preset.octets)],
                                    stdin=self.stream if self.tx else subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL if self.tx else self.stream)
        while self.iso.poll() is None:
            session.poll(.25)
            if session.states.get(ase) != STREAMING:
                raise AudioError("The remote endpoint stopped streaming")
        if self.iso.returncode:
            raise AudioError(f"LC3 stream exited with status {self.iso.returncode}")

    def close(self):
        session, ase = self.session, self.ase
        errors = []

        def attempt(function, *args):
            try:
                function(*args)
            except (AudioError, OSError, ValueError, subprocess.SubprocessError) as exc:
                errors.append(str(exc))

        attempt(stop_process, self.iso)
        if session is not None and session.process.poll() is None and ase is not None:
            if session.states.get(ase) in (ENABLING, STREAMING):
                attempt(session.command, "disable", 5, ase)
            if not self.tx and session.states.get(ase) == DISABLING:
                attempt(session.command, "stop", 6, ase)
        if self.path:
            attempt(self.hci, "le_remove_iso_path", self.cis, self.direction)
        if self.cis_created:
            attempt(self.hci, "disconnect", self.cis, 19)
        if self.cig_owned:
            attempt(self.hci, "le_remove_cig", self.cig)
        if session is not None:
            attempt(session.close)
        if errors:
            raise AudioError("LE Audio cleanup: " + "; ".join(errors))


def pipewire_command(args, negotiated):
    direction = args.direction
    name = f"freebsd.leaudio.{args.node}.{args.address.replace(':', '').lower()}.{direction}"
    media_class = "Audio/Sink" if direction == "playback" else "Audio/Source"
    properties = {"node.name": name, "node.description": f"LE Audio {args.address}",
                  "media.class": media_class, "node.virtual": True, "priority.session": 1800,
                  "node.always-process": True, "node.pause-on-idle": False,
                  "device.api": "freebsd-leaudio"}
    return name, media_class, ["pw-cat", "--record" if direction == "playback" else "--playback",
                               "--raw", "--target=0", "--format=s16", "--channels=1", "--channel-map=MONO",
                               f"--rate={negotiated['rate']}", f"--latency={negotiated['duration']}us",
                               "--properties", json.dumps(properties), "-"]


def find_node(name, media_class):
    graph = json.loads(checked_command("pw-dump", timeout=5))
    matches = [entry["id"] for entry in graph if entry.get("type") == "PipeWire:Interface:Node" and
               entry.get("info", {}).get("props", {}).get("node.name") == name and
               entry.get("info", {}).get("props", {}).get("media.class") == media_class]
    if len(matches) > 1:
        raise AudioError("Duplicate PipeWire LE Audio endpoint")
    return matches[0] if matches else None


def controller_ready(stream, process, timeout):
    deadline = time.monotonic() + timeout
    line = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(stream, selectors.EVENT_READ)
        while time.monotonic() < deadline and len(line) < 4096:
            if process.poll() is not None:
                raise AudioError("LE Audio controller exited during setup")
            if not selector.select(max(0, min(1, deadline - time.monotonic()))):
                continue
            byte = stream.recv(1)
            if not byte:
                raise AudioError("LE Audio controller exited during setup")
            if byte == b"\n":
                return json.loads(line)
            line.extend(byte)
    raise AudioError("LE Audio setup timed out")


def connect_controller(path):
    # The audio transport must be a private socket owned by the calling
    # desktop account. Keep PCM out of sudo's terminal/IO logging path.
    owner = int(os.environ.get("SUDO_UID", os.getuid()))
    directory = path.parent.lstat()
    endpoint = path.lstat()
    if (not path.is_absolute() or not stat.S_ISDIR(directory.st_mode) or directory.st_uid != owner or
            directory.st_mode & 0o077 or not stat.S_ISSOCK(endpoint.st_mode) or endpoint.st_uid != owner):
        raise AudioError("Invalid private desktop audio socket")
    stream = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        stream.connect(os.fspath(path))
        return stream
    except OSError:
        stream.close()
        raise


def desktop_route(args):
    with tempfile.TemporaryDirectory(prefix="freebsd-leaudio-") as directory:
        path = Path(directory) / "pcm.sock"
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.bind(os.fspath(path))
            listener.listen(1)
            desktop_route_socket(args, listener, path)


def desktop_route_socket(args, listener, path):
    controller = pipewire = stream = None
    command = ["/usr/local/bin/sudo", CONTROLLER, "--controller", "--socket", os.fspath(path), args.node, args.address,
               "--direction", args.direction, "--timeout", str(args.timeout)]
    if args.random:
        command.append("--random")
    if args.just_works:
        command.append("--just-works")
    if args.context:
        command.extend(("--context", args.context))
    try:
        controller = subprocess.Popen(command)
        listener.settimeout(1)
        deadline = time.monotonic() + args.timeout * 4
        while stream is None:
            if controller.poll() is not None or time.monotonic() >= deadline:
                raise AudioError("The LE Audio controller did not connect")
            try:
                stream, _ = listener.accept()
            except TimeoutError:
                continue
        negotiated = controller_ready(stream, controller, args.timeout * 8)
        if negotiated.get("direction") != args.direction or not any(
                (preset.rate, preset.duration, preset.octets) ==
                (negotiated.get("rate"), negotiated.get("duration"), negotiated.get("octets")) for preset in PRESETS):
            raise AudioError("Invalid negotiated LC3 format")
        name, media_class, pw = pipewire_command(args, negotiated)
        if find_node(name, media_class) is not None:
            raise AudioError("This LE Audio endpoint is already published")
        if args.direction == "playback":
            pipewire = subprocess.Popen(pw, stdout=stream)
        else:
            pipewire = subprocess.Popen(pw, stdin=stream)
        deadline = time.monotonic() + 10
        while True:
            if controller.poll() is not None or pipewire.poll() is not None:
                raise AudioError("LE Audio stream stopped before PipeWire publication")
            node = find_node(name, media_class)
            if node is not None:
                break
            if time.monotonic() >= deadline:
                raise AudioError("PipeWire endpoint was not published")
            time.sleep(.2)
        if args.default:
            checked_command("wpctl", "set-default", str(node), timeout=5)
        print(f"Connected {media_class} at {negotiated['rate']} Hz, {negotiated['duration']} us", flush=True)
        while controller.poll() is None and pipewire.poll() is None:
            time.sleep(.25)
        if controller.poll() not in (None, 0) or pipewire.poll() not in (None, 0):
            raise AudioError("The LE Audio stream disconnected")
    finally:
        stop_process(pipewire)
        if stream is not None:
            try:
                stream.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            stream.close()
        if controller is not None:
            try:
                controller.wait(timeout=args.timeout * 6 + 10)
            except subprocess.TimeoutExpired:
                stop_process(controller)
            if controller.returncode and sys.exc_info()[0] is None:
                raise AudioError(f"LE Audio controller exited with status {controller.returncode}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("node")
    parser.add_argument("address")
    parser.add_argument("--direction", choices=("playback", "capture"), default="playback")
    parser.add_argument("--context", choices=CONTEXTS)
    parser.add_argument("--random", action="store_true")
    parser.add_argument("--just-works", action="store_true")
    parser.add_argument("--default", action="store_true", help="select the published node as the desktop default")
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--controller", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--socket", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not NODE.fullmatch(args.node) or not ADDRESS.fullmatch(args.address) or not 5 <= args.timeout <= 120:
        parser.error("invalid controller, Bluetooth address or timeout")
    if platform.system() != "FreeBSD":
        parser.error("native LE Audio requires FreeBSD")
    if args.controller and (os.geteuid() != 0 or args.socket is None):
        parser.error("the controller process requires root and a private audio socket")

    def interrupted(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGHUP, interrupted)
    try:
        if args.controller:
            with connect_controller(args.socket) as stream:
                route = ControllerRoute(args, stream)
                try:
                    route.run()
                except BaseException as original:
                    try:
                        route.close()
                    except AudioError as exc:
                        if isinstance(original, KeyboardInterrupt):
                            raise exc from original
                        print(exc, file=sys.stderr)
                    raise
                else:
                    route.close()
        else:
            desktop_route(args)
    except KeyboardInterrupt:
        return 0
    except (AudioError, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f"LE Audio: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
