#!/usr/local/bin/python3 -I
# SPDX-License-Identifier: BSD-2-Clause
"""Switch a configured display using the FreeBSD iic driver and DDC/CI."""

from contextlib import contextmanager
import fcntl
from functools import reduce
import hashlib
import json
import operator
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time

ROOT = Path("/etc/bhyve/monitors")
I2C = "/usr/sbin/i2c"
BUS = re.compile(r"iic[0-9]{1,5}")


def config(name):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}", name):
        raise ValueError("Invalid VM name")
    path = ROOT / (name + ".json")
    for entry in (ROOT.parent, ROOT, path):
        info = entry.lstat()
        expected = stat.S_ISREG if entry == path else stat.S_ISDIR
        if info.st_uid or info.st_mode & 0o022 or not expected(info.st_mode):
            raise ValueError(f"Check ownership and permissions on {entry}")
    return parse_config(json.loads(path.read_text()))


def parse_config(data):
    if not isinstance(data, dict) or set(data) != {"bus", "edid", "host", "guest"}:
        raise ValueError("Configure bus, edid, host and guest")
    if not isinstance(data["bus"], str) or not BUS.fullmatch(data["bus"]):
        raise ValueError("Select an iicN bus")
    if not isinstance(data["edid"], str) or not re.fullmatch("[0-9a-f]{64}", data["edid"]):
        raise ValueError("Expected a SHA-256 EDID fingerprint")
    if data["host"] == data["guest"] or any(
            type(data[port]) is not int or not 1 <= data[port] <= 255 for port in ("host", "guest")):
        raise ValueError("Supply distinct numeric input codes from 1 through 255")
    return data


@contextmanager
def locked(bus):
    if not BUS.fullmatch(bus):
        raise ValueError("Select an iicN bus")
    device = "/dev/" + bus
    if not stat.S_ISCHR(os.lstat(device).st_mode):
        raise ValueError("Expected an I2C character device")
    with open(f"/var/run/desktop-monitor-{bus}.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield device


def transfer(device, address, length, packet=None):
    args = [I2C, "-f", device, "-a", address, "-m", "tr", "-b", "-w",
            "8" if address == "50" else "0", "-d", "r" if packet is None else "w",
            "-c", str(length)]
    return subprocess.run(args, input=packet, check=True, capture_output=True, timeout=3).stdout


def fingerprint(device):
    block = transfer(device, "50", 128)
    if len(block) != 128 or block[:8] != bytes.fromhex("00ffffffffffff00") or sum(block) % 256:
        raise ValueError("Invalid EDID base block")
    return hashlib.sha256(block).hexdigest()


def send(device, *body):
    packet = bytes([0x51, 0x80 | len(body), *body])
    packet += bytes([reduce(operator.xor, packet, 0x6e)])
    transfer(device, "37", len(packet), packet)


def current_input(device):
    send(device, 0x01, 0x60)
    time.sleep(0.05)
    reply = transfer(device, "37", 11)
    if (len(reply) != 11 or reply[:5] != bytes.fromhex("6e88020060")
            or reduce(operator.xor, reply, 0x50)):
        raise ValueError("Monitor did not return a valid DDC/CI input report")
    return int.from_bytes(reply[8:10], "big")


def switch(device, profile, action):
    if action not in ("status", "host", "guest"):
        raise ValueError("Select status, host or guest")
    if fingerprint(device) != profile["edid"]:
        raise ValueError("Display identity changed. Check the selected bus.")
    old = current_input(device)
    if action == "status" or profile[action] == old:
        return f"Current monitor input {old}"
    time.sleep(0.05)
    send(device, 0x03, 0x60, 0, profile[action])
    # Some displays drop DDC on the old connector immediately after switching.
    time.sleep(0.5)
    try:
        actual = current_input(device)
    except (OSError, ValueError, subprocess.SubprocessError):
        return f"Requested {action} input {profile[action]}. Readback unavailable."
    if actual != profile[action]:
        raise ValueError(f"Requested input {profile[action]}, monitor reports {actual}")
    return f"Confirmed {action} input {actual}"


def main(args):
    if os.geteuid() or os.uname().sysname != "FreeBSD":
        raise ValueError("Requires root on the Adamantium host")
    if len(args) != 2:
        raise ValueError("Use monitor identify iicN or monitor VM status|host|guest")
    name, action = args
    if name == "identify" and BUS.fullmatch(action):
        with locked(action) as device:
            print(fingerprint(device))
        return
    profile = config(name)
    with locked(profile["bus"]) as device:
        print(switch(device, profile, action))


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"Monitor control failed. {error}")
