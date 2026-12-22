#!/usr/local/bin/python3
# SPDX-License-Identifier: BSD-2-Clause
"""Exercise the generated guest service only in a disposable console test."""

import base64
from pathlib import Path
import socket
import subprocess
import sys
import time

sys.path[:0] = [str(Path(__file__).resolve().parent), "/usr/share/bsdinstall/desktop"]
import linuxbox


def execute(agent, name, script, mode):
    # Use the test VM's root-only agent as the bootstrap transport. Keep the
    # production VM Center agent API limited to its named actions.
    args = linuxbox.isolated_command(name, ["/usr/bin/bash", "-euc", script,
                                             "check", mode, "$HOME %s two words"],
                                     journal=agent is None)
    if agent is None:
        # Confined cloud-init cannot pass its pipes to the system bus.
        # Exercise the batch mode with SELinux left enforcing.
        result = subprocess.run(args, timeout=20)
        subprocess.run(["journalctl", "--sync"], check=True)
        subprocess.run(["journalctl", "-b", "-u", "linuxbox-" + name,
                        "--no-pager", "-o", "cat"], check=True)
        if result.returncode != 0:
            subprocess.run(["journalctl", "-b", "-n", "20", "--no-pager"])
            raise RuntimeError("cloud guest isolation failed")
        return
    pid = agent.command("guest-exec", {"path": args[0], "arg": args[1:], "capture-output": True})["pid"]
    for _ in range(100):
        time.sleep(0.1)
        result = agent.command("guest-exec-status", {"pid": pid})
        if result["exited"]:
            break
    else:
        raise RuntimeError("guest service timed out")
    for key in ("out-data", "err-data"):
        if key in result:
            print(base64.b64decode(result[key], validate=True).decode(errors="replace"), flush=True)
    if result.get("exitcode") != 0 or result.get("out-truncated") or result.get("err-truncated"):
        raise RuntimeError("LinuxBox guest isolation failed")


CHECK = r"""
test "$2" = '$HOME %s two words'
test "$(id -u)" -ne 0
test "$PWD" -ef "$HOME"
test "$(stat -c %a .)" = 700
test "$(ls /sys/class/net)" = lo
test ! -e /run/systemd/private
test ! -w /etc
test ! -e /dev/vda
grep -Eq '^NoNewPrivs:[[:space:]]+1$' /proc/self/status
if test "$1" = reboot; then
    test ! -e proof
    echo "$HOME" >proof
    sync -f .
fi
test "$(cat proof)" = "$HOME"
echo "LinuxBox $HOME private state uid=$(id -u) loopback-only $1"
"""


def check(agent, mode):
    for app, peer in (("writer", "reader"), ("reader", "writer")):
        script = CHECK + f'test ! -r /var/lib/linuxbox-{peer}/proof\n'
        execute(agent, app, script, mode)


def main(mode):
    if mode not in ("reboot", "shutdown"):
        raise ValueError("expected a boot phase")
    if sys.platform == "linux":
        if not Path("/mnt/seed/linuxbox_probe.py").samefile(__file__):
            raise ValueError("expected the cloud-init test seed")
        return check(None, mode)
    import vmagent
    if not Path("/root/workstation-iso-test").is_file():
        raise ValueError("expected an isolated workstation test VM")
    endpoint = vmagent.VIEW_ROOT / "desktop-probe/agent.sock"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as transport:
        transport.settimeout(5)
        transport.connect(str(endpoint))
        agent = vmagent.GuestAgent(transport)
        agent.synchronize()
        check(agent, mode)


if __name__ == "__main__":
    main(sys.argv[1])
