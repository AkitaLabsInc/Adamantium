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
from rfbclient import ConsoleSession
from sharedframe import SharedFrameSession, region_size, shared_endpoint
from vmagent import valid_name, VIEW_ROOT, VMM_ROOT

from PyQt6.QtCore import QEvent, QProcess, QProcessEnvironment, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QIcon, QImage, QKeySequence, QPainter, QPalette, QShortcut
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QFrame, QHBoxLayout,
    QFileDialog, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow,
    QMessageBox, QPushButton, QScrollArea, QSpinBox, QSplitter, QTabWidget,
    QPlainTextEdit, QVBoxLayout, QWidget,
)


PROFILE_ROOT = Path("/etc/bhyve")
JAIL_ROOT = Path("/etc/jail.conf.d")
LINUXBOX = "/usr/local/bin/linuxbox"
DESKTOPCTL = "/usr/local/sbin/desktopctl"
SUDO = "/usr/local/bin/sudo"
MOONLIGHT = "/usr/local/bin/moonlight-qt"
HOST = re.compile(r"[A-Za-z0-9:.%_][A-Za-z0-9:.%_-]{0,254}\Z")
MAX_OUTPUT = 1024 * 1024
GIB = 1024 ** 3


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
            vm = settings.get("vm", name)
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
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setMinimumSize(320, 200)
        self.image = QImage()
        self.frame_bytes = None
        self.session = None
        self.scaled_input = False
        self.pressed = {}
        self.button_mask = 0
        self.last_point = (0, 0)
        self.fit = True
        self.notice = "Select a guest with a managed console"

    def show_frame(self, frame):
        # Retain the backing bytes for as long as Qt uses the image.
        self.image = QImage(frame.pixels, frame.width, frame.height,
                            frame.width * 4, QImage.Format.Format_RGB32)
        self.frame_bytes = frame.pixels
        if not self.fit:
            self.setFixedSize(frame.width, frame.height)
        self.update()

    def clear_frame(self):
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
        painter.fillRect(self.rect(), QColor("#0b0f15"))
        if not self.image.isNull():
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, self.fit)
            painter.drawImage(self.target(), self.image)
        if self.notice:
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
        delta = event.angleDelta()
        for value, positive, negative in ((delta.y(), 8, 16), (delta.x(), 32, 64)):
            if value:
                for _ in range(min(16, max(1, abs(value) // 120))):
                    self.send_pointer(*point, self.button_mask | (positive if value > 0 else negative))
                    self.send_pointer(*point, self.button_mask)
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


class VMCenter(QMainWindow):
    def __init__(self, initial=None, discovery=discover_guests, start=False, view_vm=None):
        super().__init__()
        self.setWindowTitle("FreeBSD Virtual Machines")
        self.setMinimumSize(900, 580)
        self.resize(1260, 820)
        self.discovery = discovery
        self.view_vm = view_vm
        self.initial = initial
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
        self.last_cpu = None
        self.last_rates = (0, 0, time.monotonic())
        self.admin_output = bytearray()
        self.admin_action = None
        self.admin_guest = None

        self.make_ui()
        if self.view_vm:
            self.setWindowTitle(f"{self.view_vm} — Virtual Machine Display")
            self.sidebar.hide()
            self.lifecycle.hide()
            self.tabs.setTabVisible(2, False)
        self.admin = QProcess(self)
        self.admin.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.admin.readyReadStandardOutput.connect(self.read_admin_output)
        self.admin.finished.connect(self.admin_finished)
        self.admin.errorOccurred.connect(self.admin_failed)
        self.host_stats = QProcess(self)
        self.host_stats.finished.connect(self.host_finished)
        self.jail_stats = QProcess(self)
        self.jail_stats.finished.connect(self.jails_finished)
        self.refresh_timer = QTimer(self)
        self.refresh_timer.timeout.connect(self.refresh)
        self.refresh_timer.start(1000)
        self.display_timer = QTimer(self)
        self.display_timer.timeout.connect(self.display_update)
        self.display_timer.start(16)
        self.metrics_timer = QTimer(self)
        self.metrics_timer.timeout.connect(self.refresh_metrics)
        self.metrics_timer.start(3000)
        self.refresh()
        self.refresh_metrics()
        guest = self.current_guest()
        if start and guest and guest.profile == initial and self.start_button.isEnabled():
            QTimer.singleShot(0, lambda: self.action("vm-start"))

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
        self.metrics = label("FreeBSD host", "muted")
        header.addWidget(self.metrics)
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
        layout.setContentsMargins(4, 0, 0, 0)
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
        title_row.addWidget(self.check_button)
        title_row.addWidget(self.log_button)
        controls.addLayout(title_row)
        actions = QHBoxLayout()
        self.start_button = button("Start", lambda: self.action("vm-start"), "media-playback-start", True)
        self.shutdown_button = button("Shut down", lambda: self.action("shutdown"), "system-shutdown")
        self.reboot_button = button("Restart", lambda: self.action("reboot"), "system-reboot")
        self.recover_button = button("Recover devices", lambda: self.action("vm-recover"), "tools-wizard")
        for widget in (self.start_button, self.shutdown_button, self.reboot_button, self.recover_button):
            actions.addWidget(widget)
        actions.addStretch()
        controls.addLayout(actions)
        layout.addWidget(self.lifecycle)

        self.tabs = QTabWidget()
        self.tabs.addTab(self.make_console_tab(), "Display")
        self.tabs.addTab(self.make_stream_tab(), "GPU stream")
        self.tabs.addTab(self.make_details_tab(), "Details")
        self.tabs.currentChanged.connect(lambda _: self.canvas.release_input())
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

    def make_console_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(8, 8, 8, 8)
        tools = QHBoxLayout()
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
        layout.addLayout(tools)

        self.canvas = ConsoleCanvas()
        self.scroll = QScrollArea()
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.scroll.setWidget(self.canvas)
        layout.addWidget(self.scroll, 1)
        self.console_status = label("Disconnected", "muted")
        layout.addWidget(self.console_status)
        return tab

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
        old_selection = self.selected
        self.guests = {guest.key: guest for guest in guests}
        self.guest_list.blockSignals(True)
        old_keys = [self.guest_list.item(i).data(Qt.ItemDataRole.UserRole)
                    for i in range(self.guest_list.count())]
        changed = old_keys != [guest.key for guest in guests]
        if changed:
            self.guest_list.clear()
        selected_item = None
        for index, guest in enumerate(guests):
            status = guest.status
            if guest.key in self.launches:
                if guest.present or guest.managed or time.monotonic() >= self.launches[guest.key]:
                    del self.launches[guest.key]
                else:
                    status = "Launching"
            item = QListWidgetItem() if changed else self.guest_list.item(index)
            desc = f"{guest.vm}\n{status}" + (
                f"  ·  {guest.profile}" if guest.profile and guest.profile != guest.vm else "")
            if changed or item.text() != desc:
                item.setText(desc)
                item.setData(Qt.ItemDataRole.UserRole, guest.key)
                item.setIcon(QIcon.fromTheme("computer" if guest.present else "computer-laptop"))
                item.setForeground(QColor("#e7eff8" if guest.present else "#b2c0ce"))
            if changed:
                self.guest_list.addItem(item)
            if guest.key == old_selection or (self.initial and self.initial in (guest.profile, guest.vm)):
                selected_item = item
        self.initial = None
        if selected_item is None and guests:
            selected_item = self.guest_list.item(0)
        self.guest_list.setCurrentItem(selected_item)
        self.guest_list.blockSignals(False)
        key = selected_item.data(Qt.ItemDataRole.UserRole) if selected_item else None
        if key != old_selection:
            self.select_guest(selected_item, None)
        else:
            self.update_controls()

        guest = self.current_guest()
        if (self.want_console and guest and self.display_source.currentData() == "auto"
                and not self.shared_mode and self.shared_probe is None
                and guest.managed and guest.present and time.monotonic() >= self.shared_retry_at):
            size = region_size(guest.settings.get("shared_size"))
            endpoint = shared_endpoint(guest.vm, guest.settings.get("shared_device", "ivshmem"))
            if endpoint and size:
                self.shared_probe = SharedFrameSession(endpoint, size)
                self.shared_probe.start()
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
        self.selected = current.data(Qt.ItemDataRole.UserRole) if current else None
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
            if self.display_source.count():
                self.want_console = True
                self.tabs.setCurrentIndex(0)
            elif guest.settings.get("stream_host") or guest.settings.get("agent") == "managed":
                self.tabs.setCurrentIndex(1)
            else:
                self.tabs.setCurrentIndex(2)
            self.activity.setText(f"{guest.vm} · {guest.status}")
        self.update_controls()

    def update_controls(self):
        guest = self.current_guest()
        idle = self.admin_action is None
        self.jail_controls()
        self.new_jail.setEnabled(idle and os.access(LINUXBOX, os.X_OK))
        monitor = bool(guest and (PROFILE_ROOT / "monitors" / (guest.vm + ".json")).is_file())
        self.host_input.setVisible(monitor)
        self.guest_input.setVisible(monitor)
        self.host_input.setEnabled(idle and monitor)
        self.guest_input.setEnabled(idle and monitor and guest.present)
        present = bool(guest and guest.present)
        profile = bool(guest and guest.profile)
        managed = bool(guest and guest.managed)
        agent = bool(guest and guest.agent and present)
        launching = bool(guest and guest.key in self.launches)
        self.guest_title.setText(guest.vm if guest else "Select a guest")
        self.guest_status.setText(("Launching" if launching else guest.status) if guest else "")
        self.guest_status.setProperty("running", present)
        self.guest_status.style().unpolish(self.guest_status)
        self.guest_status.style().polish(self.guest_status)
        self.start_button.setEnabled(idle and profile and not present and not managed and not launching)
        self.check_button.setEnabled(idle and profile and not present and not managed and not launching)
        self.log_button.setEnabled(idle and profile)
        self.shutdown_button.setEnabled(idle and agent)
        self.reboot_button.setEnabled(idle and agent)
        self.recover_button.setEnabled(idle and (profile or managed) and not present and not launching)
        self.info_button.setEnabled(idle and agent)
        self.exchange_button.setEnabled(idle and present and os.access(LINUXBOX, os.X_OK))
        self.address_button.setEnabled(idle and agent)
        moonlight = os.access(MOONLIGHT, os.X_OK)
        self.pair_button.setEnabled(present and moonlight)
        self.play_button.setEnabled(present and moonlight)
        if not self.stream_status.text():
            self.stream_status.setText(
                "Sunshine must be running in the guest desktop session."
                if moonlight else "Install the FreeBSD moonlight-qt package to enable GPU streaming.")
        console = bool(guest and guest.settings.get(
            "shared_view" if self.shared_mode else "console") == "managed")
        self.connect_button.setEnabled(console)
        self.connect_button.setText("Disconnect" if self.want_console else "Connect")
        self.cad_button.setEnabled(self.canvas.session is not None)
        self.compression.setEnabled(not self.shared_mode and console)
        if not self.session:
            if not guest:
                self.canvas.notice = "No VM selected"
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

    def open_console(self, endpoint):
        self.session = ConsoleSession(endpoint, self.compression.isChecked())
        self.canvas.session = self.session
        self.canvas.scaled_input = False
        self.last_rates = (0, 0, time.monotonic())
        self.canvas.notice = "Connecting to console…"
        self.canvas.update()
        self.session.start()
        self.display_timer.setInterval(16)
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
        self.display_timer.setInterval(4)
        self.session.start()
        self.update_controls()

    def open_shared_input(self, guest, firmware=None):
        # VirtIO scanout accepts input through the authenticated firmware
        # console and its USB tablet/keyboard. IVSHMEM guests can use
        # exclusive physical HID devices or the GPU stream instead.
        if (guest and guest.settings.get("shared_device") == "gpu" and guest.endpoint):
            if firmware is None:
                firmware = ConsoleSession(guest.endpoint, display=False)
                firmware.start()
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
        self.display_timer.setInterval(16)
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

    def display_update(self):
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
                self.display_timer.setInterval(4)
                self.update_controls()
            elif not self.shared_probe.is_alive():
                self.shared_probe = None
                self.shared_retry_at = time.monotonic() + 2
        if self.session is None:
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
                self.canvas.session = firmware
                firmware.resume_display()
                self.last_rates = (0, 0, time.monotonic())
                self.canvas.notice = "Returning to firmware console…"
                self.display_timer.setInterval(16)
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
            self.last_rates = (snapshot.updates, snapshot.wire_bytes, time.monotonic())
        if not self.session.is_alive():
            self.canvas.release_input()
            self.close_shared_input()
            self.canvas.session = None
            self.canvas.scaled_input = False
            self.session = None
            self.retry_at = time.monotonic() + 2
            self.console_status.setText(snapshot.message)
            self.cad_button.setEnabled(False)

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
            for widget in (self.header, self.sidebar, self.lifecycle, self.tabs.tabBar(), self.activity):
                widget.show()
            if self.view_vm:
                self.sidebar.hide()
                self.lifecycle.hide()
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
        self.connect_button.setFocus()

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
        if action in ("info", "shutdown", "reboot"):
            args = ["vm-agent", guest.vm, action]
        elif action in ("monitor-host", "monitor-guest"):
            args = ["monitor", guest.vm, action.removeprefix("monitor-")]
        elif action == "vm-recover":
            args = [action, guest.vm]
        elif guest.profile:
            args = [action, guest.profile]
        else:
            return
        self.start_operation(action, guest, SUDO, ["-A", "--", DESKTOPCTL, *args])

    def start_operation(self, action, guest, program, args):
        if self.admin_action is not None:
            return
        env = QProcessEnvironment.systemEnvironment()
        if not env.contains("SUDO_ASKPASS"):
            env.insert("SUDO_ASKPASS", "/usr/local/bin/ksshaskpass")
        self.admin.setProcessEnvironment(env)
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
            self.admin_action = None
            self.admin_guest = None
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
            self.refresh_metrics()
            return
        if not success:
            self.activity.setText(f"{guest.vm} · operation failed")
            if self.selected == guest.key:
                self.output.setPlainText(output or "The selected operation failed.")
                self.tabs.setCurrentIndex(2)
        elif action == "vm-start":
            self.launches[guest.key] = time.monotonic() + 120
            self.activity.setText(f"{guest.vm} · launch requested")
            if self.selected == guest.key and guest.settings.get("console") == "managed":
                self.want_console = True
        elif action in ("shutdown", "reboot"):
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
        if self.host_stats.state() == QProcess.ProcessState.NotRunning:
            self.host_stats.start("/sbin/sysctl", [
                "hw.physmem", "hw.pagesize", "vm.stats.vm.v_free_count",
                "vm.stats.vm.v_wire_count", "kern.cp_time", "kstat.zfs.misc.arcstats.size"])
        if self.jail_stats.state() == QProcess.ProcessState.NotRunning:
            self.jail_stats.start("/usr/sbin/jls", ["-nq", "jid", "name"])

    def host_finished(self, code, status):
        values = {}
        for line in bytes(self.host_stats.readAllStandardOutput()).decode(errors="replace").splitlines():
            key, sep, value = line.partition(":")
            if sep:
                values[key] = value.strip()
        try:
            total = int(values["hw.physmem"])
            page = int(values["hw.pagesize"])
            free = int(values["vm.stats.vm.v_free_count"]) * page
            wired = int(values["vm.stats.vm.v_wire_count"]) * page
            items = [f"RAM {free / GIB:.1f} GiB free / {total / GIB:.0f} GiB",
                     f"Wired {wired / GIB:.1f} GiB"]
            if "kstat.zfs.misc.arcstats.size" in values:
                items.append(f"ARC {int(values['kstat.zfs.misc.arcstats.size']) / GIB:.1f} GiB")
            cpu = tuple(map(int, values.get("kern.cp_time", "").split()))
            if len(cpu) == 5 and self.last_cpu:
                total_ticks = sum(cpu) - sum(self.last_cpu)
                idle_ticks = cpu[-1] - self.last_cpu[-1]
                if total_ticks > 0 and 0 <= idle_ticks <= total_ticks:
                    items.insert(0, f"CPU {100 * (total_ticks - idle_ticks) / total_ticks:.0f}%")
            if len(cpu) == 5:
                self.last_cpu = cpu
            self.metrics.setText("   ·   ".join(items))
        except (ValueError, KeyError):
            self.metrics.setText("FreeBSD host")

    def jail_selection(self):
        item = self.jail_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def jail_controls(self):
        jail = self.jail_selection()
        self.toggle_jail.setText("Stop" if jail and jail[1] else "Start")
        self.toggle_jail.setEnabled(bool(jail and jail[2] and self.admin_action is None))

    def change_jail(self):
        jail = self.jail_selection()
        if not jail or not jail[2] or self.admin_action is not None:
            return
        name, jid, _ = jail
        if jid and QMessageBox.question(
                self, "Stop jail", f"Stop {name} and its processes?",
                defaultButton=QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        args = ["stop", name, jid] if jid else ["start", name]
        self.start_operation("jail-" + args[0], None, SUDO, ["-A", "--", DESKTOPCTL, "jail", *args])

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
        previous = self.jail_selection()
        self.jail_list.clear()
        data = bytes(self.jail_stats.readAllStandardOutput()).decode(errors="replace")
        if code != 0:
            self.jail_list.addItem("Jail status unavailable")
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
        for name in sorted(configured | running.keys()):
            jid = running.get(name)
            state = f"JID {jid}" if jid else "Stopped"
            item = QListWidgetItem(f"{name}  ·  {state}")
            item.setData(Qt.ItemDataRole.UserRole, (name, jid, name in configured))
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
        self.disconnect_console()
        for process in (self.host_stats, self.jail_stats):
            if process.state() != QProcess.ProcessState.NotRunning:
                process.kill()
                process.waitForFinished(100)
        super().closeEvent(event)


def apply_theme(app):
    app.setStyle("Fusion")
    palette = QPalette()
    for role, color in (
        (QPalette.ColorRole.Window, "#141b24"), (QPalette.ColorRole.WindowText, "#e7eff8"),
        (QPalette.ColorRole.Base, "#111720"), (QPalette.ColorRole.AlternateBase, "#1c2733"),
        (QPalette.ColorRole.Text, "#e7eff8"), (QPalette.ColorRole.Button, "#253242"),
        (QPalette.ColorRole.ButtonText, "#e7eff8"), (QPalette.ColorRole.Highlight, "#337b8c"),
        (QPalette.ColorRole.HighlightedText, "#ffffff"),
        (QPalette.ColorRole.PlaceholderText, "#8798aa"), (QPalette.ColorRole.Link, "#68d7cf"),
    ):
        palette.setColor(role, QColor(color))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText,
                 QPalette.ColorRole.WindowText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor("#718092"))
    app.setPalette(palette)
    app.setStyleSheet("""
        QFrame#sidebar { background: #1a2430; border: 1px solid #2c3947; border-radius: 9px; }
        QLabel[role="title"] { font-size: 23px; font-weight: 700; color: #f0f5fa; }
        QLabel[role="guestTitle"] { font-size: 22px; font-weight: 700; color: #f0f5fa; }
        QLabel[role="section"] { font-size: 15px; font-weight: 600; color: #d8e6f2; }
        QLabel[role="muted"] { color: #a7b9c9; }
        QLabel[role="status"] { padding: 5px 12px; background: #293747; border-radius: 10px; color: #c1cfde; }
        QLabel[role="status"][running="true"] { background: #18443f; color: #9de6d2; }
        QPushButton { padding: 7px 12px; border-radius: 5px; border: 1px solid #394b5e; background: #253242; }
        QPushButton:hover { background: #30445a; border-color: #6a8ca5; }
        QPushButton:disabled { background: #1c2732; color: #718092; border-color: #293746; }
        QPushButton[primary="true"]:enabled { background: #286c75; border-color: #3f9aa1; color: #f0fbfb; font-weight: 600; }
        QPushButton[primary="true"]:hover { background: #33848c; }
        QListWidget { border: none; background: transparent; outline: 0; }
        QListWidget::item { padding: 10px 9px; margin: 2px 0; border-radius: 5px; }
        QListWidget::item:selected { background: #2b5967; color: #f0fbfb; }
        QListWidget::item:hover:!selected { background: #253544; }
        QTabWidget::pane { border: 1px solid #344353; border-radius: 6px; background: #19232e; }
        QTabBar::tab { padding: 10px 21px; color: #a7b9c9; background: #141b24; }
        QTabBar::tab:selected { color: #f2fafc; background: #253747; border-bottom: 2px solid #68d7cf; }
        QLineEdit, QComboBox, QSpinBox, QPlainTextEdit {
            border: 1px solid #3a4b5d; border-radius: 4px; padding: 6px; background: #111922;
        }
        QSplitter::handle { background: transparent; width: 8px; }
    """)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", nargs="?")
    parser.add_argument("--start", action="store_true",
                        help="launch the selected profile if it is stopped")
    parser.add_argument("--view", metavar="VM", help="open a display-only window for a managed VM")
    parser.add_argument("--manager", action="store_true", help="open the installed vm-bhyve management app")
    parser.add_argument("--gaming", action="store_true", help="open or start the configured gaming workspace")
    args = parser.parse_args()
    if args.manager or args.gaming:
        if args.profile or args.start or args.view or (args.manager and args.gaming):
            parser.error("select a single management or display mode")
        manager = "/usr/local/bin/vm-bhyve-plasma"
        if os.access(manager, os.X_OK):
            os.execv(manager, [manager, *(["--profile", "gaming"] if args.gaming else [])])
        if args.gaming:
            args.profile, args.start = "gaming", True
    if ((args.profile and not valid_name(args.profile)) or (args.start and not args.profile)
            or (args.view and (not valid_name(args.view) or args.profile or args.start))):
        parser.error("provide a valid VM profile name")
    app = QApplication([sys.argv[0]])
    app.setApplicationName("FreeBSD Virtual Machines")
    app.setWindowIcon(QIcon.fromTheme("computer"))
    apply_theme(app)
    window = VMCenter(args.profile, start=args.start, view_vm=args.view)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
