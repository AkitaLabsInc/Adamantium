#!/usr/local/bin/python3
# SPDX-License-Identifier: BSD-2-Clause
"""Native desktop management and viewing for FreeBSD bhyve profiles."""

import argparse
from dataclasses import dataclass
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import stat
import sys
import time

# Installed beside the other desktop helpers; the source directory also
# supports running this component directly.
sys.path.append("/usr/local/libexec/freebsd-desktop")
from desktoptheme import plasma_fallback
from rfbclient import ConsoleSession
from sharedframe import SharedFrameSession, region_size, shared_endpoint
from vmagent import valid_name, VIEW_ROOT, VMM_ROOT
from vmquick import CleanCopy, QuickLaunch, pin_to_dock, SystemHealth, SYSCTLS, host_metrics
from vmworkspace import LinuxApp, WorkspaceStore, guest_id, valid_id

from PyQt6.QtCore import (QEvent, QObject, QProcess, QPropertyAnimation, QRect, QRectF,
                          Qt, QTimer, pyqtSignal, pyqtSlot)
from PyQt6.QtGui import QColor, QIcon, QImage, QKeySequence, QPainter, QPalette, QRadialGradient, QShortcut
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QFrame, QHBoxLayout,
    QFileDialog, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow,
    QMessageBox, QPushButton, QScrollArea, QSpinBox, QSplitter, QTabWidget,
    QGraphicsOpacityEffect, QMenu, QPlainTextEdit, QSizePolicy, QStyle, QToolButton, QVBoxLayout, QWidget,
)


PROFILE_ROOT = Path("/etc/bhyve")
JAIL_ROOT = Path("/etc/jail.conf.d")
LINUXBOX = "/usr/local/bin/linuxbox"
ADMIN = "/usr/local/libexec/freebsd-desktop/desktop-admin"
PKEXEC = "pkexec"
MOONLIGHT = "/usr/local/bin/moonlight-qt"
HOST = re.compile(r"[A-Za-z0-9:.%_][A-Za-z0-9:.%_-]{0,254}\Z")
MAX_OUTPUT = 1024 * 1024
STOP_TIMEOUT = 120


@dataclass(frozen=True)
class Guest:
    key: str
    vm: str
    profile: str | None
    settings: dict
    devices: tuple
    jails: tuple
    present: bool
    phase: str = ""
    managed: bool = False
    endpoint: Path | None = None

    @property
    def status(self):
        if self.phase == "recovering":
            return "Recovering"
        if self.present:
            return "Running"
        if self.phase == "starting":
            return "Starting"
        if self.phase == "running":
            return "Starting / recovery"
        return "Stopped"

    @property
    def can_tile(self):
        return (self.managed and self.present and self.phase != "recovering" and
                (self.settings.get("console") == "managed" or
                 self.settings.get("shared_view") == "managed"))

    @property
    def quick_action(self):
        if self.can_tile:
            return "Open display"
        if (self.profile and not self.present and not self.managed and
                not self.phase and not self.devices and not self.jails):
            return "Start"
        return "Review"

    @property
    def display_identity(self):
        return (self.vm, self.managed, self.present, self.phase == "recovering",
                self.endpoint, *(self.settings.get(key) for key in
                                 ("console", "shared_view", "shared_device", "shared_size")))

    @property
    def agent(self):
        return self.managed and self.settings.get("agent") == "managed"


def exchange_profiles(guest, directory=None):
    """Only offer SSH profiles explicitly associated with the selected VM."""
    if directory is None:
        directory = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "linuxbox/profiles"
    result = {}
    for path in sorted(directory.glob("*.json")):
        try:
            if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", path.stem)
                    or not stat.S_ISREG(path.lstat().st_mode) or path.stat().st_size > 65536):
                continue
            item = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(item, dict) or item.get("backend") != "vm":
                continue
            if item.get("start_guest") and item.get("start_profile"):
                continue
            if not (item.get("start_guest") == guest.vm or
                    (guest.profile and item.get("start_profile") == guest.profile)):
                continue
            if (isinstance(item.get("user"), str) and isinstance(item.get("target"), str)
                    and valid_name(item["target"]) and valid_name(item["user"])):
                result[path.stem] = f"{item['user']}@{item['target']}"
        except (OSError, ValueError, RecursionError):
            continue
    return result


def settings_from(path):
    settings, devices, jails = {}, [], []
    try:
        with path.open(encoding="utf-8") as file:
            for line in file:
                if line.startswith("#"):
                    continue
                key, sep, value = line.rstrip("\n").partition("=")
                if not sep:
                    continue
                if key == "device":
                    devices.append(value)
                elif key == "jail":
                    jails.append(value)
                else:
                    settings[key] = value
    except (OSError, UnicodeError):
        return {}, (), ()
    return settings, tuple(devices), tuple(jails)


def trusted_state(directory):
    """Managed metadata is published by the root-owned profile runner."""
    try:
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            return {}
        path = directory / "state"
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            return {}
        return settings_from(path)[0]
    except OSError:
        return {}


