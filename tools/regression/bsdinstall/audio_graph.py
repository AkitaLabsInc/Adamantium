#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Exercise LE stereo/duplex routing on a private, hardware-free PipeWire graph."""
import json
import math
import os
from pathlib import Path
import selectors
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "usr.sbin/bsdinstall/desktop"))
import leaudio

SINK = "default.configured.audio.sink"
SOURCE = "default.configured.audio.source"


def wait_for(get, expected=None):
    for _ in range(60):
        value = get()
        if (value == expected if expected is not None else bool(value)):
            return value
        time.sleep(.1)
    raise TimeoutError(f"Expected {expected}, last value {value}")


def feed(destination, channels):
    samples = bytearray()
    for i in range(4800):
        for frequency in (440, 660)[:channels]:
            samples.extend(struct.pack("<h", int(9000 * math.sin(2 * math.pi * frequency * i / 48000))))
    try:
        if isinstance(destination, socket.socket):
            destination.sendall(samples * 40)
        else:
            destination.write(samples * 40)
            destination.close()
    except OSError:
        pass  # The consumer stops once it has checked the signal.


def check_signal(source, channels):
    deadline = time.monotonic() + 10
    with selectors.DefaultSelector() as selector:
        selector.register(source, selectors.EVENT_READ)
        pending = bytearray()
        while time.monotonic() < deadline:
            if not selector.select(.2):
                continue
            data = os.read(source.fileno(), 16384)
            if not data:
                break
            pending.extend(data)
            count = len(pending) // (2 * channels)
            if count < 256:
                continue
            values = struct.unpack_from(f"<{count * channels}h", pending)
            del pending[:count * channels * 2]
            if all(any(values[i::channels]) for i in range(channels)):
                if channels == 2 and values[::2] == values[1::2]:
                    raise RuntimeError("Stereo channels are identical")
                return
    raise RuntimeError(f"No signal on {channels} channels")


def cycle(routes, duration):
    args = SimpleNamespace(node="ubt0hci", address="01:23:45:67:89:ab", bond_id=None, direction="duplex")
    procs = []
    desktop, controller = socket.socketpair()
    with desktop, controller:
        try:
            for direction, channels in (("playback", 2), ("capture", 1)):
                fmt = {"rate": 48000, "duration": duration, "channels": channels}
                name, media_class, cmd = leaudio.pipewire_command(args, fmt, direction)
                stream = {"stdout": desktop} if direction == "playback" else {"stdin": desktop}
                procs.append(subprocess.Popen(cmd, **stream))
                node = wait_for(lambda: leaudio.find_node(name, media_class))
                routes.select(name, media_class, node)
                key = SINK if direction == "playback" else SOURCE
                wait_for(lambda: leaudio.configured_route(key), {"name": name})
            common = ["pw-cat", "--raw", "--rate=48000", "--format=s16", "--latency=128", "--target=auto"]
            play = subprocess.Popen(common + ["--playback", "--channels=2", "--channel-map=FL,FR", "-"],
                                    stdin=subprocess.PIPE)
            procs.append(play)
            capture = subprocess.Popen(common + ["--record", "--channels=1", "--channel-map=MONO", "-"],
                                       stdout=subprocess.PIPE)
            procs.append(capture)
            for dest, channels in ((play.stdin, 2), (controller, 1)):
                threading.Thread(target=feed, args=(dest, channels), daemon=True).start()
            check_signal(controller, 2)
            check_signal(capture.stdout, 1)
        finally:
            routes.restore()
            for proc in reversed(procs):
                leaudio.stop_process(proc)


def private_graph():
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    with subprocess.Popen(["pipewire"]) as daemon:
        try:
            wait_for(lambda: (runtime / "pipewire-0").exists())
            manager = subprocess.Popen(["wireplumber"])
            try:
                time.sleep(1)
                previous = {"name": "previous.offline.output"}
                leaudio.checked_command("pw-metadata", "-n", "default", "0", SINK,
                                        json.dumps(previous), "Spa:String:JSON")
                wait_for(lambda: leaudio.configured_route(SINK), previous)
                routes = leaudio.DefaultRoutes()
                for duration in (7500, 10000):
                    cycle(routes, duration)
                    if leaudio.configured_route(SINK) != previous or leaudio.configured_route(SOURCE) is not None:
                        raise RuntimeError("The previous preferences were not restored")
                    print(f"Stereo playback, mono capture and route restoration passed at {duration} us", flush=True)
            finally:
                leaudio.stop_process(manager)
        finally:
            leaudio.stop_process(daemon)


def main():
    with tempfile.TemporaryDirectory(prefix="desktop-pw-") as tmp:
        env = {"PATH": os.environ["PATH"], "HOME": tmp, "XDG_RUNTIME_DIR": tmp,
               "PIPEWIRE_QUANTUM": "128/48000"}
        config = Path(tmp) / ".config/wireplumber/wireplumber.conf.d"
        config.mkdir(parents=True)
        (config / "90-isolated.conf").write_text("""wireplumber.profiles = {
    main = {
        hardware.audio = disabled
        hardware.bluetooth = disabled
        hardware.video-capture = disabled
    }
}
""")
        # Only the child has access to the temporary runtime and session bus.
        subprocess.run(["dbus-run-session", "--", sys.executable, "-B", "-c",
                        "import audio_graph; audio_graph.private_graph()"],
                       cwd=Path(__file__).parent, check=True, env=env, timeout=70)


if __name__ == "__main__":
    main()
