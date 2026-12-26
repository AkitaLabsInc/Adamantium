#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Time the Qt handoff of a ready frame. This excludes guest and screen latency."""

import argparse
from io import BytesIO
import json
import math
import os
from pathlib import Path
import random
import struct
import sys
import threading
import time
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.append(str(Path(__file__).resolve().parents[3] / "usr.sbin/bsdinstall/desktop"))
from PyQt6.QtCore import QEventLoop, QTimer, pyqtSignal
from rfbclient import ConsoleSession, Frame, RAW
from sharedframe import SharedStatus
from vmcenter import QApplication, ConsoleCanvas, VMCenter


def sparse_updates(count):
    """Two distant tiles and a replacement before a single GUI wakeup."""
    reader = ConsoleSession("unused")
    canvas = ConsoleCanvas()
    reader._request = lambda incremental: None
    reader.patches = True
    reader._resize(3840, 2160)
    samples = []

    def send(x, y, red):
        payload = struct.pack(">BHHHHHi", 0, 1, x, y, 64, 64, RAW)
        reader._receive = BytesIO(payload + bytes((0, 0, red, 255)) * 4096).read
        reader._update()

    try:
        send(0, 0, 0)
        canvas.show_frame(reader.snapshot().frame)
        for n in range(count + 1):
            start = time.monotonic_ns()
            send(0, 0, 0)
            send(3776, 2096, 255 - n % 256)
            send(0, 0, n % 256)
            frame = reader.snapshot().frame
            canvas.show_frame(frame)
            elapsed = (time.monotonic_ns() - start) / 1e6
            if (canvas.image.pixelColor(0, 0).red() != n % 256 or
                    canvas.image.pixelColor(3839, 2159).red() != 255 - n % 256):
                raise RuntimeError("Incomplete console damage")
            if n:  # Exclude initial QImage detach.
                samples.append(elapsed)
        samples.sort()
        return {"count": count, "bytes_delivered_per_batch": len(frame.pixels) +
                sum(len(pixels) for _, pixels in getattr(frame, "extra", ())),
                **{f"p{p}_ms": samples[math.ceil(p * count / 100) - 1]
                   for p in (50, 95, 99, 100)}}
    finally:
        canvas.close()
        reader._wake_read.close()
        reader._wake_write.close()


class Viewer(VMCenter):
    complete = pyqtSignal()


def measure(shared, count):
    frame = Frame(1280, 720, bytes(1280 * 720 * 4))
    samples = []
    displayed = threading.Event()
    loop = QEventLoop()
    window = Viewer(view_vm="probe", discovery=lambda: [])
    window.refresh_timer.stop()
    window.complete.connect(loop.quit)
    window.show()
    QApplication.processEvents()
    original = window.canvas.show_frame

    class Producer(threading.Thread):
        frame_ready = None
        latest = None
        sequence = 0

        def __init__(self, *args):
            super().__init__(daemon=True)

        def run(self):
            rng = random.Random(714)
            for i in range(count):
                time.sleep(rng.uniform(0.001, 0.010))
                displayed.clear()
                self.sequence = i + 1
                self.ready = time.monotonic_ns()
                self.latest = frame
                if self.frame_ready:
                    self.frame_ready(self)
                if not displayed.wait(2):
                    break
            window.complete.emit()

        def snapshot(self):
            value, self.latest = self.latest, None
            return SharedStatus(True, "", self.sequence, 0, value, 0, 0)

        def stop(self):
            displayed.set()

        def set_visible(self, visible):
            pass

    def show(value):
        original(value)
        samples.append((time.monotonic_ns() - window.session.ready) / 1e6)
        displayed.set()

    window.canvas.show_frame = show
    transport = "SharedFrameSession" if shared else "ConsoleSession"
    with patch("vmcenter." + transport, Producer):
        if shared:
            window.open_shared_display(None, 0)
        else:
            window.open_console(None)
        reader = window.session
        deadline = QTimer()
        deadline.setSingleShot(True)
        deadline.timeout.connect(loop.quit)
        deadline.start(5000 + count * 100)
        loop.exec()
        deadline.stop()
        reader.join(3)
        window.close()
    if len(samples) != count:
        raise RuntimeError(f"Only {len(samples)} of {count} frames reached the canvas")
    ordered = sorted(samples)
    return {"count": count, **{f"p{p}_ms": ordered[math.ceil(p * count / 100) - 1]
                              for p in (50, 95, 99, 100)}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frames", type=int, default=256)
    parser.add_argument("--sparse", action="store_true",
                        help="time bursts of small 4K RFB updates through Qt, excluding transport and paint")
    args = parser.parse_args()
    if not 1 <= args.frames <= 10000:
        parser.error("--frames must be between 1 and 10000")
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    if args.sparse:
        print(json.dumps(sparse_updates(args.frames), indent=2))
        sys.exit(0)
    print(json.dumps({key: measure(shared, args.frames)
                      for key, shared in (("console", False), ("shared", True))}, indent=2))
