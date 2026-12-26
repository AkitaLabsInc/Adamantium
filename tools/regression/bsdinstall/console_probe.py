#!/usr/local/bin/python3
# SPDX-License-Identifier: BSD-2-Clause
"""Probe the installed VM Center client and socket permissions inside FreeBSD."""

import os
import socket
import stat
import sys
import time

sys.path.insert(0, "/usr/share/bsdinstall/desktop")
import rfbclient
import vmagent


VM = "desktop-probe"
DIRECTORY = vmagent.VIEW_ROOT / VM
CONSOLE = DIRECTORY / "console.sock"
AGENT = DIRECTORY / "agent.sock"


def check_access():
    for path, mode in ((CONSOLE, 0o660), (AGENT, 0o600)):
        st = path.lstat()
        if not (stat.S_ISSOCK(st.st_mode) and st.st_uid == st.st_gid == 0
                and stat.S_IMODE(st.st_mode) == mode):
            raise RuntimeError(f"Unexpected ownership or mode of {path}: {st}")
    # FreeBSD wheel has GID 0. Test a normal user with and without membership.
    for member in (False, True):
        child = os.fork()
        if child == 0:
            try:
                os.setgroups([0] if member else [65534])
                os.setgid(65534)
                os.setuid(65534)
                if os.access(AGENT, os.W_OK) or os.access(CONSOLE, os.W_OK) != member:
                    os._exit(1)
                os._exit(0)
            except Exception:
                os._exit(2)
        if os.waitpid(child, 0)[1] != 0:
            raise RuntimeError(f"Unexpected socket access for wheel member={member}")
    print("Console and agent socket permissions passed", flush=True)


def frame(compressed):
    client = rfbclient.ConsoleSession(CONSOLE, compressed=compressed)
    client.start()
    try:
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            state = client.snapshot()
            if not client.is_alive():
                raise RuntimeError(state.message)
            if state.frame:
                image = state.frame
                if len(image.pixels) != image.width * image.height * 4:
                    raise RuntimeError("Wrong framebuffer length")
                print(f"Received {image.width}x{image.height} compressed={compressed}", flush=True)
                return
            time.sleep(0.05)
        raise TimeoutError("No complete frame")
    finally:
        client.stop()
        client.join(10)
        if client.is_alive():
            raise TimeoutError("Console did not disconnect")


def main():
    if sys.argv[1] == "console":
        for attempt in range(150):
            if CONSOLE.exists():
                break
            time.sleep(0.1)
        frame(False)
        # A partial protocol greeting must not prevent another viewer connecting.
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(8)
            sock.connect(str(CONSOLE))
            if not sock.recv(12).startswith(b"RFB "):
                raise RuntimeError("Missing console greeting")
            sock.sendall(b"RFB 00")
        frame(True)
        check_access()
        return
    mode = sys.argv[1]
    if mode not in ("reboot", "shutdown"):
        raise ValueError("Expected a lifecycle action")
    frame(False)
    for attempt in range(10):
        try:
            vmagent.run_action(VM, "ping")
            break
        except (OSError, EOFError, vmagent.AgentError):
            if attempt == 9:
                raise
            time.sleep(1)
    report = vmagent.run_action(VM, "info")
    expected_cpus = int(os.environ.get("ADAMANTIUM_TEST_VCPUS", "2"))
    if not report.get("os", {}).get("id") or len(report.get("vcpus", [])) != expected_cpus:
        raise RuntimeError(f"Missing guest OS or CPU information: {report}")
    if len(sys.argv) == 3 and report["os"]["id"] != sys.argv[2]:
        raise RuntimeError(f"Expected {sys.argv[2]} guest, received {report['os']['id']}")
    print("Agent", report["version"], report["os"]["id"], mode, flush=True)
    vmagent.run_action(VM, mode)


if __name__ == "__main__":
    main()
