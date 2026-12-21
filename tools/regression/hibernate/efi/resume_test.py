#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Boot a rebuilt amd64 EFI loader and restore a synthetic image under OVMF."""

import argparse
import hashlib
import os
from pathlib import Path
import re
import selectors
import shutil
import struct
import subprocess
import tempfile
import time
import uuid
import zlib

PAGE = 4096
SECTOR = 512
IMAGE_OFFSET = 65536
EFI_START = 2048
EFI_SECTORS = 64 * 1024 * 1024 // SECTOR
HIBER_START = EFI_START + EFI_SECTORS
DISK_SECTORS = HIBER_START + 32 * 1024 * 1024 // SECTOR + 34
HIBER_OFFSET = HIBER_START * SECTOR


def make_disk(directory, loader):
    disk = directory / "disk.img"
    esp = directory / "esp.img"
    with esp.open("wb") as file:
        file.truncate(EFI_SECTORS * SECTOR)
    subprocess.run(["mkfs.fat", "-F", "32", str(esp)], check=True, stdout=subprocess.DEVNULL)
    subprocess.run(["mmd", "-i", str(esp), "::/EFI", "::/EFI/BOOT"], check=True)
    subprocess.run(["mcopy", "-i", str(esp), str(loader), "::/EFI/BOOT/BOOTX64.EFI"], check=True)
    mbr = bytearray(SECTOR)
    mbr[446:462] = struct.pack("<B3sB3sII", 0, b"\0\2\0", 0xee, b"\xff" * 3,
                               1, DISK_SECTORS - 1)
    mbr[510:] = b"\x55\xaa"
    entries = bytearray(128 * 128)
    partitions = [("c12a7328-f81f-11d2-ba4b-00a0c93ec93b", EFI_START, HIBER_START - 1, "EFI"),
                  ("a4df4cda-cd93-4b4b-9bd7-abe7059a9e37", HIBER_START,
                   DISK_SECTORS - 34, "hibernation")]
    for index, (kind, first, last, label) in enumerate(partitions):
        struct.pack_into("<16s16sQQQ72s", entries, index * 128, uuid.UUID(kind).bytes_le,
                         uuid.uuid4().bytes_le, first, last, 0, label.encode("utf-16-le"))
    disk_id = uuid.uuid4().bytes_le

    def header(lba, other, table):
        h = bytearray(SECTOR)
        struct.pack_into("<8sIIIIQQQQ16sQIII", h, 0, b"EFI PART", 0x10000, 92, 0, 0,
                         lba, other, 34, DISK_SECTORS - 34, disk_id, table, 128, 128,
                         zlib.crc32(entries))
        struct.pack_into("<I", h, 16, zlib.crc32(h[:92]))
        return h

    with disk.open("wb") as file:
        file.truncate(DISK_SECTORS * SECTOR)
        file.write(mbr)
        file.write(header(1, DISK_SECTORS - 1, 2))
        file.write(entries)
        file.seek(EFI_START * SECTOR)
        file.write(esp.read_bytes())
        file.seek((DISK_SECTORS - 33) * SECTOR)
        file.write(entries)
        file.write(header(DISK_SECTORS - 1, 1, DISK_SECTORS - 33))
    return disk


