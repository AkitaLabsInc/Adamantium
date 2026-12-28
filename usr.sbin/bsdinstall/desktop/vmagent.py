#!/usr/local/bin/python3
# SPDX-License-Identifier: BSD-2-Clause
"""Restricted host-side QEMU guest-agent client for managed bhyve profiles."""

import fcntl
import json
import os
from pathlib import Path
import re
import stat
import sys
import time

VIEW_ROOT = Path("/var/run/bhyve-view")
VMM_ROOT = Path("/dev/vmm")
MAX_MESSAGE = 1024 * 1024
NAME = re.compile(r"[a-zA-Z0-9_.][a-zA-Z0-9_.-]*\Z")
ACTIONS = ("ping", "info", "shutdown", "reboot")


class AgentError(Exception):
    pass


def valid_name(name):
    return bool(NAME.fullmatch(name)) and name not in (".", "..")


def read_state(path):
    """Read key/value metadata without interpreting it as shell code."""
    values = {}
    with path.open(encoding="utf-8") as file:
        for line in file:
            if line.startswith("#"):
                continue
            key, sep, value = line.rstrip("\n").partition("=")
            if sep:
                values[key] = value
    return values


class GuestAgent:
    def __init__(self, transport):
        self.transport = transport
        self.buffer = bytearray()

    def send(self, command, arguments=None, sync=False):
        request = {"execute": command}
        if arguments is not None:
            request["arguments"] = arguments
        payload = json.dumps(request, separators=(",", ":")).encode() + b"\n"
        self.transport.settimeout(5)
        self.transport.sendall((b"\xff" if sync else b"") + payload)

    def receive(self, deadline, newline=True):
        delimiter = b"\n" if newline else b"\xff"
        while True:
            index = self.buffer.find(delimiter)
            if index >= 0:
                result = bytes(self.buffer[:index])
                del self.buffer[:index + 1]
                return result
            if len(self.buffer) >= MAX_MESSAGE:
                raise AgentError("Guest agent response exceeds the size limit")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Guest agent response timed out")
            self.transport.settimeout(remaining)
            data = self.transport.recv(min(65536, MAX_MESSAGE - len(self.buffer)))
            if not data:
                raise EOFError("Guest agent disconnected")
            self.buffer.extend(data)

    def reply(self, deadline):
        try:
            result = json.loads(self.receive(deadline))
        except (ValueError, UnicodeError) as exc:
            raise AgentError("Invalid guest agent response") from exc
        if not isinstance(result, dict):
            raise AgentError("Invalid guest agent response")
        return result

    def synchronize(self):
        import secrets

        # Discard responses from a previous connection to the virtio port.
        # The nonce distinguishes a stale delimited reply from this request.
        nonce = secrets.randbits(63)
        self.send("guest-sync-delimited", {"id": nonce}, sync=True)
        deadline = time.monotonic() + 5
        while True:
            self.receive(deadline, newline=False)
            raw = self.receive(deadline).rsplit(b"\xff", 1)[-1]
            try:
                result = json.loads(raw)
            except (ValueError, UnicodeError):
                continue
            if isinstance(result, dict) and result.get("return") == nonce:
                return

    def command(self, command, arguments=None):
        self.send(command, arguments)
        result = self.reply(time.monotonic() + 5)
        if "error" in result:
            error = result["error"]
            raise AgentError(str(error.get("desc", error) if isinstance(error, dict) else error))
        if "return" not in result:
            raise AgentError("Guest agent did not return a result")
        return result["return"]

    def shutdown(self, mode):
        self.send("guest-shutdown", {"mode": mode})
        # A successful guest-shutdown has no response. A prompt error is
        # actionable. Completion is observed through the host VM state.
        try:
            result = self.reply(time.monotonic() + 2)
        except (TimeoutError, EOFError):
            return {"requested": mode}
        if "error" in result:
            error = result["error"]
            raise AgentError(str(error.get("desc", error) if isinstance(error, dict) else error))
        return {"requested": mode}

    def info(self):
        info = self.command("guest-info")
        if not isinstance(info, dict):
            raise AgentError("Invalid guest-info response")
        result = {"version": info.get("version", "unknown")}
        commands = info.get("supported_commands")
        if not isinstance(commands, list):
            raise AgentError("Invalid guest command list")
        enabled = {item["name"] for item in commands
                   if isinstance(item, dict) and isinstance(item.get("name"), str)
                   and item.get("enabled")}
        for key, command in (
            ("os", "guest-get-osinfo"),
            ("hostname", "guest-get-host-name"),
            ("interfaces", "guest-network-get-interfaces"),
            ("vcpus", "guest-get-vcpus"),
            ("load", "guest-get-load"),
        ):
            if command in enabled:
                try:
                    result[key] = self.command(command)
                except AgentError as exc:
                    result[key + "_error"] = str(exc)
        return result


def run_action(name, action):
    import socket

    directory = VIEW_ROOT / name
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        raise AgentError("Untrusted guest-agent directory")
    path = directory / "state"
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        raise AgentError("Untrusted guest-agent state")
    state = read_state(path)
    if (state.get("vm") != name or state.get("phase") != "running"
            or state.get("agent") != "managed" or not (VMM_ROOT / name).exists()):
        raise AgentError("A running managed guest-agent port is required")
    endpoint = directory / "agent.sock"
    identity = endpoint.lstat()
    if (not stat.S_ISSOCK(identity.st_mode) or identity.st_uid != 0
            or stat.S_IMODE(identity.st_mode) & 0o077):
        raise AgentError("Guest agent socket must be accessible only to root")

    fd = os.open(directory / "agent.lock",
                 os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as transport:
            transport.settimeout(5)
            transport.connect(str(endpoint))
            agent = GuestAgent(transport)
            agent.synchronize()
            if action == "ping":
                agent.command("guest-ping")
                return {"ready": True}
            if action == "info":
                return agent.info()
            return agent.shutdown("powerdown" if action == "shutdown" else "reboot")
    finally:
        os.close(fd)


def main():
    if len(sys.argv) != 3 or not valid_name(sys.argv[1]) or sys.argv[2] not in ACTIONS:
        print("usage: vmagent vm-name ping|info|shutdown|reboot", file=sys.stderr)
        return 1
    if os.geteuid() != 0:
        print("vmagent: administrator privileges are required", file=sys.stderr)
        return 1
    try:
        print(json.dumps(run_action(sys.argv[1], sys.argv[2]), ensure_ascii=True))
    except (OSError, EOFError, AgentError, ValueError) as exc:
        print(f"vmagent: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
