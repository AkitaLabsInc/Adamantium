#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Measure UDP request/reply latency only across the isolated bhyve test TAP."""
import math
from pathlib import Path
import socket
import sys
import time

HOST = ("192.0.2.1", 46167)
GUEST = "192.0.2.2"
WARMUP = 64
COUNT = 512


def server():
    if not Path("/root/workstation-iso-test").is_file():
        sys.exit("Run inside the disposable FreeBSD workstation")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(240)
        sock.bind(HOST)
        # Bound both lifetime and packet size. The guest changes its source
        # port to exercise steering and always expects a byte-exact reply.
        for _ in range(2 * (WARMUP + COUNT)):
            payload, peer = sock.recvfrom(129)
            if peer[0] != GUEST or len(payload) != 128:
                raise ValueError("unexpected test packet")
            sock.sendto(payload, peer)
    print("UDP echo server CPU (ns)", time.process_time_ns(), flush=True)


def client():
    sockets = []
    try:
        for _ in range(8):
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sockets.append(sock)
            sock.settimeout(2)
            sock.bind((GUEST, 0))
            sock.connect(HOST)
        for profile in ("continuous", "idle"):
            samples = []
            for seq in range(WARMUP + COUNT):
                if profile == "idle":
                    time.sleep(.002)
                sock = sockets[seq % len(sockets)]
                payload = f"{profile}-{seq}".encode().ljust(128, b".")
                start = time.monotonic_ns()
                sock.send(payload)
                reply = sock.recv(129)
                elapsed = time.monotonic_ns() - start
                if reply != payload:
                    raise ValueError("UDP payload mismatch")
                if seq >= WARMUP:
                    samples.append(elapsed)
            samples.sort()
            print("TAP_RTT_NS", profile, COUNT,
                  *(samples[math.ceil(COUNT * p / 100) - 1] for p in (50, 95, 99)), flush=True)
    finally:
        for sock in sockets:
            sock.close()


if __name__ == "__main__":
    if sys.argv[1:] == ["server"]:
        server()
    elif sys.argv[1:] == ["client"]:
        client()
    else:
        sys.exit("expected server or client")
