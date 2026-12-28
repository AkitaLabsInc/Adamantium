#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Negotiate a bonded LE Audio stream and publish its PipeWire endpoint."""

import argparse
from dataclasses import dataclass
import fcntl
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
SCAN_DIR = Path("/var/run/freebsd-desktop-ble")
CONTROLLER = "/usr/local/bin/desktop-leaudio"
NODE = re.compile(r"[A-Za-z0-9_-]{1,31}\Z")
ADDRESS = re.compile(r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\Z")
BOND_ID = re.compile(r"[0-9a-f]{12}-[01]-[0-9a-f]{12}\Z")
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


def select_preset(capabilities, channel_count=1):
    for preset in PRESETS:
        for frequencies, durations, channels, minimum, maximum, frames in capabilities:
            duration = 1 if preset.duration == 7500 else 2
            if (frequencies & (1 << (preset.code - 1)) and durations & duration and
                    channels & (1 << (channel_count - 1)) and
                    minimum <= preset.octets <= maximum and
                    (frames == 0 or frames >= channel_count)):
                return preset
    raise AudioError(f"The endpoint has no compatible {channel_count}-channel LC3 configuration")


def select_qos(preset, preferences, local_phys, channels=1):
    framing = preferences["framing"]
    remote_phys = preferences["phy"]
    if not 0 <= remote_phys <= 7 or not 1 <= local_phys <= 7:
        raise AudioError("Invalid LE Audio PHY mask")
    phys = (local_phys if remote_phys == 0 else remote_phys & local_phys)
    if not phys:
        raise AudioError("No common LE Audio PHY")
    # Advertise a single PHY; some servers reject multi-bit Config QoS masks.
    phys = 2 if phys & 2 else 1 if phys & 1 else 4
    latency = min(preset.latency, preferences["latency"])
    minimum, maximum = preferences["delay-min"], preferences["delay-max"]
    if framing not in (0, 1) or latency < 5 or not 0 <= minimum <= maximum <= 0xffffff:
        raise AudioError("Invalid remote LE Audio QoS preferences")
    preferred_min = preferences["preferred-min"]
    preferred_max = preferences["preferred-max"]
    if minimum <= preferred_min <= preferred_max <= maximum and preferred_max != 0xffffff:
        minimum, maximum = preferred_min, preferred_max
    delay = max(minimum, min(40000, maximum))
    preferred_rtn = preferences["rtn"]
    rtn = min(preset.rtn, preferred_rtn) if preferred_rtn <= 15 else preset.rtn
    return {"interval": preset.duration, "framing": framing, "phy": phys,
            "sdu": preset.octets * channels, "rtn": rtn, "latency": latency, "delay": delay}


def target_phy(phys):
    if phys & 2:
        return 2
    if phys & 1:
        return 1
    if phys & 4:
        return 3
    raise AudioError("No supported LE Audio PHY")


def checked_command(*args, timeout=30):
    result = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=timeout)
    if result.returncode != 0:
        raise AudioError(f"{Path(args[0]).name}: {result.stderr.strip() or result.stdout.strip() or result.returncode}")
    return result.stdout


def resolve_bond(args, address, random):
    command = [BTGATT, "-b", "-n", args.node]
    if random:
        command.append("-r")
    if args.just_works:
        command.append("-j")
    result = subprocess.run([*command, address, "resolve-bond"], capture_output=True,
                            text=True, timeout=5, check=False)
    match = re.fullmatch(r"Bond identity=([0-9a-f]{12}-[01]-[0-9a-f]{12})\s*", result.stdout)
    return match[1] if result.returncode == 0 and match else None


