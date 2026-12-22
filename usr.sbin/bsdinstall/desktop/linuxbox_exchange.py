#!/usr/local/bin/python3
# SPDX-License-Identifier: BSD-2-Clause
"""One-shot LinuxBox exchange agent. Runs as the normal desktop account."""

import hashlib
import io
import os
from pathlib import Path
import re
import secrets
import select
import stat
import struct
import subprocess
import sys
import time


MAX_FILE = 1024 ** 3
MAX_TEXT = 1024 ** 2
CHUNK = 128 * 1024
HEADER = struct.Struct("!4sQ")


def filename(value):
    if not re.fullmatch(r"[\w][\w. +()-]{0,199}", value) or len(os.fsencode(value)) > 255:
        raise ValueError("Choose a simple filename without path components")
    return value


def send(path, output):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE:
            raise ValueError("Choose a regular file up to 1 GiB")
        output.write(HEADER.pack(b"LBX1", info.st_size))
        digest = hashlib.sha256()
        remaining = info.st_size
        while remaining:
            block = source.read(min(CHUNK, remaining))
            if not block:
                raise ValueError("File was truncated during transfer")
            output.write(block)
            digest.update(block)
            remaining -= len(block)
        if source.read(1) or os.fstat(fd).st_mtime_ns != info.st_mtime_ns:
            raise ValueError("File changed during transfer")
        output.write(digest.digest())
        output.flush()


def receive(stream, path, finish=None):
    header = stream.read(HEADER.size)
    if len(header) != HEADER.size:
        raise ValueError("Missing file header")
    magic, remaining = HEADER.unpack(header)
    if magic != b"LBX1" or remaining > MAX_FILE:
        raise ValueError("Invalid or oversized file")
    # Pin the parent and use a hard link for atomic, no-replace publication.
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    temporary = ".linuxbox-" + secrets.token_hex(16)
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, "wb") as out:
                digest = hashlib.sha256()
                while remaining:
                    block = stream.read(min(CHUNK, remaining))
                    if not block:
                        raise ValueError("Incomplete transfer")
                    out.write(block)
                    digest.update(block)
                    remaining -= len(block)
                if stream.read(32) != digest.digest() or stream.read(1):
                    raise ValueError("File verification failed")
                out.flush()
                os.fsync(fd)
            if finish:
                finish()
            os.link(temporary, path.name, src_dir_fd=directory, dst_dir_fd=directory)
        finally:
            os.unlink(temporary, dir_fd=directory)
    finally:
        os.close(directory)


def text(stream, timeout=15):
    if isinstance(stream, io.BytesIO):
        data = stream.read(MAX_TEXT + 1)
    else:
        # Only used with fresh pipes. A clipboard owner or SSH peer can stall
        # partway through a selection and never close the descriptor.
        fd = stream.fileno()
        deadline = time.monotonic() + timeout
        result = bytearray()
        while len(result) <= MAX_TEXT:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
                raise TimeoutError("Clipboard transfer timed out")
            block = os.read(fd, min(CHUNK, MAX_TEXT + 1 - len(result)))
            if not block:
                break
            result.extend(block)
        data = bytes(result)
    if len(data) > MAX_TEXT or b"\x00" in data:
        raise ValueError("Only plain UTF-8 clipboard text up to 1 MiB is supported")
    data.decode("utf-8")
    return data


def clipboard(write, display=None):
    env = os.environ.copy()
    if display is not None:
        if re.fullmatch(r"wayland-\d{1,4}", display):
            env["WAYLAND_DISPLAY"] = display
            env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
        elif re.fullmatch(r":\d{1,4}(?:\.\d{1,2})?", display):
            env.pop("WAYLAND_DISPLAY", None)
            env["DISPLAY"] = display
        else:
            raise ValueError("Specify a local guest display such as wayland-0 or :0")
    if env.get("WAYLAND_DISPLAY"):
        args = (["wl-copy", "--type", "text/plain;charset=utf-8"] if write else
                ["wl-paste", "--type", "text", "--no-newline"])
    elif env.get("DISPLAY"):
        args = ["xclip", "-selection", "clipboard", "-target", "UTF8_STRING", "-in" if write else "-out"]
    else:
        raise ValueError("No local Wayland or X11 session")
    return args, env


def paste(display=None):
    args, env = clipboard(False, display)
    with subprocess.Popen(args, stdout=subprocess.PIPE, env=env) as proc:
        try:
            data = text(proc.stdout)
            if proc.wait(timeout=10):
                raise ValueError("Clipboard read failed")
            return data
        finally:
            if proc.poll() is None:
                proc.kill()


def copy(data, display=None):
    args, env = clipboard(True, display)
    # The selection owner can outlive SSH. It must not retain the channel.
    subprocess.run(args, input=data, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   env=env, timeout=10, check=True)


def agent(action, value):
    if os.geteuid() == 0:
        raise ValueError("Exchange requires an unprivileged guest account")
    if action in ("put", "get"):
        folder = Path.home() / "LinuxBox"
        folder.mkdir(mode=0o700, exist_ok=True)
        directory = os.open(folder, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
        try:
            info = os.fstat(directory)
            if info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError("~/LinuxBox must be private to your guest account")
            os.fchdir(directory)
        finally:
            os.close(directory)
        path = Path(filename(value))
        if action == "put":
            receive(sys.stdin.buffer, path)
        else:
            send(path, sys.stdout.buffer)
    elif action == "copy":
        copy(text(sys.stdin.buffer), value)
    elif action == "paste":
        sys.stdout.buffer.write(paste(value))
    else:
        raise ValueError("Invalid exchange action")


if __name__ == "__main__":
    try:
        agent(*sys.argv[1:])
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"LinuxBox guest: {exc}")