def write_image(disk, code, variant):
    # These physical addresses fit in the 1 GiB OVMF/Q35 test configuration.
    # OVMF commonly uses the low target page for boot services, exercising
    # the second-stage copy in addition to direct restoration.
    root, staged = 0x2000000, 0x900000
    entry = 0xffffffff80200000
    rsp, context = entry + 0x1ff0, entry + 0x2000
    memory = bytearray(6 * PAGE)

    def pte(page, index, value):
        struct.pack_into("<Q", memory, page * PAGE + index * 8, value)

    pte(0, (entry >> 39) & 511, root + PAGE | 3)
    pte(1, (entry >> 30) & 511, root + 2 * PAGE | 3)
    pte(2, (entry >> 21) & 511, root + 3 * PAGE | 3)
    for index, address in enumerate((root + 4 * PAGE, root + 5 * PAGE, staged)):
        pte(3, ((entry >> 12) & 511) + index, address | 3)
    memory[4 * PAGE:4 * PAGE + len(code)] = code
    saved = bytearray(PAGE)
    struct.pack_into("<Q", saved, 0, 0x1234fefebad0abcd)
    ident = b"\x7fELF\x02\x01\x01\x09" + bytes(8)
    ehdr = struct.pack("<16sHHIQQQIHHHHHH", ident, 65025, 62, 1, 0, 64, 0, 0,
                       64, 56, 4, 0, 0, 0)
    chunks = struct.pack("<5Q", 1, 0, 1, 0x4000000, 512)
    if variant == "invalid":
        entry += 0x8000
    pcb = struct.pack("<6Q", 0x80000001, root, 0x20, rsp, entry, context)
    metadata = 64 + 56 * 4

    def phdr(kind, offset, address, size, align):
        return struct.pack("<II6Q", kind, 4, offset, address, address, size, size, align)

    headers = (phdr(0x61000054, metadata, 0, len(chunks), 0) +
               phdr(0x61000055, metadata + len(chunks), 0, len(pcb), 0) +
               phdr(1, PAGE, staged, PAGE, PAGE) + phdr(1, 2 * PAGE, root, len(memory), PAGE))
    payload = (ehdr + headers + chunks + pcb).ljust(PAGE, b"\0") + saved + memory
    commit = struct.pack("<8sIIQQ32s", b"FBSDHIB1", 1, SECTOR, len(payload), 0,
                         hashlib.sha256(payload).digest())
    if variant == "corrupt":
        payload = payload[:-1] + bytes([payload[-1] ^ 1])
    with disk.open("r+b") as file:
        file.seek(HIBER_OFFSET)
        file.write(commit.ljust(IMAGE_OFFSET, b"\0"))
        file.write(payload)


def commit_block(disk):
    with disk.open("rb") as file:
        file.seek(HIBER_OFFSET)
        return file.read(SECTOR)


