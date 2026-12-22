#!/usr/local/bin/python3
# SPDX-License-Identifier: BSD-2-Clause
"""Exercise the installed VM Center frame and input workers from FreeBSD."""

import os
import sys
import time

sys.path.insert(0, "/mnt")
from console_probe import VM, CONSOLE
from rfbclient import ConsoleSession
from sharedframe import SharedFrameSession, shared_endpoint


def pixel(frame, x, y):
    if x >= frame.width or y >= frame.height:
        raise RuntimeError("Pixel outside shared frame")
    start = 4 * (y * frame.width + x)
    return int.from_bytes(frame.pixels[start:start + 3], "little")


def wait_for_frame(reader, matches, description, timeout=25):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        status = reader.snapshot()
        if not reader.is_alive():
            raise RuntimeError(status.message)
        if status.frame:
            frame = status.frame
            if len(frame.pixels) != frame.width * frame.height * 4:
                raise RuntimeError("Frame size does not match dimensions")
            last = (frame.width, frame.height, hex(pixel(frame, 0, 0)))
            if matches(frame):
                return frame
        time.sleep(0.001)
    raise TimeoutError(f"Waiting for {description}, last frame {last}, {status.message}")


def exercise(reader, control, width, height):
    def solid(color):
        # Sample the full extent away from the keyboard focus and tablet cursor.
        def matches(frame):
            return ((frame.width, frame.height) == (width, height)
                    and all(pixel(frame, x, y) == color for x in (8, width // 3, width - 8)
                            for y in (8, height // 3, height - 8)))
        return matches

    wait_for_frame(reader, solid(0x123456), f"initial {width}x{height} surface")
    print(f"Wayland surface received at {width}x{height}", flush=True)
    control.key(ord("a"), True)
    control.key(ord("a"), False)
    wait_for_frame(reader, solid(0x26b75e), "key down and up")
    print("Keyboard input and color response verified", flush=True)
    # Start away from the previous mode's final position. Linux suppresses
    # duplicate absolute reports, even across a compositor restart.
    for x, y in ((width // 4, 3 * height // 4), (3 * width // 4, height // 4)):
        control.pointer_scaled(x, y, width, height, 0, motion=True)
        wait_for_frame(reader, lambda frame: solid(0x26b75e)(frame)
                       and pixel(frame, x + 8, y + 8) == 0xe836ca, f"cursor at {x},{y}")
    control.pointer_scaled(x, y, width, height, 1)
    control.pointer_scaled(x, y, width, height, 0)
    wait_for_frame(reader, solid(0xec8741), "tablet button down and up")
    print("Scaled tablet coordinates, cursor and click response verified", flush=True)


def viewer_account(path):
    # The helper itself must be able to open the console and mmap the
    # scanout with the same privileges as a local VM Center user.
    child = os.fork()
    if child == 0:
        os.setgroups([])
        os.setgid(65534)
        os.setuid(65534)
        try:
            os.close(os.open(path, os.O_RDONLY))
        except PermissionError:
            os._exit(0)
        os._exit(1)
    if os.waitpid(child, 0)[1]:
        raise RuntimeError("Non-wheel user could access the GPU endpoint")
    os.setgroups([0])
    os.setgid(65534)
    os.setuid(65534)
    try:
        os.close(os.open(path, os.O_RDWR))
    except PermissionError:
        return
    raise RuntimeError("Viewer has write access to the GPU endpoint")


def measure(reader, control):
    # Closed-loop functional timing, deliberately including both worker
    # threads, the guest compositor and software painting. No physical I/O.
    times = []
    for i in range(1, 129):
        color = 0x34ac00 | i
        start = time.monotonic_ns()
        control.key(ord("b"), True)
        control.key(ord("b"), False)
        wait_for_frame(reader, lambda frame: (frame.width, frame.height) == (1280, 720)
                       and all(pixel(frame, x, y) == color for x, y in
                               ((4, 4), (640, 360), (1275, 715))),
                       f"keyboard sample {i}", timeout=5)
        times.append((time.monotonic_ns() - start) // 1000)
    print("KEY_FRAME_US", *times, flush=True)
    ordered = sorted(times)
    for pct in (50, 95, 99):
        print(f"Key to shared frame p{pct} = {ordered[(len(times)*pct-1)//100]} us", flush=True)


def main():
    path = shared_endpoint(VM, "gpu")
    if not path:
        raise RuntimeError("Missing or incorrectly permissioned GPU endpoint")
    viewer_account(path)
    reader = SharedFrameSession(path, 32 * 1024 * 1024)
    control = ConsoleSession(CONSOLE, compressed=True)
    reader.start()
    control.start()
    try:
        wait_for_frame(control, lambda f: True, "firmware framebuffer")
        control.input_only()
        if sys.argv[1] == "reboot":
            exercise(reader, control, 800, 600)
        exercise(reader, control, 1280, 720)
        if sys.argv[1] == "shutdown":
            measure(reader, control)
        report = reader.snapshot()
        print(f"Shared display updates={report.updates} skipped={report.dropped}", flush=True)
        control.resume_display()
        wait_for_frame(control, lambda f: True, "return to firmware console")
        print("Resumed firmware display on same session", flush=True)
    finally:
        for session in (reader, control):
            session.stop()
            session.join(10)
            if session.is_alive():
                raise TimeoutError("Display worker did not disconnect")


if __name__ == "__main__":
    main()