def rediscover_peer(args):
    """Match current advertising addresses against the selected saved bond."""
    identity = getattr(args, "bond_id", None)
    if identity is None:
        return
    if not args.random and resolve_bond(args, args.address, False) == identity:
        return
    # Share desktopctl's per-controller scan lock. A second scan can
    # otherwise disable the first one's advertising reports on exit.
    SCAN_DIR.mkdir(mode=0o700, exist_ok=True)
    with (SCAN_DIR / f"{args.node}.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise AudioError(f"A Bluetooth scan is already running on {args.node}") from exc
        # Restore LE events after a controller reset. Request numeric
        # addresses even when the device has a name in bluetooth/hosts.
        checked_command(HCCONTROL, "-n", args.node, "le_enable", "enable", timeout=15)
        reports = checked_command(HCCONTROL, "-N", "-n", args.node, "le_scan", "-A",
                                  "-n", "0", "-t", "5", timeout=15)
    candidates = re.findall(r"(?m)^\s*BD_ADDR ((?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2})\s*\n"
                            r"\s*Address type: (Public Device Address|Random Device Address|"
                            r"Public Identity Address|Random \(static\) Identity Address)", reports)
    for address, kind in dict.fromkeys(candidates):
        random = kind.startswith("Random")
        if resolve_bond(args, address, random) == identity:
            args.address, args.random = address, random
            return
    raise AudioError("The selected bonded LE Audio device was not found in the current scan")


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
        self.locations = {}
        self.handle = None
        self.identity = None
        self.ready = False
        self.accepted = None

    def consume(self, line):
        if line.startswith("ACL handle="):
            self.handle = fields(line)["handle"]
        elif line.startswith("Bond identity="):
            identity = line.partition("=")[2]
            if BOND_ID.fullmatch(identity):
                self.identity = identity
        elif line.startswith("PACS contexts "):
            self.contexts = fields(line)
        elif line.startswith("PACS locations "):
            self.locations.update(fields(line))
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


@dataclass
class RouteEndpoint:
    ase: int
    role: str
    direction: str
    preset: Preset
    channels: int
    context: int
    qos: dict | None = None

    def format(self):
        return {"rate": self.preset.rate, "duration": self.preset.duration,
                "octets": self.preset.octets, "channels": self.channels}

    def iso_arguments(self):
        return list(map(str, (self.preset.rate, self.preset.duration,
                              self.preset.octets, self.channels)))


class ControllerRoute:
    """Privileged side owns a bonded GATT session and one unicast CIS."""

    def __init__(self, args, stream):
        self.args = args
        self.stream = stream
        self.session = None
        self.endpoints = []
        self.cig = None
        self.cis = None
        self.cig_owned = self.cis_created = False
        self.paths = []
        self.iso = None

    def hci(self, command, *values):
        return checked_command(HCCONTROL, "-n", self.args.node, command,
                               *map(str, values), timeout=self.args.timeout)

    def select_endpoint(self, role):
        session = self.session
        candidates = [ase for ase, direction in session.endpoints.items()
                      if direction == role and session.states[ase] in (IDLE, CODEC)]
        if not candidates:
            raise AudioError(f"No available {role} ASE")
        ase = min(candidates, key=lambda item: (session.states[item], item))
        requested = getattr(self.args, "channels", "auto")
        stereo = getattr(session, "locations", {}).get(role, 0) & 3 == 3
        counts = [2, 1] if requested == "auto" and role == "sink" and stereo else [1]
        if requested != "auto":
            counts = [int(requested)]
        for channels in counts:
            if channels == 2 and not stereo:
                continue
            try:
                preset = select_preset(session.capabilities[role], channels)
            except AudioError:
                continue
            break
        else:
            raise AudioError(f"No compatible {role} LC3 configuration for the requested channels")
        default_context = "media" if self.args.direction == "playback" else "conversational"
        context = CONTEXTS[self.args.context or default_context]
        available = session.contexts.get(role, 0)
        if not available & context:
            context = 1 if available & 1 else 0
        if not context:
            raise AudioError(f"No available {role} audio context")
        return RouteEndpoint(ase, role, "tx" if role == "sink" else "rx", preset, channels, context)

    def run(self):
        rediscover_peer(self.args)
        self.session = session = ASCS(self.args)
        session.wait(lambda: session.ready, "ASCS discovery")
        if session.handle is None or not 0 <= session.handle <= 0x0eff:
            raise AudioError("No authenticated ACL connection handle")
        if getattr(self.args, "bond_id", None) is not None and session.identity != self.args.bond_id:
            raise AudioError("The encrypted connection resolved to a different saved bond")
        roles = {"playback": ("sink",), "capture": ("source",), "duplex": ("sink", "source")}
        self.endpoints = [self.select_endpoint(role) for role in roles[self.args.direction]]
        features = self.hci("le_read_local_supported_features")
        match = re.search(r"^LE Features:[ \t]*([^\r\n]+)", features, re.MULTILINE)
        if match is None:
            raise AudioError("No local LE controller feature mask")
        octets = [int(value, 16) for value in match[1].split()]
        if len(octets) != 8 or any(not 0 <= value <= 255 for value in octets) or not octets[3] & 0x10:
            raise AudioError("The controller does not support central connected ISO streams")
        local_phys = 1 | (2 if octets[1] & 1 else 0) | (4 if octets[1] & 8 else 0)
        self.hci("le_iso_enable")
        for endpoint in self.endpoints:
            preset = endpoint.preset
            preferences = session.preferences.get(endpoint.ase)
            if preferences is not None:
                phy = target_phy(select_qos(preset, preferences, local_phys,
                                            endpoint.channels)["phy"])
            else:
                phy = target_phy(local_phys)
            parameters = [preset.code, int(preset.duration == 10000), preset.octets, phy]
            if endpoint.channels == 2:
                parameters.append(3)  # Front Left and Front Right, one frame block.
            session.command("codec", 1, endpoint.ase, *parameters)
            if endpoint.ase not in session.preferences:
                session.wait(lambda ase=endpoint.ase: ase in session.preferences,
                             f"ASE {endpoint.ase} preferences")
            endpoint.qos = select_qos(preset, session.preferences[endpoint.ase], local_phys,
                                      endpoint.channels)
        # Both directions of a CIS use the same framing mode. A framed-only
        # preference in either direction requires framed transport for the CIG.
        framing = max(endpoint.qos["framing"] for endpoint in self.endpoints)
        for endpoint in self.endpoints:
            endpoint.qos["framing"] = framing
        tx = next((endpoint for endpoint in self.endpoints if endpoint.direction == "tx"), None)
        rx = next((endpoint for endpoint in self.endpoints if endpoint.direction == "rx"), None)
        tx_qos, rx_qos = (tx or rx).qos, (rx or tx).qos
        allocated = checked_command(BTISO, "cigs", self.args.node, timeout=self.args.timeout)
        used = {int(line) for line in allocated.splitlines() if line.strip()}
        if any(not 0 <= value < 240 for value in used):
            raise AudioError("Invalid configured CIG inventory")
        self.cig = next((value for value in range(240) if value not in used), None)
        if self.cig is None:
            raise AudioError("All controller CIG IDs are in use")
        reply = self.hci("le_set_cig_parameters", self.cig, tx_qos["interval"], rx_qos["interval"],
                         0, 0, framing, tx_qos["latency"], rx_qos["latency"], 0,
                         tx_qos["sdu"] if tx else 0, rx_qos["sdu"] if rx else 0,
                         tx_qos["phy"], rx_qos["phy"],
                         tx_qos["rtn"] if tx else 0, rx_qos["rtn"] if rx else 0)
        self.cig_owned = True
        match = re.fullmatch(rf"CIG {self.cig} CIS 0 handle (0x[0-9a-f]+|0)\s*", reply)
        if match is None or not 0 <= int(match[1], 0) <= 0x0eff:
            raise AudioError("Invalid allocated CIS handle")
        self.cis = int(match[1], 0)
        for endpoint in self.endpoints:
            qos = endpoint.qos
            session.command("qos", 2, endpoint.ase, self.cig, 0, qos["interval"], framing,
                            qos["phy"], qos["sdu"], qos["rtn"], qos["latency"], qos["delay"])
            if session.qos.get(endpoint.ase) != {"cig": self.cig, "cis": 0, **qos}:
                raise AudioError("Remote ASE QoS differs from the selected CIG")
        for endpoint in self.endpoints:
            session.command("enable", 3, endpoint.ase, endpoint.context)
        self.hci("le_create_cis", self.cis, session.handle)
        self.cis_created = True
        for endpoint in self.endpoints:
            self.hci("le_setup_iso_path", self.cis, endpoint.direction)
            self.paths.append(endpoint.direction)
        if rx is not None:
            session.command("start", 4, rx.ase)
        session.wait(lambda: all(session.states.get(endpoint.ase) == STREAMING for endpoint in self.endpoints),
                     "streaming endpoints")
        if tx and rx:
            negotiated = {"direction": "duplex", "playback": tx.format(), "capture": rx.format()}
            arguments = ["duplex", *tx.iso_arguments(), *rx.iso_arguments()]
        else:
            endpoint = tx or rx
            negotiated = {"direction": self.args.direction, **endpoint.format()}
            arguments = [endpoint.direction, *endpoint.iso_arguments()]
        if getattr(session, "identity", None):
            negotiated["bond_id"] = session.identity
        self.stream.sendall((json.dumps(negotiated) + "\n").encode())
        self.iso = subprocess.Popen([BTISO, self.args.node, str(self.cis), *arguments],
                                    stdin=self.stream if tx else subprocess.DEVNULL,
                                    stdout=self.stream if rx else subprocess.DEVNULL)
        while self.iso.poll() is None:
            session.poll(.25)
            if any(session.states.get(endpoint.ase) != STREAMING for endpoint in self.endpoints):
                raise AudioError("The remote endpoint stopped streaming")
        if self.iso.returncode:
            raise AudioError(f"LC3 stream exited with status {self.iso.returncode}")

    def close(self):
        session = self.session
        errors = []

        def attempt(function, *args):
            try:
                function(*args)
            except (AudioError, OSError, ValueError, subprocess.SubprocessError) as exc:
                errors.append(str(exc))

        attempt(stop_process, self.iso)
        if session is not None and session.process.poll() is None:
            for endpoint in self.endpoints:
                if session.states.get(endpoint.ase) in (ENABLING, STREAMING):
                    attempt(session.command, "disable", 5, endpoint.ase)
                if endpoint.direction == "rx" and session.states.get(endpoint.ase) == DISABLING:
                    attempt(session.command, "stop", 6, endpoint.ase)
        for direction in reversed(self.paths):
            attempt(self.hci, "le_remove_iso_path", self.cis, direction)
        if self.cis_created:
            attempt(self.hci, "disconnect", self.cis, 19)
        if self.cig_owned:
            attempt(self.hci, "le_remove_cig", self.cig)
        if session is not None:
            attempt(session.close)
        if errors:
            raise AudioError("LE Audio cleanup: " + ". ".join(errors))


def pipewire_command(args, negotiated, direction=None):
    direction = direction or args.direction
    identity = getattr(args, "bond_id", None) or args.address.replace(':', '').lower()
    name = f"freebsd.leaudio.{args.node}.{identity}.{direction}"
    media_class = "Audio/Sink" if direction == "playback" else "Audio/Source"
    properties = {"node.name": name, "node.description": f"LE Audio {args.address}",
                  "media.class": media_class, "node.virtual": True, "priority.session": 1800,
                  "node.always-process": True, "node.pause-on-idle": False,
                  "device.api": "freebsd-leaudio"}
    channels = negotiated.get("channels", 1)
    return name, media_class, ["pw-cat", "--record" if direction == "playback" else "--playback",
                               "--raw", "--target=0", "--format=s16", f"--channels={channels}",
                               "--channel-map=FL,FR" if channels == 2 else "--channel-map=MONO",
                               f"--rate={negotiated['rate']}", f"--latency={negotiated['duration']}us",
                               "--properties", json.dumps(properties), "-"]


def read_graph():
    # A graph rebuild can stall a read during endpoint removal. Retry one
    # complete snapshot. Never replay a route change after a timeout.
    try:
        return json.loads(checked_command("pw-dump", timeout=5))
    except subprocess.TimeoutExpired:
        return json.loads(checked_command("pw-dump", timeout=2))


def find_node(name, media_class):
    graph = read_graph()
    matches = [entry["id"] for entry in graph if entry.get("type") == "PipeWire:Interface:Node" and
               entry.get("info", {}).get("props", {}).get("node.name") == name and
               entry.get("info", {}).get("props", {}).get("media.class") == media_class]
    if len(matches) > 1:
        raise AudioError("Duplicate PipeWire LE Audio endpoint")
    return matches[0] if matches else None


def configured_route(key):
    """Read the user's configured preference, independent of the current fallback."""
    graph = read_graph()
    defaults = [entry for entry in graph if entry.get("type") == "PipeWire:Interface:Metadata"
                and entry.get("props", {}).get("metadata.name") == "default"]
    if len(defaults) != 1 or not isinstance(defaults[0].get("metadata"), list):
        raise AudioError("Cannot read the WirePlumber default routes")
    matches = [row.get("value") for row in defaults[0]["metadata"]
               if row.get("subject") == 0 and row.get("key") == key]
    if not matches:
        return None
    if len(matches) != 1 or not isinstance(matches[0], dict) or not isinstance(matches[0].get("name"), str):
        raise AudioError("Invalid WirePlumber default route")
    return matches[0]


class DefaultRoutes:
    """Undo just this connection's choices, including partial duplex setup."""
    def __init__(self):
        self.saved = {}
        self.overridden = set()

    def select(self, name, media_class, node):
        key = {"Audio/Sink": "default.configured.audio.sink",
               "Audio/Source": "default.configured.audio.source"}[media_class]
        if key in self.overridden:
            return
        previous = configured_route(key)
        if previous and previous["name"] == name:
            return
        if find_node(name, media_class) != node:
            raise AudioError("LE Audio endpoint changed before routing")
        self.saved[key] = name, previous
        checked_command("wpctl", "set-default", str(node), timeout=5)

    def restore(self):
        while self.saved:
            key, (name, previous) = self.saved.popitem()
            try:
                current = configured_route(key)
                if not current or current["name"] != name:
                    # Respect a user's new choice on subsequent automatic reconnects.
                    self.overridden.add(key)
                    continue
                if previous is None:
                    checked_command("pw-metadata", "-n", "default", "-d", "0", key, timeout=5)
                else:
                    checked_command("pw-metadata", "-n", "default", "0", key,
                                    json.dumps(previous), "Spa:String:JSON", timeout=5)
            except (AudioError, OSError, ValueError, subprocess.SubprocessError) as exc:
                self.overridden.add(key)
                print(f"Cannot restore {key} ({exc})", file=sys.stderr)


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
    routes = DefaultRoutes()
    delay = 1
    while True:
        started = time.monotonic()
        try:
            with tempfile.TemporaryDirectory(prefix="freebsd-leaudio-") as directory:
                path = Path(directory) / "pcm.sock"
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
                    listener.bind(os.fspath(path))
                    listener.listen(1)
                    desktop_route_socket(args, listener, path, routes)
            if not args.reconnect:
                return
        except (AudioError, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
            if not args.reconnect:
                raise
            print(f"LE Audio disconnected: {exc}", file=sys.stderr, flush=True)
        if time.monotonic() - started > 30:
            delay = 1
        print(f"Reconnecting LE Audio in {delay} seconds", flush=True)
        time.sleep(delay)
        delay = min(delay * 2, 30)


def desktop_route_socket(args, listener, path, routes):
    controller = stream = None
    pipewire = []
    command = ["/usr/local/bin/sudo", CONTROLLER, "--controller", "--socket", os.fspath(path), args.node, args.address,
               "--direction", args.direction, "--channels", args.channels, "--timeout", str(args.timeout)]
    if args.random:
        command.append("--random")
    if args.just_works:
        command.append("--just-works")
    if args.context:
        command.extend(("--context", args.context))
    if args.bond_id:
        command.extend(("--bond-id", args.bond_id))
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
        negotiated = controller_ready(stream, controller, args.timeout * (12 if args.direction == "duplex" else 8) + 15)
        if negotiated.get("direction") != args.direction:
            raise AudioError("Invalid negotiated LC3 format")
        identity = negotiated.get("bond_id")
        if identity is not None:
            if not BOND_ID.fullmatch(identity) or (args.bond_id and args.bond_id != identity):
                raise AudioError("Invalid negotiated bond identity")
            args.bond_id = identity
        formats = ({direction: negotiated[direction] for direction in ("playback", "capture")}
                   if args.direction == "duplex" else {args.direction: negotiated})
        nodes = []
        for direction, audio_format in formats.items():
            channels = audio_format.get("channels", 1)
            if channels not in (1, 2) or (args.channels != "auto" and channels != int(args.channels)) or not any(
                    (preset.rate, preset.duration, preset.octets) ==
                    (audio_format.get("rate"), audio_format.get("duration"), audio_format.get("octets")) for preset in PRESETS):
                raise AudioError("Invalid negotiated LC3 format")
            name, media_class, pw = pipewire_command(args, audio_format, direction)
            if find_node(name, media_class) is not None:
                raise AudioError("This LE Audio endpoint is already published")
            if direction == "playback":
                pipewire.append(subprocess.Popen(pw, stdout=stream))
            else:
                pipewire.append(subprocess.Popen(pw, stdin=stream))
            nodes.append((name, media_class, audio_format))
        deadline = time.monotonic() + 10
        while True:
            if controller.poll() is not None or any(process.poll() is not None for process in pipewire):
                raise AudioError("LE Audio stream stopped before PipeWire publication")
            published = [find_node(name, media_class) for name, media_class, _ in nodes]
            if all(node is not None for node in published):
                break
            if time.monotonic() >= deadline:
                raise AudioError("PipeWire endpoint was not published")
            time.sleep(.2)
        for node, (name, media_class, audio_format) in zip(published, nodes):
            if args.default:
                routes.select(name, media_class, node)
            print(f"Connected {media_class} at {audio_format['rate']} Hz, "
                  f"{audio_format.get('channels', 1)} channel(s), {audio_format['duration']} us", flush=True)
        while controller.poll() is None and all(process.poll() is None for process in pipewire):
            time.sleep(.25)
        if controller.poll() not in (None, 0) or any(process.poll() not in (None, 0) for process in pipewire):
            raise AudioError("The LE Audio stream disconnected")
    finally:
        routes.restore()
        for process in reversed(pipewire):
            stop_process(process)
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
    parser.add_argument("--direction", choices=("playback", "capture", "duplex"), default="playback")
    parser.add_argument("--channels", choices=("auto", "1", "2"), default="auto")
    parser.add_argument("--reconnect", action="store_true", help="retry the selected bonded device after disconnect")
    parser.add_argument("--context", choices=CONTEXTS)
    parser.add_argument("--random", action="store_true")
    parser.add_argument("--just-works", action="store_true")
    parser.add_argument("--default", action="store_true", help="select the published node as the desktop default")
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--controller", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--bond-id", help=argparse.SUPPRESS)
    parser.add_argument("--socket", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not NODE.fullmatch(args.node) or not ADDRESS.fullmatch(args.address) or not 5 <= args.timeout <= 120:
        parser.error("invalid controller, Bluetooth address or timeout")
    if args.bond_id is not None and not BOND_ID.fullmatch(args.bond_id):
        parser.error("invalid saved bond identity")
    if platform.system() != "FreeBSD":
        parser.error("native LE Audio requires Adamantium")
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