def console_endpoint(directory):
    path = directory / "console.sock"
    try:
        info = path.lstat()
        if stat.S_ISSOCK(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o007:
            return path
    except OSError:
        pass
    return None


def discover_guests(profile_root=PROFILE_ROOT, view_root=VIEW_ROOT, vmm_root=VMM_ROOT):
    profiles = {}
    try:
        for path in sorted(profile_root.glob("*.profile")):
            name = path.stem
            if not valid_name(name):
                continue
            settings, devices, jails = settings_from(path)
            # An unreadable or incomplete profile is not a launch target.
            # Its active journal, if any, still appears below.
            vm = settings.get("vm", "")
            if valid_name(vm):
                profiles[name] = (vm, settings, devices, jails)
    except OSError:
        pass

    running = set()
    try:
        running = {item.name for item in vmm_root.iterdir() if valid_name(item.name)}
    except OSError:
        pass

    states = {}
    try:
        for directory in view_root.iterdir():
            if not valid_name(directory.name):
                continue
            values = trusted_state(directory)
            if values.get("vm") != directory.name:
                continue
            states[directory.name] = values
    except OSError:
        pass

    guests = []
    represented = set()
    claimed = set()
    for profile, (vm, settings, devices, jails) in profiles.items():
        # A profile may have been edited after launch. Use the active
        # journal's VM identity and socket settings during that session.
        active = next((name for name, values in states.items()
                       if values.get("profile") == profile), None)
        if active is not None:
            vm = active
            state = states[vm]
            settings = {**settings, **state}
            claimed.add(vm)
        else:
            state = {}
        represented.add(vm)
        endpoint = console_endpoint(view_root / vm) if state.get("console") == "managed" else None
        guests.append(Guest("profile/" + profile, vm, profile, settings, devices, jails,
                            vm in running, state.get("phase", ""), bool(state), endpoint))

    # Manual VMs and active profiles whose file is no longer readable still
    # appear in the inventory. Only a known profile is eligible for launch.
    for vm in sorted((running | states.keys()) - claimed):
        if vm in represented and vm not in states:
            continue
        state = states.get(vm, {})
        endpoint = console_endpoint(view_root / vm) if state.get("console") == "managed" else None
        guests.append(Guest("vm/" + vm, vm, None, state, (), (), vm in running,
                            state.get("phase", ""), bool(state), endpoint))
    return guests


# X11 keysyms are the keyboard representation used by RFB. Prefer Qt's
# native keysym on X11/Wayland, and handle standard and keypad keys directly.
KEYS = {
    Qt.Key.Key_Backspace: 0xff08, Qt.Key.Key_Tab: 0xff09,
    Qt.Key.Key_Backtab: 0xff09, Qt.Key.Key_Return: 0xff0d,
    Qt.Key.Key_Enter: 0xff8d, Qt.Key.Key_Escape: 0xff1b,
    Qt.Key.Key_Insert: 0xff63, Qt.Key.Key_Delete: 0xffff,
    Qt.Key.Key_Home: 0xff50, Qt.Key.Key_End: 0xff57,
    Qt.Key.Key_Left: 0xff51, Qt.Key.Key_Up: 0xff52,
    Qt.Key.Key_Right: 0xff53, Qt.Key.Key_Down: 0xff54,
    Qt.Key.Key_PageUp: 0xff55, Qt.Key.Key_PageDown: 0xff56,
    Qt.Key.Key_Shift: 0xffe1, Qt.Key.Key_Control: 0xffe3,
    Qt.Key.Key_Alt: 0xffe9, Qt.Key.Key_Meta: 0xffeb,
    Qt.Key.Key_AltGr: 0xfe03, Qt.Key.Key_CapsLock: 0xffe5,
    Qt.Key.Key_NumLock: 0xff7f, Qt.Key.Key_ScrollLock: 0xff14,
    Qt.Key.Key_Pause: 0xff13, Qt.Key.Key_Print: 0xff61,
    Qt.Key.Key_Menu: 0xff67,
}


def keysym(event):
    native = int(event.nativeVirtualKey())
    if 0xfe00 <= native <= 0xffff or 0x01000100 <= native <= 0x0110ffff:
        return native
    key = event.key()
    if event.modifiers() & Qt.KeyboardModifier.KeypadModifier:
        if Qt.Key.Key_0 <= key <= Qt.Key.Key_9:
            return 0xffb0 + key - Qt.Key.Key_0
        keypad = {Qt.Key.Key_Plus: 0xffab, Qt.Key.Key_Minus: 0xffad,
                  Qt.Key.Key_Asterisk: 0xffaa, Qt.Key.Key_Slash: 0xffaf,
                  Qt.Key.Key_Period: 0xffae, Qt.Key.Key_Enter: 0xff8d}
        if key in keypad:
            return keypad[key]
    if key in KEYS:
        return KEYS[key]
    if Qt.Key.Key_F1 <= key <= Qt.Key.Key_F35:
        return 0xffbe + key - Qt.Key.Key_F1
    text = event.text()
    if text and text[0].isprintable():
        value = ord(text[0])
        return value if value <= 0xff else 0x01000000 | value
    if 0x20 <= native <= 0xff:
        return native
    if Qt.Key.Key_A <= key <= Qt.Key.Key_Z:
        return key if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else key + 32
    if 0x20 <= key < 0x100:
        return key
    return None


def pointer_buttons(buttons):
    result = 0
    for button, mask in ((Qt.MouseButton.LeftButton, 1),
                         (Qt.MouseButton.MiddleButton, 2),
                         (Qt.MouseButton.RightButton, 4)):
        if buttons & button:
            result |= mask
    return result


class ConsoleCanvas(QWidget):
    def __init__(self):
        super().__init__()
        # paintEvent covers every dirty pixel, including the letterbox.
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setMinimumSize(320, 200)
        self.image = QImage()
        self.frame_bytes = None
        self.capture_ns = self.read_ns = 0
        self.session = None
        self.scaled_input = False
        self.pressed = {}
        self.button_mask = 0
        self.last_point = (0, 0)
        self.wheel_remainder = [0, 0]
        self.fit = True
        self.notice = "Select a guest with a managed console"
        self.last_input = 0.0
        self.trace = os.environ.get("ADAMANTIUM_VIEWER_TRACE") == "1"
        self.trace_start = self.trace_accept = 0
        self.first_frame = None
        self.interactive = None

    def mark_input(self, measure=False):
        now = time.monotonic()
        if self.trace and measure and not self.trace_start:
            self.trace_start = time.monotonic_ns()
        if self.interactive and now - self.last_input > 0.5:
            self.interactive()
        self.last_input = now

    def show_frame(self, frame):
        self.capture_ns, self.read_ns = frame.capture_ns, frame.read_ns
        if frame.rect:
            if (self.image.width(), self.image.height()) != (frame.width, frame.height):
                if self.session:
                    self.session.resume_display()
                return
            # Paint the ordered changes in a single pass. Qt combines
            # the clipped update regions without repainting the gaps.
            target = self.target()
            scale = target.width() / frame.width
            painter = QPainter(self.image)
            try:
                for (x, y, width, height), pixels in frame.regions():
                    patch = QImage(pixels, width, height, width * 4, QImage.Format.Format_RGB32)
                    painter.drawImage(x, y, patch)
                    area = QRectF(target.x() + x * scale, target.y() + y * scale,
                                  width * scale, height * scale).toAlignedRect()
                    self.update(area.adjusted(-2, -2, 2, 2))
            finally:
                painter.end()
            if self.trace_start and not self.trace_accept:
                self.trace_accept = time.monotonic_ns()
            return
        if self.trace_start and not self.trace_accept:
            self.trace_accept = time.monotonic_ns()
        first = self.image.isNull()
        # Retain the backing bytes for as long as Qt uses the image.
        resized = (self.image.width(), self.image.height()) != (frame.width, frame.height)
        self.image = QImage(frame.pixels, frame.width, frame.height,
                            frame.width * 4, QImage.Format.Format_RGB32)
        self.frame_bytes = frame.pixels
        if first and self.first_frame:
            self.first_frame()
        if resized and not self.fit:
            self.setFixedSize(frame.width, frame.height)
        if resized:
            self.update()
        else:
            self.update(self.target().toAlignedRect())

    def clear_frame(self):
        self.trace_start = self.trace_accept = 0
        self.capture_ns = self.read_ns = 0
        # A GPU scanout may disappear while the firmware input channel
        # stays connected. Release a drag before losing its scale factors.
        self.release_input()
        self.image = QImage()
        self.frame_bytes = None
        self.update()

    def target(self):
        if self.image.isNull():
            return QRectF()
        scale = min(self.width() / self.image.width(),
                    self.height() / self.image.height()) if self.fit else 1.0
        width, height = self.image.width() * scale, self.image.height() * scale
        return QRectF((self.width() - width) / 2, (self.height() - height) / 2,
                      width, height)

    def paintEvent(self, event):
        painter = QPainter(self)
        if self.image.isNull():
            glow = QRadialGradient(self.width() * .5, self.height() * .4,
                                   max(self.width(), self.height()) * .68)
            glow.setColorAt(0, QColor("#203345"))
            glow.setColorAt(1, QColor("#0b0f15"))
            painter.fillRect(self.rect(), glow)
        else:
            painter.fillRect(self.rect(), QColor("#0b0f15"))
        if not self.image.isNull():
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, self.fit)
            painter.drawImage(self.target(), self.image)
            if self.trace_accept:
                now = time.monotonic_ns()
                print(f"vmcenter {self.window().windowTitle()} "
                      f"input_to_next_frame_ms={(self.trace_accept - self.trace_start) / 1e6:.3f} "
                      f"frame_to_paint_ms={(now - self.trace_accept) / 1e6:.3f}", file=sys.stderr)
                self.trace_start = self.trace_accept = 0
        if self.notice and not self.image.isNull():
            painter.fillRect(self.rect(), QColor(11, 15, 21, 190))
            painter.setPen(QColor("#b9c8d7"))
            painter.drawText(self.rect().adjusted(24, 24, -24, -24),
                             Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                             self.notice)

    def map_pointer(self, position):
        target = self.target()
        if target.isEmpty():
            return None
        x = int((position.x() - target.x()) * self.image.width() / target.width())
        y = int((position.y() - target.y()) * self.image.height() / target.height())
        return (max(0, min(self.image.width() - 1, x)),
                max(0, min(self.image.height() - 1, y)))

    def mouse(self, event, motion):
        if self.session:
            self.mark_input(not motion)
        if self.session is None:
            return
        point = self.map_pointer(event.position())
        if point is not None:
            self.last_point = point
            self.button_mask = pointer_buttons(event.buttons())
            self.send_pointer(*point, self.button_mask, motion=motion)

    def send_pointer(self, x, y, buttons, motion=False):
        if self.scaled_input:
            self.session.pointer_scaled(x, y, self.image.width(), self.image.height(),
                                        buttons, motion=motion)
        else:
            self.session.pointer(x, y, buttons, motion=motion)

    def mousePressEvent(self, event):
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        self.mouse(event, False)

    def mouseReleaseEvent(self, event):
        self.mouse(event, False)

    def mouseMoveEvent(self, event):
        self.mouse(event, True)

    def wheelEvent(self, event):
        if self.session is None:
            return
        point = self.map_pointer(event.position())
        if point is None:
            return
        self.mark_input()
        if event.phase() == Qt.ScrollPhase.ScrollBegin:
            self.wheel_remainder = [0, 0]
        delta = event.angleDelta()
        # RFB sends a button pair for each wheel notch. High-resolution
        # wheels can split Qt's 120 units per notch over many input events.
        for axis, (value, positive, negative) in enumerate(((delta.y(), 8, 16), (delta.x(), 32, 64))):
            pending = self.wheel_remainder[axis]
            if pending * value > 0:
                value += pending
            if not value:
                continue
            steps, partial = divmod(abs(value), 120)
            self.wheel_remainder[axis] = partial if value > 0 else -partial
            if steps:
                self.last_point = point
            for _ in range(min(16, steps)):
                self.send_pointer(*point, self.button_mask | (positive if value > 0 else negative))
                self.send_pointer(*point, self.button_mask)
        if event.phase() == Qt.ScrollPhase.ScrollEnd:
            self.wheel_remainder = [0, 0]
        event.accept()

    def event(self, event):
        if event.type() == QEvent.Type.ShortcutOverride and self.hasFocus():
            # Reserve the two host shortcuts. All other keyboard shortcuts
            # and navigation keys can be passed through to the guest.
            modifiers = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
            if not (event.modifiers() == modifiers
                    and event.key() in (Qt.Key.Key_F11, Qt.Key.Key_F12)):
                event.accept()
                return True
        if event.type() in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease) and self.hasFocus():
            self.deliver_key(event, event.type() == QEvent.Type.KeyPress)
            return True
        return super().event(event)

    def deliver_key(self, event, down):
        if self.session is None or event.isAutoRepeat():
            return
        self.mark_input(down)
        identity = event.nativeScanCode() or event.key()
        if down:
            symbol = self.pressed.get(identity, keysym(event))
            if symbol is not None:
                self.pressed[identity] = symbol
                self.session.key(symbol, True)
        else:
            symbol = self.pressed.pop(identity, None)
            if symbol is not None:
                self.session.key(symbol, False)

    def release_input(self):
        if self.session is not None:
            for symbol in self.pressed.values():
                self.session.key(symbol, False)
            if self.button_mask:
                self.send_pointer(*self.last_point, 0)
        self.pressed.clear()
        self.button_mask = 0
        self.wheel_remainder = [0, 0]

    def focusOutEvent(self, event):
        self.release_input()
        super().focusOutEvent(event)

    def ctrl_alt_del(self):
        if self.session is None:
            return
        self.release_input()
        sequence = (0xffe3, 0xffe9, 0xffff)
        for symbol in sequence:
            self.session.key(symbol, True)
        for symbol in reversed(sequence):
            self.session.key(symbol, False)


def button(text, handler, icon=None, primary=False):
    widget = QPushButton(text)
    if icon:
        widget.setIcon(QIcon.fromTheme(icon))
    if primary:
        widget.setProperty("primary", True)
    widget.clicked.connect(handler)
    return widget


def label(text="", role=None):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    if role:
        widget.setProperty("role", role)
    return widget


def stream_args(host, app, resolution, fps, bitrate, codec, decoder, hdr, overlay, display,
                audio="stereo", vsync=True, pacing=True, yuv444=False):
    if not HOST.fullmatch(host) or not app or app.startswith("-") or any(ord(c) < 32 for c in app):
        raise ValueError("Enter a valid guest hostname and application name.")
    args = ["stream", host, app, "--resolution", resolution, "--fps", str(fps),
            "--bitrate", str(bitrate * 1000), "--display-mode", display,
            "--video-codec", codec, "--video-decoder", decoder, "--keep-awake",
            "--audio-config", audio, "--capture-system-keys", "fullscreen",
            "--no-quit-after", "--performance-overlay" if overlay else "--no-performance-overlay",
            "--hdr" if hdr else "--no-hdr", "--vsync" if vsync else "--no-vsync",
            "--frame-pacing" if pacing else "--no-frame-pacing",
            "--yuv444" if yuv444 else "--no-yuv444"]
    return args