def boot(args, disk, success, mode="manual", variables=None, duplicate=None):
    command = [args.qemu, "-machine", "q35", "-m", "1024", "-smp", "2",
               "-cpu", "host" if args.kvm else "max", "-drive", f"file={disk},format=raw,if=virtio",
               "-nic", "none", "-device", "isa-debug-exit,iobase=0xf4,iosize=4",
               "-nographic", "-monitor", "none", "-serial", "stdio", "-no-reboot"]
    if variables is None:
        command.extend(["-bios", args.firmware])
    else:
        command.extend(["-drive", f"if=pflash,format=raw,readonly=on,file={args.firmware}",
                        "-drive", f"if=pflash,format=raw,file={variables}"])
    if duplicate is not None:
        command.extend(["-drive", f"file={duplicate},format=raw,if=virtio"])
    if args.kvm:
        command.append("-enable-kvm")
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, bufsize=0)
    selector = selectors.DefaultSelector()
    selector.register(process.stdout, selectors.EVENT_READ)
    buffer = b""

    def expect(pattern, timeout=None):
        nonlocal buffer
        deadline = time.monotonic() + (args.timeout if timeout is None else timeout)
        while time.monotonic() < deadline:
            match = re.search(pattern, buffer)
            if match:
                buffer = buffer[match.end():]
                return match
            if selector.select(min(0.25, max(0, deadline - time.monotonic()))):
                chunk = os.read(process.stdout.fileno(), 65536)
                if not chunk:
                    break
                buffer += chunk
        raise RuntimeError(f"expected {pattern!r}, QEMU status {process.poll()}: {buffer[-1800:]!r}")

    def send(value):
        process.stdin.write(value)
        process.stdin.flush()

    def loader_prompt():
        prompt = expect(rb"(Attempting one-shot hibernation resume|press any key to interrupt reboot|OK )")
        assert not prompt.group(0).startswith(b"Attempting one-shot")
        if prompt.group(0) != b"OK ":
            send(b" ")
            expect(b"OK ")

    try:
        if mode == "arm":
            loader_prompt()
            send(b"hibernate_arm 0 2\r")
            expect(b"Hibernation resume armed for the next EFI boot")
            expect(b"OK ")
            send(b"reboot\r")
            assert process.wait(timeout=15) == 0
            return
        if mode == "unarmed":
            loader_prompt()
            return
        if mode == "duplicate":
            expect(b"Unable to locate a unique hibernation partition")
            loader_prompt()
            return
        if mode == "automatic":
            expect(b"Attempting one-shot hibernation resume")
        else:
            loader_prompt()
            send(b"hibernate_resume 0 2\r")
        if success:
            match = expect(rb"Restoring verified hibernation image \([^\r\n]*?(\d+) staged bytes\)")
            if args.require_staging:
                assert int(match.group(1)) >= PAGE
            expect(b"RESUMED_OK")
            assert process.wait(timeout=10) == 33
        else:
            expect(b"Hibernation resume failed before handoff")
            if mode == "automatic":
                expect(b"Hibernation resume request failed")
                loader_prompt()
            else:
                expect(b"OK ")
    finally:
        selector.close()
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--loader", type=Path, required=True)
    parser.add_argument("--firmware", required=True, help="non-Secure Boot OVMF firmware image")
    parser.add_argument("--variables", type=Path,
                        help="OVMF VARS template when --firmware is the separate CODE image")
    parser.add_argument("--qemu", default="qemu-system-x86_64")
    parser.add_argument("--cc", default="cc")
    parser.add_argument("--objcopy", default="objcopy")
    parser.add_argument("--kvm", action="store_true")
    parser.add_argument("--require-staging", action="store_true")
    parser.add_argument("--timeout", type=int, default=90)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="hibernate-efi-") as temp:
        directory = Path(temp)
        object_file, binary = directory / "entry.o", directory / "entry.bin"
        source = Path(__file__).with_name("test-entry.S")
        subprocess.run([args.cc, "-c", str(source), "-o", str(object_file)], check=True)
        subprocess.run([args.objcopy, "-O", "binary", "-j", ".text", str(object_file), str(binary)], check=True)
        code = binary.read_bytes()
        assert len(code) < PAGE
        disk = make_disk(directory, args.loader.resolve())
        variables = None
        if args.variables is not None:
            variables = directory / "vars.fd"
            shutil.copyfile(args.variables, variables)
        write_image(disk, code, "good")
        boot(args, disk, True, variables=variables)
        assert commit_block(disk) == bytes(SECTOR)
        boot(args, disk, False, variables=variables)
        for variant in ("corrupt", "invalid"):
            write_image(disk, code, variant)
            before = commit_block(disk)
            boot(args, disk, False, variables=variables)
            assert commit_block(disk) == before
        print("EFI memory restore, one-shot commit, corrupt data and invalid continuation checks passed")
        if variables is not None:
            write_image(disk, code, "good")
            boot(args, disk, False, mode="arm", variables=variables)
            boot(args, disk, True, mode="automatic", variables=variables)
            assert commit_block(disk) == bytes(SECTOR)
            write_image(disk, code, "good")
            boot(args, disk, False, mode="unarmed", variables=variables)

            boot(args, disk, False, mode="arm", variables=variables)
            write_image(disk, code, "invalid")
            before = commit_block(disk)
            boot(args, disk, False, mode="automatic", variables=variables)
            assert commit_block(disk) == before
            boot(args, disk, False, mode="unarmed", variables=variables)

            write_image(disk, code, "good")
            boot(args, disk, False, mode="arm", variables=variables)
            duplicate = directory / "duplicate.img"
            shutil.copyfile(disk, duplicate)
            before = commit_block(disk)
            boot(args, disk, False, mode="duplicate", variables=variables, duplicate=duplicate)
            assert commit_block(disk) == before == commit_block(duplicate)
            boot(args, disk, False, mode="unarmed", variables=variables)
            print("EFI one-shot boot request, digest binding and duplicate partition rejection passed")


if __name__ == "__main__":
    main()
