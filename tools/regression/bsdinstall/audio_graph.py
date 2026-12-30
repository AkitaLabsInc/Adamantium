#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Exercise LE stereo/duplex routing on a private, hardware-free PipeWire graph."""
import argparse
from contextlib import contextmanager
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
            # A real controller produces microphone data as soon as the
            # ISO path is up. Waiting for routing first can block pw-cat's
            # initial read and stall graph discovery for every client.
            threading.Thread(target=feed, args=(controller, 1), daemon=True).start()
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
            threading.Thread(target=feed, args=(play.stdin, 2), daemon=True).start()
            check_signal(controller, 2)
            check_signal(capture.stdout, 1)
        finally:
            routes.restore()
            for proc in reversed(procs):
                leaudio.stop_process(proc)


def quantum(frames, *, reject=False):
    ctl = Path(__file__).resolve().parents[3] / "usr.sbin/bsdinstall/desktop/desktopctl.sh"
    result = subprocess.run(["sh", ctl, "audio-latency", str(frames)], timeout=5, capture_output=True)
    if (result.returncode == 0) == reject:
        raise RuntimeError(f"Unexpected quantum result for {frames}: {result.stderr!r}")


@contextmanager
def screen_capture():
    if "TEST_SCREEN" not in os.environ:
        yield
        return
    procs = []
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    frames = runtime / "frames.bgra"
    try:
        procs.append(subprocess.Popen([
            "weston", "--no-config", "--backend=pipewire", "--renderer=pixman",
            "--width=640", "--height=480", "--shell=kiosk-shell.so",
            "--socket=screen-test", "--idle-time=0"]))
        wait_for((runtime / "screen-test").is_socket)
        procs.append(subprocess.Popen(["weston-simple-shm"], env=dict(os.environ, WAYLAND_DISPLAY="screen-test")))

        def output():
            for obj in json.loads(subprocess.check_output(["pw-dump"], timeout=4)):
                if obj["type"].endswith(":Node"):
                    props = obj["info"]["props"]
                    if props.get("node.name") == "weston.pipewire":
                        return props["object.serial"]

        serial = wait_for(output)
        record = subprocess.Popen([
            "gst-launch-1.0", "-q", "pipewiresrc", f"target-object={serial}", "num-buffers=60",
            "!", "videoconvert", "!", "videoscale", "!", "video/x-raw,format=BGRA,width=320,height=240",
            "!", "filesink", f"location={frames}"])
        procs.append(record)
        wait_for(lambda: frames.exists() and frames.stat().st_size > 0)
        if record.poll() is not None:
            raise RuntimeError("Capture ended before audio started")
        yield
        size = 320 * 240 * 4
        if record.wait(timeout=10) or frames.stat().st_size != size * 60:
            raise RuntimeError("Screen capture frame count mismatch")
        with frames.open("rb") as source:
            first = source.read(size)
            if not any(source.read(size) != first for _ in range(59)):
                raise RuntimeError("No motion in the captured screen")
        print("Verified 60 Wayland screen frames with motion during the audio test", flush=True)
    finally:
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
                try:
                    for frames in (64, 128):
                        quantum(frames)
                        quantum(1, reject=True)
                        quantum(2147483647, reject=True)
                        if os.environ.get("JACK_PROBE"):
                            env = dict(os.environ, PIPEWIRE_QUANTUM=f"{frames}/48000",
                                       DESKTOP_TEST_GRAPH="1", JACK_DEFAULT_SERVER="pipewire-0")
                            subprocess.run([env["JACK_PROBE"], str(frames)], check=True, timeout=12, env=env)
                finally:
                    quantum("auto")
                print("Quantum limits, readback and automatic selection passed", flush=True)
                previous = {"name": "previous.offline.output"}
                leaudio.checked_command("pw-metadata", "-n", "default", "0", SINK,
                                        json.dumps(previous), "Spa:String:JSON")
                wait_for(lambda: leaudio.configured_route(SINK), previous)
                routes = leaudio.DefaultRoutes()
                for duration in (7500, 10000):
                    with screen_capture():
                        cycle(routes, duration)
                    if leaudio.configured_route(SINK) != previous or leaudio.configured_route(SOURCE) is not None:
                        raise RuntimeError("The previous preferences were not restored")
                    print(f"Stereo playback, mono capture and route restoration passed at {duration} us", flush=True)
            finally:
                leaudio.stop_process(manager)
        finally:
            leaudio.stop_process(daemon)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screen", action="store_true",
                        help="capture a private Weston PipeWire output during each audio trial")
    parser.add_argument("--jack-probe", type=Path,
                        help="jack_graph executable linked to the PipeWire JACK implementation")
    parser.add_argument("--jack-config", type=Path,
                        help="use a separate PipeWire jack.conf inside the test session")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="desktop-pw-") as tmp:
        env = {"PATH": os.environ["PATH"], "HOME": tmp, "XDG_RUNTIME_DIR": tmp,
               "PIPEWIRE_QUANTUM": "128/48000"}
        if args.screen:
            env["TEST_SCREEN"] = "1"
        if args.jack_probe:
            env["JACK_PROBE"] = str(args.jack_probe.resolve(strict=True))
        if args.jack_config:
            jack = Path(tmp) / ".config/pipewire/jack.conf"
            jack.parent.mkdir(parents=True)
            jack.write_bytes(args.jack_config.read_bytes())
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
