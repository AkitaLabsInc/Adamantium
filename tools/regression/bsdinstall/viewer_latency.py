#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Time the Qt handoff of a ready frame. This excludes guest and screen latency."""

import argparse
import json
import math
import os
from pathlib import Path
import random
import sys
import threading
import time
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.append(str(Path(__file__).resolve().parents[3] / "usr.sbin/bsdinstall/desktop"))
from PyQt6.QtCore import QEventLoop, QTimer, pyqtSignal
from rfbclient import Frame
from sharedframe import SharedStatus
from vmcenter import QApplication, VMCenter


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
    args = parser.parse_args()
    if not 1 <= args.frames <= 10000:
        parser.error("--frames must be between 1 and 10000")
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    print(json.dumps({key: measure(shared, args.frames)
                      for key, shared in (("console", False), ("shared", True))}, indent=2))
