# SPDX-License-Identifier: BSD-2-Clause
"""Submit a Vulkan transfer through the Venus wire protocol and read it back."""

import mmap
import os
import struct
import time


def run_vulkan(command, retire, reply_stream, display, gpu_scanout=False):
    """The caller owns the Venus context and mapped command/reply resource 22."""
    def pack(fmt, *values):
        return struct.pack("<" + fmt, *values)

    def structure(stype, fields=b"", next_structure=None):
        return pack("IQ", stype, int(next_structure is not None)) + (
            next_structure or b"") + fields

    def submit(stream, ring=0, asynchronous=False):
        token = command(0x207, pack("II", len(stream), 0) + stream,
                        context=3, ring=ring, asynchronous=asynchronous)
        if asynchronous:
            retire({token})

    def call(op, args, *, result=True, reply=True, ring=0):
        # Venus EXT_command_serialization uses 32-bit opcodes, 64-bit
        # pointer-presence/array counts and opaque guest object IDs.
        if reply:
            reply_stream[:] = b"\xff" * len(reply_stream)
            seek = pack("IIQ", 179, 0, 0)  # vkSeekReplyCommandStreamMESA
        else:
            seek = b""
        submit(seek + pack("II", op, int(reply)) + args, ring, ring != 0)
        if not reply:
            return b""
        assert struct.unpack_from("<I", reply_stream)[0] == op, (op, bytes(reply_stream[:16]))
        if result:
            status = struct.unpack_from("<i", reply_stream, 4)[0]
            assert status == 0, (op, status)
        return bytes(reply_stream[8 if result else 4:])

    # vkSetReplyCommandStreamMESA points at a shared command/reply blob.
    submit(pack("IIQIQQ", 178, 0, 1, 22, 0, len(reply_stream)))
    instance, device, queue = 0x101, 0x201, 0x202
    buffer, memory, pool, cmdbuf = 0x301, 0x302, 0x303, 0x304
    app_info = structure(0, pack("QIQII", 0, 0, 0, 0, (1 << 22) | (2 << 12)))
    instance_info = structure(1, pack("IQ", 0, 1) + app_info + pack("IQIQ", 0, 0, 0, 0))
    assert struct.unpack_from("<QQ", call(0, pack("Q", 1) + instance_info +
                              pack("QQQ", 0, 1, instance))) == (1, instance)

    # Enumerate devices twice to supply the corresponding guest handle IDs.
    count_reply = call(2, pack("QQIQ", instance, 1, 0, 0))
    present, count = struct.unpack_from("<QI", count_reply)
    assert present == 1 and 0 < count <= 32
    physical_ids = list(range(0x110, 0x110 + count))
    reply = call(2, pack("QQIQ", instance, 1, count, count) + pack(f"{count}Q", *physical_ids))
    assert struct.unpack_from("<QI", reply) == (1, count)
    assert struct.unpack_from(f"<{count}Q", reply, 20) == tuple(physical_ids)

    devices = []
    for physical_id in physical_ids:
        properties = call(6, pack("QQ", physical_id, 1), result=False)
        present, _, _, vendor, product, kind, name_size = struct.unpack_from("<Q5IQ", properties)
        assert present == 1 and name_size == 256
        name = properties[36:36 + name_size].split(b"\0", 1)[0].decode(errors="replace")
        devices.append((kind, physical_id, vendor, product, name))
    kind, physical, vendor, product, name = max(devices, key=lambda d: {2: 4, 1: 3, 3: 2, 4: 1}.get(d[0], 0))
    print(f"Venus Vulkan device: {name} ({vendor:04x}:{product:04x}, type {kind})")
    reply = call(7, pack("QQIQ", physical, 1, 0, 0), result=False)
    present, families = struct.unpack_from("<QI", reply)
    assert present == 1 and 0 < families <= 64
    reply = call(7, pack("QQIQ", physical, 1, families, families), result=False)
    assert struct.unpack_from("<QIQ", reply) == (1, families, families)
    queue_family = next(i for i in range(families)
                        if (struct.unpack_from("<I", reply, 20 + i * 24)[0] & 7) != 0)

    # vkCreateDevice, vkGetDeviceQueue2 with the Venus queue timeline extension.
    queue_info = structure(2, pack("IIIQf", 0, queue_family, 1, 1, 1.0))
    device_info = structure(3, pack("IIQ", 0, 1, 1) + queue_info +
                            pack("IQIQQ", 0, 0, 0, 0, 0))
    assert struct.unpack_from("<QQ", call(11, pack("QQ", physical, 1) + device_info +
                              pack("QQQ", 0, 1, device))) == (1, device)
    timeline = structure(1000384005, pack("I", 1))
    queue_info = structure(1000145003, pack("III", 0, queue_family, 0), timeline)
    assert struct.unpack_from("<QQ", call(155, pack("QQ", device, 1) + queue_info +
                              pack("QQ", 1, queue), result=False)) == (1, queue)

    # Create a transfer-destination buffer and allocate coherent host-visible
    # Vulkan memory according to the physical device's memory requirements.
    width, height = 32, 32
    length = width * height * 4
    buffer_info = structure(12, pack("IQIIIQ", 0, length, 2, 0, 0, 0))
    assert struct.unpack_from("<QQ", call(50, pack("QQ", device, 1) + buffer_info +
                              pack("QQQ", 0, 1, buffer))) == (1, buffer)
    present, size, alignment, mask = struct.unpack_from(
        "<QQQI", call(30, pack("QQQ", device, buffer, 1), result=False))
    assert present == 1 and size >= length and alignment > 0
    reply = call(8, pack("4Q", physical, 1, 32, 16), result=False)
    present, types, slots = struct.unpack_from("<QIQ", reply)
    assert present == 1 and 0 < types <= 32 and slots == 32
    candidates = [(i, struct.unpack_from("<I", reply, 20 + i * 8)[0])
                  for i in range(types) if mask & (1 << i)]
    coherent = [(i, flags) for i, flags in candidates if flags & 6 == 6]
    assert coherent, "Vulkan device has no compatible coherent host-visible memory"
    memory_type = max(coherent, key=lambda candidate: candidate[1] & 1)[0]
    allocation = (size + mmap.PAGESIZE - 1) & ~(mmap.PAGESIZE - 1)
    allocation_info = structure(5, pack("QI", allocation, memory_type))
    assert struct.unpack_from("<QQ", call(21, pack("QQ", device, 1) + allocation_info +
                              pack("QQQ", 0, 1, memory))) == (1, memory)
    call(28, pack("4Q", device, buffer, memory, 0))  # vkBindBufferMemory

    # Map the actual Vulkan allocation through the renderer's shared mapping.
    command(0x10c, pack("4I2Q", 23, 2, 1, 0, memory, allocation), context=3, ring=0)
    _, actual, fd_type, value = command(0x208, pack("IIQ", 23, 0, 0), context=3, ring=0,
                                         expect=0x1106, mapping=True)
    export_names = {1: "DMA-BUF", 3: "shared memory", 4: "renderer-owned mapping"}
    print(f"Venus Vulkan memory export: {export_names[fd_type]}")
    direct_mapping = None
    if fd_type != 4:
        try:
            direct_mapping = mmap.mmap(value, allocation, flags=mmap.MAP_SHARED,
                                       prot=mmap.PROT_READ | mmap.PROT_WRITE)
        except OSError:
            # Opaque or otherwise non-mappable exports use the renderer path.
            print("The export requires mapping in the renderer")
        finally:
            os.close(value)
        command(0x209, pack("II", 23, 0), context=3, ring=0)
        _, actual, address = command(0x208, pack("IIQ", 23, 0, 0), context=3, ring=0,
                                      expect=0x1106, remote=True)
    else:
        address = value
    assert actual == allocation and address > 0

    # Record vkCmdFillBuffer and a transfer-to-host barrier. The response to
    # vkQueueSubmit and the context fence must both retire on the real queue.
    pool_info = structure(39, pack("II", 0, queue_family))
    call(85, pack("QQ", device, 1) + pool_info + pack("QQQ", 0, 1, pool))
    command_info = structure(40, pack("QII", pool, 0, 1))
    call(88, pack("QQ", device, 1) + command_info + pack("QQ", 1, cmdbuf))
    call(90, pack("QQ", cmdbuf, 1) + structure(42, pack("IQ", 1, 0)))
    pattern = 0xff563412
    call(118, pack("4QI", cmdbuf, buffer, 0, length, pattern), reply=False)
    barrier = structure(46, pack("II", 0x1000, 0x2000))
    call(126, pack("Q4IQ", cmdbuf, 0x1000, 0x4000, 0, 1, 1) + barrier +
         pack("IQIQ", 0, 0, 0, 0), reply=False)
    call(91, pack("Q", cmdbuf))
    submit_info = structure(4, pack("IQQIQQIQ", 0, 0, 0, 1, 1, cmdbuf, 0, 0))
    call(18, pack("QIQ", queue, 1, 1) + submit_info + pack("Q", 0), ring=1)
    expected = pack("I", pattern) * (length // 4)
    if direct_mapping is not None:
        try:
            assert direct_mapping[:length] == expected
            print("Direct exported Vulkan memory contains the GPU transfer")
        finally:
            direct_mapping.close()

    # The display path reads the same memory object the GPU filled above.
    command(0x10d, pack("18I", 0, 0, width, height, 0, 23, width, height, 2, 0,
                         width * 4, 0, 0, 0, 0, 0, 0, 0), context=3, ring=0)
    command(0x104, pack("6I", 0, 0, width, height, 23, 0), context=3, ring=0)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        published = struct.unpack_from("<Q", display, 16)[0]
        span = ((len(display) - 4096) // 2) & ~63
        slot = 4096 + (published & 1) * span
        stamp, _, w, h = struct.unpack_from("<QQII", display, slot)
        if published and stamp == published * 2 and (w, h) == (width, height):
            if display[slot + 64:slot + 64 + length] == expected:
                break
        time.sleep(.005)
    else:
        raise AssertionError("Vulkan GPU writes never appeared in the shared scanout")

    command(0x209, pack("II", 23, 0), context=3, ring=0)
    command(0x102, pack("II", 23, 0), context=3, ring=0)
    if gpu_scanout:
        # Request cross-device DMA-BUF storage in device-local memory.
        # The scanout is deliberately non-mappable and has two distinct row
        # colors. Verify cropped readback and replacement of the current image.
        gpu_buffer, gpu_memory, gpu_cmd = 0x310, 0x311, 0x312
        export = structure(1000072000, pack("I", 0x200))
        info = structure(12, pack("IQIIIQ", 0, length, 2, 0, 0, 0), export)
        assert struct.unpack_from("<QQ", call(50, pack("QQ", device, 1) + info +
                                  pack("QQQ", 0, 1, gpu_buffer))) == (1, gpu_buffer)
        present, size, _, mask = struct.unpack_from(
            "<QQQI", call(30, pack("QQQ", device, gpu_buffer, 1), result=False))
        assert present == 1 and size >= length
        local = [i for i in range(types) if mask & (1 << i) and
                 struct.unpack_from("<I", reply, 20 + i * 8)[0] & 3 == 1]
        assert local, "No non-host-visible device-local memory type"
        export = structure(1000072002, pack("I", 0x200))
        info = structure(5, pack("QI", size, local[0]), export)
        assert struct.unpack_from("<QQ", call(21, pack("QQ", device, 1) + info +
                                  pack("QQQ", 0, 1, gpu_memory))) == (1, gpu_memory)
        call(28, pack("4Q", device, gpu_buffer, gpu_memory, 0))
        command(0x10c, pack("4I2Q", 24, 2, 6, 0, gpu_memory, size), context=3, ring=0)
        command(0x208, pack("IIQ", 24, 0, 0), context=3, ring=0, expect=0x1205)
        call(88, pack("QQ", device, 1) + command_info + pack("QQ", 1, gpu_cmd))
        call(90, pack("QQ", gpu_cmd, 1) + structure(42, pack("IQ", 1, 0)))
        colors = (0xff3496e2, 0xffdb4621)
        for half, color in enumerate(colors):
            call(118, pack("4QI", gpu_cmd, gpu_buffer, half * length // 2,
                           length // 2, color), reply=False)
        barrier = structure(44, pack("4I3Q", 0x1000, 0, queue_family, 0xfffffffe,
                                     gpu_buffer, 0, length))
        call(126, pack("Q4IQ", gpu_cmd, 0x1000, 0x10000, 0, 0, 0) +
             pack("IQ", 1, 1) + barrier + pack("IQ", 0, 0), reply=False)
        call(91, pack("Q", gpu_cmd))
        info = structure(4, pack("IQQIQQIQ", 0, 0, 0, 1, 1, gpu_cmd, 0, 0))
        call(18, pack("QIQ", queue, 1, 1) + info + pack("Q", 0), ring=1)
        for x, y, w, h in ((0, 0, width, height), (5, 13, 17, 7)):
            previous = struct.unpack_from("<Q", display, 16)[0]
            command(0x10d, pack("18I", x, y, w, h, 0, 24, width, height, 1, 0,
                                 width * 4, 0, 0, 0, 0, 0, 0, 0), context=3, ring=0)
            command(0x104, pack("6I", x, y, w, h, 24, 0), context=3, ring=0)
            expected = b"".join(pack("I", colors[row >= height // 2]) * w
                                for row in range(y, y + h))
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                published = struct.unpack_from("<Q", display, 16)[0]
                span = ((len(display) - 4096) // 2) & ~63
                slot = 4096 + (published & 1) * span
                stamp, _, sw, sh = struct.unpack_from("<QQII", display, slot)
                if published != previous and stamp == published * 2 and (sw, sh) == (w, h):
                    actual = display[slot + 64:slot + 64 + w * h * 4]
                    assert actual == expected, (actual[:16].hex(), expected[:16].hex())
                    break
                time.sleep(.005)
            else:
                raise AssertionError("GPU-only DMA-BUF scanout never published")
        command(0x102, pack("II", 24, 0), context=3, ring=0)
        call(51, pack("3Q", device, gpu_buffer, 0), reply=False)
        call(22, pack("3Q", device, gpu_memory, 0), reply=False)
        print("Venus non-mappable device-local DMA-BUF, full and cropped GPU scanout passed")
    call(86, pack("3Q", device, pool, 0), reply=False)
    call(51, pack("3Q", device, buffer, 0), reply=False)
    call(22, pack("3Q", device, memory, 0), reply=False)
    call(12, pack("QQ", device, 0), reply=False)
    call(1, pack("QQ", instance, 0), reply=False)
    print("Venus Vulkan allocation, GPU transfer, queue fence and mapped scanout passed")
