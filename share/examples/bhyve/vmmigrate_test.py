#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Measure one established TCP stream and a guest file across migration.

Use on a trusted, isolated lab network. Start the observer on a separate
machine, then the guest. Migrate after the first heartbeat. This test
neither initiates migration nor authenticates its peer.
"""

import argparse
import ipaddress
import os
import socket
import struct
import sys
import tempfile
import time


INTERVAL = 0.25
MAX_SECONDS = 3600
FRAME = struct.Struct("!cQ")


def receive(conn, timeout):
    """Bound the entire frame, including fragmented TCP reads."""
    deadline = time.monotonic() + timeout
    data = bytearray()
    while len(data) < FRAME.size:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("incomplete heartbeat")
        conn.settimeout(remaining)
        chunk = conn.recv(FRAME.size - len(data))
        if not chunk:
            raise ConnectionError("stream closed before completion")
        data.extend(chunk)
    conn.settimeout(timeout)
    return FRAME.unpack(data)


def observe(listener, duration, max_gap, timeout):
    listener.settimeout(timeout)
    conn, peer = listener.accept()
    listener.close()  # One connection only. Never reconnect after a drop.
    with conn:
        count = 0
        longest = 0.0
        while True:
            kind, seq = receive(conn, timeout)
            now = time.monotonic()
            count += 1
            if kind != b"H" or seq != count:
                raise ValueError(f"expected heartbeat {count}, received {kind!r} {seq}")
            if count == 1:
                started = now
                print(f"First heartbeat from {peer[0]}. Start migration now.", flush=True)
            else:
                longest = max(longest, now - previous)
                if longest > max_gap:
                    raise ValueError(f"max_gap={longest:.3f}s exceeds {max_gap:g}s")
            previous = now
            if now - started >= duration:
                conn.sendall(FRAME.pack(b"D", seq))
                if receive(conn, timeout) != (b"F", seq):
                    raise ValueError("missing final file verification")
                conn.sendall(FRAME.pack(b"F", seq))
                return f"heartbeats={count} elapsed={now-started:.3f}s max_gap={longest:.3f}s"
            conn.sendall(FRAME.pack(b"A", seq))


def check_file(path, expected):
    with open(path, "rb") as stream:
        if stream.read(len(expected) + 1) != expected:
            raise ValueError("guest file contents changed")


def guest(conn, directory, timeout):
    # Keep a descriptor open across the move, and reopen the path to verify
    # each previously acknowledged record before replacing it.
    token = os.urandom(32)
    deadline = time.monotonic() + MAX_SECONDS + timeout
    seq = 0
    conn.settimeout(timeout)
    fd, path = tempfile.mkstemp(dir=directory, prefix="vmmigrate-")
    try:
        with os.fdopen(fd, "wb") as stream:
            while True:
                if time.monotonic() >= deadline:
                    raise TimeoutError("observer did not finish")
                if seq:
                    check_file(path, record)
                seq += 1
                message = FRAME.pack(b"H", seq)
                record = token + message
                stream.seek(0)
                stream.write(record)
                stream.flush()
                os.fsync(stream.fileno())
                conn.sendall(message)
                kind, number = receive(conn, timeout)
                if number != seq or kind not in (b"A", b"D") or (seq == 1 and kind == b"D"):
                    raise ValueError(f"invalid acknowledgement for heartbeat {seq}")
                if kind == b"D":
                    check_file(path, record)
                    break
                time.sleep(INTERVAL)
    finally:
        os.unlink(path)
    conn.sendall(FRAME.pack(b"F", seq))
    if receive(conn, timeout) != (b"F", seq):
        raise ValueError("missing final observer acknowledgement")
    return f"heartbeats={seq} guest file verified and removed"


def address(value):
    ip = ipaddress.IPv4Address(value)
    if ip.is_unspecified or ip.is_multicast or str(ip) == "255.255.255.255":
        raise argparse.ArgumentTypeError("choose one specific unicast IPv4 address")
    return str(ip)


def seconds(value):
    value = float(value)
    if not 0 < value <= MAX_SECONDS:
        raise argparse.ArgumentTypeError(f"seconds must be positive and at most {MAX_SECONDS}")
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    roles = parser.add_subparsers(dest="role", required=True)
    server = roles.add_parser("observer")
    server.add_argument("--bind", type=address, required=True, help="observer's lab IPv4 address")
    server.add_argument("--duration", type=seconds, default=180, help="seconds from first heartbeat")
    server.add_argument("--max-gap", type=seconds, default=45, help="maximum heartbeat gap in seconds")
    client = roles.add_parser("guest")
    client.add_argument("--observer", type=address, required=True, help="observer's lab IPv4 address")
    client.add_argument("--directory", required=True, help="existing guest directory on the disk under test")
    for role in (server, client):
        role.add_argument("--port", type=int, required=True)
        role.add_argument("--timeout", type=seconds, default=60, help="socket timeout in seconds")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(args.timeout)
            if args.role == "observer":
                sock.bind((args.bind, args.port))
                sock.listen(1)
                print(f"Listening on {args.bind}:{args.port}", flush=True)
                result = observe(sock, args.duration, args.max_gap, args.timeout)
            else:
                sock.connect((args.observer, args.port))
                result = guest(sock, args.directory, args.timeout)
    except (OSError, ValueError) as error:
        print(f"FAIL {error}", file=sys.stderr)
        return 1
    print(f"PASS {result}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
