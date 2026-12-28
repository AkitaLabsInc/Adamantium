#!/usr/local/bin/python3
# SPDX-License-Identifier: BSD-2-Clause
"""Exercise the installed viewer from an unprivileged Plasma session."""

import os
from pathlib import Path
import runpy
import subprocess
import sys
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


def check_launcher(workspace):
    # Only invoked in the disposable desktop_profile test account.
    from vmquick import CleanCopy, QuickLaunch, SystemHealth
    from vmworkspace import applications, CLOUDS, dock_entry, HELPER, pin

    validator = runpy.run_path(HELPER)["validate"]
    for image in CLOUDS.values():
        assert validator("control", ["os", "deploy", "-L", "-k", "/tmp/lab.pub", image, "devlab"])
    clean = CleanCopy()
    assert clean.go.isEnabled(), clean.status.text()
    clean.close()
    health = SystemHealth(workspace.discovery)
    health.show()
    wait_for(lambda: "RAM " in health.metrics.text(), "host metrics")
    health.close()
    assert not health.timer.isActive()
    subprocess.run(["/usr/local/bin/linuxbox", "export", "native", "diagnostics",
                    "Linux Diagnostics", "/usr/bin/uname", "-a"], check=True)
    app = next(a for a in applications() if a.name == "diagnostics")
    guests = workspace.discovery()
    atlas = next(g for g in guests if g.vm == "Atlas")
    config = Path.home() / ".config/plasma-org.kde.plasma.desktop-appletsrc"
    def launchers():
        return next(line.split("=", 1)[1].split(",") for line in config.read_text().splitlines()
                    if line.startswith("launchers=") and "applications:freebsd-vmcenter.desktop" in line)

    expected = launchers()
    for target in (atlas, app):
        url = "applications:" + dock_entry(target)
        if url not in expected:
            expected.append(url)
        pin(target)
        pin(target)
    wait_for(lambda: launchers() == expected, "launcher order and duplicate pins")
    picker = QuickLaunch(guests, workspace.store)
    picker.search.setText("diagnostics")
    assert picker.selected() == app
    picker.search.clear()
    picker.show()
    settle(1)
    print("QUICK_LAUNCH_VISIBLE", flush=True)
    settle(5)
    picker.close()


def exercise(workspace):
    if sys.argv[1:] == ["--launcher"]:
        check_launcher(workspace)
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
    requests = [["--view", "Atlas"], ["--tile"]]
    if getattr(workspace, "store", None):
        assert workspace.save() == 2
        requests.extend([["--restore"], ["--open", "vm/Atlas"]])
    for args in requests:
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
    stages = {w: [] for w in pair}
    dispatch = {w: [] for w in pair}
    samples = int(Path(__file__).with_name("display-samples").read_text())
    for i in range(1, samples + 1):
        start = time.monotonic_ns()
        for window in pair:
            key(window, "b")
        pending = set(pair)
        while pending:
            QApplication.processEvents()
            for window in list(pending):
                if has_color(window, size, 0x34ac00 | (i & 0xff)):
                    end = time.monotonic_ns()
                    times[window].append((end - start) // 1000)
                    # Older installed viewers do not expose timestamps.
                    # Match the same frame, never a subsequent publication.
                    capture = getattr(window.canvas, "capture_ns", 0)
                    read = getattr(window.canvas, "read_ns", 0)
                    if start <= capture <= read <= end:
                        stages[window].append((end - start, capture - start,
                                               read - capture, end - read))
                        sent = getattr(window.input_session, "last_key_release_ns", None)
                        if sent is not None:
                            # The writer can be preempted just after send().
                            # Never attribute a stale or late timestamp to this frame.
                            delta = (sent - start) // 1000 if start <= sent <= capture else -1
                            dispatch[window].append(f"{delta}/{(capture - start) // 1000}")
                    pending.remove(window)
            if time.monotonic_ns() - start > 5_000_000_000:
                raise TimeoutError(f"key response {i}")
            time.sleep(.001)
    for window, values in times.items():
        print("PAIR_KEY_FRAME_US", window.view_vm, *values, flush=True)
        if stages[window]:
            # Keep the components of the single slowest response together.
            worst = max(stages[window])
            print("PAIR_WORST_US", window.view_vm, len(stages[window]),
                  *(ns // 1000 for ns in worst), flush=True)
        if dispatch[window]:
            print("PAIR_DISPATCH_US", window.view_vm, *dispatch[window], flush=True)
    # Newer test clients report their local paint durations on the serial
    # console. Older images ignore this key. Do this outside the timed loop.
    for window in pair:
        key(window, "c")
    settle(.5)
    first.close()
    settle(.5)
    assert list(workspace.windows) == ["Boreal"]
    key(second, "b")
    final = 0x34ac00 | ((samples + 1) & 0xff)
    wait_for(lambda: has_color(second, size, final), "surviving display")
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
    options = {"store": viewer["WorkspaceStore"]()} if "WorkspaceStore" in viewer else {}
    workspace = viewer["DisplayWorkspace"](**options)
    try:
        exercise(workspace)
    finally:
        for window in list(workspace.windows.values()):
            print("LAST", window.view_vm, window.canvas.notice, window.console_status.text(), flush=True)
            window.close()
