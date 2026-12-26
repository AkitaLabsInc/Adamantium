# SPDX-License-Identifier: BSD-2-Clause
"""Read complete GPU frames from a managed IVSHMEM or VirtIO scanout."""

from collections import deque
import ctypes
from dataclasses import dataclass
import os
from pathlib import Path
import stat
import threading
import time
import weakref

from rfbclient import Frame
from vmagent import valid_name


LIBRARY = "/usr/libexec/vmframe.so"
VMM_IO = Path("/dev/vmm.io")


class FrameInfo(ctypes.Structure):
    _fields_ = [("epoch", ctypes.c_uint64), ("sequence", ctypes.c_uint64),
                ("capture_ns", ctypes.c_uint64), ("width", ctypes.c_uint32),
                ("height", ctypes.c_uint32)]


@dataclass(frozen=True)
class SharedStatus:
    connected: bool
    message: str
    updates: int
    wire_bytes: int
    frame: Frame | None
    dropped: int
    age: float


def region_size(value):
    try:
        size = int(value or 0)
    except (TypeError, ValueError):
        return 0
    if 1024 ** 2 <= size <= 512 * 1024 ** 2 and size & (size - 1) == 0:
        return size
    return 0


def shared_endpoint(vm, source="ivshmem"):
    if not valid_name(vm) or source not in ("ivshmem", "gpu"):
        return None
    path = VMM_IO / (vm + "." + source)
    try:
        info = path.lstat()
        # display_mem_viewer_access grants read-only access to wheel.
        if (stat.S_ISCHR(info.st_mode) and info.st_uid == info.st_gid == 0
                and stat.S_IMODE(info.st_mode) in (0o600, 0o640)):
            return path
    except OSError:
        pass
    return None


def load_reader(path):
    library = ctypes.CDLL(path, use_errno=True)
    library.vmframe_open.argtypes = (ctypes.c_char_p, ctypes.c_size_t)
    library.vmframe_open.restype = ctypes.c_void_p
    library.vmframe_close.argtypes = (ctypes.c_void_p,)
    library.vmframe_close.restype = None
    library.vmframe_alive.argtypes = (ctypes.c_void_p,)
    library.vmframe_alive.restype = ctypes.c_int
    library.vmframe_read.argtypes = (ctypes.c_void_p, ctypes.POINTER(FrameInfo),
                                     ctypes.c_void_p, ctypes.c_size_t)
    library.vmframe_read.restype = ctypes.c_int
    return library


class PixelBuffers:
    """Reuse storage only after every view of a published frame is gone."""

    def __init__(self):
        # deque append/pop are thread-safe. A late GUI release must never
        # wait for the reader, including during shutdown or a resize.
        self.free = deque(maxlen=2)

    def acquire(self, length):
        while True:
            try:
                storage = self.free.pop()
            except IndexError:
                storage = bytearray(length)
                break
            if len(storage) == length:
                break
        target = (ctypes.c_ubyte * length).from_buffer(storage)
        # Views and their slices keep the ctypes exporter alive. The callback
        # holds only its backing store, never a reference to the exporter.
        weakref.finalize(target, self.free.append, storage)
        return target


