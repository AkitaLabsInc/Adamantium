#!/usr/local/bin/python3
# SPDX-License-Identifier: BSD-2-Clause
"""Check the disposable Linux guest input device or Vulkan display through VM Center."""

import base64
from pathlib import Path
import socket
import sys
import time

sys.path[:0] = ["/mnt", "/usr/share/bsdinstall/desktop"]
from console_probe import AGENT, VM
from sharedframe import SharedFrameSession, shared_endpoint
import vmagent


def run(agent, argv, reader=None, data=None, timeout=25):
    args = {"path": argv[0], "arg": argv[1:], "capture-output": True}
    if data is not None:
        args["input-data"] = base64.b64encode(data).decode("ascii")
    pid = agent.command("guest-exec", args)["pid"]
    deadline = time.monotonic() + timeout
    samples = set()
    last = -1
    while time.monotonic() < deadline:
        if reader is not None:
            snapshot = reader.snapshot()
            if not reader.is_alive():
                raise RuntimeError(snapshot.message)
            frame = snapshot.frame
            if frame and last != snapshot.updates:
                last = snapshot.updates
                if (frame.width, frame.height) != (1280, 720):
                    raise RuntimeError("unexpected scanout geometry")
                # Ignore the edges, shell background and the small cursor.
                # A moving textured cube must change the central area.
                colors = tuple(bytes(frame.pixels[j:j + 3]) for y in range(280, 440, 8)
                               for j in range(4 * (1280 * y + 560), 4 * (1280 * y + 720), 32))
                if len(set(colors)) >= 8:
                    samples.add(colors)
        result = agent.command("guest-exec-status", {"pid": pid})
        if result["exited"]:
            break
        time.sleep(.05)
    else:
        raise TimeoutError(f"{argv[0]} did not complete")
    for key in ("out-data", "err-data"):
        if key in result:
            print(base64.b64decode(result[key], validate=True).decode(errors="replace"), flush=True)
    if result.get("exitcode") != 0 or result.get("err-truncated") or result.get("out-truncated"):
        raise RuntimeError(f"{argv[0]} failed with status {result.get('exitcode')}")
    if reader is not None:
        if len(samples) < 3:
            raise RuntimeError(f"insufficient distinct textured frames ({len(samples)})")
        print(f"VULKAN_WAYLAND distinct_samples={len(samples)}", flush=True)


def main():
    if not Path("/root/workstation-iso-test").is_file():
        raise ValueError("expected a disposable FreeBSD VM")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as transport:
        transport.settimeout(5)
        transport.connect(str(AGENT))
        agent = vmagent.GuestAgent(transport)
        agent.synchronize()
        if sys.argv[1:] == ["xhci"]:
            serials = "yes" if Path("/mnt/tablet-serials").is_file() else "no"
            run(agent, ["/usr/bin/bash", "-c", Path("/mnt/xhci.sh").read_text(),
                        "xhci.sh", serials], timeout=40)
            return
        if sys.argv[1:] == ["evdev"]:
            run(agent, ["/usr/bin/bash", "-ec", Path("/mnt/evdev.sh").read_text()])
            return
        path = shared_endpoint(VM, "gpu")
        if not path:
            raise RuntimeError("missing shared display")
        # Only this trusted, disposable CachyOS test fixture accepts a
        # test binary. No guest-exec interface is added to the desktop.
        program = Path("/mnt/vulkan_frames").read_bytes()
        run(agent, ["/usr/bin/bash", "-ec",
                    "test -d /run/desktop && umask 077 && cat > /run/desktop/frames && "
                    "chmod 0700 /run/desktop/frames && uname -r && "
                    "pacman -Q vulkan-tools vulkan-icd-loader && /run/desktop/frames"],
            data=program)
        compat = Path("/mnt/vulkan_frames32")
        if compat.exists():
            print("VULKAN_ELF32", flush=True)
            run(agent, ["/usr/bin/bash", "-ec",
                        "umask 077 && cat > /run/desktop/frames32 && chmod 0700 /run/desktop/frames32 && "
                        "pacman -Q lib32-vulkan-icd-loader && /run/desktop/frames32"],
                data=compat.read_bytes())
        reader = SharedFrameSession(path, 32 * 1024 * 1024)
        reader.start()
        try:
            run(agent, ["/usr/bin/env", "XDG_RUNTIME_DIR=/run/desktop", "WAYLAND_DISPLAY=wayland-test",
                        "/usr/bin/vkcube", "--wsi", "wayland", "--c", "48",
                        "--width", "320", "--height", "320"], reader=reader)
        finally:
            reader.stop()
            reader.join(timeout=5)
        runtime = Path("/mnt/runtime.sh")
        if runtime.exists():
            run(agent, ["/usr/bin/bash", "-eu", "-c", runtime.read_text()], timeout=205)


if __name__ == "__main__":
    main()