def tile_rects(area, count):
    """Fit native window frames in the usable screen, in Qt logical pixels."""
    if not count:
        return []
    gap = 10
    width, height = area.width() - gap, area.height() - gap

    def score(columns):
        # Allow for window decorations and the display controls. Prefer
        # side-by-side windows on a landscape screen when the fit is close.
        rows = (count + columns - 1) // columns
        w, h = width // columns - gap, height // rows - gap
        return (w >= 400 and h >= 280, min(w, (h - 84) * 16 / 9), -rows)

    columns = max(range(1, count + 1), key=score)
    if count == 2 and width > height and width // 2 - gap >= 400:
        columns = 2
    rows = (count + columns - 1) // columns
    w = width // columns - gap
    h = min(height // rows - gap, w * 3 // 4 + 84)
    top = area.y() + (area.height() - rows * (h + gap) + gap) // 2
    rects = []
    for i in range(count):
        row, col = divmod(i, columns)
        items = min(count - row * columns, columns)
        left = area.x() + (area.width() - items * (w + gap) + gap) // 2
        rects.append(QRect(left + col * (w + gap), top + row * (h + gap), w, h))
    return rects


class DisplayWorkspace(QObject):
    """One inventory and one input connection per guest across display windows."""

    SERVICE = "org.adamantium.Displays"
    PATH = "/Displays"

    def __init__(self, discovery=discover_guests, store=None):
        super().__init__()
        self.store = store
        self.adaptive = store.read()["adaptive"] if store else False
        self.discovery = discovery
        self.guests = []
        self.windows = {}
        self.foreground = None
        self.tile_request = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)

    def refresh(self):
        self.guests = self.discovery()
        if self.foreground and time.monotonic() - self.foreground.canvas.last_input >= 2:
            self.foreground = None
        for window in list(self.windows.values()):
            window.update_budget()
            window.refresh()

    def interact(self, view):
        if self.foreground is view:
            return
        self.foreground = view
        for window in self.windows.values():
            window.update_budget()

    def window(self, name, *, use_last_position=True):
        if name not in self.windows:
            view = VMCenter(view_vm=name, discovery=lambda: self.guests, workspace=self)
            view.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            self.windows[name] = view
            # Restore and Tile already supply all positions. Avoid a full
            # state-file read and an intermediate resize for each display.
            if use_last_position and self.store and view.current_guest():
                item = self.store.read()["windows"].get(guest_id(view.current_guest()))
                if item:
                    self.place(view, item)
            if not self.timer.isActive():
                self.timer.start(1000)
        return self.windows[name]

    @pyqtSlot(str, result=bool)
    def display(self, name):
        if name and not valid_name(name):
            return False
        self.refresh()
        if not name:
            return self.tile()
        window = self.window(name)
        if window.isMinimized():
            window.showNormal()
        window.show()
        window.raise_()
        window.activateWindow()
        if self.store and window.current_guest():
            self.store.remember(used=guest_id(window.current_guest()))
        return True

    @staticmethod
    def placement(window):
        screen = window.screen()
        area = screen.availableGeometry()
        # Store proportions in the available area, excluding docks and panels.
        rect = (window.normalGeometry() if window.isFullScreen() or window.isMaximized()
                else window.geometry())
        def part(n, span):
            return min(10000, max(0, round(10000 * n / max(1, span))))
        return [screen.name(), part(rect.x() - area.x(), area.width()),
                part(rect.y() - area.y(), area.height()), part(rect.width(), area.width()),
                part(rect.height(), area.height()), window.canvas.fit]

    @staticmethod
    def place(window, item):
        name, x, y, w, h, fit = item
        screen = next((s for s in QApplication.screens() if s.name() == name),
                      QApplication.primaryScreen())
        area = screen.availableGeometry()
        if window.isFullScreen():
            window.fullscreen()
        if window.isMinimized() or window.isMaximized():
            window.showNormal()
        if window.canvas.fit != fit:
            window.toggle_fit()
        width = min(area.width(), max(window.minimumWidth(), round(w * area.width() / 10000)))
        height = min(area.height(), max(window.minimumHeight(), round(h * area.height() / 10000)))
        left = min(area.width() - width, round(x * area.width() / 10000))
        top = min(area.height() - height, round(y * area.height() / 10000))
        window.setGeometry(area.x() + left, area.y() + top, width, height)

    def save(self):
        layout = {guest_id(w.current_guest()): self.placement(w) for w in self.windows.values()
                  if w.current_guest() and w.current_guest().can_tile and not w.isMinimized()}
        if not layout:
            raise ValueError("Open a running guest display first.")
        if len(layout) > 48:
            raise ValueError("A workspace can hold up to 48 windows.")
        self.store.update(layout=layout)
        return len(layout)

    @pyqtSlot(result=bool)
    def restore(self):
        if not self.store:
            return False
        self.refresh()
        layout = self.store.read()["layout"]
        restored = False
        for guest in self.guests:
            item = layout.get(guest_id(guest))
            if not item or not guest.can_tile:
                continue
            self.tile_request = None
            window = self.window(guest.vm, use_last_position=False)
            window.tabs.setCurrentIndex(0)
            self.place(window, item)
            window.show()
            window.raise_()
            restored = True
        return restored

    def tile(self):
        names = sorted({g.vm for g in self.guests if g.can_tile})
        if not names:
            return False
        active = QApplication.activeWindow()
        screen = active.screen() if active else QApplication.primaryScreen()
        request = self.tile_request = object()
        views = []
        for name in names:
            window = self.window(name, use_last_position=False)
            views.append(window)
            if window.isFullScreen():
                window.fullscreen()
            window.showNormal()
            window.tabs.setCurrentIndex(0)
            if not window.canvas.fit:
                window.toggle_fit()
            window.raise_()
        # X11 decorations are only known once the WM has mapped each frame.
        def arrange():
            # A newer Tile, a restored layout or a reopened guest takes
            # precedence over this delayed adjustment.
            if self.tile_request is not request or screen not in QApplication.screens():
                return
            rects = tile_rects(screen.availableGeometry(), len(names))
            for name, window, rect in zip(names, views, rects):
                if (self.windows.get(name) is window and
                        not window.isFullScreen() and not window.isMinimized()):
                    margins = window.windowHandle().frameMargins()
                    window.resize(rect.marginsRemoved(margins).size())
                    window.move(rect.topLeft())

        arrange()
        QTimer.singleShot(180, arrange)
        return True

    def launch(self, name, restore=False):
        unavailable = ("No saved displays are running. Open the guests and save a workspace "
                       "from a display’s ••• menu." if restore else
                       "No running guests have a managed display.")
        # Plasma launches --view separately for each guest. Route subsequent
        # requests to the same user session, including repeated clicks.
        try:
            from PyQt6.QtDBus import QDBusConnection, QDBusMessage
        except ImportError:
            bus = None
        else:
            bus = QDBusConnection.sessionBus()
        if bus and bus.isConnected():
            if not bus.registerObject(self.PATH, self.SERVICE, self,
                                      QDBusConnection.RegisterOption.ExportAllSlots):
                raise RuntimeError("Could not register the display service.")
            if not bus.registerService(self.SERVICE):
                message = QDBusMessage.createMethodCall(self.SERVICE, self.PATH,
                                                         self.SERVICE, "restore" if restore else "display")
                if not restore:
                    message.setArguments([name])
                reply = bus.call(message, timeout=3000)
                if reply.type() == QDBusMessage.MessageType.ErrorMessage:
                    raise RuntimeError(reply.errorMessage())
                if not reply.arguments()[0]:
                    raise ValueError(unavailable)
                return False
        if not (self.restore() if restore else self.display(name)):
            raise ValueError(unavailable)
        return True


class DisplayNotifications(QObject):
    # The reader can finish after its window has closed. Keep the sender
    # independent of the widget so Qt can safely disconnect the receiver.
    ready = pyqtSignal(object)

    def publish(self, reader):
        self.ready.emit(reader)