class SharedFrameSession(threading.Thread):
    """One reader per display. The GUI only receives complete, owned frames."""

    def __init__(self, path, size, library=LIBRARY):
        super().__init__(name="bhyve-shared-display", daemon=True)
        self.path = os.fsencode(path)
        self.size = size
        self.library = library
        self._stopping = threading.Event()
        self._visible = threading.Event()
        self._visible.set()
        self._foreground = threading.Event()
        self._foreground.set()
        self._lock = threading.Lock()
        self._connected = False
        self._waiting = ("Waiting for the VirtIO GPU scanout…" if self.path.endswith(b".gpu")
                         else "Waiting for the guest capture producer…")
        self._message = self._waiting
        self._latest = None
        self.frame_ready = None
        self._updates = self._bytes = self._dropped = 0
        self._last_frame = 0.0

    def snapshot(self):
        with self._lock:
            age = time.monotonic() - self._last_frame if self._last_frame else 0
            result = SharedStatus(self._connected, self._message, self._updates,
                                  self._bytes, self._latest, self._dropped, age)
            self._latest = None
            return result

    def stop(self):
        self._stopping.set()
        self._visible.set()
        self._foreground.set()

    def set_background(self, limited):
        if limited and not self._stopping.is_set():
            self._foreground.clear()
        else:
            self._foreground.set()

    def set_visible(self, visible):
        if visible or self._stopping.is_set():
            self._visible.set()
        else:
            self._visible.clear()

    def run(self):
        reader = None
        try:
            library = load_reader(self.library)
            reader = library.vmframe_open(self.path, self.size)
            if not reader:
                raise OSError(ctypes.get_errno(), "Could not map shared display")
            info = FrameInfo()
            epoch = sequence = 0
            check_at = 0.0
            buffers = PixelBuffers()
            while not self._stopping.is_set():
                if not self._visible.is_set():
                    # A minimized display needs no polling or frame copies.
                    # Recheck the mapping before touching the region again.
                    self._visible.wait()
                    if self._stopping.is_set():
                        break
                    check_at = 0.0
                # Pace only optional copies for an inactive window while the
                # user interacts elsewhere. Focus changes wake us immediately.
                if not self._foreground.is_set():
                    delay = self._last_frame + 1 / 30 - time.monotonic()
                    if delay > 0:
                        self._foreground.wait(delay)
                        continue
                now = time.monotonic()
                if now >= check_at:
                    if not library.vmframe_alive(reader):
                        raise OSError("Shared region was replaced or removed")
                    check_at = now + 0.5
                result = library.vmframe_read(reader, ctypes.byref(info), None, 0)
                if result < 0:
                    raise OSError(ctypes.get_errno(), "Invalid shared-frame protocol")
                if result == 2:
                    width, height = info.width, info.height
                    # The native reader validates every offset before copying.
                    # This independent bound also protects the Python allocator.
                    if not 0 < width <= 3840 or not 0 < height <= 2160:
                        raise OSError("Invalid shared image dimensions")
                    length = width * height * 4
                    target = buffers.acquire(length)
                    result = library.vmframe_read(reader, ctypes.byref(info),
                                                  target, length)
                    if result < 0:
                        raise OSError(ctypes.get_errno(), "Invalid shared-frame protocol")
                    if result == 1:
                        # A producer restart can change resolution between the
                        # probe and copy. Use only the actual populated image.
                        used = info.width * info.height * 4
                        pixels = memoryview(target).cast("B")[:used].toreadonly()
                        with self._lock:
                            if epoch == info.epoch and info.sequence > sequence:
                                self._dropped += info.sequence - sequence - 1
                            elif epoch != info.epoch:
                                self._dropped = 0
                            notify = self._latest is None
                            if not notify:
                                self._dropped += 1
                            epoch, sequence = info.epoch, info.sequence
                            read_ns = time.monotonic_ns()
                            self._latest = Frame(info.width, info.height, pixels,
                                                 capture_ns=info.capture_ns, read_ns=read_ns)
                            self._connected = True
                            self._message = "Shared GPU display"
                            self._last_frame = read_ns / 1e9
                            self._updates += 1
                            self._bytes += len(pixels)
                        del pixels, target
                        if notify and self.frame_ready is not None:
                            self.frame_ready(self)
                        continue
                    del target
                if result == 3:
                    with self._lock:
                        self._connected = False
                        self._latest = None
                        self._message = self._waiting
                        self._last_frame = 0.0
                # Keep latency low during interaction, back off on static
                # desktops and while waiting for the producer to start.
                active = self._connected and now - self._last_frame < 0.25
                self._stopping.wait(0.001 if active else 0.005 if self._connected else 0.010)
        except (OSError, ValueError) as exc:
            with self._lock:
                self._message = str(exc)
        finally:
            if reader:
                library.vmframe_close(reader)
            with self._lock:
                self._connected = False
                self._latest = None
