#!/usr/local/bin/python3
# SPDX-License-Identifier: BSD-2-Clause
"""FreeBSD disk partition manager using the kernel GEOM topology."""

import ctypes
from dataclasses import asdict, dataclass, field, replace
import fcntl
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import xml.etree.ElementTree as ET


SYSCTL = "/sbin/sysctl"
GPART = "/sbin/gpart"
MIB = 1024 * 1024
MAX_LAYOUT = 65536
PART_TYPES = ("efi", "freebsd-zfs", "freebsd-ufs", "freebsd-swap", "freebsd-hibernate",
              "linux-data", "linux-swap", "ms-basic-data")
FILESYSTEMS = {"freebsd-ufs": ("UFS",), "efi": ("FAT32",),
               "ms-basic-data": ("FAT32", "FAT16", "FAT12"),
               "linux-data": ("ext4", "ext3", "ext2")}
MOVABLE = ("freebsd-ufs", "linux-data", "ms-basic-data")
E2DIR = "/usr/local/sbin/"


@dataclass
class Partition:
    name: str
    index: int
    start: int
    end: int
    type: str
    label: str
    uuid: str
    busy: bool
    attributes: tuple = ()


@dataclass
class Disk:
    name: str
    provider_id: str
    description: str
    ident: str
    size: int
    sector: int
    busy: bool
    scheme: str = ""
    first: int = 0
    last: int = 0
    state: str = "OK"
    modified: bool = False
    parts: list[Partition] = field(default_factory=list)
    entries: int = 0

    @property
    def optical(self):
        return re.fullmatch(r"a?cd[0-9]+", self.name) is not None

    @property
    def editable(self):
        return (not self.optical and not self.busy and not any(p.busy for p in self.parts)
                and self.state == "OK" and not self.modified)

    def signature(self):
        return hashlib.sha256(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()

    def extents(self):
        if not self.scheme:
            return [(0, self.size // self.sector - 1, None)]
        result = []
        start = self.first
        for part in self.parts:
            if start < part.start:
                result.append((start, part.start - 1, None))
            result.append((part.start, part.end, part))
            start = part.end + 1
        if start <= self.last:
            result.append((start, self.last, None))
        return result


def text(element, path):
    return element.findtext(path, default="").strip()


def occupied(provider):
    return text(provider, "mode") != "r0w0e0"


def parse_disks(xml):
    root = ET.fromstring(xml.rstrip("\0\n"))
    tables = {}
    disks = []
    for klass in root.findall("class"):
        kind = text(klass, "name")
        for geom in klass.findall("geom"):
            if geom.find("wither") is not None:
                continue
            if kind == "PART":
                for consumer in geom.findall("consumer/provider"):
                    tables[consumer.get("ref")] = geom
            elif kind in ("DISK", "MD"):
                for provider in geom.findall("provider"):
                    name = text(provider, "name")
                    size = int(text(provider, "mediasize") or 0)
                    sector = int(text(provider, "sectorsize") or 0)
                    if (not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]*", name)
                            or size <= 0 or sector <= 0 or provider.find("wither") is not None):
                        continue
                    disks.append(Disk(name, provider.get("id", ""),
                                      text(provider, "config/descr") or text(geom, "config/descr"),
                                      text(provider, "config/ident") or text(geom, "config/ident"),
                                      size, sector, occupied(provider)))
    for disk in disks:
        table = tables.get(disk.provider_id)
        if table is None:
            continue
        disk.scheme = text(table, "config/scheme")
        disk.entries = int(text(table, "config/entries") or 0)
        disk.first = int(text(table, "config/first") or 0)
        disk.last = int(text(table, "config/last") or 0)
        disk.state = text(table, "config/state") or "unknown"
        disk.modified = text(table, "config/modified") == "true"
        for provider in table.findall("provider"):
            if not text(provider, "config/index"):
                continue
            disk.parts.append(Partition(text(provider, "name"),
                                        int(text(provider, "config/index")),
                                        int(text(provider, "config/start")),
                                        int(text(provider, "config/end")),
                                        text(provider, "config/type"),
                                        provider.findtext("config/label") or "",
                                        text(provider, "config/rawuuid"), occupied(provider),
                                        tuple(a.text for a in provider.findall("config/attrib"))))
        disk.parts.sort(key=lambda part: part.start)
    return sorted(disks, key=lambda disk: (disk.optical, disk.name))


def read_disks():
    xml = subprocess.check_output([SYSCTL, "-n", "kern.geom.confxml"], text=True, timeout=8)
    return parse_disks(xml)


def backup_layout(disk):
    """Export the same GPT fields that gpart restore can reproduce."""
    if disk.scheme != "GPT" or disk.modified or disk.state != "OK":
        raise ValueError("A healthy, committed GPT is required")
    layout = {"format": "FreeBSD-GPT-1", "sector": disk.sector, "bytes": disk.size,
              "entries": disk.entries, "partitions": [
                  [p.index, p.type, p.start, p.end - p.start + 1, p.label, list(p.attributes)]
                  for p in disk.parts]}
    restore_input(disk, layout)
    return layout


def restore_input(disk, layout):
    """Build gpart stdin from validated values. Never pass through file contents."""
    if (not isinstance(layout, dict) or layout.get("format") != "FreeBSD-GPT-1"
            or len(json.dumps(layout)) + 1 > MAX_LAYOUT):
        raise ValueError("Invalid or oversized GPT backup")
    if (type(layout.get("sector")) is not int or layout["sector"] != disk.sector
            or type(layout.get("bytes")) is not int or layout["bytes"] != disk.size):
        raise ValueError("The destination capacity and sector size must match the original disk")
    entries, parts = layout.get("entries"), layout.get("partitions")
    if (type(entries) is not int or not 128 <= entries <= 4096
            or not isinstance(parts, list) or not 1 <= len(parts) <= entries):
        raise ValueError("Expected a nonempty GPT with 128 to 4096 entry slots")
    # Reserve the protective MBR, two headers and two arrays of 128-byte entries.
    sectors = (entries * 128 + disk.sector - 1) // disk.sector
    first = 2 + sectors
    limit = disk.size // disk.sector - 1 - sectors
    indexes = set()
    lines = [f"GPT {entries}"]
    for row in parts:
        if not isinstance(row, list) or len(row) != 6:
            raise ValueError("Invalid GPT backup row")
        index, kind, start, count, label, attrs = row
        if (any(type(n) is not int for n in (index, start, count))
                or not 1 <= index <= entries or index in indexes
                or start < first or count <= 0 or start + count > limit):
            raise ValueError("Invalid index, overlap, unordered partitions or out-of-range extent")
        if (not isinstance(kind, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,47}", kind)
                or not isinstance(label, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{0,36}", label)):
            raise ValueError("Unsupported GPT type or label. Use simple labels without spaces.")
        if (not isinstance(attrs, list) or len(attrs) > 3
                or any(a not in ("bootme", "bootonce", "bootfailed") for a in attrs)
                or len(attrs) != len(set(attrs)) or ("bootonce" in attrs and "bootme" not in attrs)):
            raise ValueError("Unsupported GPT boot attributes")
        first = start + count
        indexes.add(index)
        fields = [str(index), kind, str(start), str(count)]
        if label:
            fields.append(label)
        if attrs:
            fields.append("[" + ",".join(attrs) + "]")
        lines.append(" ".join(fields))
    return "\n".join(lines) + "\n"


def move_targets(disk, part):
    """Only offer disjoint extents. Never overwrite the source in place."""
    if (part.type not in MOVABLE or part.attributes or not part.uuid
            or not re.fullmatch(r"[A-Za-z0-9_. -]{0,36}", part.label)
            or not len(disk.parts) < disk.entries <= 4096):
        return []
    alignment = max(1, MIB // disk.sector)
    result = []
    for first, last, used in disk.extents():
        start = (first + alignment - 1) // alignment * alignment
        if used is None and start + part.end - part.start <= last:
            result.append(start)
    return result


def operation_command(disk, operation):
    """Validate an operation against current geometry and return native tool argv."""
    if disk.optical:
        raise ValueError("Optical media are available for inspection only")
    if not disk.editable:
        raise ValueError("The disk is active, has pending changes, or needs partition-table recovery")
    op = operation["op"]
    if op == "restore":
        if disk.scheme or disk.parts:
            raise ValueError("Restore requires a disk without a partition table")
        restore_input(disk, operation["layout"])
        return [GPART, "restore", "-l", disk.name]
    if op == "init":
        if disk.scheme:
            raise ValueError("The disk already has a partition table")
        return [GPART, "create", "-s", "GPT", disk.name]
    if disk.scheme != "GPT":
        raise ValueError("Partition modifications require an idle GPT disk")
    if op == "destroy":
        if disk.parts:
            raise ValueError("Remove the partitions before destroying the table")
        return [GPART, "destroy", disk.name]
    if op == "add":
        start, size = int(operation["start"]), int(operation["size"])
        valid = any(part is None and first <= start and start + size - 1 <= last
                    for first, last, part in disk.extents())
        alignment = max(1, MIB // disk.sector)
        if size <= 0 or start % alignment or not valid:
            raise ValueError("The requested aligned partition does not fit in free space")
        if operation["type"] not in PART_TYPES:
            raise ValueError("Unsupported partition type")
        label = operation.get("label", "")
        if not re.fullmatch(r"[A-Za-z0-9_. -]{0,36}", label):
            raise ValueError("Use up to 36 letters, numbers, spaces, dots, underscores or hyphens for the label")
        args = [GPART, "add", "-b", str(start), "-s", str(size), "-t", operation["type"]]
        if label:
            args += ["-l", label]
        return [*args, disk.name]
    part = next((part for part in disk.parts if part.index == int(operation["index"])), None)
    if part is None:
        raise ValueError("The selected partition is missing")
    if op == "delete":
        return [GPART, "delete", "-i", str(part.index), disk.name]
    if op == "grow":
        size = int(operation["size"])
        limit = min((other.start - 1 for other in disk.parts if other.start > part.start),
                    default=disk.last)
        if size <= part.end - part.start + 1 or part.start + size - 1 > limit:
            raise ValueError("The partition can grow only into adjacent free space")
        return [GPART, "resize", "-i", str(part.index), "-s", str(size), disk.name]
    if part.name != f"{disk.name}p{part.index}":
        raise ValueError("Unexpected partition provider name")
    provider = "/dev/" + part.name
    if op == "format":
        filesystem = operation.get("filesystem")
        if filesystem not in FILESYSTEMS.get(part.type, ()):
            raise ValueError("The filesystem must be compatible with the partition type")
        if filesystem == "UFS":
            return ["/sbin/newfs", "-j", provider]
        if filesystem.startswith("ext"):
            return [E2DIR + "mke2fs", "-t", filesystem, "-F", provider]
        return ["/sbin/newfs_msdos", "-F", filesystem[3:], provider]
    if op == "shrink":
        size = operation["size"]
        if (part.type != "linux-data" or part.attributes or type(size) is not int
                or not 0 < size < part.end - part.start + 1
                or size * disk.sector < 16 * MIB or size * disk.sector % MIB):
            raise ValueError("Select an idle Linux data partition and a smaller whole MiB size (minimum 16 MiB)")
        return [GPART, "resize", "-i", str(part.index), "-s", str(size), disk.name]
    if op == "move":
        start = operation["start"]
        if type(start) is not int or start not in move_targets(disk, part):
            raise ValueError("Select an aligned, non-overlapping free region for this data partition")
        spare = next(i for i in range(1, disk.entries + 1)
                     if all(p.index != i for p in disk.parts))
        return [GPART, "add", "-f", "x", "-i", str(spare), "-t", part.type, "-b", str(start),
                "-s", str(part.end - part.start + 1), disk.name]
    if op == "growfs" and part.type == "freebsd-ufs":
        return ["/sbin/growfs", "-y", provider]
    raise ValueError("Unknown partition operation")


def current(name):
    disk = next((d for d in read_disks() if d.name == name), None)
    if disk is None:
        raise ValueError("Disk disappeared")
    return disk


def ext_size(path):
    output = subprocess.check_output([E2DIR + "dumpe2fs", "-h", path],
                                     env={**os.environ, "LC_ALL": "C"}, text=True, timeout=30)
    fields = dict(line.split(":", 1) for line in output.splitlines() if ":" in line)
    if fields.get("Filesystem magic number", "").strip().lower() != "0xef53":
        raise ValueError("Expected an ext2, ext3 or ext4 filesystem")
    size = int(fields["Block size"])
    blocks = int(fields["Block count"])
    if size not in (1024, 2048, 4096, 8192, 16384, 32768, 65536) or blocks <= 0:
        raise ValueError("Invalid ext filesystem geometry")
    return size * blocks


def shrink_ext(disk, part, size, command):
    path = "/dev/" + part.name
    target = size * disk.sector
    original = ext_size(path)
    if original > (part.end - part.start + 1) * disk.sector:
        raise ValueError("The filesystem already exceeds its partition")
    # A failed resize or check must leave the partition at its original size.
    # Never expand a smaller filesystem to fill a requested partition size.
    check = [E2DIR + "e2fsck", "-f", "-n", path]
    subprocess.run(check, check=True)
    if original > target:
        subprocess.run([E2DIR + "resize2fs", path, f"{target // MIB}M"], check=True)
        subprocess.run(check, check=True)
    if ext_size(path) > target or current(disk.name) != disk:
        raise ValueError("Filesystem size or disk state changed. Partition left unchanged.")
    subprocess.run(command, check=True)


def copy_verified(source, destination, length, flush):
    for offset in range(0, length, MIB):
        count = min(length - offset, MIB)
        data = os.pread(source, count, offset)
        if len(data) != count or os.pwrite(destination, data, offset) != count:
            raise OSError(f"Short partition copy at byte {offset}")
    flush(destination)
    for offset in range(0, length, MIB):
        count = min(length - offset, MIB)
        data = os.pread(source, count, offset)
        if len(data) != count or os.pread(destination, count, offset) != data:
            raise OSError(f"Partition verification failed at byte {offset}")


def copy_providers(disk, source, target):
    geom = ctypes.CDLL("/lib/libgeom.so.5", use_errno=True)
    geom.g_mediasize.restype = ctypes.c_int64
    geom.g_sectorsize.restype = ctypes.c_ssize_t
    length = (source.end - source.start + 1) * disk.sector

    def flush(fd):
        if geom.g_flush(fd) != 0:
            raise OSError(ctypes.get_errno(), "GEOM could not flush the destination")

    with (open("/dev/" + source.name, "rb", buffering=0) as src,
          open("/dev/" + target.name, "r+b", buffering=0) as dst):
        for fd in (src.fileno(), dst.fileno()):
            if geom.g_mediasize(fd) != length or geom.g_sectorsize(fd) != disk.sector:
                raise ValueError("GEOM provider geometry changed")
        copy_verified(src.fileno(), dst.fileno(), length, flush)


def move_partition(disk, part, start, command):
    # gpart -f x stages edits. The on-disk GPT still points at the original
    # data until the copy has been flushed and independently read back.
    spare = int(command[command.index("-i") + 1])
    subprocess.run(command, check=True)
    try:
        staged = current(disk.name)
        target = next((p for p in staged.parts if p.index == spare), None)
        if (not staged.modified or target is None or target.busy
                or target.name != f"{disk.name}p{spare}" or target.type != part.type
                or target.start != start or target.end != start + part.end - part.start
                or replace(staged, modified=False, busy=False,
                           parts=[p for p in staged.parts if p.index != spare]) != disk):
            raise ValueError("Unexpected staging partition or changes to source disk")
        copy_providers(disk, part, target)
        if current(disk.name) != staged:
            raise ValueError("Disk state changed during the copy")
        for index in (spare, part.index):
            subprocess.run([GPART, "delete", "-f", "x", "-i", str(index), disk.name], check=True)
        final = command.copy()
        final[final.index("-i") + 1] = str(part.index)
        if part.label:
            final[-1:-1] = ["-l", part.label]
        subprocess.run(final, check=True)
        layout = current(disk.name)
        moved = next((p for p in layout.parts if p.index == part.index), None)
        if (moved is None or not layout.modified or not moved.uuid or
                replace(moved, start=part.start, end=part.end, uuid=part.uuid) != part
                or moved.start != start or moved.end != target.end or
                replace(layout, modified=False, busy=False,
                        parts=sorted([p for p in layout.parts if p != moved] + [part],
                                     key=lambda p: p.start)) != disk):
            raise ValueError("Unexpected final partition layout")
    except BaseException:
        subprocess.run([GPART, "undo", disk.name], check=True)
        raise
    # A failed commit may already have reached one GPT copy. Leave recovery
    # to gpart instead of blindly undoing or retrying a partial commit.
    subprocess.run([GPART, "commit", disk.name], check=True)


def apply_operation(payload):
    if os.geteuid() != 0:
        raise ValueError("Partition changes require administrator privileges")
    request = json.loads(payload)
    disk = current(request["disk"])
    if disk.signature() != request["signature"]:
        raise ValueError("Disk geometry or identity changed. Refresh and review the operation again.")
    operation = request["operation"]
    command = operation_command(disk, operation)
    if operation["op"] == "restore":
        subprocess.run(command, input=restore_input(disk, operation["layout"]), text=True, check=True)
    elif operation["op"] in ("shrink", "move"):
        part = next(p for p in disk.parts if p.index == int(operation["index"]))
        if operation["op"] == "shrink":
            shrink_ext(disk, part, operation["size"], command)
        else:
            move_partition(disk, part, operation["start"], command)
    else:
        subprocess.run(command, check=True)


def human_size(size):
    for unit in ("B", "KiB", "MiB", "GiB", "TiB", "PiB"):
        if size < 1024 or unit == "PiB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.2f} {unit}"
        size /= 1024


def gui():
    sys.path.append("/usr/local/libexec/freebsd-desktop")
    from desktoptheme import WORKSTATION_STYLE, plasma_fallback
    from PyQt6.QtCore import QIODevice, QProcess, QProcessEnvironment, QRectF, QSaveFile, Qt
    from PyQt6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPainterPath
    from PyQt6.QtWidgets import (QApplication, QComboBox, QHBoxLayout, QInputDialog,
                                 QLabel, QMainWindow, QMessageBox, QPushButton,
                                 QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
                                 QAbstractItemView, QFileDialog, QHeaderView)

    colors = {"efi": "#6799e8", "freebsd-zfs": "#4da9b5", "freebsd-ufs": "#769bd1",
              "freebsd-swap": "#e0a864", "freebsd-hibernate": "#a7a2df",
              "linux-data": "#67b38d", "linux-swap": "#cc916c",
              "ms-basic-data": "#a58ac8"}

    class DiskMap(QWidget):
        def __init__(self):
            super().__init__()
            self.disk = None
            self.setMinimumHeight(50)

        def paintEvent(self, event):
            painter = QPainter(self)
            if self.disk is None:
                return
            disk = self.disk
            width = self.width() - 4
            sectors = disk.size // disk.sector
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            track = QPainterPath()
            track.addRoundedRect(QRectF(2, 5, width, 40), 10, 10)
            painter.setClipPath(track)
            painter.fillPath(track, self.palette().base())
            for first, last, part in disk.extents():
                if part is None:
                    continue
                left = 2 + width * first / sectors
                right = 2 + width * (last + 1) / sectors
                rect = QRectF(left, 5, max(1, right - left), 40)
                painter.fillRect(rect, QColor(colors.get(part.type, "#78899c")))
                if rect.width() > 82:
                    painter.setPen(QColor("#131923"))
                    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, part.name)

    class Window(QMainWindow):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("Adamantium Disk Manager")
            self.setWindowIcon(QIcon.fromTheme("drive-harddisk"))
            self.resize(980, 600)
            self.disks = []
            self.rows = []
            self.disk = None
            self.process = None
            container = QWidget()
            container.setObjectName("workstation")
            container.setStyleSheet(WORKSTATION_STYLE)
            self.setCentralWidget(container)
            layout = QVBoxLayout(container)
            layout.setContentsMargins(24, 22, 24, 20)
            layout.setSpacing(14)
            selector = QHBoxLayout()
            selector.addWidget(QLabel("Disk"))
            self.selector = QComboBox()
            self.selector.setAccessibleName("Disk")
            self.selector.currentIndexChanged.connect(self.select_disk)
            selector.addWidget(self.selector, 1)
            self.backup_button = QPushButton("Back up GPT…")
            self.backup_button.clicked.connect(self.backup)
            selector.addWidget(self.backup_button)
            self.restore_button = QPushButton("Restore GPT…")
            self.restore_button.clicked.connect(self.restore)
            selector.addWidget(self.restore_button)
            self.refresh_button = QPushButton(QIcon.fromTheme("view-refresh"), "Refresh")
            self.refresh_button.setShortcut(QKeySequence("F5"))
            self.refresh_button.setToolTip("Refresh disks (F5)")
            self.refresh_button.clicked.connect(self.refresh)
            selector.addWidget(self.refresh_button)
            layout.addLayout(selector)
            self.summary = QLabel()
            self.summary.setStyleSheet("font-size: 15px; font-weight: 500;")
            layout.addWidget(self.summary)
            self.map = DiskMap()
            layout.addWidget(self.map)
            self.table = QTableWidget(0, 6)
            self.table.setAccessibleName("Partitions")
            self.table.setShowGrid(False)
            self.table.setFrameShape(QTableWidget.Shape.NoFrame)
            self.table.setHorizontalHeaderLabels(["Partition", "Type", "Label", "Size", "First sector", "Last sector"])
            self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
            self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            self.table.setAlternatingRowColors(True)
            self.table.verticalHeader().setVisible(False)
            self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
            self.table.itemSelectionChanged.connect(self.update_actions)
            layout.addWidget(self.table, 1)
            self.status = QLabel()
            self.status.setWordWrap(True)
            layout.addWidget(self.status)
            buttons = QHBoxLayout()
            self.init_button = QPushButton("Create GPT")
            self.add_button = QPushButton("Add partition")
            self.grow_button = QPushButton("Grow partition")
            self.shrink_button = QPushButton("Shrink ext…")
            self.move_button = QPushButton("Move…")
            self.format_button = QPushButton("Format…")
            self.growfs_button = QPushButton("Expand UFS")
            self.delete_button = QPushButton("Delete partition")
            self.destroy_button = QPushButton("Remove empty GPT")
            self.init_button.clicked.connect(lambda: self.execute({"op": "init"}, "Create a new GPT partition table"))
            self.add_button.clicked.connect(self.add)
            self.grow_button.clicked.connect(self.grow)
            self.shrink_button.clicked.connect(self.shrink)
            self.move_button.clicked.connect(self.move_partition)
            self.format_button.clicked.connect(self.format_partition)
            self.growfs_button.clicked.connect(self.grow_filesystem)
            self.delete_button.clicked.connect(self.delete)
            self.destroy_button.clicked.connect(lambda: self.execute({"op": "destroy"}, "Remove the empty GPT table"))
            for button in (self.init_button, self.add_button, self.grow_button,
                           self.shrink_button, self.move_button):
                buttons.addWidget(button)
            buttons.addStretch(1)
            layout.addLayout(buttons)
            filesystem = QHBoxLayout()
            filesystem.addWidget(self.format_button)
            filesystem.addWidget(self.growfs_button)
            filesystem.addStretch(1)
            filesystem.addWidget(self.delete_button)
            filesystem.addWidget(self.destroy_button)
            layout.addLayout(filesystem)
            self.refresh()

        def refresh(self):
            previous = self.disk.name if self.disk else ""
            try:
                self.disks = read_disks()
            except (OSError, ValueError, ET.ParseError, subprocess.SubprocessError) as error:
                QMessageBox.warning(self, "Disk discovery failed", str(error))
                self.disks = []
            self.selector.blockSignals(True)
            self.selector.clear()
            selected = 0
            for index, disk in enumerate(self.disks):
                self.selector.addItem("  ·  ".join(filter(None, (disk.name, human_size(disk.size), disk.description))))
                if disk.name == previous:
                    selected = index
            self.selector.setCurrentIndex(selected if self.disks else -1)
            self.selector.blockSignals(False)
            self.select_disk(self.selector.currentIndex())

        def select_disk(self, index):
            self.disk = self.disks[index] if 0 <= index < len(self.disks) else None
            self.map.disk = self.disk
            self.map.update()
            self.rows = self.disk.extents() if self.disk else []
            self.table.clearContents()
            self.table.setRowCount(len(self.rows))
            if self.disk is None:
                self.summary.setText("No disk providers found")
            else:
                disk = self.disk
                self.summary.setText(f"{human_size(disk.size)}   /   {disk.scheme or 'No partition table'}   /   "
                                     f"{disk.sector}-byte sectors")
                for row, (first, last, part) in enumerate(self.rows):
                    unused = "Optical media" if disk.optical and not disk.scheme else "Unallocated"
                    cells = (part.name if part else unused, part.type if part else "—",
                             part.label if part else "—", human_size((last - first + 1) * disk.sector),
                             str(first), str(last))
                    for column, value in enumerate(cells):
                        item = QTableWidgetItem(value)
                        if part and column == 0:
                            item.setIcon(QIcon.fromTheme("drive-harddisk"))
                        self.table.setItem(row, column, item)
            self.update_actions()

        def selected_row(self):
            index = self.table.currentRow()
            return self.rows[index] if 0 <= index < len(self.rows) else None

        def update_actions(self):
            disk = self.disk
            row = self.selected_row()
            editable = disk is not None and disk.editable and self.process is None
            gpt = editable and disk.scheme == "GPT"
            part = row[2] if row else None
            self.init_button.setEnabled(bool(editable and not disk.scheme))
            self.restore_button.setEnabled(bool(editable and not disk.scheme))
            self.backup_button.setEnabled(bool(disk and disk.scheme == "GPT" and disk.parts
                                               and not self.process and disk.state == "OK" and not disk.modified))
            self.add_button.setEnabled(bool(gpt and row and part is None))
            self.delete_button.setEnabled(bool(gpt and part))
            self.grow_button.setEnabled(bool(gpt and part))
            self.shrink_button.setEnabled(bool(gpt and part and part.type == "linux-data"
                                               and not part.attributes
                                               and (part.end - part.start + 1) * disk.sector > 16 * MIB))
            self.move_button.setEnabled(bool(gpt and part and move_targets(disk, part)))
            self.format_button.setEnabled(bool(gpt and part and part.type in FILESYSTEMS))
            self.growfs_button.setEnabled(bool(gpt and part and part.type == "freebsd-ufs"))
            self.destroy_button.setEnabled(bool(gpt and not disk.parts))
            if disk is None:
                self.status.setText("Select a disk to view its partition layout.")
            elif self.process:
                self.status.setText("Applying disk operation…")
            elif disk.optical:
                self.status.setText("Optical media are available for inspection only.")
            elif not disk.editable:
                self.status.setText("Partition editing requires an inactive disk with a healthy, committed table.")
            elif disk.scheme and disk.scheme != "GPT":
                self.status.setText("This partition scheme is available for inspection.")
            else:
                self.status.setText("Select a partition or free region to manage its geometry.")

        def backup(self):
            try:
                data = (json.dumps(backup_layout(self.disk)) + "\n").encode()
                path, _ = QFileDialog.getSaveFileName(self, "Back up partition layout only",
                                                      self.disk.name + ".gpt.json", "GPT layout (*.json)")
                if not path:
                    return
                target = QSaveFile(path)
                if (not target.open(QIODevice.OpenModeFlag.WriteOnly)
                        or target.write(data) != len(data) or not target.commit()):
                    raise OSError(target.errorString())
                self.status.setText("Layout saved. Back up files, boot code and UUIDs separately.")
            except (OSError, ValueError) as error:
                QMessageBox.warning(self, "Cannot save GPT layout", str(error))

        def restore(self):
            path, _ = QFileDialog.getOpenFileName(self, "Restore partition layout", "", "GPT layout (*.json)")
            if not path:
                return
            try:
                with open(path, "rb") as source:
                    raw = source.read(MAX_LAYOUT + 1)
                if len(raw) > MAX_LAYOUT:
                    raise ValueError("Oversized GPT backup")
                layout = json.loads(raw)
                preview = restore_input(self.disk, layout)
            except (OSError, ValueError, RecursionError) as error:
                QMessageBox.warning(self, "Cannot load GPT layout", str(error))
                return
            self.execute({"op": "restore", "layout": layout},
                         f"Restore {len(layout['partitions'])} partitions? Existing raw data may be lost. "
                         "This creates new UUIDs and restores no files or boot code.", preview)

        def add(self):
            first, last, _ = self.selected_row()
            disk = self.disk
            alignment = max(1, MIB // disk.sector)
            start = (first + alignment - 1) // alignment * alignment
            maximum = min((last - start + 1) * disk.sector // MIB, 2147483647)
            if maximum < 1:
                QMessageBox.information(self, "Insufficient free space", "At least 1 MiB of aligned space is required.")
                return
            kind, ok = QInputDialog.getItem(self, "Add partition", "Partition type", PART_TYPES, 1, False)
            if not ok:
                return
            size, ok = QInputDialog.getInt(self, "Add partition", "Size (MiB)", maximum, 1, maximum)
            if not ok:
                return
            label, ok = QInputDialog.getText(self, "Add partition", "Optional GPT label")
            if ok:
                self.execute({"op": "add", "start": start, "size": size * MIB // disk.sector,
                              "type": kind, "label": label}, f"Create a {size} MiB {kind} partition")

        def delete(self):
            _, _, part = self.selected_row()
            self.execute({"op": "delete", "index": part.index}, f"Delete {part.name} ({part.type}). Its data may become inaccessible.")

        def grow(self):
            _, _, part = self.selected_row()
            disk = self.disk
            end = min((item.start - 1 for item in disk.parts if item.start > part.start), default=disk.last)
            minimum = ((part.end - part.start + 1) * disk.sector) // MIB + 1
            maximum = min((end - part.start + 1) * disk.sector // MIB, 2147483647)
            if maximum < minimum:
                QMessageBox.information(self, "No adjacent space", "There is insufficient contiguous free space to grow this partition.")
                return
            size, ok = QInputDialog.getInt(self, "Grow partition", "New partition size (MiB)", maximum, minimum, maximum)
            if ok:
                self.execute({"op": "grow", "index": part.index, "size": size * MIB // disk.sector},
                             f"Grow {part.name} to {size} MiB. Expand its filesystem separately if needed.")

        def shrink(self):
            _, _, part = self.selected_row()
            maximum = min(((part.end - part.start + 1) * self.disk.sector - 1) // MIB, 2147483647)
            size, ok = QInputDialog.getInt(self, "Shrink ext filesystem and GPT partition",
                                           "New size (MiB)", maximum, 16, maximum)
            if ok:
                self.execute({"op": "shrink", "index": part.index, "size": size * MIB // self.disk.sector},
                             f"Check and shrink the offline ext filesystem on {part.name} before "
                             f"reducing its partition to {size} MiB. Back up the data first.",
                             "Run e2fsck, resize2fs if needed and verify the filesystem size with "
                             "dumpe2fs before resizing the GPT partition. Requires e2fsprogs-core.")

        def move_partition(self):
            _, _, part = self.selected_row()
            starts = move_targets(self.disk, part)
            choices = [f"Sector {start}  ·  {human_size(start * self.disk.sector)}" for start in starts]
            choice, ok = QInputDialog.getItem(self, "Move partition", "New position on this disk",
                                              choices, 0, False)
            if ok:
                start = starts[choices.index(choice)]
                self.execute({"op": "move", "index": part.index, "start": start},
                             f"Move {part.name} to sector {start}? Back up your data first. "
                             "The partition UUID may change. Update references before rebooting.",
                             "Copy into separate free space, flush and compare every byte. Commit "
                             "the new GPT location with the original index and label only after "
                             "verification. The old data remains in unallocated space.")

        def format_partition(self):
            _, _, part = self.selected_row()
            options = FILESYSTEMS[part.type]
            filesystem = options[0]
            if len(options) > 1:
                filesystem, ok = QInputDialog.getItem(self, "Format partition", "Filesystem", options, 0, False)
                if not ok:
                    return
            self.execute({"op": "format", "index": part.index, "filesystem": filesystem},
                         f"Format {part.name} as {filesystem}. All existing data on the partition will be erased.")

        def grow_filesystem(self):
            _, _, part = self.selected_row()
            self.execute({"op": "growfs", "index": part.index},
                         f"Expand the UFS filesystem on {part.name} to the full partition size.")

        def execute(self, operation, description, details=None):
            try:
                args = operation_command(self.disk, operation)
            except (ValueError, KeyError) as error:
                QMessageBox.warning(self, "Invalid operation", str(error))
                return
            dialog = QMessageBox(QMessageBox.Icon.Warning, "Confirm partition change", description,
                                 QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
            dialog.setInformativeText(f"Disk: {self.disk.name} ({human_size(self.disk.size)})\n"
                                      f"Operation: {shlex.join(args)}\n\nApply this change?")
            if details:
                dialog.setDetailedText(details)
            dialog.setDefaultButton(QMessageBox.StandardButton.No)
            result = dialog.exec()
            if result != QMessageBox.StandardButton.Yes:
                return
            payload = json.dumps({"disk": self.disk.name, "signature": self.disk.signature(), "operation": operation})
            self.process = QProcess(self)
            helper = [os.path.abspath(__file__), "--apply", payload]
            if os.geteuid() == 0:
                self.process.setProgram(helper[0])
                self.process.setArguments(helper[1:])
            else:
                env = QProcessEnvironment.systemEnvironment()
                if not env.contains("SUDO_ASKPASS"):
                    env.insert("SUDO_ASKPASS", "/usr/local/bin/ksshaskpass")
                self.process.setProcessEnvironment(env)
                self.process.setProgram("/usr/local/bin/sudo")
                self.process.setArguments(["-A", "--", *helper])
            self.process.finished.connect(self.finished)
            self.process.errorOccurred.connect(self.process_error)
            self.update_actions()
            self.refresh_button.setEnabled(False)
            self.selector.setEnabled(False)
            self.process.start()

        def finished(self, code, _):
            output = bytes(self.process.readAllStandardOutput()).decode(errors="replace")
            error = bytes(self.process.readAllStandardError()).decode(errors="replace")
            if code != 0:
                QMessageBox.warning(self, "Partition operation failed", error or output or f"Exit status {code}")
            self.process.deleteLater()
            self.process = None
            self.refresh_button.setEnabled(True)
            self.selector.setEnabled(True)
            self.refresh()

        def process_error(self, error):
            if self.process and error == QProcess.ProcessError.FailedToStart:
                QMessageBox.warning(self, "Cannot start partition operation", self.process.errorString())
                self.process.deleteLater()
                self.process = None
                self.refresh_button.setEnabled(True)
                self.selector.setEnabled(True)
                self.update_actions()

        def closeEvent(self, event):
            if self.process is not None:
                QMessageBox.information(self, "Partition change in progress",
                                        "Wait until the current partition operation finishes.")
                event.ignore()
            else:
                event.accept()

    app = QApplication(sys.argv[:1])
    plasma_fallback(app)
    app.setDesktopFileName("freebsd-disks")
    app.setApplicationDisplayName("Disk Manager")
    window = Window()
    window.show()
    return app.exec()


if __name__ == "__main__":
    try:
        if len(sys.argv) == 3 and sys.argv[1] == "--apply":
            with open("/var/run/desktop-disks.lock", "a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                apply_operation(sys.argv[2])
        else:
            sys.exit(gui())
    except (OSError, ValueError, KeyError, ET.ParseError, subprocess.SubprocessError) as error:
        print(f"desktop-disks: {error}", file=sys.stderr)
        sys.exit(1)