class VMCenter(QMainWindow):
    def __init__(self, initial=None, discovery=discover_guests, start=False, view_vm=None,
                 workspace=None, expected_guest=None, store=None):
        super().__init__()
        self.setWindowTitle("Adamantium Virtual Machines")
        if view_vm:
            self.setMinimumSize(380, 240)
            self.resize(1060, 696)
        else:
            self.setMinimumSize(900, 580)
            self.resize(1260, 820)
        self.workspace = workspace
        self.store = workspace.store if workspace else store
        self.open_after_start = None
        self.adaptive = (workspace.adaptive if workspace else
                         self.store.read()["adaptive"] if self.store else False)
        self.paused = False
        self.discovery = discovery
        self.view_vm = view_vm
        self.initial = initial
        self.initial_key = expected_guest.key if expected_guest else None
        self.guests = {}
        self.selected = None
        self.session = None
        self.shared_probe = None
        self.shared_retry_at = 0.0
        self.input_session = None
        self.input_retry_at = 0.0
        self.want_console = False
        self.retry_at = 0.0
        self.launches = {}
        self.stopping = {}
        self.last_cpu = None
        self.last_metrics = 0.0
        self.background = False
        self.status_since = time.monotonic()
        self.start_error = ""
        self.last_rates = (0, 0, time.monotonic())
        self.admin_output = bytearray()
        self.admin_action = None
        self.admin_guest = None

        self.make_ui()
        if self.view_vm:
            self.make_display_bar()
        self.admin = QProcess(self)
        self.admin.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.admin.readyReadStandardOutput.connect(self.read_admin_output)
        self.admin.finished.connect(self.admin_finished)
        self.admin.errorOccurred.connect(self.admin_failed)
        self.host_stats = QProcess(self)
        self.host_stats.finished.connect(self.host_finished)
        self.jail_stats = QProcess(self)
        self.jail_stats.finished.connect(self.jails_finished)
        self.jail_stats.errorOccurred.connect(self.jails_error)
        self.jail_rows = None
        self.jail_retry = False
        self.refresh_timer = QTimer(self)
        self.refresh_timer.timeout.connect(self.refresh)
        if not workspace:
            self.refresh_timer.start(1000)
        self.display_timer = QTimer(self)
        # Reader notifications handle frames. Keep a slow heartbeat for
        # disconnects, producer restarts and transport statistics.
        self.display_timer.setInterval(100)
        self.display_timer.timeout.connect(self.display_update)
        self.notifications = DisplayNotifications()
        self.notifications.ready.connect(self.frame_available, Qt.ConnectionType.QueuedConnection)
        self.tabs.currentChanged.connect(self.sync_visibility)
        self.metrics_timer = QTimer(self)
        self.metrics_timer.timeout.connect(self.refresh_metrics)
        self.refresh()
        if not self.view_vm:
            self.metrics_timer.start(3000)
            self.refresh_metrics()
        guest = self.current_guest()
        if (start and guest and guest.profile == initial and self.start_button.isEnabled()
                and (expected_guest is None or expected_guest == guest)):
            def start_selected():
                # A discovery refresh or a selection change must not start a
                # different VM, or claim hardware assigned after selection.
                if (self.current_guest() == guest and self.start_button.isEnabled() and
                        guest in self.discovery()):
                    self.open_after_start = expected_guest
                    self.action("vm-start")
            QTimer.singleShot(0, start_selected)

    def make_ui(self):
        root = QWidget()
        outer = QVBoxLayout(root)
        outer.setContentsMargins(18, 16, 18, 14)
        outer.setSpacing(12)
        self.header = QWidget()
        header = QHBoxLayout(self.header)
        header.setContentsMargins(0, 0, 0, 0)
        title = label("Virtual Machines", "title")
        header.addWidget(title)
        header.addStretch()
        self.metrics = label("Adamantium host", "muted")
        header.addWidget(self.metrics)
        header.addWidget(button("Tile displays", self.tile_displays, "view-grid"))
        header.addWidget(button("Refresh", self.refresh, "view-refresh"))
        outer.addWidget(self.header)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        self.sidebar = QFrame()
        self.sidebar.setObjectName("sidebar")
        nav = QVBoxLayout(self.sidebar)
        nav.setContentsMargins(14, 14, 14, 14)
        nav.addWidget(label("Guests", "section"))
        self.guest_list = QListWidget()
        self.guest_list.currentItemChanged.connect(self.select_guest)
        nav.addWidget(self.guest_list, 4)
        nav.addSpacing(8)
        nav.addWidget(label("Jails", "section"))
        self.jail_list = QListWidget()
        self.jail_list.addItem("Loading…")
        nav.addWidget(self.jail_list, 2)
        jail_actions = QHBoxLayout()
        self.new_jail = button("New jail…", self.create_jail, "list-add")
        self.toggle_jail = button("Start", self.change_jail, "system-run")
        jail_actions.addWidget(self.new_jail)
        jail_actions.addWidget(self.toggle_jail)
        nav.addLayout(jail_actions)
        self.jail_list.currentItemChanged.connect(self.jail_controls)
        self.sidebar.setMinimumWidth(220)
        splitter.addWidget(self.sidebar)

        main = QWidget()
        layout = QVBoxLayout(main)
        layout.setContentsMargins(0 if self.view_vm else 4, 0, 0, 0)
        layout.setSpacing(10)
        self.lifecycle = QWidget()
        controls = QVBoxLayout(self.lifecycle)
        controls.setContentsMargins(0, 0, 0, 0)
        title_row = QHBoxLayout()
        self.guest_title = label("Select a guest", "guestTitle")
        self.guest_status = label("", "status")
        title_row.addWidget(self.guest_title)
        title_row.addWidget(self.guest_status)
        title_row.addStretch()
        self.check_button = button("Check", lambda: self.action("vm-check"), "dialog-ok-apply")
        self.log_button = button("Log", lambda: self.action("vm-log"), "document-open")
        self.pin_button = button("Pin to Dock", self.pin_selected, "pin")
        title_row.addWidget(self.pin_button)
        title_row.addWidget(self.check_button)
        title_row.addWidget(self.log_button)
        controls.addLayout(title_row)
        actions = QHBoxLayout()
        self.start_button = button("Start", lambda: self.action("vm-start"), "media-playback-start", True)
        self.stop_button = button("Stop", lambda: self.action("vm-stop"), "process-stop")
        self.force_stop_button = button("Force stop", lambda: self.action("vm-force-stop"), "dialog-warning")
        self.shutdown_button = button("Shut down", lambda: self.action("shutdown"), "system-shutdown")
        self.reboot_button = button("Restart", lambda: self.action("reboot"), "system-reboot")
        self.recover_button = button("Recover devices", lambda: self.action("vm-recover"), "tools-wizard")
        for widget in (self.start_button, self.stop_button, self.force_stop_button,
                       self.shutdown_button, self.reboot_button, self.recover_button):
            actions.addWidget(widget)
        actions.addStretch()
        controls.addLayout(actions)
        layout.addWidget(self.lifecycle)

        self.tabs = QTabWidget()
        self.tabs.addTab(self.make_console_tab(), "Display")
        self.tabs.addTab(self.make_stream_tab(), "GPU stream")
        self.tabs.addTab(self.make_details_tab(), "Details")
        layout.addWidget(self.tabs, 1)
        self.activity = label("Select a VM profile.", "muted")
        self.activity.setWordWrap(True)
        layout.addWidget(self.activity)
        splitter.addWidget(main)
        splitter.setSizes([250, 980])
        splitter.setStretchFactor(1, 1)
        outer.addWidget(splitter, 1)
        self.setCentralWidget(root)
        QShortcut(QKeySequence("Ctrl+Shift+F11"), self, self.fullscreen)
        QShortcut(QKeySequence("Ctrl+Shift+F12"), self, self.release_input)

    def make_display_bar(self):
        self.setWindowTitle(f"{self.view_vm} — Adamantium")
        self.centralWidget().setObjectName("viewer")
        self.centralWidget().layout().setContentsMargins(0, 0, 0, 0)
        self.centralWidget().layout().setSpacing(0)
        for widget in (self.header, self.sidebar, self.lifecycle, self.activity,
                       self.tabs.tabBar(), self.console_tools):
            widget.hide()
        self.tabs.setTabVisible(2, False)
        self.tabs.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.tabs.widget(0).layout().setContentsMargins(0, 0, 0, 0)
        self.tabs.widget(0).layout().setSpacing(0)
        self.console_status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.console_status.hide()
        self.scroll.viewport().setAutoFillBackground(False)

        bar = QWidget()
        bar.setObjectName("displayBar")
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(10, 6, 8, 6)
        layout.setSpacing(6)
        self.display_source.setAccessibleName("Display source")
        self.display_source.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.display_source.setMinimumWidth(96)
        layout.addWidget(self.display_source)
        self.signal = label("●")
        self.signal.setAccessibleName("Display status")
        layout.addWidget(self.signal)
        self.display_info = label("", "muted")
        self.display_info.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.display_info, 1)
        tile = button("Tile", self.tile_displays, "view-grid")
        tile.setToolTip("Tile running VMs on this screen")
        layout.addWidget(tile)
        self.full_button.setToolTip("Toggle full screen (Ctrl+Shift+F11)")
        layout.addWidget(self.full_button)
        self.options = QToolButton()
        self.options.setText("•••")
        self.options.setAccessibleName("Display options")
        self.options.setToolTip("Display, input and GPU streaming options")
        self.options.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.options)
        menu.aboutToShow.connect(self.display_menu)
        self.options.setMenu(menu)
        layout.addWidget(self.options)
        self.centralWidget().layout().insertWidget(0, bar)

    def display_menu(self):
        menu = self.options.menu()
        menu.clear()
        stream = self.tabs.currentIndex() == 1
        menu.addAction("Return to display" if stream else "GPU stream…",
                       lambda: self.tabs.setCurrentIndex(0 if stream else 1))
        menu.addSeparator()
        for control in (self.connect_button, self.fit_button, self.cad_button):
            action = menu.addAction(control.text(), control.click)
            action.setEnabled(control.isEnabled())
        compress = menu.addAction("Compress console", self.compression.toggle)
        compress.setCheckable(True)
        compress.setChecked(self.compression.isChecked())
        compress.setEnabled(self.compression.isEnabled())
        menu.addAction("Release input    Ctrl+Shift+F12", self.release_input)
        menu.addSeparator()
        if self.current_guest():
            menu.addAction("Pin to Dock", self.pin_selected)
        if self.workspace and self.store:
            menu.addAction("Save Workspace", self.save_layout)
            menu.addAction("Restore Workspace", self.restore_layout)
            adaptive = menu.addAction("Resource Intelligence")
            adaptive.setCheckable(True)
            adaptive.setChecked(self.adaptive)
            adaptive.triggered.connect(self.set_adaptive)
            menu.addSeparator()
        menu.addAction(self.console_status.text()).setEnabled(False)

    def pin_selected(self):
        if self.current_guest() and pin_to_dock(self, self.current_guest()):
            self.activity.setText("Pinned to Dock")
            if self.view_vm:
                self.display_info.setText("Pinned to Dock")

    def save_layout(self):
        try:
            count = self.workspace.save()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Save Workspace", str(exc))
            return
        self.display_info.setText(f"Workspace saved  ·  {count} displays")

    def restore_layout(self):
        if not self.workspace.restore():
            self.display_info.setText("No saved displays are running")

    def set_adaptive(self, enabled):
        try:
            self.store.update(adaptive=enabled)
        except OSError as exc:
            QMessageBox.warning(self, "Resource Intelligence", str(exc))
            return
        self.workspace.adaptive = enabled
        for view in self.workspace.windows.values():
            view.adaptive = enabled
            view.update_budget()

    def tile_displays(self):
        if self.workspace:
            if not self.workspace.display(""):
                self.display_info.setText("No running displays")
        else:
            # The standalone manager embeds a console. Hand its socket to
            # the display service before opening the separate windows.
            if not any(g.can_tile for g in self.guests.values()):
                self.activity.setText("No running guests have a managed display.")
                return
            self.disconnect_console()
            self.update_controls()
            ok, _ = QProcess.startDetached(sys.executable, [os.path.abspath(__file__), "--tile"])
            if not ok:
                self.activity.setText("Could not launch guest displays.")
                self.toggle_console()

    def make_console_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(8, 8, 8, 8)
        self.console_tools = QWidget()
        tools = QHBoxLayout(self.console_tools)
        tools.setContentsMargins(0, 0, 0, 0)
        self.display_source = QComboBox()
        self.display_source.currentIndexChanged.connect(self.change_display_source)
        tools.addWidget(self.display_source)
        self.connect_button = button("Connect", self.toggle_console, "network-connect", True)
        self.fit_button = button("Actual size", self.toggle_fit, "zoom-original")
        self.full_button = button("Full screen", self.fullscreen, "view-fullscreen")
        self.cad_button = button("Ctrl+Alt+Del", lambda: self.canvas.ctrl_alt_del())
        self.compression = QCheckBox("Compress")
        self.compression.toggled.connect(self.reconnect_console)
        for widget in (self.connect_button, self.fit_button, self.full_button, self.cad_button,
                       self.compression):
            tools.addWidget(widget)
        tools.addStretch()
        layout.addWidget(self.console_tools)

        self.canvas = ConsoleCanvas()
        self.canvas.interactive = self.on_interaction
        self.canvas.first_frame = self.first_frame
        center = QVBoxLayout(self.canvas)
        center.setContentsMargins(12, 10, 12, 10)
        self.card = QFrame()
        self.card.setObjectName("startupCard")
        self.card.setMaximumWidth(460)
        self.card.setMinimumWidth(264)
        center.addWidget(self.card, 0, Qt.AlignmentFlag.AlignCenter)
        card = QVBoxLayout(self.card)
        card.setContentsMargins(22, 18, 22, 18)
        card.setSpacing(9)
        self.stage = label("", "stage")
        self.stage_name = label("", "guestTitle")
        self.stage_hint = label("")
        self.stage_hint.setWordWrap(True)
        for line in (self.stage, self.stage_name, self.stage_hint):
            line.setAlignment(Qt.AlignmentFlag.AlignCenter)
            line.setTextFormat(Qt.TextFormat.PlainText)
            card.addWidget(line)
        actions = QHBoxLayout()
        self.retry_button = button("Reconnect", self.retry_display)
        self.review_button = button("Manage", self.review_guest)
        actions.addStretch()
        actions.addWidget(self.retry_button)
        actions.addWidget(self.review_button)
        actions.addStretch()
        card.addLayout(actions)
        opacity = QGraphicsOpacityEffect(self.card)
        opacity.setOpacity(1)
        self.card.setGraphicsEffect(opacity)
        self.fade = QPropertyAnimation(opacity, b"opacity", self.card)
        self.fade.setStartValue(.45)
        self.fade.setEndValue(1.0)
        self.fade.setDuration(160)
        self.scroll = QScrollArea()
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.scroll.setWidget(self.canvas)
        layout.addWidget(self.scroll, 1)
        self.console_status = label("Disconnected", "muted")
        layout.addWidget(self.console_status)
        return tab

    def first_frame(self):
        self.fade.stop()
        self.card.hide()
        if self.view_vm:
            self.display_summary("Connected", True)

    def retry_display(self):
        self.disconnect_console()
        self.want_console = True
        self.retry_at = 0.0
        self.status_since = time.monotonic()
        self.refresh()

    def review_guest(self):
        if self.view_vm:
            guest = self.current_guest()
            args = [guest.profile] if guest and guest.profile else ["--manager"]
            ok, _ = QProcess.startDetached(sys.executable, [os.path.abspath(__file__), *args])
            if ok:
                self.close()
            else:
                self.display_info.setText("Could not open Virtual Machines")
        else:
            self.tabs.setCurrentIndex(2)

    def startup(self):
        if not self.canvas.image.isNull():
            return
        guest = self.current_guest()
        name = (guest.vm if guest else self.view_vm) or "Virtual Machines"
        recover = bool(guest and guest.phase == "recovering")
        launching = bool(guest and guest.key in self.launches)
        stopping = bool(guest and guest.key in self.stopping)
        can_retry = bool(guest and guest.can_tile)
        if self.admin_action == "vm-start" and guest == self.admin_guest:
            stage, hint = "STARTING", "Authorizing startup and checking resources…"
        elif (self.admin_action in ("vm-stop", "vm-force-stop", "shutdown") and
              guest == self.admin_guest):
            stage, hint = "STOPPING", "Authorizing guest stop…"
        elif recover:
            stage, hint = "RECOVERING", "Waiting for devices to return to the host."
        elif stopping:
            stage, hint = "STOPPING", "Waiting for the guest to stop and release devices."
        elif launching or (guest and guest.phase == "starting"):
            stage, hint = "STARTING", "Waiting for the guest to start…"
        elif not guest:
            stage = "WAITING" if self.view_vm else "READY"
            hint = ("This display will reconnect when the guest starts." if self.view_vm
                    else "Select a guest or open a clean copy in Quick Launch.")
        elif not guest.present and guest.managed:
            stage, hint = "WAITING", "Waiting for the guest to restart or release devices."
        elif not guest.present:
            stage, hint = "STOPPED", "Choose Start to open this machine."
        elif not can_retry:
            stage, hint = "RUNNING", "Use the assigned display or GPU stream."
        elif not self.want_console:
            stage, hint = "DISCONNECTED", "The guest is still running."
        elif self.start_error:
            stage, hint = "RECONNECTING", self.start_error[:140]
        else:
            stage, hint = "CONNECTING", self.canvas.notice or "Waiting for the first frame…"
        if stage != self.stage.text() or name != self.stage_name.text():
            self.status_since = time.monotonic()
            self.stage.setText(stage)
            self.stage_name.setText(name)
            if self.style().styleHint(QStyle.StyleHint.SH_Widget_Animation_Duration) > 0:
                self.fade.start()
        if stage in ("STARTING", "CONNECTING", "RECONNECTING") and time.monotonic() - self.status_since > 20:
            hint = "Taking longer than usual. Check the guest log in Virtual Machines."
        self.stage_hint.setText(hint)
        self.retry_button.setVisible(can_retry and not stopping)
        self.review_button.setVisible(bool(self.view_vm or guest))
        self.review_button.setText("Manage" if self.view_vm else "Details")
        self.card.show()

    def make_stream_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.addWidget(label("Hardware-accelerated guest display", "section"))
        note = label("Connect to Sunshine in the guest using Moonlight. "
                     "The guest controls its GPU, game runtime and display.", "muted")
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addSpacing(12)
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.stream_host = QComboBox()
        self.stream_host.setEditable(True)
        self.stream_host.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.stream_app = QLineEdit("Desktop")
        self.stream_app.setMaxLength(128)
        self.resolution = QComboBox()
        for text, value in (("1920 × 1080", "1920x1080"), ("2560 × 1440", "2560x1440"),
                            ("3840 × 2160", "3840x2160"), ("1280 × 720", "1280x720")):
            self.resolution.addItem(text, value)
        self.framerate = QComboBox()
        for fps in (60, 90, 120, 144, 165, 240, 30):
            self.framerate.addItem(f"{fps} Hz", fps)
        self.bitrate = QSpinBox()
        self.bitrate.setRange(1, 500)
        self.bitrate.setValue(50)
        self.bitrate.setSuffix(" Mb/s")
        self.codec = QComboBox()
        self.codec.addItems(["auto", "H.264", "HEVC", "AV1"])
        self.decoder = QComboBox()
        self.decoder.addItems(["auto", "hardware", "software"])
        self.display_mode = QComboBox()
        self.display_mode.addItems(["fullscreen", "borderless", "windowed"])
        self.audio = QComboBox()
        self.audio.addItems(["stereo", "5.1-surround", "7.1-surround"])
        self.hdr = QCheckBox("HDR")
        self.yuv444 = QCheckBox("4:4:4 color")
        self.vsync = QCheckBox("V-Sync")
        self.pacing = QCheckBox("Frame pacing")
        self.vsync.setChecked(True)
        self.pacing.setChecked(True)
        self.overlay = QCheckBox("Performance statistics")
        self.overlay.setChecked(True)
        for title, field in (("Guest address", self.stream_host), ("Application", self.stream_app),
                             ("Resolution", self.resolution), ("Frame rate", self.framerate),
                             ("Video bitrate", self.bitrate), ("Video codec", self.codec),
                             ("Decoder", self.decoder), ("Display mode", self.display_mode),
                             ("Audio", self.audio)):
            form.addRow(title, field)
        options = QHBoxLayout()
        for option in (self.hdr, self.yuv444, self.vsync, self.pacing, self.overlay):
            options.addWidget(option)
        options.addStretch()
        form.addRow(options)
        layout.addLayout(form)
        actions = QHBoxLayout()
        self.pair_button = button("Pair", lambda: self.launch_stream(True), "network-connect")
        self.play_button = button("Open stream", lambda: self.launch_stream(False),
                                  "media-playback-start", True)
        self.address_button = button("Guest addresses", lambda: self.action("info"),
                                     "network-wired")
        for widget in (self.pair_button, self.play_button, self.address_button):
            actions.addWidget(widget)
        actions.addStretch()
        layout.addLayout(actions)
        self.stream_status = label("", "muted")
        self.stream_status.setWordWrap(True)
        layout.addWidget(self.stream_status)
        layout.addStretch()
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setWidget(tab)
        return scroll

    def make_details_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(12, 12, 12, 12)
        self.details = label("", "muted")
        self.details.setWordWrap(True)
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.details)
        row = QHBoxLayout()
        self.info_button = button("Guest information", lambda: self.action("info"), "document-properties")
        row.addWidget(self.info_button)
        self.exchange_button = button("Files and clipboard…", self.exchange, "folder-sync")
        row.addWidget(self.exchange_button)
        self.host_input = button("Host input", lambda: self.action("monitor-host"), "video-display")
        self.guest_input = button("Guest input", lambda: self.action("monitor-guest"), "video-display")
        row.addWidget(self.host_input)
        row.addWidget(self.guest_input)
        row.addStretch()
        layout.addLayout(row)
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setPlaceholderText("Guest information and profile logs appear here.")
        self.output.document().setMaximumBlockCount(500)
        layout.addWidget(self.output, 1)
        return tab

    def current_guest(self):
        return self.guests.get(self.selected)

    def refresh(self):
        guests = self.discovery()
        if self.view_vm:
            # The manager owns lifecycle operations. Keep this viewer pinned
            # to the same VM, including throughout a guest restart.
            guests = [guest for guest in guests if guest.vm == self.view_vm and guest.managed]
        old_guest = self.current_guest()
        old_selection = self.selected
        previous = self.guests
        self.guests = {guest.key: guest for guest in guests}
        now = time.monotonic()
        # A profile name can be reused for another machine. Do not carry
        # over an outstanding request to the new target.
        for key in self.launches.keys() | self.stopping.keys():
            if key not in self.guests or (key in previous and previous[key].vm != self.guests[key].vm):
                self.launches.pop(key, None)
                self.stopping.pop(key, None)
        for key in list(self.stopping):
            guest = self.guests[key]
            # Recovery runs after bhyve exits. A retained recovery journal
            # must not hide Recover devices behind the stop timeout.
            if guest.status == "Stopped" or guest.phase == "recovering":
                del self.stopping[key]
                if self.selected == key:
                    self.activity.setText(f"{guest.vm} · {guest.status}")
            elif now >= self.stopping[key]:
                del self.stopping[key]
                if self.selected == key:
                    self.activity.setText(f"{guest.vm} · still running after stop timeout")
        self.guest_list.blockSignals(True)
        old_keys = [self.guest_list.item(i).data(Qt.ItemDataRole.UserRole)
                    for i in range(self.guest_list.count())]
        changed = old_keys != [guest.key for guest in guests]
        if changed:
            self.guest_list.clear()
        # Quick Launch supplies the exact inventory key. For command-line
        # requests prefer a profile over an unrelated VM of the same name.
        requested = self.initial_key or old_selection
        if not requested and self.initial:
            requested = next((g.key for g in guests if g.profile == self.initial), None)
            if not requested:
                requested = next((g.key for g in guests if g.vm == self.initial), None)
        selected_item = None
        for index, guest in enumerate(guests):
            status = "Stopping" if guest.key in self.stopping else guest.status
            if guest.key in self.launches:
                if guest.key in self.stopping or guest.present or guest.managed:
                    del self.launches[guest.key]
                elif now >= self.launches[guest.key]:
                    del self.launches[guest.key]
                    if guest.key == old_selection:
                        self.activity.setText(f"{guest.vm} did not start in time. Open Log to check startup.")
                else:
                    status = "Launching"
            item = QListWidgetItem() if changed else self.guest_list.item(index)
            desc = f"{guest.vm}\n{status}" + (
                f"  ·  {guest.profile}" if guest.profile and guest.profile != guest.vm else "")
            if changed or item.text() != desc:
                item.setText(desc)
                item.setData(Qt.ItemDataRole.UserRole, guest.key)
                item.setIcon(QIcon.fromTheme("computer" if guest.present else "computer-laptop"))
                item.setForeground(self.palette().brush(
                    QPalette.ColorRole.Text if guest.present else QPalette.ColorRole.PlaceholderText))
            if changed:
                self.guest_list.addItem(item)
            if guest.key == requested:
                selected_item = item
        self.initial = self.initial_key = None
        if selected_item is None and guests:
            selected_item = self.guest_list.item(0)
        self.guest_list.setCurrentItem(selected_item)
        self.guest_list.blockSignals(False)
        key = selected_item.data(Qt.ItemDataRole.UserRole) if selected_item else None
        new_guest = self.guests.get(key)
        if (key != old_selection or (old_guest and new_guest and
                                     old_guest.display_identity != new_guest.display_identity)):
            self.select_guest(selected_item, None)
        elif not self.view_vm or old_guest != new_guest or not new_guest:
            self.update_controls()

        guest = self.current_guest()
        self.startup()
        if self.open_after_start:
            waiting = self.admin_action == "vm-start" or self.open_after_start.key in self.launches
            if (not guest or guest_id(guest) != guest_id(self.open_after_start)
                    or guest.phase == "recovering" or (not waiting and guest.status == "Stopped")):
                self.open_after_start = None
        if guest and guest.key in self.stopping:
            return
        if self.paused or not guest or not guest.can_tile:
            return
        if self.open_after_start and self.admin_action is None and self.store:
            self.open_after_start = None
            self.disconnect_console()
            ok, _ = QProcess.startDetached(sys.executable, [os.path.abspath(__file__), "--view", guest.vm])
            if ok:
                QTimer.singleShot(0, self.close)
                return
            self.want_console = True
        if (self.want_console and guest and self.display_source.currentData() == "auto"
                and not self.shared_mode and self.shared_probe is None
                and guest.managed and guest.present and time.monotonic() >= self.shared_retry_at):
            size = region_size(guest.settings.get("shared_size"))
            endpoint = shared_endpoint(guest.vm, guest.settings.get("shared_device", "ivshmem"))
            if endpoint and size:
                self.shared_probe = SharedFrameSession(endpoint, size)
                self.start_reader(self.shared_probe)
        if self.want_console and guest and self.session is None and time.monotonic() >= self.retry_at:
            if self.shared_mode and guest.managed and guest.present:
                size = region_size(guest.settings.get("shared_size"))
                endpoint = shared_endpoint(guest.vm, guest.settings.get("shared_device", "ivshmem"))
                if endpoint and size and guest.settings.get("shared_view") == "managed":
                    self.open_shared_display(endpoint, size)
            elif not self.shared_mode and guest.endpoint:
                self.open_console(guest.endpoint)
        if (self.want_console and guest and isinstance(self.session, SharedFrameSession)
                and self.input_session is None and time.monotonic() >= self.input_retry_at):
            self.open_shared_input(guest)

    @property
    def shared_mode(self):
        return (self.display_source.currentData() == "shared" or
                isinstance(self.session, SharedFrameSession))

    def change_display_source(self):
        wanted = self.want_console
        self.disconnect_console()
        self.want_console = wanted
        self.retry_at = 0.0
        self.refresh()

    def select_guest(self, current, previous):
        self.disconnect_console()
        self.retry_at = 0.0
        self.selected = current.data(Qt.ItemDataRole.UserRole) if current else None
        self.start_error = ""
        guest = self.current_guest()
        self.output.clear()
        self.stream_host.clear()
        self.stream_app.setText("Desktop")
        self.stream_status.clear()
        self.display_source.blockSignals(True)
        self.display_source.clear()
        if (guest and guest.settings.get("console") == "managed" and
                guest.settings.get("shared_view") == "managed"):
            self.display_source.addItem("Auto display", "auto")
        if guest and guest.settings.get("console") == "managed":
            self.display_source.addItem("Firmware console", "console")
        if guest and guest.settings.get("shared_view") == "managed":
            gpu = guest.settings.get("shared_device", guest.settings.get("shared_source")) == "gpu"
            self.display_source.addItem("VirtIO GPU display" if gpu else "Shared GPU display", "shared")
        self.display_source.blockSignals(False)
        self.display_source.setEnabled(self.display_source.count() > 1)
        if guest:
            self.stream_host.setEditText(guest.settings.get("stream_host", ""))
            self.stream_app.setText(guest.settings.get("stream_app", "Desktop"))
            stopping = guest.key in self.stopping
            if self.display_source.count() and not stopping:
                self.want_console = True
                self.tabs.setCurrentIndex(0)
            elif guest.settings.get("stream_host") or guest.settings.get("agent") == "managed":
                self.tabs.setCurrentIndex(1)
            else:
                self.tabs.setCurrentIndex(2)
            self.activity.setText(f"{guest.vm} · {'Stopping' if stopping else guest.status}")
        self.update_controls()

    def update_controls(self):
        guest = self.current_guest()
        idle = self.admin_action is None
        self.jail_controls()
        self.new_jail.setEnabled(idle and os.access(LINUXBOX, os.X_OK))
        monitor = bool(guest and (PROFILE_ROOT / "monitors" / (guest.vm + ".json")).is_file())
        self.host_input.setVisible(monitor)
        self.guest_input.setVisible(monitor)
        present = bool(guest and guest.present)
        profile = bool(guest and guest.profile)
        managed = bool(guest and guest.managed)
        # The agent helper accepts only a running managed session. A VMM
        # entry can already be visible during startup or linger in a poll
        # that spans the transition to passthrough recovery.
        launching = bool(guest and guest.key in self.launches)
        stopping = bool(guest and guest.key in self.stopping)
        recovering = bool(guest and guest.phase == "recovering")
        interactive = present and not stopping and not recovering
        agent = interactive and guest.agent and guest.phase == "running"
        self.host_input.setEnabled(idle and monitor and not stopping)
        self.guest_input.setEnabled(idle and monitor and interactive)
        active = bool(guest and not stopping and not recovering and
                      (present or launching or guest.phase in ("starting", "running")))
        self.guest_title.setText(guest.vm if guest else "Select a guest")
        self.guest_status.setText(
            ("Stopping" if stopping else "Launching" if launching else guest.status)
            if guest else "")
        self.guest_status.setProperty("running", present)
        self.guest_status.style().unpolish(self.guest_status)
        self.guest_status.style().polish(self.guest_status)
        self.start_button.setEnabled(idle and profile and not present and not managed and
                                     not launching and not stopping)
        self.stop_button.setEnabled(idle and active)
        self.force_stop_button.setEnabled(
            idle and bool(guest and not recovering and
                          (present or launching or stopping or guest.phase in ("starting", "running"))))
        self.check_button.setEnabled(idle and profile and not present and not managed and
                                     not launching and not stopping)
        self.log_button.setEnabled(idle and profile)
        self.pin_button.setEnabled(bool(guest))
        self.shutdown_button.setEnabled(idle and agent)
        self.reboot_button.setEnabled(idle and agent)
        self.recover_button.setEnabled(idle and (profile or managed) and not present and
                                       not launching and not stopping)
        self.info_button.setEnabled(idle and agent)
        self.exchange_button.setEnabled(idle and interactive and os.access(LINUXBOX, os.X_OK))
        self.address_button.setEnabled(idle and agent)
        moonlight = os.access(MOONLIGHT, os.X_OK)
        self.pair_button.setEnabled(interactive and moonlight)
        self.play_button.setEnabled(interactive and moonlight)
        if not self.stream_status.text():
            self.stream_status.setText(
                "Sunshine must be running in the guest desktop session."
                if moonlight else "Install the moonlight-qt package to enable GPU streaming.")
        console = bool(guest and guest.settings.get(
            "shared_view" if self.shared_mode else "console") == "managed")
        self.connect_button.setEnabled(console and interactive)
        self.connect_button.setText("Disconnect" if self.want_console and present else "Connect")
        if self.view_vm and (not self.session or self.canvas.image.isNull()):
            self.display_summary("Recovering" if recovering else
                                 "Connecting" if guest and self.want_console else
                                 "Disconnected" if guest else "Waiting for guest", False)
        self.cad_button.setEnabled(self.canvas.session is not None)
        self.compression.setEnabled(not self.shared_mode and console)
        if not self.session:
            if not guest:
                self.canvas.notice = (f"Waiting for {self.view_vm} to start…" if self.view_vm
                                      else "No VM selected")
            elif guest.phase == "recovering":
                self.canvas.notice = "Waiting for device recovery…"
            elif not console:
                self.canvas.notice = "This profile has no emulated console. Use its GPU display or stream."
            elif self.shared_mode and self.want_console:
                self.canvas.notice = "Waiting for the shared GPU display…"
            elif self.want_console:
                self.canvas.notice = "Waiting for the managed console…"
            else:
                self.canvas.notice = "Console disconnected"
            self.canvas.update()
        if guest:
            devices = ", ".join(guest.devices) or "None specified"
            jails = ", ".join(guest.jails) or "None specified"
            self.details.setText(
                f"Profile  {guest.profile or 'Manual / active session'}\n"
                f"Console  {guest.settings.get('console', 'off')}    "
                f"Shared display  {guest.settings.get('shared_view', 'off')}    "
                f"Agent  {guest.settings.get('agent', 'off')}    "
                f"Host cores reserved  {guest.settings.get('host_cores', 'Manual')}\n"
                f"Configured PCI devices  {devices}\n"
                f"Configured jails  {jails}"
            )
        else:
            self.details.setText("Create a profile in /etc/bhyve to manage and view a guest.")
        self.startup()

    def display_summary(self, text, connected):
        if self.display_info.text() != text:
            self.display_info.setText(text)
            self.signal.setStyleSheet("color: #64dec1" if connected else "color: #ecac77")
        self.signal.setToolTip(text)
        self.display_info.setToolTip(self.console_status.text())

    def on_interaction(self):
        if self.workspace:
            self.workspace.interact(self)

    def update_budget(self):
        limited = bool(self.adaptive and self.workspace and self.workspace.foreground
                       and self.workspace.foreground is not self and not self.isActiveWindow()
                       and time.monotonic() - self.canvas.last_input >= 2)
        if limited == self.background:
            return
        self.background = limited
        for reader in (self.session, self.shared_probe):
            if isinstance(reader, SharedFrameSession):
                reader.set_background(limited)

    def start_reader(self, reader):
        if self.background and isinstance(reader, SharedFrameSession):
            reader.set_background(True)
        reader.frame_ready = self.notifications.publish
        reader.start()
        self.display_timer.start()

    @pyqtSlot(object)
    def frame_available(self, reader):
        if reader is self.session or reader is self.shared_probe:
            self.display_update()

    def open_console(self, endpoint):
        self.session = ConsoleSession(endpoint, self.compression.isChecked())
        self.session.patches = True
        self.canvas.session = self.session
        self.canvas.scaled_input = False
        self.last_rates = (0, 0, time.monotonic())
        self.canvas.notice = "Connecting to console…"
        self.canvas.update()
        self.start_reader(self.session)
        self.update_controls()

    def open_shared_display(self, endpoint, size):
        self.session = SharedFrameSession(endpoint, size)
        self.canvas.session = None
        guest = self.current_guest()
        self.open_shared_input(guest)
        self.last_rates = (0, 0, time.monotonic())
        self.canvas.notice = ("Waiting for the guest VirtIO GPU scanout…"
                              if guest and guest.settings.get("shared_device") == "gpu"
                              else "Waiting for the guest capture producer…")
        self.canvas.update()
        self.start_reader(self.session)
        self.update_controls()

    def open_shared_input(self, guest, firmware=None):
        # VirtIO scanout accepts input through the authenticated firmware
        # console and its USB tablet/keyboard. IVSHMEM guests can use
        # exclusive physical HID devices or the GPU stream instead.
        if (guest and guest.settings.get("shared_device") == "gpu" and guest.endpoint):
            if firmware is None:
                firmware = ConsoleSession(guest.endpoint, display=False)
                self.start_reader(firmware)
            else:
                firmware.input_only()
            self.input_session = firmware
            self.canvas.session = firmware
            self.canvas.scaled_input = True
            self.update_controls()
        elif firmware is not None:
            firmware.stop()

    def close_shared_input(self):
        if self.input_session is not None:
            self.canvas.release_input()
            self.input_session.stop()
            self.input_session = None
            self.canvas.session = None
            self.canvas.scaled_input = False

    def disconnect_console(self, clear=True):
        self.want_console = False
        self.canvas.release_input()
        self.close_shared_input()
        if self.session is not None:
            self.session.stop()
            self.session = None
        if self.shared_probe is not None:
            self.shared_probe.stop()
            self.shared_probe = None
        self.shared_retry_at = 0.0
        self.input_retry_at = 0.0
        self.canvas.session = None
        self.canvas.scaled_input = False
        self.display_timer.stop()
        self.console_status.setText("Disconnected")
        if clear:
            self.canvas.clear_frame()

    def toggle_console(self):
        if self.want_console:
            self.disconnect_console()
        else:
            self.want_console = True
            self.retry_at = 0.0
        self.refresh()

    def reconnect_console(self):
        if self.want_console:
            self.disconnect_console()
            self.want_console = True
            self.retry_at = 0.0
            self.refresh()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and getattr(self, "workspace", None):
            if self.isActiveWindow():
                self.workspace.interact(None)
            self.update_budget()
        if event.type() == QEvent.Type.WindowStateChange:
            self.sync_visibility()

    def sync_visibility(self):
        paused = self.isMinimized() or self.tabs.currentIndex() != 0
        if paused == self.paused:
            return
        self.paused = paused
        if paused:
            self.canvas.release_input()
            self.display_timer.stop()
        for session in (self.session, self.shared_probe):
            if isinstance(session, SharedFrameSession):
                session.set_visible(not paused)
            elif session:
                if paused:
                    session.input_only()
                else:
                    session.resume_display()
        if not paused:
            self.refresh()
            if self.session or self.shared_probe:
                self.display_timer.start()
                self.display_update()

    def display_update(self):
        if self.paused:
            return
        if self.shared_probe is not None:
            ready = self.shared_probe.snapshot()
            if ready.frame is not None and self.shared_probe.is_alive():
                self.canvas.release_input()
                firmware = self.session
                self.session = self.shared_probe
                self.shared_probe = None
                self.canvas.session = None
                self.open_shared_input(self.current_guest(), firmware)
                self.canvas.show_frame(ready.frame)
                self.last_rates = (ready.updates, ready.wire_bytes, time.monotonic())
                self.update_controls()
            elif not self.shared_probe.is_alive():
                self.shared_probe = None
                self.shared_retry_at = time.monotonic() + 2
        if self.session is None:
            if self.shared_probe is None:
                self.display_timer.stop()
            return
        if self.input_session is not None and not self.input_session.is_alive():
            self.close_shared_input()
            self.input_retry_at = time.monotonic() + 2
            self.update_controls()
        snapshot = self.session.snapshot()
        guest = self.current_guest()
        if (isinstance(self.session, SharedFrameSession) and not snapshot.connected
                and self.display_source.currentData() == "auto" and guest and guest.endpoint):
            self.canvas.release_input()
            self.shared_probe = self.session
            self.session = None
            firmware = self.input_session
            self.input_session = None
            self.canvas.session = None
            self.canvas.scaled_input = False
            self.canvas.clear_frame()
            if firmware is not None and firmware.is_alive():
                self.session = firmware
                firmware.patches = True
                self.canvas.session = firmware
                firmware.resume_display()
                self.last_rates = (0, 0, time.monotonic())
                self.canvas.notice = "Returning to firmware console…"
                self.update_controls()
            else:
                self.open_console(guest.endpoint)
            return
        if snapshot.frame is not None:
            self.canvas.show_frame(snapshot.frame)
        elif self.shared_mode and not snapshot.connected and not self.canvas.image.isNull():
            self.canvas.clear_frame()
        notice = "" if snapshot.connected and not self.canvas.image.isNull() else snapshot.message
        if (self.shared_mode and snapshot.connected and snapshot.age > 2 and
                guest and guest.settings.get("shared_device", "ivshmem") != "gpu"):
            notice = "Waiting for the next captured frame…"
        if notice != self.canvas.notice:
            self.canvas.notice = notice
            self.canvas.update()
            self.startup()
        frames, bytes_, previous = self.last_rates
        elapsed = time.monotonic() - previous
        if elapsed >= 1:
            rate = (snapshot.updates - frames) / elapsed
            mbps = (snapshot.wire_bytes - bytes_) * 8 / elapsed / 1000000
            if snapshot.connected:
                if self.shared_mode:
                    transport = (f"{mbps / 8:.1f} MB/s shared   ·   "
                                 f"{snapshot.dropped} skipped frames   ·   "
                                 f"{'Console input' if self.input_session else 'View only'}")
                else:
                    transport = (f"{mbps:.1f} Mb/s   ·   "
                                 f"{'Zlib' if self.compression.isChecked() else 'Raw'}")
                self.console_status.setText(
                    f"{self.canvas.image.width()} × {self.canvas.image.height()}   ·   "
                    f"{rate:.1f} updates/s   ·   {transport}")
                if self.view_vm:
                    source = "GPU" if self.shared_mode else "Console"
                    self.display_summary(
                        f"{source}  ·  {self.canvas.image.width()} × {self.canvas.image.height()}", True)
            self.last_rates = (snapshot.updates, snapshot.wire_bytes, time.monotonic())
        if not self.session.is_alive():
            self.canvas.release_input()
            self.close_shared_input()
            self.canvas.session = None
            self.canvas.scaled_input = False
            self.session = None
            self.retry_at = time.monotonic() + 2
            self.canvas.clear_frame()
            self.console_status.setText(snapshot.message)
            self.start_error = snapshot.message
            self.update_controls()

    def toggle_fit(self):
        self.canvas.fit = not self.canvas.fit
        if self.canvas.fit:
            self.canvas.setMinimumSize(320, 200)
            self.canvas.setMaximumSize(16777215, 16777215)
            self.scroll.setWidgetResizable(True)
        elif not self.canvas.image.isNull():
            self.scroll.setWidgetResizable(False)
            self.canvas.setFixedSize(self.canvas.image.size())
        self.fit_button.setText("Actual size" if self.canvas.fit else "Fit display")
        self.canvas.update()

    def fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
            if not self.view_vm:
                for widget in (self.header, self.sidebar, self.lifecycle, self.tabs.tabBar(), self.activity):
                    widget.show()
            self.full_button.setText("Full screen")
        else:
            self.tabs.setCurrentIndex(0)
            for widget in (self.header, self.sidebar, self.lifecycle, self.tabs.tabBar(), self.activity):
                widget.hide()
            self.showFullScreen()
            self.full_button.setText("Exit full screen")
            self.canvas.setFocus()

    def release_input(self):
        self.canvas.release_input()
        self.canvas.clearFocus()
        (self.options if self.view_vm else self.connect_button).setFocus()

    def exchange(self):
        guest = self.current_guest()
        if not guest or not guest.present or self.admin_action is not None:
            return
        profiles = exchange_profiles(guest)
        if not profiles:
            QMessageBox.information(self, "Connect LinuxBox",
                                    "Register an SSH profile with linuxbox add and select this VM "
                                    "using --start-guest or --start-profile.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(f"{guest.vm} · Files and clipboard")
        form = QFormLayout(dialog)
        account = QComboBox()
        for name, endpoint in profiles.items():
            account.addItem(f"{name} · {endpoint}", name)
        form.addRow("LinuxBox account", account)
        operation = QComboBox()
        operation.addItems(["Send a file to ~/LinuxBox", "Receive a file from ~/LinuxBox",
                            "Send clipboard text to guest", "Replace local clipboard with guest text"])
        form.addRow("Action", operation)
        display = QComboBox()
        display.setEditable(True)
        display.addItems(["wayland-0", "wayland-1", ":0", ":1"])
        display.setEnabled(False)
        operation.currentIndexChanged.connect(lambda i: display.setEnabled(i >= 2))
        form.addRow("Guest display", display)
        form.addRow(label("One transfer only. Existing files are never replaced.", "muted"))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        profile = account.currentData()
        index = operation.currentIndex()
        if index == 0:
            path, _ = QFileDialog.getOpenFileName(self, "Send file to guest")
            if not path:
                return
            args = ["send", profile, path]
        elif index == 1:
            name, ok = QInputDialog.getText(self, "Receive file", "Filename inside ~/LinuxBox")
            if not ok or not name:
                return
            if "/" in name or name.startswith((".", "-")):
                QMessageBox.warning(self, "Invalid filename", "Enter a filename without a path.")
                return
            path, _ = QFileDialog.getSaveFileName(self, "Save as a new file", name)
            if not path:
                return
            args = ["receive", profile, name, path]
        else:
            args = ["clipboard", profile, "to-guest" if index == 2 else "from-guest",
                    "--guest-display", display.currentText()]
        # A modal dialog continues to run the guest discovery timer.
        if (self.current_guest() != guest or self.admin_action is not None
                or exchange_profiles(guest).get(profile) != profiles[profile]):
            self.activity.setText("Guest or SSH profile changed. Review the transfer again.")
            return
        self.start_operation("LinuxBox transfer", guest, LINUXBOX, args)

    def action(self, action):
        guest = self.current_guest()
        if guest is None or self.admin_action is not None:
            return
        if action == "vm-stop":
            args = [action, guest.vm, "graceful"]
        elif action == "vm-force-stop":
            if QMessageBox.question(
                    self, "Force stop",
                    f"Force stop {guest.vm}? Unsaved guest data may be lost.",
                    defaultButton=QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
            # Discovery runs during the modal dialog. The VM can have
            # exited or entered device recovery while awaiting the answer.
            self.refresh()
            if self.current_guest() != guest or not self.force_stop_button.isEnabled():
                self.activity.setText(f"{guest.vm} changed. Review the guest before forcing a stop.")
                return
            args = ["vm-stop", guest.vm, "force"]
        elif action in ("info", "shutdown", "reboot"):
            args = ["vm-agent", guest.vm, action]
        elif action in ("monitor-host", "monitor-guest"):
            args = ["monitor", guest.vm, action.removeprefix("monitor-")]
        elif action == "vm-recover":
            args = [action, guest.vm]
        elif guest.profile:
            args = [action, guest.profile]
        else:
            return
        self.start_operation(action, guest, PKEXEC, ["--disable-internal-agent", ADMIN, *args])

    def start_operation(self, action, guest, program, args):
        if self.admin_action is not None:
            return
        self.admin_output.clear()
        self.admin_action = action
        self.admin_guest = guest
        title = guest.vm if guest else "Jails"
        self.activity.setText(f"{title} · requesting {action.removeprefix('vm-')}…")
        self.admin.start(program, args)
        self.update_controls()

    def read_admin_output(self):
        self.admin_output.extend(bytes(self.admin.readAllStandardOutput()))
        if len(self.admin_output) > MAX_OUTPUT:
            del self.admin_output[:-MAX_OUTPUT]

    def admin_failed(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            action, guest = self.admin_action, self.admin_guest
            self.admin_action = None
            self.admin_guest = None
            if action == "vm-start":
                self.open_after_start = None
            if action in ("vm-stop", "vm-force-stop") and guest:
                self.stopping.pop(guest.key, None)
            self.activity.setText("Could not start the selected operation")
            self.update_controls()

    def admin_finished(self, code, status):
        self.read_admin_output()
        action, guest = self.admin_action, self.admin_guest
        self.admin_action = self.admin_guest = None
        output = self.admin_output.decode("utf-8", "replace").strip()
        success = code == 0 and status == QProcess.ExitStatus.NormalExit
        if guest is None:
            self.activity.setText("Jail operation completed" if success else "Jail operation failed")
            self.output.setPlainText(output)
            self.tabs.setCurrentIndex(2)
            self.update_controls()
            # Don't let an older in-flight sample overwrite a completed
            # start or stop. Refresh immediately, even in adaptive mode.
            if self.jail_stats.state() == QProcess.ProcessState.NotRunning:
                self.refresh_jails()
            else:
                self.jail_retry = True
                self.jail_controls()
            return
        target = self.guests.get(guest.key)
        if not target or target.vm != guest.vm:
            # A profile can change during authorization. Never show the
            # previous guest's results or apply a stop to its replacement.
            self.open_after_start = None
            self.refresh()
            self.activity.setText(f"{guest.vm} · operation {'completed' if success else 'failed'}. "
                                  "The guest inventory has changed.")
            return
        if not success:
            self.open_after_start = None
            if action in ("vm-stop", "vm-force-stop"):
                self.stopping.pop(guest.key, None)
            self.activity.setText(f"{guest.vm} · operation failed")
            if self.selected == guest.key:
                self.output.setPlainText(output or "The selected operation failed.")
                self.tabs.setCurrentIndex(2)
            self.refresh()
            return
        if action in ("vm-stop", "vm-force-stop", "shutdown"):
            # An agent shutdown request can take time to finish. Track it
            # like a stop, but keep the guest display visible during exit.
            self.stopping[guest.key] = time.monotonic() + STOP_TIMEOUT
            self.launches.pop(guest.key, None)
            self.open_after_start = None
            if self.selected == guest.key and action != "shutdown":
                self.disconnect_console()
            label = {"vm-force-stop": "Force stop", "vm-stop": "Stop", "shutdown": "Shutdown"}[action]
            self.activity.setText(f"{label} requested for {guest.vm}. Waiting for guest state.")
        elif action == "vm-start":
            self.stopping.pop(guest.key, None)
            self.launches[guest.key] = time.monotonic() + 120
            if self.store:
                self.store.remember(used=guest_id(guest))
            self.activity.setText(f"{guest.vm} · launch requested")
            if self.selected == guest.key and guest.settings.get("console") == "managed":
                self.want_console = True
        elif action == "reboot":
            self.activity.setText(f"{guest.vm} · {action} requested. Waiting for guest state.")
        elif action == "info":
            self.activity.setText(f"{guest.vm} · guest agent replied")
            if self.selected == guest.key:
                self.show_agent_info(output)
        else:
            self.activity.setText(f"{guest.vm} · {action.removeprefix('vm-')} completed")
            if self.selected == guest.key:
                self.output.setPlainText(output or "Completed.")
                self.tabs.setCurrentIndex(2)
        self.refresh()

    def show_agent_info(self, output):
        try:
            info = json.loads(output)
        except ValueError:
            self.output.setPlainText(output)
            return
        self.output.setPlainText(json.dumps(info, indent=2))
        current = self.stream_host.currentText()
        addresses = []
        interfaces = info.get("interfaces") if isinstance(info, dict) else None
        if not isinstance(interfaces, list):
            return
        for interface in interfaces:
            entries = interface.get("ip-addresses") if isinstance(interface, dict) else None
            if not isinstance(entries, list):
                continue
            for address in entries:
                try:
                    ip = ipaddress.ip_address(address["ip-address"])
                except (ValueError, KeyError, TypeError):
                    continue
                if not (ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast):
                    addresses.append(str(ip))
        self.stream_host.clear()
        self.stream_host.addItems(list(dict.fromkeys(addresses)))
        if current:
            self.stream_host.setEditText(current)
        elif addresses:
            self.stream_host.setCurrentIndex(0)

    def launch_stream(self, pair):
        host = self.stream_host.currentText().strip()
        try:
            if not HOST.fullmatch(host):
                raise ValueError("Enter a valid guest hostname or address.")
            args = ["pair", host] if pair else stream_args(
                host, self.stream_app.text().strip(), self.resolution.currentData(),
                self.framerate.currentData(), self.bitrate.value(), self.codec.currentText(),
                self.decoder.currentText(), self.hdr.isChecked(), self.overlay.isChecked(),
                self.display_mode.currentText(), self.audio.currentText(),
                self.vsync.isChecked(), self.pacing.isChecked(), self.yuv444.isChecked())
        except ValueError as exc:
            self.stream_status.setText(str(exc))
            return
        ok, _ = QProcess.startDetached(MOONLIGHT, args)
        self.stream_status.setText("Moonlight opened." if ok else "Could not start Moonlight.")

    def refresh_metrics(self):
        now = time.monotonic()
        if (self.adaptive and now - self.last_metrics < 12 and
                (self.isMinimized() or now - self.canvas.last_input < 2)):
            return
        self.last_metrics = now
        if self.host_stats.state() == QProcess.ProcessState.NotRunning:
            self.host_stats.start("/sbin/sysctl", SYSCTLS)
        if self.jail_stats.state() == QProcess.ProcessState.NotRunning:
            self.refresh_jails()

    def refresh_jails(self):
        self.jail_stats.start("/usr/sbin/jls", ["-nq", "jid", "name"])

    def jails_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.jails_unavailable()

    def jails_unavailable(self):
        self.jail_retry = False
        self.jail_rows = None
        self.jail_list.clear()
        self.jail_list.addItem("Jail status unavailable")
        self.jail_controls()

    def host_finished(self, code, status):
        items, self.last_cpu = host_metrics(self.host_stats, self.last_cpu)
        self.metrics.setText("   ·   ".join(items))

    def jail_selection(self):
        item = self.jail_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def jail_controls(self):
        jail = self.jail_selection()
        self.toggle_jail.setText("Stop" if jail and jail[1] else "Start")
        self.toggle_jail.setEnabled(bool(jail and jail[2] and not self.jail_retry and self.admin_action is None))

    def change_jail(self):
        jail = self.jail_selection()
        if not jail or not jail[2] or self.jail_retry or self.admin_action is not None:
            return
        name, jid, _ = jail
        if jid and QMessageBox.question(
                self, "Stop jail", f"Stop {name} and its processes?",
                defaultButton=QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        if self.jail_selection() != jail:
            self.activity.setText(f"{name} changed. Review the jail before stopping it.")
            return
        args = ["stop", name, jid] if jid else ["start", name]
        self.start_operation("jail-" + args[0], None, PKEXEC,
                             ["--disable-internal-agent", ADMIN, "jail", *args])

    def create_jail(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("New Debian jail")
        form = QFormLayout(dialog)
        name, bridge, address, gateway = (QLineEdit() for _ in range(4))
        name.setPlaceholderText("debian-dev")
        bridge.setPlaceholderText("bridge0")
        address.setPlaceholderText("192.0.2.2/24")
        gateway.setPlaceholderText("Optional")
        mode = QComboBox()
        mode.addItems(["Private loopback only", "Private stack on a bridge", "Inherit host IPv4"])
        form.addRow("Name", name)
        form.addRow("Networking", mode)
        for title, field in (("Existing bridge", bridge), ("IPv4 / prefix", address), ("Gateway", gateway)):
            form.addRow(title, field)
            field.setEnabled(False)
            mode.currentIndexChanged.connect(lambda index, widget=field: widget.setEnabled(index == 1))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        args = ["create", name.text().strip()]
        if mode.currentIndex() != 2:
            args.append("--vnet")
        if mode.currentIndex() == 1:
            args += ["--bridge", bridge.text().strip(), "--address", address.text().strip()]
            if gateway.text().strip():
                args += ["--gateway", gateway.text().strip()]
        # LinuxBox creates the per-user profile and invokes sudo only for
        # the host-side bootstrap. Never run the profile writer as root.
        self.start_operation("jail-create", None, LINUXBOX, args)

    def jails_finished(self, code, status):
        data = bytes(self.jail_stats.readAllStandardOutput()).decode(errors="replace")
        self.jail_stats.readAllStandardError()
        if self.jail_retry:
            self.jail_retry = False
            self.refresh_jails()
            return
        if code != 0 or status == QProcess.ExitStatus.CrashExit:
            self.jails_unavailable()
            return
        running = {}
        for line in data.splitlines():
            try:
                values = dict(field.split("=", 1) for field in shlex.split(line) if "=" in field)
                if valid_name(values.get("name", "")) and values.get("jid", "").isdigit():
                    running[values["name"]] = values["jid"]
            except ValueError:
                continue
        try:
            configured = {path.stem for path in JAIL_ROOT.glob("*.conf")
                          if valid_name(path.stem) and not path.stem.isdigit() and path.is_file()}
        except OSError:
            configured = set()
        rows = [(name, running.get(name), name in configured)
                for name in sorted(configured | running.keys())]
        if rows == self.jail_rows:
            self.jail_controls()
            return
        self.jail_rows = rows
        previous = self.jail_selection()
        self.jail_list.clear()
        for name, jid, managed in rows:
            state = f"JID {jid}" if jid else "Stopped"
            item = QListWidgetItem(f"{name}  ·  {state}")
            item.setData(Qt.ItemDataRole.UserRole, (name, jid, managed))
            self.jail_list.addItem(item)
            if previous and previous[0] == name:
                self.jail_list.setCurrentItem(item)
        if not self.jail_list.count():
            self.jail_list.addItem("No jails")
        self.jail_controls()

    def closeEvent(self, event):
        # A launch / recovery command may be finishing device transactions.
        # Let it complete before destroying the QProcess object.
        if self.admin.state() != QProcess.ProcessState.NotRunning:
            self.activity.setText("Waiting for the administrator command to finish.")
            event.ignore()
            return
        self.refresh_timer.stop()
        self.metrics_timer.stop()
        self.disconnect_console()
        if self.workspace:
            if self.store and self.current_guest() and not self.isMinimized():
                self.store.remember(window=(guest_id(self.current_guest()), self.workspace.placement(self)))
            self.workspace.windows.pop(self.view_vm, None)
            if self.workspace.foreground is self:
                self.workspace.interact(None)
            if not self.workspace.windows:
                self.workspace.timer.stop()
        for process in (self.host_stats, self.jail_stats):
            if process.state() != QProcess.ProcessState.NotRunning:
                process.kill()
                process.waitForFinished(100)
        super().closeEvent(event)


def apply_theme(app):
    plasma_fallback(app)
    app.setDesktopFileName("freebsd-vmcenter")
    app.setApplicationName("Adamantium Virtual Machines")
    app.setWindowIcon(QIcon.fromTheme("adamantium-vm", QIcon.fromTheme("computer")))
    # Follow the active Plasma scheme, including high-contrast palettes.
    app.setStyleSheet("""
        QWidget#viewer, QWidget#viewer QTabWidget::pane { border: none; background: #0b0f15; }
        QFrame#startupCard { background: #17222f; border: 1px solid #33465a; border-radius: 18px; }
        QFrame#startupCard QLabel { color: #cedbea; }
        QFrame#startupCard QLabel[role="stage"] { color: #80decd; font-weight: 600; }
        QFrame#startupCard QLabel[role="guestTitle"] { color: #f1f6ff; }
        QFrame#startupCard QPushButton { background: #304156; color: white; border-radius: 8px; }
        QFrame#startupCard QPushButton:hover, QFrame#startupCard QPushButton:focus { background: #426180; }
        QWidget#displayBar { background: #181d25; }
        QWidget#displayBar QLabel { color: #bcc8da; }
        QWidget#displayBar QPushButton, QWidget#displayBar QToolButton, QWidget#displayBar QComboBox {
            padding: 6px 10px; border-radius: 7px; color: #edf3fb; background: #2b333f;
        }
        QWidget#displayBar QPushButton:hover, QWidget#displayBar QToolButton:hover,
        QWidget#displayBar QPushButton:focus, QWidget#displayBar QToolButton:focus,
        QWidget#displayBar QComboBox:focus, QWidget#displayBar QComboBox:hover {
            background: #40526b; color: white;
        }
        QWidget#displayBar QToolButton::menu-indicator { image: none; }
        QFrame#sidebar { background: palette(alternate-base); border-radius: 10px; }
        QDialog#quickLaunch QFrame QLabel[role="name"] { font-size: 11pt; font-weight: 600; }
        QDialog#quickLaunch QFrame QLabel[role="profile"] { font-size: 9pt; }
        QDialog#quickLaunch QToolButton, QDialog#quickLaunch QPushButton:!enabled,
        QDialog#quickLaunch QPushButton:enabled:!default {
            padding: 8px 12px; background: palette(button); border-radius: 8px;
        }
        QDialog#quickLaunch QPushButton:enabled:hover, QDialog#quickLaunch QToolButton:hover {
            background: palette(highlight); color: palette(highlighted-text);
        }
        QDialog#quickLaunch QToolButton::menu-indicator { image: none; }
        QDialog#quickLaunch QListWidget::item { padding: 0; }
        QFrame#emptyWorkspace { background: palette(base); border-radius: 14px; }
        QLineEdit#vmSearch { font-size: 13pt; padding: 10px; border-radius: 10px;
                             background: palette(base); border: 1px solid rgba(132, 146, 164, 55); }
        QLineEdit#vmSearch:focus { border-color: palette(link); }
        QLabel[role="title"], QLabel[role="guestTitle"] { font-size: 16pt; font-weight: 600; }
        QLabel[role="section"] { font-size: 11pt; font-weight: 600; }
        QLabel[role="status"] { padding: 5px 12px; background: palette(button); border-radius: 10px; }
        QLabel[role="status"][running="true"] { color: palette(link); }
        QPushButton { padding: 7px 12px; }
        QPushButton[primary="true"]:enabled {
            color: palette(highlighted-text); background: palette(highlight);
            border-radius: 6px; font-weight: 600; border: 1px solid palette(highlight);
        }
        QPushButton[primary="true"]:hover, QPushButton[primary="true"]:focus {
            border-color: palette(highlighted-text);
        }
        QListWidget { border: none; background: transparent; }
        QListWidget::item { padding: 10px 9px; margin: 2px 0; border-radius: 6px; }
        QListWidget::item:selected { background: palette(highlight); color: palette(highlighted-text); }
        QListWidget::item:hover:!selected { background: palette(button); }
        QTabBar::tab { padding: 10px 18px; }
        QTabBar::tab:selected { border-bottom: 2px solid palette(link); }
        QSplitter::handle { background: transparent; width: 8px; }
    """)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", nargs="?")
    parser.add_argument("--start", action="store_true",
                        help="launch the selected profile if it is stopped")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--view", metavar="VM", help="open a managed guest display")
    modes.add_argument("--tile", action="store_true", help="tile running managed guest displays")
    modes.add_argument("--restore", action="store_true", help="restore running workspace displays")
    modes.add_argument("--restore-login", action="store_true", help="restore at login if guests are running")
    modes.add_argument("--open", metavar="ID", help="open a pinned guest")
    modes.add_argument("--quick", action="store_true", help="find a VM or Linux app")
    modes.add_argument("--add-appimage", type=Path, metavar="FILE",
                       help="review an AppImage before adding it to Quick Launch")
    modes.add_argument("--clean", action="store_true", help="deploy a fresh catalog VM")
    modes.add_argument("--manager", action="store_true", help="open the installed vm-bhyve management app")
    modes.add_argument("--gaming", action="store_true", help="open the configured gaming workspace")
    args = parser.parse_args(argv)
    if ((args.profile is not None or args.start) and (args.view is not None or args.open is not None
            or args.tile or args.restore or args.restore_login or args.quick or args.clean
            or args.manager or args.gaming or args.add_appimage)):
        parser.error("select a single management or display mode")
    if ((args.profile is not None and not valid_name(args.profile)) or (args.start and not args.profile)
            or (args.view is not None and not valid_name(args.view))
            or (args.open is not None and (not valid_id(args.open) or args.open.startswith("app/")))):
        parser.error("provide a valid VM profile name")
    return args


def main():
    args = parse_args()
    manager = "/usr/local/bin/vm-bhyve-plasma"
    if args.manager or args.gaming:
        if os.access(manager, os.X_OK):
            os.execv(manager, [manager, *(["--profile", "gaming"] if args.gaming else [])])
        if args.gaming:
            args.profile, args.start = "gaming", True
    app = QApplication([sys.argv[0]])
    apply_theme(app)
    store = WorkspaceStore()
    guest = None
    if args.clean:
        if not CleanCopy().exec():
            return 0
        if os.access(manager, os.X_OK):
            os.execv(manager, [manager])
    if args.quick or args.add_appimage:
        picker = QuickLaunch(discover_guests(), store)
        if args.add_appimage and not picker.add_app(args.add_appimage):
            return 0
        if not picker.exec():
            return 0
        guest, args.restore = picker.choice, picker.restore
        if isinstance(guest, LinuxApp):
            try:
                guest.open_cached_image(store)
                os.execv(LINUXBOX, [LINUXBOX, "launch", "--desktop", guest.name])
            except (OSError, ValueError) as exc:
                QMessageBox.warning(None, "Linux application", str(exc))
                return 1
        if picker.health:
            SystemHealth(discover_guests).exec()
            return 0
        if guest is None and not args.restore and os.access(manager, os.X_OK):
            os.execv(manager, [manager])
    if args.open:
        guest = next((g for g in discover_guests() if guest_id(g) == args.open), None)
        if guest is None:
            QMessageBox.information(None, "Virtual Machines",
                                    "This guest is unavailable or its profile changed. "
                                    "Choose it again in Quick Launch.")
            return 1
    if guest:
        if guest.can_tile:
            args.view = guest.vm
        else:
            args.profile = guest.profile or guest.vm
            args.start = guest.quick_action == "Start"
    if args.tile or args.view or args.restore or args.restore_login:
        workspace = DisplayWorkspace(store=store)
        try:
            if not workspace.launch(args.view or "", args.restore or args.restore_login):
                return 0
        except (ValueError, RuntimeError) as exc:
            if args.restore_login:
                return 0
            QMessageBox.information(None, "Virtual Machines", str(exc))
            return 1
    else:
        window = VMCenter(args.profile, start=args.start, expected_guest=guest, store=store)
        window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
