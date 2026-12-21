#!/usr/local/bin/python3
# SPDX-License-Identifier: BSD-2-Clause
"""Exercise the renderer's real VirtIO command, fence and scanout protocol."""

import argparse
import array
import fcntl
import mmap
import os
import signal
import socket
import struct
import tempfile
import time

INPUT = 16 * 1024 ** 2
OUTPUT = 64 * 1024
REGION = 1024 ** 2
MEMORY = 16 * 1024 ** 2
HEADER = struct.Struct("<IIQIB3x")
REPLY = struct.Struct("<QIIiIQIIQ")
MAX_PENDING = 64


def run(helper, render_node, venus=False, venus_vulkan=False, gpu_scanout=False):
    with (tempfile.TemporaryFile() as memory,
          tempfile.TemporaryFile() as stage_file,
          tempfile.TemporaryFile() as scanout_file,
          open(render_node, "r+b", buffering=0) as drm):
        memory.truncate(MEMORY)
        stage_file.truncate(INPUT + OUTPUT)
        scanout_file.truncate(REGION)
        with (mmap.mmap(memory.fileno(), MEMORY) as guest,
              mmap.mmap(stage_file.fileno(), INPUT + OUTPUT) as stage,
              mmap.mmap(scanout_file.fileno(), REGION) as display):
            parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            parent.settimeout(12)
            descriptors = [child.fileno(), memory.fileno(), stage_file.fileno(),
                           scanout_file.fileno(), drm.fileno()]
            passed = [fcntl.fcntl(fd, fcntl.F_DUPFD_CLOEXEC, 16) for fd in descriptors]
            pid = os.fork()
            if pid == 0:
                for index, fd in enumerate(passed):
                    os.dup2(fd, index + 3, inheritable=True)
                os.closerange(8, 65536)
                os.execve(helper, [helper], {
                    "PATH": "/usr/bin:/bin", "HOME": "/var/empty",
                    "EGL_PLATFORM": "surfaceless", "MESA_SHADER_CACHE_DISABLE": "true",
                    "ASAN_OPTIONS": "detect_leaks=0",
                })
            child.close()
            for fd in passed:
                os.close(fd)
            try:
                init = struct.pack("<6I2Q", 5, 1, 64, 64, 120, 12 if venus else 0,
                                   REGION, 64 * 1024 ** 2)
                init += struct.pack("<2Q", 0, MEMORY) + bytes(15 * 16)
                parent.sendall(init)
                seq, length, capsets, error, features, size, fd_type, reserved, address = REPLY.unpack(
                    parent.recv(REPLY.size))
                assert (seq, length, error, size, fd_type, reserved, address) == (0, 0, 0, 0, 0, 0, 0)
                assert 1 <= capsets <= (3 if venus else 2)
                assert not venus or features & 15 == 15
                sequence = 0

                def command(kind, payload=b"", context=0, fence=True, expect=0x1100,
                            queue=0, ring=None, negotiated=features & 3, export=False,
                            asynchronous=False, remote=False, mapping=False):
                    nonlocal sequence
                    sequence += 1
                    flags = int(fence) | (2 if ring is not None else 0)
                    request = HEADER.pack(kind, flags, sequence, context, ring or 0) + payload
                    stage[:len(request)] = request
                    parent.sendall(struct.pack("<Q6I", sequence, 3 if asynchronous else 1,
                                               len(request), OUTPUT,
                                               queue, negotiated | (8 if remote else 0), 0))
                    packet, ancillary, recv_flags, _ = parent.recvmsg(
                        REPLY.size, socket.CMSG_SPACE(array.array("i").itemsize))
                    reply_seq, length, _, error, _, size, fd_type, pending, address = REPLY.unpack(packet)
                    assert reply_seq == sequence and error == 0
                    assert pending == int(asynchronous), (hex(kind), pending, asynchronous)
                    assert not recv_flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC)
                    reply = bytes(stage[INPUT:INPUT + length])
                    response_type, rsp_flags, fence_id, rsp_context, rsp_ring = HEADER.unpack_from(reply)
                    assert response_type == expect, (hex(kind), hex(response_type), hex(expect))
                    assert (rsp_flags, fence_id) == (flags, sequence if fence else 0)
                    if ring is not None:
                        assert (rsp_context, rsp_ring) == (context, ring)
                    if mapping and fd_type == 4:
                        assert not ancillary and size > 0
                        assert address > 0 and address % mmap.PAGESIZE == 0
                        return reply[HEADER.size:], size, fd_type, address
                    if export or mapping:
                        assert len(ancillary) == 1 and size > 0 and fd_type in (1, 3) and address == 0
                        level, msg_type, raw = ancillary[0]
                        assert (level, msg_type) == (socket.SOL_SOCKET, socket.SCM_RIGHTS)
                        fds = array.array("i")
                        fds.frombytes(raw)
                        assert len(fds) == 1
                        if mapping:
                            return reply[HEADER.size:], size, fd_type, fds[0]
                        return reply[HEADER.size:], size, fds[0]
                    if remote:
                        assert not ancillary and size > 0 and fd_type == 4
                        assert address > 0 and address % mmap.PAGESIZE == 0
                        return reply[HEADER.size:], size, address
                    assert not ancillary and size == fd_type == address == 0
                    if asynchronous:
                        return sequence
                    return reply[HEADER.size:]

                def poll_fences():
                    nonlocal sequence
                    sequence += 1
                    parent.sendall(struct.pack("<Q6I", sequence, 4, 0, MAX_PENDING * 8,
                                               0, 0, 0))
                    seq, length, caps, error, feat, size, fd_type, pending, address = REPLY.unpack(
                        parent.recv(REPLY.size))
                    assert (seq, caps, error, feat, size, fd_type, pending, address) == (
                        sequence, 0, 0, 0, 0, 0, 0, 0)
                    assert length % 8 == 0 and length <= MAX_PENDING * 8
                    tokens = struct.unpack_from(f"<{length // 8}Q", stage, INPUT)
                    assert len(set(tokens)) == len(tokens)
                    return set(tokens)

                def retire(tokens):
                    deadline = time.monotonic() + 5
                    while tokens and time.monotonic() < deadline:
                        completed = poll_fences()
                        assert completed <= tokens
                        tokens -= completed
                        if tokens:
                            time.sleep(.00025)
                    assert not tokens, f"unretired fences: {tokens}"
                    assert not poll_fences()

                ids = set()
                for index in range(capsets):
                    info = command(0x108, struct.pack("<II", index, 0), expect=0x1102)
                    cap, version, size, _ = struct.unpack("<4I", info)
                    data = command(0x109, struct.pack("<II", cap, version), expect=0x1103)
                    assert len(data) == size and any(data)
                    ids.add(cap)
                assert 1 in ids or 2 in ids
                assert (4 in ids) == venus

                command(0x200, struct.pack("<II64s", 4, 0, b"test"), context=1,
                        negotiated=0)
                if features & 1:
                    command(0x200, struct.pack("<II64s", 4, max(ids & {1, 2}), b"test"),
                            context=2, ring=3)
                    command(0x207, struct.pack("<III", 4, 0, 0), context=2, ring=7)
                    # Fill the outstanding window across two contexts before
                    # observing any completion.
                    tokens = {
                        command(0x207, struct.pack("<III", 4, 0, 0),
                                context=1 + i % 2, ring=i % 8, asynchronous=True)
                        for i in range(MAX_PENDING)
                    }
                    assert len(tokens) == MAX_PENDING
                    retire(tokens)
                    token = command(0x207, struct.pack("<III", 4, 0, 0),
                                    context=2, ring=7, asynchronous=True)
                    command(0x201, context=2, ring=3)
                    # Destroy is a barrier but does not lose an unreported fence.
                    retire({token})
                # Resource 1 is a 3D texture with coherent real guest backing.
                command(0x204, struct.pack("<12I", 1, 2, 2, 2 | 8 | (1 << 18),
                                           64, 64, 1, 1, 0, 0, 1, 0), context=1)
                pixels = bytes(channel for y in range(64) for x in range(64)
                               for channel in (x, y, 0x62, 0xff))
                guest[4096:4096 + len(pixels)] = pixels
                command(0x106, struct.pack("<IIQII", 1, 1, 4096, len(pixels), 0))
                command(0x202, struct.pack("<II", 1, 0), context=1)
                transfer = struct.pack("<6IQ4I", 0, 0, 0, 64, 64, 1, 0, 1, 0, 256, 0)
                command(0x205, transfer, context=1)
                # An empty VirGL NOP command buffer must complete its real fence.
                command(0x207, struct.pack("<III", 4, 0, 0), context=1)
                guest[4096:4096 + len(pixels)] = bytes(len(pixels))
                command(0x206, transfer, context=1)
                assert guest[4096:4096 + len(pixels)] == pixels
                command(0x103, struct.pack("<6I", 1, 1, 32, 32, 0, 1))
                command(0x104, struct.pack("<6I", 1, 1, 32, 32, 1, 0))
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    published = struct.unpack_from("<Q", display, 16)[0]
                    if published:
                        span = ((REGION - 4096) // 2) & ~63
                        slot = 4096 + (published & 1) * span
                        stamp, _, w, h = struct.unpack_from("<QQII", display, slot)
                        if stamp == published * 2:
                            assert (w, h) == (32, 32)
                            assert display[slot + 64:slot + 68] == pixels[(64 + 1) * 4:(64 + 2) * 4]
                            break
                    time.sleep(.01)
                else:
                    raise AssertionError("renderer never published its scanout")
                command(0x103, struct.pack("<6I", 0, 0, 0, 0, 0, 0))
                assert struct.unpack_from("<Q", display, 16)[0] == 0
                command(0x203, struct.pack("<II", 1, 0), context=1)
                command(0x201, context=1)
                command(0x102, struct.pack("<II", 1, 0))
                if venus:
                    # A guest-memory blob must use the supplied scatter/gather backing.
                    blob_size = 64 * 64 * 4
                    guest[65536:65536 + blob_size] = pixels
                    blob = struct.pack("<4I2Q", 21, 1, 2, 1, 0, blob_size)
                    entry = struct.pack("<QII", 65536, blob_size, 0)
                    command(0x10c, blob + entry, expect=0x1205, negotiated=1)
                    command(0x10c, blob + struct.pack("<QII", MEMORY, blob_size, 0), expect=0x1205)
                    command(0x10c, blob + entry)
                    scanout = struct.pack("<10I8I", 1, 1, 32, 32, 0, 21, 64, 64, 2, 0,
                                          256, 0, 0, 0, 0, 0, 0, 0)
                    command(0x10d, scanout)
                    command(0x104, struct.pack("<6I", 1, 1, 32, 32, 21, 0))
                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline:
                        published = struct.unpack_from("<Q", display, 16)[0]
                        if published:
                            span = ((REGION - 4096) // 2) & ~63
                            slot = 4096 + (published & 1) * span
                            stamp, _, w, h = struct.unpack_from("<QQII", display, slot)
                            if stamp == published * 2:
                                assert (w, h) == (32, 32)
                                assert display[slot + 64:slot + 68] == pixels[(64 + 1) * 4:(64 + 2) * 4]
                                break
                        time.sleep(.01)
                    else:
                        raise AssertionError("blob scanout never published")
                    command(0x102, struct.pack("<II", 21, 0))
                    command(0x200, struct.pack("<II64s", 5, 4, b"venus"), context=3,
                            fence=False)
                    # Venus blob id zero allocates the renderer's shared command/reply memory.
                    host_blob = struct.pack("<4I2Q", 22, 2, 1, 0, 0, 4096)
                    command(0x10c, host_blob, context=3, ring=0)
                    info, blob_size, exported = command(
                        0x208, struct.pack("<IIQ", 22, 0, 0), context=3,
                        ring=0, expect=0x1106, export=True)
                    assert blob_size == 4096 and struct.unpack("<II", info)[0] == 1
                    try:
                        with mmap.mmap(exported, blob_size, flags=mmap.MAP_SHARED) as blob_view:
                            blob_view[:] = bytes((0x12, 0x34, 0x56, 0xff)) * (blob_size // 4)
                            command(0x209, struct.pack("<II", 22, 0), context=3, ring=0)
                            _, remote_size, address = command(
                                0x208, struct.pack("<IIQ", 22, 0, 0), context=3,
                                ring=0, expect=0x1106, remote=True)
                            assert remote_size == blob_size and address > 0
                            host_scanout = struct.pack("<18I", 0, 0, 32, 32, 0, 22,
                                                       32, 32, 2, 0, 128, 0, 0, 0, 0, 0, 0, 0)
                            command(0x10d, host_scanout, context=3, ring=0)
                            command(0x104, struct.pack("<6I", 0, 0, 32, 32, 22, 0),
                                    context=3, ring=0)
                            deadline = time.monotonic() + 5
                            while time.monotonic() < deadline:
                                published = struct.unpack_from("<Q", display, 16)[0]
                                if published:
                                    span = ((REGION - 4096) // 2) & ~63
                                    slot = 4096 + (published & 1) * span
                                    stamp, _, w, h = struct.unpack_from("<QQII", display, slot)
                                    if stamp == published * 2:
                                        assert (w, h) == (32, 32)
                                        assert display[slot + 64:slot + 68] == blob_view[:4]
                                        break
                                time.sleep(.01)
                            else:
                                raise AssertionError("remote blob scanout never published")
                            # A failed monitor-side import rolls back only the
                            # guest mapping, while the scanout retains its map.
                            sequence += 1
                            struct.pack_into("<I", stage, 0, 22)
                            parent.sendall(struct.pack("<Q6I", sequence, 5, 4, 0, 0, 0, 0))
                            assert REPLY.unpack(parent.recv(REPLY.size)) == (
                                sequence, 0, 0, 0, 0, 0, 0, 0, 0)
                            _, _, again = command(0x208, struct.pack("<IIQ", 22, 0, 0),
                                                 context=3, ring=0, expect=0x1106, remote=True)
                            assert again == address
                            command(0x209, struct.pack("<II", 22, 0), context=3, ring=0)
                            if venus_vulkan:
                                from venus_vulkan_test import run_vulkan
                                run_vulkan(command, retire, blob_view, display, gpu_scanout)
                        command(0x102, struct.pack("<II", 22, 0), context=3, fence=False)
                    finally:
                        os.close(exported)
                    command(0x201, context=3, fence=False)
                if features & 1:
                    command(0x200, struct.pack("<II64s", 4, max(ids & {1, 2}), b"test"),
                            context=5)
                    command(0x207, struct.pack("<III", 4, 0, 0), context=5,
                            ring=0, asynchronous=True)
                sequence += 1
                parent.sendall(struct.pack("<Q6I", sequence, 2, 0, 0, 0, 0, 0))
                assert REPLY.unpack(parent.recv(REPLY.size))[:4] == (sequence, 0, 0, 0)
                assert not poll_fences()
                command(0x200, struct.pack("<II64s", 4, 0, b"test"), context=1)
                command(0x201, context=1)
                print("VirGL capsets, contexts, coherent 3D transfers, asynchronous fences, scanout and reset passed")
                if venus:
                    print("Venus capset, context, guest blob scanout, remote mapping and shared scanout passed")
            finally:
                parent.close()
                deadline = time.monotonic() + 5
                while True:
                    result, status = os.waitpid(pid, os.WNOHANG)
                    if result:
                        break
                    if time.monotonic() >= deadline:
                        os.kill(pid, signal.SIGKILL)
                        _, status = os.waitpid(pid, 0)
                        break
                    time.sleep(.05)
                assert os.waitstatus_to_exitcode(status) == 0, status


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--helper", default="/usr/libexec/bhyve-virgl-renderer")
    parser.add_argument("--render-node", default="/dev/dri/renderD128")
    parser.add_argument("--venus", action="store_true")
    parser.add_argument("--venus-vulkan", action="store_true",
                        help="also allocate Vulkan memory and execute a real GPU transfer")
    parser.add_argument("--venus-gpu-scanout", action="store_true",
                        help="test non-mappable device-local DMA-BUF scanout")
    args = parser.parse_args()
    run(args.helper, args.render_node, args.venus or args.venus_vulkan or args.venus_gpu_scanout,
        args.venus_vulkan or args.venus_gpu_scanout, args.venus_gpu_scanout)
