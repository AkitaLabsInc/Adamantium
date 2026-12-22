#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Make a USB-sized regular file from a verified amd64 workstation ISO."""

import argparse
import os
from pathlib import Path
import shutil
import stat
import struct
from uuid import UUID
import zlib


# The fixed layout emitted by release/amd64/mkisoimages.sh. Do not try to
# repair arbitrary partition tables, mounted filesystems or physical disks.
SECTOR = 512
TABLE_SECTORS = 32
HEADER = struct.Struct("<8sIIIIQQQQ16sQIII")
BOOT = UUID("83bd6b9d-7f41-11dc-be0b-001560b84f0f").bytes_le
EFI = UUID("c12a7328-f81f-11d2-ba4b-00a0c93ec93b").bytes_le


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def header(block, here, other, last, table_lba, table):
    """Verify a GPT copy before changing any geometry."""
    require(len(block) == SECTOR, "Short GPT header")
    fields = list(HEADER.unpack_from(block))
    checksum = fields[3]
    fields[3] = 0
    require(fields[:5] == [b"EFI PART", 65536, HEADER.size, 0, 0] and
            zlib.crc32(HEADER.pack(*fields)) == checksum, "Invalid GPT header")
    require(fields[5:9] == [here, other, 34, last - 33] and
            fields[10:] == [table_lba, 128, 128, zlib.crc32(table)],
            "Unexpected GPT geometry or partition array checksum")
    return fields


def layout(source, size):
    require(size % SECTOR == 0 and size >= 18 * 2048 + 33 * SECTOR,
            "Invalid hybrid image length")
    last = size // SECTOR - 1
    mbr = bytearray(source.read(SECTOR))
    require(mbr[510:] == b"\x55\xaa" and mbr[450] == 0xee and
            struct.unpack_from("<II", mbr, 454) == (1, min(last, 0xffffffff)) and
            not any(mbr[462:510]), "Invalid protective MBR")
    primary = source.read(SECTOR)
    table = source.read(TABLE_SECTORS * SECTOR)
    source.seek((last - TABLE_SECTORS) * SECTOR)
    require(source.read(len(table)) == table, "GPT partition arrays differ")
    secondary = source.read(SECTOR)
    a = header(primary, 1, last, last, 2, table)
    b = header(secondary, last, 1, last, last - TABLE_SECTORS, table)
    require(a[9] == b[9], "GPT disk identifiers differ")
    # The boot code sits in the ISO system area and the ESP is embedded in
    # the ISO volume. Only the trailer can be moved.
    source.seek(16 * 2048)
    pvd = source.read(2048)
    require(pvd[:7] == b"\x01CD001\x01", "Missing ISO volume descriptor")
    volume = int.from_bytes(pvd[80:84], "little")
    require(volume == int.from_bytes(pvd[84:88], "big") and
            17 * 2048 <= volume * 2048 <= (last - TABLE_SECTORS) * SECTOR,
            "ISO volume overlaps backup GPT")
    first, end = struct.unpack_from("<QQ", table, 32)
    esp, esp_end = struct.unpack_from("<QQ", table, 128 + 32)
    require(table[:16] == BOOT and table[128:144] == EFI and not any(table[256:]) and
            34 <= first <= end < 64 <= esp <= esp_end < volume * 4,
            "Expected an amd64 FreeBSD boot partition and embedded ESP")
    return mbr, a, b, table


def resized(fields, last, backup):
    fields[5:7] = [last, 1] if backup else [1, last]
    fields[8] = last - 33
    fields[10] = last - TABLE_SECTORS if backup else 2
    fields[3] = zlib.crc32(HEADER.pack(*fields))
    return HEADER.pack(*fields).ljust(SECTOR, b"\0")


def create(image, output, capacity):
    require(image.is_file(), "Input must be a regular image file")
    with image.open("rb") as source:
        info = os.fstat(source.fileno())
        require(stat.S_ISREG(info.st_mode), "Input must be a regular file")
        require(info.st_size <= capacity <= (1 << 63) - 1 and capacity % SECTOR == 0,
                "Capacity must fit the ISO and be a multiple of 512 bytes")
        mbr, primary, backup, table = layout(source, info.st_size)
        last = capacity // SECTOR - 1
        struct.pack_into("<I", mbr, 458, min(last, 0xffffffff))
        # Exclusive creation prevents overwriting a disk, symlink or image.
        with output.open("xb+") as target:
            try:
                source.seek(0)
                shutil.copyfileobj(source, target, 1024 * 1024)
                require(target.tell() == info.st_size, "Input length changed during copy")
                target.seek(0)
                target.write(mbr)
                target.write(resized(primary, last, False))
                target.truncate(info.st_size - 33 * SECTOR)
                target.seek((last - TABLE_SECTORS) * SECTOR)
                target.write(table)
                target.write(resized(backup, last, True))
                target.flush()
                os.fsync(target.fileno())
                target.seek(0)
                layout(target, os.fstat(target.fileno()).st_size)
            except BaseException:
                if os.path.samestat(output.lstat(), os.fstat(target.fileno())):
                    output.unlink()
                raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    parser.add_argument("output", type=Path, help="new sparse file, never a device")
    parser.add_argument("--bytes", type=int, required=True,
                        help="exact capacity of the 512-byte logical sector USB drive")
    args = parser.parse_args()
    try:
        create(args.iso, args.output, args.bytes)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(f"Verified both GPT copies in {args.output} ({args.bytes} bytes)")


if __name__ == "__main__":
    main()
