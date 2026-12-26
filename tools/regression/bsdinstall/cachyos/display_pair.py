#!/usr/local/bin/python3
# SPDX-License-Identifier: BSD-2-Clause
"""Exercise the installed viewer from an unprivileged Plasma session."""

import os
import runpy
import subprocess
import time

from PyQt6.QtCore import QEvent, QPointF, Qt
from PyQt6.QtGui import QKeyEvent, QMouseEvent
from PyQt6.QtWidgets import QApplication

VIEWER = "/usr/local/bin/vmcenter"


def wait_for(condition, message, limit=15):
    until = time.monotonic() + limit
    while time.monotonic() < until:
        QApplication.processEvents()
        if condition():
            return
        time.sleep(.001)
    raise TimeoutError(message)


def settle(seconds):
    end = time.monotonic() + seconds
    wait_for(lambda: time.monotonic() >= end, "event loop")


def has_color(window, size, color):
    image = window.canvas.image
    return ((image.width(), image.height()) == size and
            all(image.pixel(x, y) & 0xffffff == color
                for x, y in ((8, 8), (size[0] // 3, size[1] // 3), (size[0] - 8, size[1] - 8))))


def key(window, letter):
    for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
        event = QKeyEvent(kind, ord(letter.upper()), Qt.KeyboardModifier.NoModifier, letter)
        window.canvas.deliver_key(event, kind == QEvent.Type.KeyPress)


def click(window, size):
    canvas = window.canvas
    rect = canvas.target()
    left, none = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
    for x, y in ((.25, .75), (.75, .25)):
        point = QPointF(rect.x() + rect.width() * x, rect.y() + rect.height() * y)
        QApplication.sendEvent(canvas, QMouseEvent(QEvent.Type.MouseMove, point, point,
                               none, none, Qt.KeyboardModifier.NoModifier))
        cx, cy = int(x * size[0]) + 8, int(y * size[1]) + 8
        wait_for(lambda: (canvas.image.pixel(cx, cy) & 0xffffff) == 0xe836ca, "cursor")
    for kind, buttons in ((QEvent.Type.MouseButtonPress, left), (QEvent.Type.MouseButtonRelease, none)):
        QApplication.sendEvent(canvas, QMouseEvent(kind, point, point, left, buttons,
                               Qt.KeyboardModifier.NoModifier))
    wait_for(lambda: has_color(window, size, 0xec8741), "tablet press and release")


def exercise(workspace):
    assert workspace.launch("")
    first, second = (workspace.windows[name] for name in ("Atlas", "Boreal"))
    pair = (first, second)
    wait_for(lambda: all(w.session and not w.canvas.image.isNull() for w in pair),
             "parallel firmware displays", 60)
    settle(.5)
    assert not first.frameGeometry().intersects(second.frameGeometry()), [
        w.frameGeometry() for w in pair]
    for window in pair:
        print("WINDOW", window.view_vm, window.frameGeometry(), flush=True)
    # Repeat the manager and launcher requests through the real session bus.
    for args in (["--view", "Atlas"], ["--tile"]):
        child = subprocess.Popen([VIEWER, *args])
        try:
            wait_for(lambda: child.poll() is not None, "second viewer instance", 10)
            assert child.returncode == 0
        finally:
            if child.poll() is None:
                child.terminate()
                child.wait(5)
    assert tuple(workspace.windows.values()) == pair
    for size in ((800, 600), (1280, 720)):
        wait_for(lambda: all(w.shared_mode and w.input_session and has_color(w, size, 0x123456)
                             for w in pair), f"two scanouts at {size}", 150)
        key(first, "a")
        wait_for(lambda: has_color(first, size, 0x26b75e), "Atlas key response")
        assert has_color(second, size, 0x123456)
        if size[0] == 800:
            second.showMinimized()
            wait_for(lambda: second.paused and not second.display_timer.isActive(), "pause")
            settle(.4)
            second.showNormal()
            wait_for(lambda: not second.paused and second.display_timer.isActive(), "resume")
            settle(.5)
            print("DISPLAY_PAIR_VISIBLE", flush=True)
            settle(5)
        key(second, "a")
        wait_for(lambda: has_color(second, size, 0x26b75e), "Boreal key response")
        click(second, size)
        assert has_color(first, size, 0x26b75e)
        click(first, size)
        print("ISOLATED_INPUT", *size, flush=True)
    times = {w: [] for w in pair}
    for i in range(1, 65):
        start = time.monotonic_ns()
        for window in pair:
            key(window, "b")
        pending = set(pair)
        while pending:
            QApplication.processEvents()
            for window in list(pending):
                if has_color(window, size, 0x34ac00 | i):
                    times[window].append((time.monotonic_ns() - start) // 1000)
                    pending.remove(window)
            if time.monotonic_ns() - start > 5_000_000_000:
                raise TimeoutError(f"key response {i}")
            time.sleep(.001)
    for window, values in times.items():
        print("PAIR_KEY_FRAME_US", window.view_vm, *values, flush=True)
    first.close()
    settle(.5)
    assert list(workspace.windows) == ["Boreal"]
    key(second, "b")
    wait_for(lambda: has_color(second, size, 0x34ac41), "surviving display")
    second.close()
    settle(.5)
    assert not workspace.windows
    print("DISPLAY_PAIR_PASSED", flush=True)


if __name__ == "__main__":
    assert os.getuid() != 0
    viewer = runpy.run_path(VIEWER)
    app = QApplication(["vmcenter"])
    app.setQuitOnLastWindowClosed(False)
    viewer["apply_theme"](app)
    workspace = viewer["DisplayWorkspace"]()
    try:
        exercise(workspace)
    finally:
        for window in list(workspace.windows.values()):
            print("LAST", window.view_vm, window.canvas.notice, window.console_status.text(), flush=True)
            window.close()
