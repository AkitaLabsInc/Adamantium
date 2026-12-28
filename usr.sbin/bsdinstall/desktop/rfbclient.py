# SPDX-License-Identifier: BSD-2-Clause
"""The local bhyve console protocol and its cancellable I/O worker."""

from collections import deque
from dataclasses import dataclass
import select
import socket
import struct
import threading
import time
import zlib


MAX_WIDTH = 3840
MAX_HEIGHT = 2160
MAX_FRAME = MAX_WIDTH * MAX_HEIGHT * 4
MAX_RECTS = ((MAX_WIDTH + 31) // 32) * ((MAX_HEIGHT + 31) // 32) + 2
MAX_TEXT = 1024 * 1024
MAX_INPUT = 512
MAX_PATCHES = 24
# A full 4K rectangle expands to ~32 MiB. Keep both compressed reads and
# inflate output bounded between input checks. A 32-row tile still fits.
INFLATE_STEP = 512 * 1024
IO_TIMEOUT = 5
RAW = 0
ZLIB = 6
DESKTOP_SIZE = -223
INPUT_ONLY = 0x42485649  # BHVI, a local bhyve SetEncodings hint.


class ProtocolError(Exception):
    pass


class Disconnected(Exception):
    pass


@dataclass(frozen=True)
class Frame:
    width: int
    height: int
    pixels: bytes | bytearray | memoryview
    # Only the local Qt consumer opts into incremental patches. Other
    # consumers always get a complete frame.
    rect: tuple[int, int, int, int] | None = None
    extra: tuple[tuple[tuple[int, int, int, int], bytes | bytearray], ...] = ()
    # Only local VirtIO GPU frames share the viewer's monotonic clock.
    capture_ns: int = 0
    read_ns: int = 0

    def regions(self):
        if self.rect is not None:
            yield self.rect, self.pixels
            yield from self.extra


@dataclass(frozen=True)
class Status:
    connected: bool
    message: str
    updates: int
    wire_bytes: int
    frame: Frame | None


class ConsoleSession(threading.Thread):
    """A single local RFB connection. Only this thread accesses the socket.

    The GUI submits bounded input and retrieves the latest complete image.
    A wakeup socket keeps input responsive while an incremental request waits
    for guest screen changes.
    """

    def __init__(self, path, compressed=False, display=True):
        super().__init__(name="bhyve-console", daemon=True)
        self.path = str(path)
        self.compressed = compressed
        self._wake_read, self._wake_write = socket.socketpair()
        self._wake_read.setblocking(False)
        self._wake_write.setblocking(False)
        self._stopping = threading.Event()
        self._lock = threading.Lock()
        self._input = deque()
        self.last_key_release_ns = 0
        self._connected = False
        self._display_enabled = display
        self._generation = 0
        self._sent_display = None
        self._full_refresh = False
        self._message = "Connecting to console…"
        self._latest = None
        self.patches = False
        self._base = False
        self.frame_ready = None
        self._updates = 0
        self._wire_bytes = 0
        self._width = self._height = 0
        self._pixels = bytearray()
        self._inflater = zlib.decompressobj()
        self._transport = None

    def snapshot(self):
        with self._lock:
            result = Status(self._connected, self._message, self._updates,
                            self._wire_bytes, self._latest)
            if self._latest is not None:
                self._base = True
            self._latest = None
            return result

    def input_only(self):
        """Keep the authenticated console and input path across scanout changes."""
        with self._lock:
            self._generation += 1
            self._display_enabled = False
            self._latest = None
            self._base = False
            self._full_refresh = False
        self._wake()

    def resume_display(self):
        """Request the current firmware image on the existing console connection."""
        with self._lock:
            self._generation += 1
            self._latest = None
            self._display_enabled = True
            self._base = False
            self._full_refresh = True
        self._wake()

    def _wake(self):
        try:
            self._wake_write.send(b"\x00")
        except (BlockingIOError, OSError):
            pass

    def _drain_wake(self):
        try:
            while self._wake_read.recv(4096):
                pass
        except BlockingIOError:
            pass
        if self._stopping.is_set():
            raise Disconnected()

    def stop(self):
        self._stopping.set()
        self._wake()

    def _enqueue(self, kind, mask, payload):
        with self._lock:
            if not self._connected or self._stopping.is_set():
                return
            # A pending batch already has a wakeup. The writer rechecks
            # the queue after every batch, including partial socket writes.
            wake = not self._input
            # Coalesce adjacent movements with the same button state.
            # Key transitions and mouse button changes retain their order.
            if kind == "motion" and self._input and self._input[-1][:2] == (kind, mask):
                self._input[-1] = (kind, mask, payload)
            elif len(self._input) >= MAX_INPUT:
                self._message = "Input queue full. Reconnect the console."
                self._stopping.set()
                wake = True
            else:
                self._input.append((kind, mask, payload))
        if wake:
            self._wake()

    def key(self, keysym, pressed):
        self._enqueue("key" if pressed else "release", 0,
                      struct.pack(">BB2xI", 4, int(pressed), keysym))

    def pointer(self, x, y, buttons, motion=False):
        self._enqueue("motion" if motion else "button", buttons,
                      struct.pack(">BBHH", 5, buttons, x, y))

    def pointer_scaled(self, x, y, width, height, buttons, motion=False):
        # The USB tablet converts coordinates against the firmware framebuffer.
        with self._lock:
            target_width, target_height = self._width, self._height
        if width > 0 and height > 0 and target_width > 0 and target_height > 0:
            x = min(target_width - 1, max(0, x * target_width // width))
            y = min(target_height - 1, max(0, y * target_height // height))
            self.pointer(x, y, buttons, motion=motion)

    def _send(self, data):
        view = memoryview(data)
        deadline = time.monotonic() + IO_TIMEOUT
        while view:
            if self._stopping.is_set():
                raise Disconnected()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Console write timed out")
            readers, writers, _ = select.select(
                [self._wake_read], [self._transport], [], remaining)
            if self._wake_read in readers:
                self._drain_wake()
            if self._transport in writers:
                try:
                    sent = self._transport.send(view)
                except BlockingIOError:
                    continue
                if sent == 0:
                    raise Disconnected()
                view = view[sent:]

    def _send_input(self):
        # This worker owns all wire writes, including console requests.
        with self._lock:
            if not self._connected:
                return
            display = self._display_enabled
            refresh = self._full_refresh
            if not self._input and not refresh and display == self._sent_display:
                return
            pending = b"".join(item[2] for item in self._input)
            release = any(item[0] == "release" for item in self._input)
            self._input.clear()
            self._full_refresh = False
        if display != self._sent_display:
            self._set_encodings(display)
        if pending:
            self._send(pending)
            if release:
                self.last_key_release_ns = time.monotonic_ns()
        if refresh:
            self._request(False)
        # A write may have consumed the wake byte for another transition.
        with self._lock:
            if self._connected and (self._input or self._full_refresh
                                    or self._display_enabled != self._sent_display):
                self._wake()

    def _receive_into(self, target, timeout=IO_TIMEOUT):
        view = memoryview(target)
        deadline = None if timeout is None else time.monotonic() + timeout
        while view:
            if self._stopping.is_set():
                raise Disconnected()
            self._send_input()
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                raise TimeoutError("Incomplete console message")
            readers, _, _ = select.select(
                [self._transport, self._wake_read], [], [], remaining)
            if self._wake_read in readers:
                self._drain_wake()
                self._send_input()
            if self._transport in readers:
                try:
                    received = self._transport.recv_into(view)
                except BlockingIOError:
                    continue
                if received == 0:
                    raise Disconnected()
                self._wire_bytes += received
                view = view[received:]

    def _receive(self, size, timeout=IO_TIMEOUT):
        data = bytearray(size)
        self._receive_into(data, timeout)
        return data

    def _resize(self, width, height):
        if not (0 < width <= MAX_WIDTH and 0 < height <= MAX_HEIGHT):
            raise ProtocolError("Unsupported console dimensions")
        with self._lock:
            self._width, self._height = width, height
            self._base = False
            self._latest = None
        self._pixels = bytearray(width * height * 4)

    def _handshake(self):
        version = self._receive(12)
        if version != b"RFB 003.008\n":
            raise ProtocolError("The managed console requires RFB 3.8")
        self._send(version)
        count = self._receive(1)[0]
        if count == 0:
            raise ProtocolError("The console rejected the connection")
        if 1 not in self._receive(count):
            raise ProtocolError("The managed UNIX console requires socket-based access")
        self._send(b"\x01")
        if struct.unpack(">I", self._receive(4))[0] != 0:
            raise ProtocolError("Console authentication failed")
        self._send(b"\x01")
        width, height = struct.unpack(">HH", self._receive(4))
        self._resize(width, height)
        self._receive(16)  # replace the server pixel format with canonical RGB
        name_length = struct.unpack(">I", self._receive(4))[0]
        if name_length > 4096:
            raise ProtocolError("Invalid console name")
        self._receive(name_length)

        self._send(struct.pack(">B3xBBBBHHHBBB3x", 0, 32, 24, 0, 1,
                               255, 255, 255, 16, 8, 0))
        with self._lock:
            display = self._display_enabled
        self._set_encodings(display)
        with self._lock:
            self._connected = True
            self._message = "Connected"
        self._request(False)

    def _set_encodings(self, display):
        # Older servers ignore the hint. Keep decoding any updates from
        # them so that their persistent zlib stream stays synchronized.
        encodings = (ZLIB, RAW, DESKTOP_SIZE) if self.compressed else (RAW, DESKTOP_SIZE)
        if not display:
            encodings += (INPUT_ONLY,)
        self._send(struct.pack(">BBH", 2, 0, len(encodings)) +
                   struct.pack(">" + "i" * len(encodings), *encodings))
        self._sent_display = display

    def _request(self, incremental):
        self._send(struct.pack(">BBHHHH", 3, int(incremental), 0, 0,
                               self._width, self._height))

    def _inflate_into(self, length, target):
        # Keep one wire deadline across reads. Bounding the input also
        # prevents zlib copying a frame-sized unconsumed_tail at each step.
        deadline = time.monotonic() + IO_TIMEOUT
        while length:
            count = min(length, INFLATE_STEP)
            payload = self._receive(count, deadline - time.monotonic())
            length -= count
            while payload:
                # Reserve one byte past the last expected pixel to detect
                # excess output. bhyve uses one persistent Z_SYNC_FLUSH stream.
                limit = len(target) + 1 if len(target) <= INFLATE_STEP else INFLATE_STEP
                part = self._inflater.decompress(payload, limit)
                if (len(part) > len(target) or self._inflater.eof or self._inflater.unused_data
                        or not part and len(self._inflater.unconsumed_tail) == len(payload)):
                    raise ProtocolError("Invalid compressed rectangle")
                target[:len(part)] = part
                target = target[len(part):]
                payload = self._inflater.unconsumed_tail
                # One tiny wire payload can produce an entire screen.
                if self._stopping.is_set():
                    raise Disconnected()
                self._send_input()
        if target:
            raise ProtocolError("Invalid compressed rectangle")

    def _rectangle(self, x, y, width, height, encoding):
        if (width == 0 or height == 0 or x + width > self._width
                or y + height > self._height):
            raise ProtocolError("Rectangle lies outside the framebuffer")
        size = width * height * 4
        offset = (y * self._width + x) * 4
        if encoding == RAW and width == self._width:
            self._receive_into(memoryview(self._pixels)[offset:offset + size])
            return
        if encoding == RAW:
            pixels = self._receive(size)
        elif encoding == ZLIB:
            length = struct.unpack(">I", self._receive(4))[0]
            if not 0 < length <= min(size + size // 8 + 65536, MAX_FRAME + MAX_FRAME // 8):
                raise ProtocolError("Invalid compressed rectangle length")
            if size > INFLATE_STEP or length > INFLATE_STEP:
                if width == self._width:
                    self._inflate_into(length, memoryview(self._pixels)[offset:offset + size])
                    return
                pixels = bytearray(size)
                self._inflate_into(length, memoryview(pixels))
            else:
                pixels = self._inflater.decompress(self._receive(length), size + 1)
                if (len(pixels) != size or self._inflater.unconsumed_tail
                        or self._inflater.unused_data or self._inflater.eof):
                    raise ProtocolError("Invalid compressed rectangle")
        else:
            raise ProtocolError(f"Unsupported console encoding {encoding}")

        if width == self._width:
            self._pixels[offset:offset + size] = pixels
            return pixels
        row_bytes = width * 4
        for row in range(height):
            dest = offset + row * self._width * 4
            source = row * row_bytes
            self._pixels[dest:dest + row_bytes] = pixels[source:source + row_bytes]

        # _receive and zlib each own this storage. No second copy is
        # required to pass a decoded tile to the GUI.
        return pixels

    def _frame(self, pending, tiles, bounds):
        # Retain changes the GUI has not taken yet. Repeated writes to a
        # tile need only the last copy, in wire order relative to overlaps.
        changes = dict(pending.regions()) if pending else {}
        for rect, pixels in tiles:
            changes.pop(rect, None)
            changes[rect] = pixels
        limit = self._width * self._height // 2
        if (tiles and len(changes) <= MAX_PATCHES
                and sum(w * h for _, _, w, h in changes) < limit):
            parts = []
            for rect, pixels in changes.items():
                if pixels is None:  # Full-width bands can arrive in place.
                    _, y, w, h = rect
                    pixels = bytes(memoryview(self._pixels)[y * w * 4:(y + h) * w * 4])
                parts.append((rect, pixels))
            rect, pixels = parts[0]
            return Frame(self._width, self._height, pixels, rect, tuple(parts[1:]))

        # Many adjacent tiles are still cheap to send as one rectangle.
        left, top, right, bottom = bounds
        if pending:
            for (x, y, w, h), _ in pending.regions():
                left, top = min(left, x), min(top, y)
                right, bottom = max(right, x + w), max(bottom, y + h)
        w, h = right - left, bottom - top
        if w * h < limit:
            stride = self._width * 4
            rows = memoryview(self._pixels)
            pixels = b"".join(rows[y * stride + left * 4:y * stride + right * 4]
                              for y in range(top, bottom))
            return Frame(self._width, self._height, pixels, (left, top, w, h))
        return Frame(self._width, self._height, bytes(self._pixels))

    def _update(self):
        with self._lock:
            generation = self._generation
        _, count = struct.unpack(">BH", self._receive(3))
        if count > MAX_RECTS:
            raise ProtocolError("Too many framebuffer rectangles")
        resized = False
        tiles = []
        tile_bytes = 0
        left, top, right, bottom = self._width, self._height, 0, 0
        for index in range(count):
            x, y, width, height, encoding = struct.unpack(">HHHHi", self._receive(12))
            if encoding == DESKTOP_SIZE:
                if x or y or index != count - 1:
                    raise ProtocolError("Invalid framebuffer resize")
                self._resize(width, height)
                resized = True
            else:
                pixels = self._rectangle(x, y, width, height, encoding)
                if self.patches:
                    tile_bytes += width * height * 4
                    if count <= MAX_PATCHES and tile_bytes * 2 < len(self._pixels):
                        tiles.append(((x, y, width, height), pixels))
                    elif tiles:
                        tiles.clear()
                    left, top = min(left, x), min(top, y)
                    right, bottom = max(right, x + width), max(bottom, y + height)
        if count:
            with self._lock:
                # DesktopSize allocates a blank buffer. Wait for its first
                # pixel update before publishing the new dimensions.
                display = self._display_enabled and not resized
                pending = self._latest
                incremental = (self.patches and self._base
                               and (pending is None or pending.rect is not None))
            frame = None
            if display:
                if incremental:
                    frame = self._frame(pending, tiles, (left, top, right, bottom))
                else:
                    frame = Frame(self._width, self._height, bytes(self._pixels))
            with self._lock:
                # A pause and resume during decode invalidates the GUI base.
                publish = self._display_enabled and generation == self._generation
                notify = publish and frame is not None and self._latest is None
                if publish:
                    self._latest = frame
                self._updates += 1
            # A slow consumer only needs one wakeup for the newest image.
            # It may call snapshot() immediately, so signal outside the lock.
            if notify and self.frame_ready is not None:
                self.frame_ready(self)
        self._request(not resized)

    def _messages(self):
        while not self._stopping.is_set():
            kind = self._receive(1, timeout=None)[0]
            if kind == 0:
                self._update()
            elif kind == 2:  # bell
                continue
            elif kind == 3:  # server clipboard; the viewer does not use it
                length = struct.unpack(">3xI", self._receive(7))[0]
                if length > MAX_TEXT:
                    raise ProtocolError("Clipboard message exceeds the size limit")
                self._receive(length)
            else:
                raise ProtocolError(f"Unknown console message {kind}")

    def run(self):
        message = "Console disconnected"
        try:
            transport = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self._transport = transport
            transport.settimeout(3)
            transport.connect(self.path)
            transport.setblocking(False)
            self._handshake()
            self._messages()
        except Disconnected:
            pass
        except (OSError, ProtocolError, zlib.error) as exc:
            message = str(exc)
        finally:
            with self._lock:
                self._connected = False
                if self._stopping.is_set() and self._message.startswith("Input queue full"):
                    message = self._message
                self._message = message
                self._input.clear()
            if self._transport is not None:
                self._transport.close()
            self._wake_read.close()
            self._wake_write.close()
