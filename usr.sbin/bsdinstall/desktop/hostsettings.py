#!/usr/local/bin/python3
# SPDX-License-Identifier: BSD-2-Clause
"""Native desktop hardware and power settings using the FreeBSD interfaces."""

import argparse
import base64
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import re
import shutil
import ssl
import stat
import sys

from PyQt6.QtCore import (QEasingCurve, QPropertyAnimation, QProcess, QSettings, QSize,
                          QStorageInfo, Qt, QTimer, QUrl)
from PyQt6.QtGui import QDesktopServices, QIcon, QKeySequence, QShortcut, QTextCursor
from PyQt6.QtWidgets import (QApplication, QComboBox, QCompleter, QDialog, QDialogButtonBox,
                             QFileDialog, QFormLayout, QFrame, QGridLayout, QGroupBox,
                             QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
                             QListWidgetItem, QMainWindow, QTextBrowser, QToolButton,
                             QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
                             QScrollArea, QSizePolicy, QSpinBox, QStyle, QTabWidget, QVBoxLayout, QWidget,
                             QCheckBox)


sys.path.append("/usr/local/libexec/freebsd-desktop")
from akitalabs import (APP_NAMES as AKITA_NAMES, APP_ORDER as AKITA_ORDER,
                       MANUAL_SECTIONS, read_manual)
from desktoptheme import WORKSTATION_STYLE, plasma_fallback
from networkpanel import NetworkPanel, note
from themegallery import AppearanceGallery
import gnupgsettings

CTL = "/usr/local/sbin/desktopctl"
ADMIN = "/usr/local/libexec/freebsd-desktop/desktop-admin"
PORTS = "/usr/local/libexec/freebsd-desktop/portsapps.py"
CONTROL = "/usr/local/sbin/adamantiumctl"
AKITA = "/usr/local/libexec/freebsd-desktop/akitalabs.py"
PAGES = ("system", "appearance", "hardware", "network", "sound", "power", "control", "devices", "vpn", "keys", "akita")
AKITA_NOTES = {
    "wais": "Search and share a catalog. The local web console and catalog service run independently.",
    "ospreyvr": "Stream your desktop to a compatible VR headset.",
    "supermodem": "Manage the modem and transfers in a local console on this computer.",
    "decepticon": "Read Decepticon files offline. Creating files requires a licensed build.",
    "t150": "Add support for Thrustmaster T150 and TMX wheels. Restart after installing or removing the driver.",
}
AKITA_UNINSTALL_NOTES = {
    "wais": "The catalog service is removed. Catalog data in /var/db/akita-wais is preserved.",
    "ospreyvr": "Application files are removed. Your ~/.config/ospreyvr settings are preserved.",
    "supermodem": "The dedicated virtual environment is removed. User data and keys are preserved.",
    "decepticon": ("Application files are removed. Licensing and usage state under "
                   "~/.local/state/AreiosDecepticon is preserved."),
    "t150": ("The driver, control tool and hotplug configuration will be removed. "
             "Restart to finish unloading the driver."),
}
AKITA_T150_PRESETS = ("sim", "arcade", "street", "offroad", "rally", "drift", "truck")
AKITA_T150_ORDER = ("range", "gain", "autocenter", "enable_autocenter",
                    "spring_level", "damper_level")
AKITA_T150_FIELDS = (
    ("range", "Rotation range", 270, 1080, 1),
    ("gain", "Overall gain", 0, 65535, 50),
    ("autocenter", "Autocenter strength", 0, 65535, 50),
    ("enable_autocenter", "Autocenter lock", 0, 1, 1),
    ("spring_level", "Spring level", 0, 100, 1),
    ("damper_level", "Damper level", 0, 100, 1),
)
WIFI_MODES = {"sae": "WPA3", "transition": "WPA2/WPA3", "psk": "WPA2",
              "enterprise": "WPA2/WPA3 Enterprise", "enterprise6": "6 GHz Enterprise",
              "owe": "Enhanced Open", "open": "Open"}
ZFS_NEW = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:-]{0,62}")


def tailscale_sign_in_url(text, final=False):
    for line in (text or "").splitlines(keepends=True):
        if not final and not line.endswith(("\n", "\r")):
            continue
        candidate = line.strip()
        if (not candidate.startswith("https://") or len(candidate) > 2048
                or not candidate.isascii()):
            continue
        if any(character.isspace() or ord(character) < 32 or ord(character) == 127
               or character in "\"\\<>'" for character in candidate):
            continue
        try:
            url = QUrl(candidate, QUrl.ParsingMode.StrictMode)
        except (TypeError, ValueError):
            continue
        if (not url.isValid() or url.scheme() != "https" or not url.host()
                or url.userInfo() or url.port() not in (-1, 443)):
            continue
        return candidate
    return ""


def tailscale_login_message(text):
    lines = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("{") or line.startswith("https://"):
            continue
        if any(ord(character) < 32 and character != "\t" for character in line):
            continue
        lines.append(line[:500])
    return "\n".join(lines[-8:])


def inside_boot_environment(name, root, datasets):
    # Match zfsmgr.inside_boot_environment. The settings program is installed
    # on its own, so it cannot import that module.
    if not isinstance(name, str) or not isinstance(root, str) or root.count("/") < 2:
        return False
    parent = root.rsplit("/", 1)[0]
    names = {row.get("name") for row in datasets if isinstance(row, dict)}
    blocked = {root, parent}
    blocked.update(item for item in names if isinstance(item, str) and item.startswith(parent + "/"))
    return any(name == item or name.startswith(item + "/") for item in blocked)


class GenerateKeyDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Create GnuPG key")
        self.name = QLineEdit()
        self.name.setPlaceholderText("Full name")
        self.email = QLineEdit()
        self.email.setPlaceholderText("name@example.org")
        self.expire = QLineEdit("2y")
        self.expire.setPlaceholderText("e.g. 2y, 6m or 0")
        self.passphrase = QLineEdit()
        self.passphrase.setEchoMode(QLineEdit.EchoMode.Password)
        self.passphrase.setPlaceholderText("Optional passphrase")
        self.confirm = QLineEdit()
        self.confirm.setEchoMode(QLineEdit.EchoMode.Password)
        self.confirm.setPlaceholderText("Repeat passphrase")
        explanation = label("Creates an Ed25519 signing key with a Cv25519 encryption subkey "
                            "in your own GnuPG keyring. This uses no administrator rights.")
        explanation.setWordWrap(True)
        form = QFormLayout(self)
        form.addRow(explanation)
        form.addRow("Name", self.name)
        form.addRow("Email", self.email)
        form.addRow("Expiration", self.expire)
        form.addRow("Passphrase", self.passphrase)
        form.addRow("Confirm", self.confirm)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        name = self.name.text().strip()
        email = self.email.text().strip()
        expire = self.expire.text().strip()
        passphrase = self.passphrase.text()
        if passphrase != self.confirm.text():
            raise ValueError("The passphrases do not match.")
        name = gnupgsettings.validate_name(name)
        email = gnupgsettings.validate_email(email)
        expire = gnupgsettings.validate_expire(expire)
        passphrase = gnupgsettings.validate_passphrase(passphrase)
        return name, email, expire, passphrase

    def accept(self):
        try:
            self.values()
        except ValueError as error:
            QMessageBox.warning(self, "Check key details", str(error))
            return
        super().accept()


def wifi_choices(output, saved):
    """Keep byte-exact SSIDs and security modes separate from display text."""
    networks = {}
    for row in output.splitlines():
        fields = row.split()
        if len(fields) != (2 if saved else 4):
            continue
        ssid, mode = fields[:2]
        if mode not in WIFI_MODES or not re.fullmatch(r"(?:[0-9a-f]{2}){1,32}", ssid):
            continue
        if not saved and not re.fullmatch(r"[0-9]{3,5} -?[0-9]{1,3}", " ".join(fields[2:])):
            continue
        # The scan can report many BSSIDs for the same network.
        signal = 0 if saved else int(fields[3])
        if (ssid, mode) in networks and networks[ssid, mode][0] >= signal:
            continue
        name = bytes.fromhex(ssid).decode("utf-8", "surrogateescape")
        if not name.isprintable() or not name.strip():
            name = f"SSID 0x{ssid}"
        detail = "" if saved else f" · {fields[2]} MHz · {signal} dBm"
        networks[ssid, mode] = (signal, f"{name} · {WIFI_MODES[mode]}{detail}")
    choices = {}
    for key, (_, title) in sorted(networks.items(), key=lambda entry: -entry[1][0]):
        choices[f"{len(choices) + 1}. {title}"] = key
    return choices


def access_point_choices(output):
    """Keep the scanned network and original BSSID with each handoff."""
    mac = r"[0-9a-f][02468ace](?::[0-9a-f]{2}){5}"
    points = []
    for row in output.splitlines():
        fields = row.split()
        if len(fields) != 5:
            continue
        ssid, current, target, freq, signal = fields
        if (not re.fullmatch(r"(?:[0-9a-f]{2}){1,32}", ssid) or current == target or
                not all(re.fullmatch(mac, ap) and ap != "00:00:00:00:00:00" for ap in (current, target)) or
                not re.fullmatch(r"[1-9][0-9]{2,4}", freq) or not re.fullmatch(r"-?[0-9]{1,3}", signal)):
            continue
        title = f"{target} · {freq} MHz · {signal} dBm"
        points.append((int(signal), title, f"{ssid} {current} {target}\n".encode()))
    return {title: request for _, title, request in sorted(points, reverse=True)}


def traffic_summary(previous, sample):
    if not sample:
        return "Unavailable"
    if (not previous or sample["link"] != previous["link"] or
            sample["address"] != previous["address"]):
        return "Measuring…"
    seconds = (sample["time_ns"] - previous["time_ns"]) / 1e9
    incoming, outgoing = (sample[key] - previous[key] for key in ("received", "sent"))
    if seconds <= 0 or seconds > 60 or min(incoming, outgoing) < 0:
        return "Measuring…"

    def rate(count):
        bits = count * 8 / seconds
        for unit in ("bit/s", "kbit/s", "Mbit/s", "Gbit/s"):
            if bits < 1000 or unit == "Gbit/s":
                return f"{bits:.1f} {unit}"
            bits /= 1000
    return f"Down {rate(incoming)}  ·  Up {rate(outgoing)}"


def size(value):
    if value is None:
        return "Unavailable"
    return f"{value / (1024 ** 3):,.1f} GiB"


def label(text=""):
    result = QLabel(text)
    result.setTextFormat(Qt.TextFormat.PlainText)
    result.setWordWrap(True)
    result.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return result


def vulkan_label(devices):
    if devices is None:
        return "Vulkan check failed. Check the graphics driver and vulkaninfo installation."
    if not devices:
        return "No Vulkan adapter reported."
    kinds = {"DISCRETE_GPU": "Discrete GPU", "INTEGRATED_GPU": "Integrated GPU",
             "VIRTUAL_GPU": "Virtual GPU", "CPU": "Software rendering"}
    lines = []
    for device in devices:
        kind = kinds.get(device["type"].removeprefix("VK_").removeprefix("PHYSICAL_DEVICE_TYPE_"), "Other device")
        version = device.get("api", "").split(" ")[0]
        lines.append(" · ".join(filter(None, (kind, device["name"], "Vulkan " + version if version else ""))))
    return "\n".join(lines)


def linux_label(report):
    if report.get("backend") != "native" or not isinstance(report.get("checks"), dict):
        raise ValueError("Invalid native Linux report")
    checks = report["checks"]
    core = ("epoll_eventfd", "pty_ioctl", "shm_fd_transfer", "memfd_seals", "memfd_pread")
    passed = sum(checks.get(key) == "ok" for key in core)
    gpu = "Vulkan GPU detected" if checks.get("vulkan_gpu") == "ok" else "No Vulkan GPU detected"
    lines = [f"{passed} of {len(core)} core checks passed · {gpu}"]
    if any(checks.get(key) != "ok" for key in ("user_namespace", "sandbox_namespaces", "seccomp_query")):
        lines.append("Use a Linux VM for Flatpak.")
    return "\n".join(lines)


def hardware_text(report):
    pci = report.get("pci")

    def names(kind):
        return [row for row in pci or [] if row["kind"] == kind]

    def adapter(row):
        return row.get("device") or " · ".join(filter(None, (row.get("vendor"), row["id"])))

    bridges = names("bridge")
    firmware = {"BIOS": "Legacy BIOS"}.get(report.get("boot"), report.get("boot") or "Boot mode unknown")
    guest = report.get("guest")
    if guest and guest != "none":
        firmware += "  ·  " + guest.upper() + " virtual machine"
    if report.get("firmware", "").lower() not in ("", "unknown", "not specified", "default string"):
        firmware += "  ·  " + report["firmware"]
    missing = "PCI information unavailable" if pci is None else "No display adapter listed"
    graphics = []
    for row in names("graphics"):
        driver = row["unit"]
        if driver.startswith("none"):
            driver = "No PCI driver"
        elif driver.startswith("ppt"):
            driver = "PCI passthrough"
        name = adapter(row) if row.get("device") or row.get("vendor") else "Display adapter " + row["id"]
        graphics.append(f"{name} · {driver}")
    usb = report.get("usb")
    # Some USB descriptions repeat the manufacturer at the start of the product name.
    peripherals = [" · ".join(filter(None, (re.sub(r"^(\S+) \1 ", r"\1 ", dev["name"]), dev.get("speed"))))
                   for dev in usb or []]
    controllers = ", ".join(row["unit"] for row in names("usb") if not row["unit"].startswith("ppt"))
    ports = "\n".join(peripherals) or ("USB list unavailable" if usb is None else "No USB peripherals listed")
    if controllers:
        ports = "USB  ·  " + controllers + "\n" + ports
    devices = {d["unit"]: d for d in pci or [] if d["unit"].startswith("ppt")}
    owners = report.get("ppt", {})
    ownership = []
    for unit in sorted(set(devices) | set(owners)):
        row = owners.get(unit, {})
        state = {"assigned": "In use by " + row.get("owner", ""), "recovery": "Recovery required",
                 "idle": "Available", "busy": "Unavailable"}.get(row.get("state"), "Ownership unknown")
        device = devices.get(unit, {})
        ownership.append(" · ".join(filter(None, (device.get("device"), device.get("address", unit), state))))
    if not ownership:
        ownership.append("No devices reserved for passthrough" if report.get("ppt_count") == 0 else
                         "PCI passthrough status unavailable")
    vm = ("bhyve · Virtualization module loaded" if report.get("vmm") else "bhyve · Module not loaded")
    if not report.get("bhyve"):
        vm = "bhyve unavailable"
    linux = ("Linux compatibility enabled" if report.get("linux64") else "Linux compatibility inactive")
    if not report.get("userland"):
        linux += " · Linux runtime missing"
    elif not report.get("linux_python"):
        linux += " · Linux Python missing"
    count = report.get("jails")
    jails = ("Jail count unavailable" if count is None else
             f"{count} running jail{'s' if count != 1 else ''}" if count else "No jails running")
    return {"platform": firmware, "chipset": adapter(bridges[0]) if bridges else "Host bridge unavailable",
            "adapters": "\n".join(graphics) or missing, "ports": ports,
            "virtualization": vm, "ownership": "\n".join(ownership), "linux": linux, "jails": jails}


def system_identity():
    # rc.d/os-release omits the product stamp on a partial upgrade.
    # VERSION_ID and the kernel release describe the compatibility base.
    try:
        info = platform.freedesktop_os_release()
    except (OSError, ValueError):
        info = {}
    edition = {"core": "Core", "workstation": "Workstation"}.get(info.get("VARIANT_ID"))
    name = f"Adamantium {edition}" if edition else "Adamantium"
    version = info.get("ADAMANTIUM_VERSION")
    channel = info.get("ADAMANTIUM_CHANNEL")
    if not version or channel not in ("preview", "candidate", "stable"):
        return name, "Release information unavailable"
    details = [f"Version {version}", f"{channel.title()} channel"]
    if info.get("BUILD_ID"):
        details.append(f'Build {info["BUILD_ID"]}')
    return name, "  ·  ".join(details)


def akita_icon():
    for icon in (QIcon.fromTheme("akita-labs-inc"),
                 QIcon("/usr/local/share/icons/hicolor/256x256/apps/akita-labs-inc.png"),
                 QIcon.fromTheme("applications-utilities")):
        if not icon.isNull():
            return icon
    return QIcon()


class AppManuals(QDialog):
    """Read app guides even when the offline package cache is unavailable."""

    def __init__(self, parent, app_id=AKITA_ORDER[0], installed=False):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowIcon(akita_icon())
        self.setWindowTitle("Akita Labs · App manuals")
        self.setObjectName("workstation")
        self.setStyleSheet(WORKSTATION_STYLE)
        self.resize(680, 580)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        header = QHBoxLayout()
        self.choice = QComboBox()
        self.choice.setAccessibleName("Application")
        for app in AKITA_ORDER:
            self.choice.addItem(QIcon.fromTheme("akita-" + app, akita_icon()), AKITA_NAMES[app], app)
        self.choice.setCurrentIndex(self.choice.findData(app_id))
        header.addWidget(self.choice, 1)
        self.search = QLineEdit()
        self.search.setObjectName("search")
        self.search.setAccessibleName("Find in this guide")
        self.search.setPlaceholderText("Find in this guide (Ctrl+F)")
        self.search.setClearButtonEnabled(True)
        self.search.returnPressed.connect(self.find_next)
        QShortcut(QKeySequence.StandardKey.Find, self, activated=self.focus_search)
        header.addWidget(self.search, 1)
        layout.addLayout(header)
        self.tabs = QTabWidget()
        for title in ("Setup", "User manual"):
            page = QTextBrowser()
            page.setAccessibleName(title)
            page.setFrameShape(QFrame.Shape.NoFrame)
            page.document().setDocumentMargin(16)
            page.setOpenLinks(False)
            page.anchorClicked.connect(self.open_reference)
            self.tabs.addTab(page, title)
        self.tabs.setCurrentIndex(1 if installed else 0)
        layout.addWidget(self.tabs, 1)
        footer = QHBoxLayout()
        self.message = QLabel()
        footer.addWidget(self.message, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setAutoDefault(False)
        buttons.rejected.connect(self.reject)
        footer.addWidget(buttons)
        layout.addLayout(footer)
        self.search.textChanged.connect(self.message.clear)
        self.choice.currentIndexChanged.connect(self.load_guides)
        self.tabs.currentChanged.connect(self.message.clear)
        self.load_guides()

    def load_guides(self):
        self.message.clear()
        for index, section in enumerate(MANUAL_SECTIONS):
            page = self.tabs.widget(index)
            try:
                page.setMarkdown(read_manual(self.choice.currentData(), section))
            except ValueError as error:
                page.setPlainText(str(error))
            page.moveCursor(QTextCursor.MoveOperation.Start)

    def focus_search(self):
        self.search.setFocus()
        self.search.selectAll()

    def find_next(self):
        page = self.tabs.currentWidget()
        query = self.search.text().strip()
        self.message.clear()
        if query and not page.find(query):
            page.moveCursor(QTextCursor.MoveOperation.Start)
            if not page.find(query):
                self.message.setText("No matches in this guide")

    def open_reference(self, url):
        if url.scheme() == "https" and url.host() == "ts.thrustmaster.com":
            if not QDesktopServices.openUrl(url):
                self.message.setText("Could not open the manufacturer's website.")


class AppLicenses(QDialog):
    """Show the publisher's evaluation grant alongside the original notices."""
    def __init__(self, parent, share=Path("/usr/local/share/adamantium")):
        super().__init__(parent)
        self.setWindowTitle("Akita Labs Inc. · Licenses")
        self.resize(640, 500)
        layout = QVBoxLayout(self)
        self.choice = QComboBox()
        self.choice.setAccessibleName("License or notice")
        self.choice.addItem("Adamantium evaluation license", share / "AKITA-EVALUATION.txt")
        for app in AKITA_ORDER:
            folder = share / "akita" / app
            self.choice.addItem(AKITA_NAMES[app], folder / "LICENSE")
            if (folder / "THIRD_PARTY_NOTICES.txt").is_file():
                self.choice.addItem(AKITA_NAMES[app] + " · Third-party notices",
                                    folder / "THIRD_PARTY_NOTICES.txt")
        layout.addWidget(self.choice)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setFrameShape(QFrame.Shape.NoFrame)
        self.text.document().setDocumentMargin(14)
        self.text.setAccessibleName("License text")
        layout.addWidget(self.text)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.choice.currentIndexChanged.connect(self.show_license)
        self.show_license()

    def show_license(self):
        path = self.choice.currentData()
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = "This document is unavailable. Check the Workstation media for " + path.name + "."
        self.text.setPlainText(text)


def akita_brand_row(size=32):
    row = QHBoxLayout()
    row.setSpacing(8)
    icon = akita_icon()
    if not icon.isNull():
        mark = QLabel()
        mark.setPixmap(icon.pixmap(size, size))
        row.addWidget(mark)
    text = QVBoxLayout()
    text.setSpacing(2)
    title = label("Akita Labs Inc.")
    font = title.font()
    font.setBold(True)
    title.setFont(font)
    text.addWidget(title)
    caption = ("Try these apps offline under the Adamantium evaluation license."
               if size == 46 else "Publisher of Adamantium")
    text.addWidget(label(caption))
    row.addLayout(text, 1)
    return row


def read_wifi_ca(path):
    # Only the desktop user handles this path. Pass one public certificate
    # to the helper without forwarding any trailing private key material.
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), "rb") as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ValueError("Select a regular certificate file.")
        data = source.read(32769)
    if len(data) > 32768 or data.count(b"-----BEGIN ") != 1:
        raise ValueError("Select one PEM certificate up to 32 KiB.")
    der = ssl.PEM_cert_to_DER_cert(data.decode("ascii").strip())
    return base64.b64encode(der).decode("ascii")


class EnterpriseNetwork(QDialog):
    def __init__(self, parent, mode):
        super().__init__(parent)
        self.setWindowTitle(WIFI_MODES[mode])
        form = QFormLayout(self)
        form.addRow(label("Use the authentication server domain and CA supplied by your network administrator."))
        self.method = QComboBox()
        self.method.addItem("PEAP / MSCHAPv2", "PEAP")
        self.method.addItem("TTLS / PAP", "TTLS")
        self.identity = QLineEdit()
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.domain = QLineEdit()
        self.domain.setPlaceholderText("radius.example.org")
        self.trust = QComboBox()
        self.trust.addItem("System certificate authorities", "system")
        self.trust.addItem("Choose a PEM certificate…", "file")
        for name, field in (("EAP method", self.method), ("Identity", self.identity),
                            ("Password", self.password), ("Server domain", self.domain),
                            ("Trusted CA", self.trust)):
            form.addRow(name, field)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def credentials(self):
        secret, identity = self.password.text(), self.identity.text()
        domain = self.domain.text().strip()
        for value in (secret, identity):
            if not 1 <= len(value.encode()) <= 253 or any(c in value for c in "\r\n\0"):
                raise ValueError("Enter a single-line identity and password of up to 253 bytes each.")
        if len(domain) > 253 or any(not re.fullmatch(
                r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", part)
                for part in domain.split(".")):
            raise ValueError("Enter the server domain as a DNS name.")
        trust = self.trust.currentData()
        if trust == "file":
            path, _ = QFileDialog.getOpenFileName(self, "Trusted CA certificate", "",
                                                  "PEM certificate (*.crt *.pem);;All files (*)")
            if not path:
                return None
            trust = read_wifi_ca(path)
        return f"{secret}\n{identity}\n{self.method.currentData()}\n{domain}\n{trust}\n"


class Workstation(QMainWindow, NetworkPanel):
    def __init__(self, page="system", initial_refresh=True):
        super().__init__()
        self.setWindowTitle("Adamantium Workstation Settings")
        mark = QIcon("/usr/local/share/icons/hicolor/scalable/apps/adamantium.svg")
        self.setWindowIcon(mark if not mark.isNull() else QIcon.fromTheme("preferences-system"))
        self.setMinimumSize(640, 480)
        available = self.screen().availableGeometry()
        self.resize(min(1010, available.width() - 48), min(716, available.height() - 76))
        # Retain the existing preference namespace across upgrades.
        self.settings = QSettings("FreeBSD", "Workstation")
        geometry = self.settings.value("geometry")
        if geometry:
            self.restoreGeometry(geometry)
        self.inventory = {}
        self.admin_controls = []
        self.wifi_controls = []
        self.wifi_query = None
        self.wifi_results = ""
        self.tailscale_login_pending = False
        self.tailscale_login_opened = False
        self.tailscale_login_output = ""
        self.ble_controls = []
        self.zfs_controls = []
        self.fields = {}
        self.akita_apps = {}
        self.akita_wais = {}
        self.akita_t150 = {}
        self.akita_status_fields = {}
        self.akita_path_fields = {}
        self.akita_install_controls = {}
        self.akita_forms = {}
        self.akita_console_pending = False
        self.akita_launch_controls = {}
        self.akita_uninstall_controls = {}
        self.akita_wais_controls = []
        self.akita_wais_open_controls = []
        self.akita_t150_controls = []
        self.akita_t150_setting_boxes = {}
        self.akita_t150_unit = None
        self.akita_t150_preset = None
        self.akita_t150_populating = False
        self.akita_t150_dirty = False
        self.akita_t150_pending = False
        self.traffic = {}
        self.refresh_pending = False
        self.status_process = QProcess(self)
        self.status_process.finished.connect(self.status_ready)
        self.status_process.errorOccurred.connect(self.status_error)
        self.hardware_process = QProcess(self)
        self.hardware_process.finished.connect(self.hardware_ready)
        self.hardware_process.errorOccurred.connect(self.hardware_error)
        self.hardware = {}
        self.graphics_process = QProcess(self)
        self.graphics_process.finished.connect(self.graphics_ready)
        self.graphics_process.errorOccurred.connect(self.graphics_error)
        self.linux_process = QProcess(self)
        self.linux_current = False
        self.linux_process.finished.connect(self.linux_ready)
        self.linux_process.errorOccurred.connect(self.linux_error)
        self.graphics_identity = None
        self.job = QProcess(self)
        self.job.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.job.readyReadStandardOutput.connect(self.job_output)
        self.job.finished.connect(self.job_finished)
        self.job.errorOccurred.connect(self.job_error)
        self.job.setProgram(CTL)

        root = QWidget()
        root.setObjectName("workstation")
        root.setStyleSheet(WORKSTATION_STYLE + """
            QScrollBar:vertical { background: transparent; width: 9px; margin: 4px 0; }
            QScrollBar::handle:vertical {
                background: rgba(137, 149, 169, 110); border-radius: 4px; min-height: 28px;
            }
            QScrollBar::handle:vertical:hover { background: rgba(137, 149, 169, 175); }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
            QGroupBox, QFrame#hardwarePanel {
                background-color: palette(button); border-radius: 14px;
                border: 1px solid rgba(132, 146, 164, 44);
            }
            QGroupBox { margin-top: 0; padding-top: 24px; font-weight: 600; }
            QGroupBox::title { subcontrol-origin: margin; subcontrol-position: top left;
                               left: 16px; top: 12px; }
        """)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(14, 10, 14, 6)
        layout.setSpacing(12)
        header = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setObjectName("search")
        self.search.setAccessibleName("Find a setting")
        self.search.setPlaceholderText("Find a setting")
        self.search.setClearButtonEnabled(True)
        find = self.search.addAction(QIcon.fromTheme("edit-find"), QLineEdit.ActionPosition.LeadingPosition)
        find.triggered.connect(self.focus_search)
        header.addWidget(self.search)
        header.addSpacing(12)

        def direction(name, icon, fallback, key, step):
            button = QToolButton()
            button.setObjectName("history")
            button.setIcon(QIcon.fromTheme(icon, self.style().standardIcon(fallback)))
            button.setAccessibleName(name)
            button.setToolTip(f"{name} ({key})")
            button.setShortcut(QKeySequence(key))
            button.clicked.connect(lambda: self.navigate(step))
            header.addWidget(button)
            return button

        self.back = direction("Back", "go-previous", QStyle.StandardPixmap.SP_ArrowBack, "Alt+Left", -1)
        self.forward = direction("Forward", "go-next", QStyle.StandardPixmap.SP_ArrowForward, "Alt+Right", 1)
        header.addSpacing(6)
        self.heading = label("")
        self.heading.setWordWrap(False)
        font = self.heading.font()
        font.setBold(True)
        font.setPointSizeF(max(13, font.pointSizeF() + 4))
        self.heading.setFont(font)
        header.addWidget(self.heading)
        self.sections = QComboBox()
        self.sections.setAccessibleName("Settings section")
        header.addWidget(self.sections)
        header.addStretch()
        refresh = self.button("Refresh", self.refresh, "view-refresh")
        refresh.setShortcut(QKeySequence("F5"))
        refresh.setToolTip("Refresh host status (F5)")
        help_button = QToolButton()
        help_button.setAccessibleName("Workstation help")
        help_button.setToolTip("Workstation help (F1)")
        help_button.setIcon(QIcon.fromTheme("help-contents", self.style().standardIcon(
            QStyle.StandardPixmap.SP_DialogHelpButton)))
        help_button.setShortcut(QKeySequence("F1"))
        help_button.clicked.connect(self.show_help)
        header.addWidget(help_button)
        header.addWidget(refresh)
        layout.addLayout(header)
        columns = QHBoxLayout()
        self.navigation = QListWidget()
        self.navigation.setAccessibleName("Settings sections")
        self.navigation.setIconSize(QSize(24, 24))
        self.navigation.setSpacing(2)
        self.navigation.setFrameShape(QScrollArea.Shape.NoFrame)
        self.navigation.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.navigation.setStyleSheet("""
            QListWidget { background: palette(base); border-radius: 14px; padding: 5px; }
            QListWidget::item { padding: 7px 8px; border-radius: 9px; }
            QListWidget::item:hover:!selected { background: palette(button); }
            QListWidget::item:selected { background: palette(highlight); color: palette(highlighted-text); }
        """)
        columns.addWidget(self.navigation)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().hide()
        self.destinations = {}
        for index, (title, icon, builder) in enumerate((
            ("System", "preferences-system", self.system_page),
            ("Appearance", "adamantium-appearance", self.appearance_page),
            ("Hardware", "preferences-desktop-peripherals", self.hardware_page),
            ("Network && Bluetooth", "preferences-system-network", self.network_page),
            ("Sound", "audio-volume-high", self.audio_page),
            ("Power && Storage", "preferences-system-power-management", self.power_page),
            ("Adamantium Control", "adamantium", self.control_page),
            ("Devices", "drive-removable-media-usb", self.devices_page),
            ("VPN && DNS", "network-vpn", self.vpn_page),
            ("Encryption && Keys", "dialog-password", self.keys_page),
            ("Akita Labs", "akita-labs", self.akita_page),
        )):
            section = title.replace("&&", "&")
            entry = akita_icon() if icon == "akita-labs" else QIcon.fromTheme(icon)
            if PAGES[index] in ("appearance", "hardware", "sound", "power", "vpn", "keys"):
                entry = QIcon.fromTheme("adamantium-" + PAGES[index], entry)
            self.navigation.addItem(QListWidgetItem(entry, section))
            self.sections.addItem(entry, section)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QScrollArea.Shape.NoFrame)
            content = QWidget()
            body = QVBoxLayout(content)
            body.setContentsMargins(14, 0, 4, 12)
            body.setSpacing(14)
            builder(body)
            body.addStretch(1)
            scroll.setWidget(content)
            self.tabs.addTab(scroll, entry, title)
            self.destinations[section] = (index, content)
            # Index static names only. Host data and user input stay out of search.
            for block in content.findChildren(QGroupBox):
                self.destinations[block.title()] = (index, block)
                for button in block.findChildren(QPushButton):
                    if button.text():
                        name = button.text().rstrip("…").replace("&&", "&")
                        self.destinations.setdefault(name, (index, button))
        self.destinations["Bluetooth Low Energy (BLE)"] = self.destinations["Bluetooth"]
        for alias, target in (("WiFi", "Wi-Fi"), ("Wi Fi", "Wi-Fi"), ("VMs", "Virtual machines"),
                              ("Audio", "Sound"), ("VM Center", "Jails"),
                              ("Rollback", "ZFS boot environments"),
                              ("BLE", "Bluetooth"), ("PipeWire", "PipeWire latency"),
                              ("Resolution", "Displays"),
                              ("Scaling", "Displays"), ("Hotkeys", "Keyboard shortcuts")):
            self.destinations[alias] = self.destinations[target]
        self.navigation.setFixedWidth(max(220, self.navigation.sizeHintForColumn(0) + 26))
        self.sections.currentIndexChanged.connect(self.tabs.setCurrentIndex)
        self.navigation.currentRowChanged.connect(self.tabs.setCurrentIndex)
        self.tabs.currentChanged.connect(self.navigation.setCurrentRow)
        self.tabs.currentChanged.connect(self.sections.setCurrentIndex)
        self.navigation.setCurrentRow(PAGES.index(page))
        self.history = [self.tabs.currentIndex()]
        self.history_index = 0
        self.tabs.currentChanged.connect(self.page_changed)
        self.page_changed(self.tabs.currentIndex())
        columns.addWidget(self.tabs, 1)
        layout.addLayout(columns, 1)
        matches = QCompleter(list(self.destinations), self.search)
        matches.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        matches.setFilterMode(Qt.MatchFlag.MatchContains)
        matches.activated[str].connect(self.show_setting)
        self.search.setCompleter(matches)
        self.search.returnPressed.connect(self.find_setting)
        QShortcut(QKeySequence.StandardKey.Find, self, activated=self.focus_search)
        self.scroll_motion = QPropertyAnimation(self)
        self.scroll_motion.setPropertyName(b"value")
        self.scroll_motion.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setMaximumBlockCount(600)
        self.details.setVisible(False)
        self.details.setMinimumHeight(140)
        layout.addWidget(self.details)
        self.setCentralWidget(root)
        # Qt caches palette() references in the style sheet for every child.
        self.gallery.themeChanged.connect(lambda: root.setStyleSheet(root.styleSheet()))
        self.statusBar().showMessage("Reading host status…")
        self.timer = QTimer(self)
        self.timer.setInterval(15000)
        # Timer ticks never invalidate an in-flight read on slower hardware.
        self.timer.timeout.connect(self.poll)
        self.timer.start()
        self.tabs.currentChanged.connect(self.refresh_hardware)
        self.update_controls()
        if initial_refresh:
            self.refresh()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        wide = self.width() >= self.navigation.width() + 665
        self.navigation.setVisible(wide)
        self.heading.setVisible(wide)
        self.sections.setVisible(not wide)
        self.search.setFixedWidth(self.navigation.width() if wide else min(200, self.width() // 4))
        self.layout_hardware()

    def show_help(self):
        path = Path(__file__).with_name("HELP.md")
        if not path.is_file():
            path = Path("/usr/share/bsdinstall/desktop/HELP.md")
        try:
            guide = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            self.statusBar().showMessage("The offline Workstation guide is unavailable.")
            return
        topics = {part.partition("\n")[0]: part.partition("\n")[2]
                  for part in guide.split("\n## ")[1:]}
        dialog = QDialog(self)
        dialog.setWindowTitle("Adamantium Workstation Help")
        dialog.resize(560, 410)
        box = QVBoxLayout(dialog)
        box.setContentsMargins(18, 16, 18, 16)
        section = QComboBox()
        section.setAccessibleName("Help topic")
        section.addItems(list(topics))
        section.setCurrentText(self.sections.currentText())
        page = QTextBrowser()
        page.setOpenLinks(False)
        page.setFrameShape(QFrame.Shape.NoFrame)
        page.document().setDocumentMargin(14)
        section.currentTextChanged.connect(lambda topic: page.setMarkdown(topics[topic]))
        page.setMarkdown(topics.get(section.currentText(), guide))
        box.addWidget(section)
        box.addWidget(page)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        manuals = buttons.addButton("App manuals…", QDialogButtonBox.ButtonRole.ActionRole)
        manuals.clicked.connect(lambda: AppManuals(dialog).exec())
        buttons.rejected.connect(dialog.reject)
        box.addWidget(buttons)
        dialog.exec()

    def page_changed(self, index):
        if self.history[self.history_index] != index:
            # A new selection after going back replaces the forward branch.
            self.history[self.history_index + 1:] = [index]
            self.history_index += 1
        self.back.setEnabled(self.history_index > 0)
        self.forward.setEnabled(self.history_index + 1 < len(self.history))
        self.heading.setText(self.sections.itemText(index))

    def navigate(self, step):
        destination = self.history_index + step
        if 0 <= destination < len(self.history):
            self.history_index = destination
            self.tabs.setCurrentIndex(self.history[destination])

    def focus_search(self):
        self.search.setFocus()
        self.search.selectAll()

    def find_setting(self):
        query = self.search.text().strip().casefold()
        if not query:
            return
        match = next((name for name in self.destinations if query == name.casefold()), None)
        if not match:
            match = next((name for name in self.destinations if query in name.casefold()), None)
        if match:
            self.show_setting(match)
        else:
            self.statusBar().showMessage("No matching setting", 3000)

    def show_setting(self, name):
        # Navigation may focus a button but must never execute its action.
        index, target = self.destinations[name]
        self.search.clear()
        self.tabs.setCurrentIndex(index)
        scroll = self.tabs.currentWidget()
        if index == PAGES.index("appearance") and self.gallery.icons:
            icons = self.gallery.icons
            self.gallery.show_icons(target is self.gallery.icons_tab or icons.isAncestorOf(target))
        # An unavailable adapter collapses its actions. Show its status instead.
        if not target.isVisibleTo(scroll):
            target = next((group for group in scroll.findChildren(QGroupBox)
                           if group.isAncestorOf(target)), scroll.widget())
        bar = scroll.verticalScrollBar()
        self.scroll_motion.stop()
        self.scroll_motion.setTargetObject(bar)
        self.scroll_motion.setStartValue(bar.value())
        offset = target.mapTo(scroll.widget(), target.rect().topLeft()).y()
        self.scroll_motion.setEndValue(min(bar.maximum(), max(0, offset - 20)))
        duration = self.style().styleHint(QStyle.StyleHint.SH_Widget_Animation_Duration)
        self.scroll_motion.setDuration(max(0, min(190, duration)))
        self.scroll_motion.start()
        (target if target.isEnabled() and isinstance(target, QPushButton) else scroll).setFocus()

    def button(self, text, action, icon=None, admin=False):
        result = QPushButton(QIcon.fromTheme(icon), text) if icon else QPushButton(text)
        result.clicked.connect(lambda _checked=False: action())
        if admin:
            self.admin_controls.append(result)
        return result

    def group(self, parent, title):
        box = QGroupBox(title)
        form = QFormLayout(box)
        form.setContentsMargins(16, 17, 16, 15)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        # Qt can give a wrapped label its narrow size hint but only
        # allocate the height of a single line, hiding the remaining text.
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(8)
        parent.addWidget(box)
        return form

    def data(self, form, name, key):
        value = label("—")
        self.fields[key] = value
        form.addRow(name, value)
        return value

    def actions(self, form, *buttons):
        row = QHBoxLayout()
        row.setSpacing(8)
        for button in buttons:
            row.addWidget(button)
        row.addStretch(1)
        form.addRow(row)

    def system_page(self, body):
        form = self.group(body, "About")
        for term in ("About Adamantium", "System information", "Version", "Release channel"):
            self.destinations[term] = (PAGES.index("system"), form.parentWidget())
        name, details = system_identity()
        identity = QHBoxLayout()
        if not self.windowIcon().isNull():
            mark = QLabel()
            mark.setPixmap(self.windowIcon().pixmap(46, 46))
            identity.addWidget(mark)
        description = QVBoxLayout()
        description.setSpacing(2)
        title = label(name)
        font = title.font()
        font.setBold(True)
        font.setPointSizeF(max(14, font.pointSizeF() + 5))
        title.setFont(font)
        description.addWidget(title)
        description.addWidget(label(details))
        identity.addLayout(description, 1)
        discover = shutil.which("adamantium-discover")
        if discover:
            releases = self.button("Adamantium Updates", lambda: self.launch("adamantium-discover", "--updates"),
                                   "system-software-update")
            releases.setToolTip("Check for official Adamantium releases on this channel")
            identity.addWidget(releases)
        form.addRow(identity)
        form.addRow(akita_brand_row())
        self.data(form, "Kernel release", "release")
        self.data(form, "Processor", "cpu")
        self.data(form, "Logical CPUs", "cpus")
        self.data(form, "Graphics virtualization", "graphics")
        self.actions(form,
                     self.button("About This System", lambda: self.launch("systemsettings", "kcm_about-distro"), "help-about"),
                     self.button("System Settings", lambda: self.launch("systemsettings"), "preferences-system"),
                     self.button("System Monitor", lambda: self.launch("plasma-systemmonitor"), "utilities-system-monitor"))
        apps = self.group(body, "Applications")
        buttons = []
        if discover:
            buttons.append(self.button("Discover", lambda: self.launch("adamantium-discover"), "plasmadiscover"))
        self.actions(apps, *buttons,
                     self.button("Review app updates", self.review_packages, "system-software-update", True),
                     self.button("Update apps…", self.upgrade, "system-software-update"))
        desktop = self.group(body, "Desktop")
        self.actions(desktop,
                     self.button("Appearance", lambda: self.show_setting("Appearance"),
                                 "adamantium-appearance"),
                     self.button("Displays", lambda: self.launch("systemsettings", "kcm_kscreen"), "video-display"),
                     self.button("Keyboard shortcuts", lambda: self.launch("systemsettings", "kcm_keys"),
                                 "input-keyboard"))
        memory = self.group(body, "Memory")
        self.memory_bar = QProgressBar()
        self.memory_bar.setTextVisible(True)
        self.memory_bar.setRange(0, 0)
        memory.addRow(self.memory_bar)
        self.data(memory, "Physical memory", "memory")
        self.data(memory, "Free and inactive", "available")
        self.data(memory, "Wired", "wired")
        self.data(memory, "ZFS ARC", "arc")
        vm = self.group(body, "Virtual machines")
        self.actions(vm,
                     self.button("Virtual Machines", lambda: self.launch("vmcenter", "--manager"), "computer"),
                     self.button("Jails", lambda: self.launch("vmcenter"), "utilities-terminal"),
                     self.button("Gaming workspace", lambda: self.launch("vmcenter", "--gaming"), "applications-games"))

    def appearance_page(self, body):
        self.gallery = AppearanceGallery(self.launch)
        body.addWidget(self.gallery)
        for name in ("Themes", "Wallpaper", "Light mode", "Dark mode"):
            self.destinations[name] = (PAGES.index("appearance"), self.gallery)
        if self.gallery.icons:
            if self.gallery.tools:
                for action in self.gallery.tools.menu().actions():
                    self.destinations[action.text()] = (PAGES.index("appearance"), self.gallery.tools)
            for name in ("Icons", "Icon style", "App icons", "Folder icons"):
                self.destinations[name] = (PAGES.index("appearance"), self.gallery.icons_tab)
            if not self.gallery.icons.browse.isHidden():
                for name in ("App icons", "Browse app icons", "Launcher icons"):
                    self.destinations[name] = (PAGES.index("appearance"), self.gallery.icons.browse)
            for name, row in self.gallery.icons.rows.items():
                self.destinations[name] = (PAGES.index("appearance"), row)
            self.destinations["Black theme"] = (PAGES.index("appearance"), self.gallery.cards["Onyx"])
        for name, card in self.gallery.cards.items():
            self.destinations[name] = (PAGES.index("appearance"), card)

    def hardware_page(self, body):
        self.hardware_fields = {}
        self.hardware_cards = []
        self.hardware_columns = 0

        def line(layout, key, prominent=False):
            text = label("Reading…" if prominent else "")
            text.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            if prominent:
                font = text.font()
                font.setBold(True)
                text.setFont(font)
            layout.addWidget(text)
            self.hardware_fields[key] = text

        def panel(title, icon, tint, aliases, *, banner=False):
            box = QFrame()
            box.setObjectName("hardwarePanel")
            section = QVBoxLayout(box)
            section.setContentsMargins(18, 14, 18, 14)
            section.setSpacing(7)
            row = QHBoxLayout()
            badge = QLabel()
            badge.setFixedSize(36, 36)
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            badge.setStyleSheet(f"background: rgba({tint}, 42); border-radius: 10px;")
            badge.setPixmap(QIcon.fromTheme(icon, self.windowIcon()).pixmap(QSize(24, 24), self.devicePixelRatioF()))
            row.addWidget(badge)
            heading = label(title)
            font = heading.font()
            font.setPointSizeF(max(11, font.pointSizeF() + 1))
            font.setBold(True)
            heading.setFont(font)
            row.addWidget(heading, 1)
            section.addLayout(row)
            for keyword in (title, *aliases):
                self.destinations[keyword] = (PAGES.index("hardware"), box)
            if banner:
                body.addWidget(box)
            else:
                self.hardware_cards.append(box)
            return section

        def link(layout, title, action, icon):
            layout.addStretch(1)
            button = self.button(title, action, icon)
            layout.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
            self.destinations[title] = (PAGES.index("hardware"), button)
            return button

        platform_card = panel("Firmware and chipset", "computer", "117,156,240",
                              ("BIOS", "UEFI", "Host bridge"), banner=True)
        line(platform_card, "platform", True)
        line(platform_card, "chipset")
        self.hardware_grid = QGridLayout()
        self.hardware_grid.setSpacing(12)
        body.addLayout(self.hardware_grid)
        gpu = panel("Graphics", "video-display", "157,130,240", ("GPU", "Graphics drivers", "Vulkan"))
        line(gpu, "adapters", True)
        line(gpu, "vulkan")
        self.test_vulkan = link(gpu, "Check Vulkan", self.check_vulkan, "media-playback-start")
        self.test_vulkan.setEnabled(False)
        ports = panel("USB and radios", "drive-removable-media", "65,196,178", ("Peripherals", "USB controllers"))
        line(ports, "radios", True)
        line(ports, "ports")
        link(ports, "Wireless settings", lambda: self.show_setting("Wi-Fi"), "network-wireless")
        vm = panel("Virtualization", "adamantium-vm", "87,168,235",
                   ("bhyve", "PCI passthrough", "GPU passthrough"))
        line(vm, "virtualization", True)
        line(vm, "ownership")
        link(vm, "Manage VMs", lambda: self.launch("vmcenter", "--manager"), "computer")
        linux = panel("Linux and containers", "utilities-terminal", "225,163,85", ("Jail status", "LinuxBox", "AppImages"))
        line(linux, "linux", True)
        line(linux, "jails")
        line(linux, "compatibility")
        self.linux_check = link(linux, "Check Linux runtime", self.check_linux, "utilities-terminal")
        self.linux_check.setToolTip("Run linuxbox doctor native in a terminal for the full report.")
        self.linux_check.setEnabled(False)
        self.layout_hardware()

    def layout_hardware(self):
        columns = 2 if self.width() - (self.navigation.width() if not self.navigation.isHidden() else 0) >= 680 else 1
        if columns == self.hardware_columns:
            return
        self.hardware_columns = columns
        for i, card in enumerate(self.hardware_cards):
            self.hardware_grid.removeWidget(card)
            self.hardware_grid.addWidget(card, i // columns, i % columns)
        self.hardware_grid.setColumnStretch(0, 1)
        self.hardware_grid.setColumnStretch(1, int(columns == 2))

    def control_page(self, body):
        vm = self.group(body, "Host and guest placement")
        self.actions(vm, self.button("Inspect hardware", lambda: self.privileged("control", "inventory"),
                                     "computer", True),
                     self.button("VM manager", lambda: self.launch("vmcenter", "--manager"), "computer"),
                     self.button("Check evidence…", self.qualify, "document-open"))
        vm.addRow(label("Enter a guest from workloads.json, or leave it blank to plan on an idle host. "
                        "A preview leaves CPU affinity and device ownership unchanged."))
        self.plan_guest = QLineEdit()
        self.plan_guest.setPlaceholderText("Optional guest budget")
        self.plan_cores, self.plan_memory = QSpinBox(), QSpinBox()
        self.plan_cores.setRange(1, 4096)
        self.plan_cores.setValue(2)
        self.plan_memory.setRange(1, 1 << 30)
        self.plan_memory.setSingleStep(512)
        self.plan_memory.setValue(2048)
        self.plan_memory.setSuffix(" MiB")
        for box in (self.plan_cores, self.plan_memory):
            self.plan_guest.textChanged.connect(lambda value, b=box: b.setEnabled(not value.strip()))
        vm.addRow("Guest name", self.plan_guest)
        vm.addRow("Physical cores", self.plan_cores)
        vm.addRow("Guest memory", self.plan_memory)
        self.actions(vm, self.button("Preview placement", self.preview, "view-preview", True))
        updates = self.group(body, "ZFS boot environments")
        updates.addRow(label("Stage app updates in a clone. Try it for one boot, then confirm from the new "
                             "environment after checking login, networking and guest access."))
        self.boot_name = QLineEdit(self.settings.value("lastUpdateName", "", type=str))
        self.boot_name.setMaxLength(63)
        self.boot_name.setPlaceholderText("Leave blank to generate a new name when staging")
        updates.addRow("Update name", self.boot_name)
        self.actions(updates, self.button("List environments", lambda: self.privileged("control", "update", "status"),
                                          "view-list-details", True),
                     self.button("Stage app updates…", lambda: self.boot_action("stage"), "system-software-update"))
        self.actions(updates, self.button("Try once…", lambda: self.boot_action("trial")),
                     self.button("Confirm…", lambda: self.boot_action("confirm")),
                     self.button("Roll back…", lambda: self.boot_action("rollback")))
        zfs = self.group(body, "ZFS storage")
        self.data(zfs, "Pools", "zfs_pools")
        self.data(zfs, "Root dataset", "zfs_root")
        self.zfs_pool = QComboBox()
        self.zfs_pool.setAccessibleName("ZFS pool")
        self.zfs_pool.currentIndexChanged.connect(self.zfs_details)
        zfs.addRow("Pool", self.zfs_pool)
        self.data(zfs, "Pool detail", "zfs_pool_detail")
        self.zfs_dataset = QComboBox()
        self.zfs_dataset.setAccessibleName("ZFS dataset")
        self.zfs_dataset.currentIndexChanged.connect(self.zfs_details)
        zfs.addRow("Dataset", self.zfs_dataset)
        self.data(zfs, "Dataset detail", "zfs_dataset_detail")
        self.zfs_snapshot = QComboBox()
        self.zfs_snapshot.setAccessibleName("ZFS snapshot")
        self.zfs_snapshot.currentIndexChanged.connect(self.zfs_details)
        zfs.addRow("Snapshot", self.zfs_snapshot)
        self.data(zfs, "Snapshot detail", "zfs_snapshot_detail")
        self.zfs_snapshot_name = QLineEdit()
        self.zfs_snapshot_name.setMaxLength(63)
        self.zfs_snapshot_name.setPlaceholderText("Name for a snapshot of the selected dataset")
        zfs.addRow("New snapshot", self.zfs_snapshot_name)
        self.zfs_new_dataset = QLineEdit()
        self.zfs_new_dataset.setMaxLength(63)
        self.zfs_new_dataset.setPlaceholderText("Child dataset name under the selected dataset")
        zfs.addRow("New dataset", self.zfs_new_dataset)
        start = len(self.admin_controls)
        self.zfs_details_button = self.button(
            "Storage details", lambda: self.privileged("control", "zfs", "status"),
            "view-list-details", True)
        self.zfs_scrub_start = self.button(
            "Start scrub…", lambda: self.zfs_scrub("scrub-start"), "view-refresh", True)
        self.zfs_scrub_stop = self.button(
            "Stop scrub…", lambda: self.zfs_scrub("scrub-stop"), "process-stop", True)
        self.zfs_clear = self.button(
            "Clear errors…", lambda: self.zfs_scrub("clear"), "edit-clear", True)
        self.actions(zfs, self.zfs_details_button, self.zfs_scrub_start,
                     self.zfs_scrub_stop, self.zfs_clear)
        self.zfs_snapshot_create = self.button(
            "Create snapshot…", self.zfs_snapshot_create_action, "document-new", True)
        self.zfs_snapshot_destroy = self.button(
            "Destroy snapshot…", lambda: self.zfs_snapshot_action("snapshot-destroy"),
            "edit-delete", True)
        self.zfs_snapshot_rollback = self.button(
            "Roll back snapshot…", lambda: self.zfs_snapshot_action("snapshot-rollback"),
            "edit-undo", True)
        self.actions(zfs, self.zfs_snapshot_create, self.zfs_snapshot_destroy,
                     self.zfs_snapshot_rollback)
        self.zfs_backup = self.button(
            "Back up snapshot…", lambda: self.zfs_transfer("backup"), "document-save-as", True)
        self.zfs_restore = self.button(
            "Restore a copy…", lambda: self.zfs_transfer("restore"), "document-revert", True)
        self.zfs_restore.setToolTip("Recover the selected snapshot to a new, offline dataset.")
        self.actions(zfs, self.zfs_backup, self.zfs_restore)
        self.zfs_dataset_create = self.button(
            "Create dataset…", self.zfs_dataset_create_action, "list-add", True)
        self.zfs_dataset_destroy = self.button(
            "Destroy dataset…", self.zfs_dataset_destroy_action, "edit-delete", True)
        self.actions(zfs, self.zfs_dataset_create, self.zfs_dataset_destroy)
        self.zfs_controls = self.admin_controls[start:]

    def preview(self):
        name = self.plan_guest.text().strip()
        if name:
            self.privileged("control", "plan", "--guest", name)
        else:
            self.privileged("control", "plan", "--cores", str(self.plan_cores.value()),
                            "--memory-mib", str(self.plan_memory.value()))

    def qualify(self):
        path, _ = QFileDialog.getOpenFileName(self, "Workstation acceptance manifest", "", "JSON (*.json)")
        if path:
            self.run(CONTROL, "qualify", "--manifest", path)

    def boot_action(self, action):
        name = self.boot_name.text().strip()
        if action == "stage" and (not name or name == self.settings.value("lastUpdateName")):
            name = datetime.now(timezone.utc).strftime("adamantium-%Y%m%d-%H%M%S")
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,62}", name):
            QMessageBox.warning(self, "Boot environment", "Enter a valid boot environment name.")
            return
        message = {"stage": f"Create {name} and stage app updates there?",
                   "trial": f"Boot {name} once at the next restart?",
                   "confirm": f"Make {name} the permanent default?",
                   "rollback": f"Return to the boot default from before {name}?"}[action]
        if QMessageBox.question(self, "ZFS update", message + " This will not restart the computer.",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            if action == "stage":
                self.boot_name.setText(name)
                self.settings.setValue("lastUpdateName", name)
            self.launch("konsole", "--hold", "-e", "/usr/local/bin/sudo", CONTROL, "update", action, name)

    def zfs_report(self):
        report = self.inventory.get("zfs") or {}
        if not isinstance(report, dict) or not report.get("available"):
            return {}
        return report

    @staticmethod
    def zfs_row(rows, name):
        return next((row for row in rows if isinstance(row, dict) and row.get("name") == name), {})

    @staticmethod
    def zfs_size(value):
        return "—" if value is None else size(value)

    def zfs_details(self):
        report = self.zfs_report()
        pool = self.zfs_row(report.get("pools", []), self.zfs_pool.currentText())
        if pool:
            parts = [pool.get("health") or "UNKNOWN"]
            if pool.get("cap") is not None:
                parts.append(f"{pool['cap']}% used")
            if pool.get("alloc") is not None or pool.get("size") is not None:
                parts.append(f"{self.zfs_size(pool.get('alloc'))} / {self.zfs_size(pool.get('size'))} allocated")
            if pool.get("free") is not None:
                parts.append(f"{self.zfs_size(pool.get('free'))} free")
            if pool.get("frag") is not None:
                parts.append(f"frag {pool['frag']}%")
            if pool.get("dedup") not in (None, "", "-"):
                parts.append(f"dedup {pool['dedup']}")
            lines = [" · ".join(parts)]
            if pool.get("scan"):
                lines.append(f"scan: {pool['scan']}")
            if pool.get("errors"):
                lines.append(f"errors: {pool['errors']}")
            self.fields["zfs_pool_detail"].setText("\n".join(lines))
        else:
            self.fields["zfs_pool_detail"].setText("Unavailable" if not report else "—")
        dataset = self.zfs_row(report.get("datasets", []), self.zfs_dataset.currentText())
        if dataset:
            parts = [dataset.get("type") or "dataset"]
            if dataset.get("used") is not None:
                parts.append(f"used {self.zfs_size(dataset['used'])}")
            if dataset.get("avail") is not None:
                parts.append(f"avail {self.zfs_size(dataset['avail'])}")
            if dataset.get("compression"):
                parts.append(f"compression {dataset['compression']}")
            if dataset.get("mountpoint"):
                parts.append(dataset["mountpoint"])
            parts.append("mounted" if dataset.get("mounted") else "unmounted")
            if dataset.get("readonly"):
                parts.append("read-only")
            if dataset.get("origin"):
                parts.append(f"origin {dataset['origin']}")
            if dataset.get("name") in report.get("protected", []):
                parts.append("protected")
            self.fields["zfs_dataset_detail"].setText(" · ".join(parts))
        else:
            self.fields["zfs_dataset_detail"].setText("Unavailable" if not report else "—")
        snapshot = self.zfs_row(report.get("snapshots", []), self.zfs_snapshot.currentText())
        if snapshot:
            parts = [snapshot["dataset"]] if snapshot.get("dataset") else []
            if snapshot.get("used") is not None:
                parts.append(f"used {self.zfs_size(snapshot['used'])}")
            creation = snapshot.get("creation_text") or ""
            if snapshot.get("creation") is not None:
                try:
                    creation = datetime.fromtimestamp(snapshot["creation"]).strftime("%Y-%m-%d %H:%M")
                except (OSError, OverflowError, ValueError):
                    creation = ""
            if creation:
                parts.append(creation)
            if snapshot.get("other_pool_copies"):
                parts.append("Matching snapshots on other pools  " +
                             ", ".join(snapshot["other_pool_copies"]))
            if any((row.get("origin") or "") == snapshot.get("name")
                   for row in report.get("datasets", [])):
                parts.append("clone origin")
            self.fields["zfs_snapshot_detail"].setText(" · ".join(filter(None, parts)))
        else:
            self.fields["zfs_snapshot_detail"].setText("Unavailable" if not report else "—")
        self.update_controls()

    def zfs_operate(self, operation, *args, prompt=None):
        if not self.admin_ready() or not self.zfs_report():
            return
        if prompt is not None and QMessageBox.question(
                self, "ZFS storage", prompt,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        self.privileged("control", "zfs", operation, *args)

    def zfs_scrub(self, operation):
        pool = self.zfs_row(self.zfs_report().get("pools", []), self.zfs_pool.currentText())
        if not pool:
            return
        name = pool["name"]
        if operation == "scrub-start":
            prompt = (f"Start a scrub on pool {name}? It checks all data and may reduce "
                      "guest performance while it runs.")
        elif operation == "scrub-stop":
            prompt = f"Stop the active scrub on pool {name}?"
        else:
            prompt = f"Clear recorded errors on pool {name}? Correct any underlying fault first."
        self.zfs_operate(operation, name, prompt=prompt)

    def zfs_snapshot_create_action(self):
        report = self.zfs_report()
        dataset = self.zfs_row(report.get("datasets", []), self.zfs_dataset.currentText())
        if not dataset:
            return
        name = self.zfs_snapshot_name.text().strip()
        if not ZFS_NEW.fullmatch(name):
            QMessageBox.warning(self, "ZFS snapshot",
                                "Enter a snapshot name using letters, digits, _, ., : or -; "
                                "begin with a letter, digit or _.")
            return
        snapshot = f"{dataset['name']}@{name}"
        if len(snapshot) >= 256:
            QMessageBox.warning(self, "ZFS snapshot", "The full snapshot name is too long.")
            return
        if any(row.get("name") == snapshot for row in report.get("snapshots", [])):
            QMessageBox.warning(self, "ZFS snapshot", f"Snapshot {snapshot} already exists.")
            return
        self.zfs_operate("snapshot-create", dataset["name"], name,
                         prompt=f"Create snapshot {snapshot}?")

    def zfs_snapshot_action(self, operation):
        report = self.zfs_report()
        snapshot = self.zfs_row(report.get("snapshots", []), self.zfs_snapshot.currentText())
        if not snapshot:
            return
        if operation == "snapshot-destroy":
            prompt = (f"Permanently destroy snapshot {snapshot['name']}? "
                      "Dependent clones must be removed first.")
        else:
            prompt = (f"Roll back {snapshot['dataset']} to {snapshot['name']}? "
                      "Data written after this snapshot will be lost and cannot be recovered.")
        self.zfs_operate(operation, snapshot["name"], prompt=prompt)

    def zfs_transfer(self, operation):
        report = self.zfs_report()
        snap = self.zfs_row(report.get("snapshots", []), self.zfs_snapshot.currentText())
        datasets = report.get("datasets", [])
        source = self.zfs_row(datasets, snap.get("dataset"))
        if not source or not self.admin_ready() or report.get("root_error"):
            return
        backup = operation == "backup"
        title = "Back up snapshot" if backup else "Restore a copy"
        name = source["name"]
        leaf = name.rsplit("/", 1)[-1]
        if not ZFS_NEW.fullmatch(leaf):
            leaf = "data"
        pools = [p["name"] for p in report["pools"] if p["name"] != name.split("/")[0]]
        if not backup:
            pools.append(name.split("/")[0])
            leaf = leaf[:53] + "-recovered"
        choices = [f"{p}/{leaf}" for p in pools]
        if backup:
            # Suggest previously used names, including renamed datasets.
            # The privileged manager independently verifies ownership and lineage.
            previous = {copy.split("@")[0] for row in report["snapshots"]
                        if row["dataset"] == name for copy in row.get("other_pool_copies", [])}
            matches = sorted(row["name"] for row in datasets if row["name"] in previous
                             and row.get("readonly") and not row.get("mounted"))
            choices = matches + [choice for choice in choices if choice not in matches]
        if not choices:
            return
        if backup:
            hint = ("Choose a dataset on another pool. Use the same destination for later "
                    "snapshots to send only changes.")
        else:
            hint = "Choose a new dataset. The original and the backup will stay intact."
        target, ok = QInputDialog.getItem(
            self, title, f"{snap['name']}\n{hint}", choices, 0, True)
        if not ok:
            return
        target = target.strip()
        parent, _, child = target.rpartition("/")
        existing = self.zfs_row(datasets, target)
        if (not ZFS_NEW.fullmatch(child) or len(target + "@" + snap["snapshot"]) >= 256
                or target.count("/") >= 50 or target.split("/")[0] not in pools
                or self.zfs_row(datasets, parent).get("type") != "filesystem"
                or inside_boot_environment(target, report.get("root"), datasets)
                or target in report.get("protected", []) or target == name
                or target.startswith(name + "/")):
            QMessageBox.warning(self, title, "Choose a valid destination under an existing "
                                "filesystem outside the source and boot environments.")
            return
        if existing and (not backup or not existing.get("readonly") or existing.get("mounted")
                         or existing.get("origin") or existing.get("type") != source["type"]):
            QMessageBox.warning(self, title, "Choose an unused destination." if not backup else
                                "Choose an unused destination or a matching read-only backup.")
            return
        if backup:
            effect = ("Only a matching backup can be extended. Older snapshots will be kept."
                      if existing else "This creates a read-only backup on another pool.")
        else:
            effect = ("The recovered volume will stay hidden until you enable its device."
                      if source["type"] == "volume" else "The recovered filesystem will stay unmounted.")
        self.zfs_operate(operation, snap["name"], target,
                         prompt=f"{title} from {snap['name']} to {target}?\n\n{effect} "
                                "Only this dataset is included. Child datasets are separate.")

    def zfs_dataset_create_action(self):
        report = self.zfs_report()
        parent = self.zfs_row(report.get("datasets", []), self.zfs_dataset.currentText())
        if not parent:
            return
        name = self.zfs_new_dataset.text().strip()
        if not ZFS_NEW.fullmatch(name):
            QMessageBox.warning(self, "ZFS dataset",
                                "Enter a dataset name using letters, digits, _, ., : or -; "
                                "begin with a letter, digit or _.")
            return
        if inside_boot_environment(parent["name"], report.get("root") or "",
                                   report.get("datasets") or []):
            QMessageBox.warning(self, "ZFS dataset",
                                "Datasets cannot be created inside a boot environment.")
            return
        target = f"{parent['name']}/{name}"
        known = ({row.get("name") for row in report.get("datasets", [])} |
                 {row.get("name") for row in report.get("snapshots", [])} |
                 {row.get("name") for row in report.get("pools", [])})
        if target in known or any(item and item.startswith(target + "/") for item in known):
            QMessageBox.warning(self, "ZFS dataset", f"Dataset {target} already exists.")
            return
        self.zfs_operate("dataset-create", parent["name"], name,
                         prompt=f"Create dataset {target}?")

    def zfs_dataset_destroy_action(self):
        report = self.zfs_report()
        dataset = self.zfs_row(report.get("datasets", []), self.zfs_dataset.currentText())
        if not dataset:
            return
        self.zfs_operate("dataset-destroy", dataset["name"],
                         prompt=(f"Permanently destroy dataset {dataset['name']}? It must be "
                                 "unmounted, empty and have no snapshots or clones."))

    def devices_page(self, body):
        def module(title, icon, name):
            return self.button(title, lambda: self.launch("kcmshell6", name), icon)

        printers = self.group(body, "Printers")
        self.data(printers, "Printing", "printing")
        self.queues = QComboBox()
        self.queues.setAccessibleName("Printer queue")
        self.queues.setPlaceholderText("No printers configured")
        self.queue_viewer = shutil.which("plasma-print-queue") or shutil.which("kde-print-queue")
        self.jobs = self.button("Print jobs", self.print_jobs, "document-print")
        self.jobs.setEnabled(False)
        self.actions(printers, module("Set up printers", "printer", "kcm_printer_manager"),
                     self.queues, self.jobs)
        printers.addRow(label("Connect a USB printer or join its network. Choose Add Printer to find it or enter its IPP address."))

        cameras = self.group(body, "Cameras")
        self.data(cameras, "Camera access", "cameras")
        preview = self.button("Preview webcam", lambda: self.launch("kamoso"), "camera-web")
        preview.setEnabled(bool(shutil.which("kamoso")))
        photo = module("Digital cameras", "camera-photo", "kcm_kamera")
        photo.setEnabled(os.path.isfile("/usr/local/share/applications/kcm_kamera.desktop"))
        self.actions(cameras, preview, photo)
        cameras.addRow(label("Preview opens the camera in Kamoso. For a digital camera, select USB photo transfer on the camera first."))

        media = self.group(body, "USB drives and SD cards")
        self.data(media, "Removable storage", "media")
        self.actions(media, module("Automount settings", "drive-removable-media-usb", "kcm_device_automounter"),
                     self.button("Disks", lambda: self.launch("desktop-disks"), "media-flash-sd"))
        media.addRow(label("Open a drive from Disks & Devices in the system tray. Eject it there before unplugging it."))

    def print_jobs(self):
        queue = self.queues.currentText()
        if self.queue_viewer and queue in self.inventory.get("devices", {}).get("queues", []) and re.fullmatch(
                r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,126}", queue):
            self.launch(self.queue_viewer, queue)

    def connection_details(self):
        net = self.inventory.get("connections", {})
        name = self.ethernet.currentText()
        row = next((r for r in net.get("links", []) if r["interface"] == name), {})
        gateway = net.get("gateway") if name and name == net.get("default") else ""
        state = row.get("state")
        link = {"active": "Connected", "associated": "Connected",
                "no carrier": "Disconnected" if row.get("parent") else "Cable disconnected",
                "no network": "Disconnected"}.get(state, state or "No Ethernet or Wi-Fi interface detected")
        if row.get("dhcp"):
            link += " · DHCP"
        dns = ", ".join(net.get("dns", [])) or "No servers reported"
        if net.get("mode") in ("dot", "doh"):
            dns = self.resolver_summary(net)
        if row.get("mtu"):
            link += f" · MTU {row['mtu']}"
        self.set_fields({"link": link, "link_media": row.get("media"),
                         "traffic": self.traffic.get(name),
                         "ipv4": row.get("address") or "No address",
                         "router": gateway or "No default route on this interface",
                         "dns": dns})
        self.ip_button.setEnabled(self.admin_ready() and bool(row) and not row.get("multiple"))
        self.mtu_button.setEnabled(self.ip_button.isEnabled() and bool(row.get("mtu")))
        self.mtu_button.setToolTip("Change the maximum transmission unit (MTU)")
        self.ip_button.setToolTip("Manage multiple IPv4 addresses using the host configuration."
                                  if row.get("multiple") else "")

    def enable_radio(self):
        radios = self.inventory.get("connections", {}).get("radios", [])
        if not radios or not self.admin_ready():
            return
        name, ok = QInputDialog.getItem(self, "Enable Wi-Fi", "Create or restore a station on this radio",
                                        radios, 0, False)
        if ok and name in radios:
            self.privileged("network", "enable-wifi", name)

    def edit_address(self):
        from networksettings import parse_ipv4

        name = self.ethernet.currentText()
        net = self.inventory.get("connections", {})
        row = next((r for r in net.get("links", []) if r["interface"] == name), None)
        if not row or row.get("multiple") or not self.admin_ready():
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(f"IPv4 on {name}")
        form = QFormLayout(dialog)
        mode = QComboBox()
        mode.addItems(["Automatic (DHCP)", "Manual"])
        form.addRow("Configuration", mode)
        ip = QLineEdit(row.get("address", ""))
        ip.setPlaceholderText("192.168.1.20/24")
        router = QLineEdit(net.get("gateway", "") if net.get("default") == name else "")
        router.setPlaceholderText("192.168.1.1")
        form.addRow("Address and prefix", ip)
        form.addRow("Gateway", router)
        for field in (ip, router):
            field.setEnabled(False)
            mode.currentIndexChanged.connect(lambda i, field=field: field.setEnabled(bool(i)))
        if row.get("address") and row.get("dhcp") is False:
            mode.setCurrentIndex(1)
        form.addRow(label("Applying settings can briefly interrupt this connection. Automatic requests a new DHCP lease."))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Apply")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        while dialog.exec() == QDialog.DialogCode.Accepted:
            values = ["manual", ip.text().strip(), router.text().strip()] if mode.currentIndex() else ["dhcp"]
            try:
                parse_ipv4(values)
            except ValueError as error:
                QMessageBox.warning(self, "Check the IPv4 settings", str(error))
                continue
            if name == self.ethernet.currentText() and self.ip_button.isEnabled():
                self.privileged("network", "ipv4", name, input_data=(" ".join(values) + "\n").encode())
            return

    def network_page(self, body):
        form = self.group(body, "Internet")
        self.ethernet = QComboBox()
        self.ethernet.setAccessibleName("Internet interface")
        self.ethernet.setPlaceholderText("No network interfaces")
        form.addRow("Interface", self.ethernet)
        self.data(form, "Link", "link")
        self.data(form, "Media", "link_media")
        self.data(form, "Transfer rate", "traffic")
        self.fields["traffic"].setToolTip("Average traffic since the previous reading. Press F5 to sample again.")
        self.data(form, "IPv4", "ipv4")
        self.data(form, "Gateway", "router")
        self.data(form, "DNS servers", "dns")
        self.ip_button = self.button("Configure IPv4…", self.edit_address, "preferences-system-network", True)
        self.actions(form, self.ip_button, self.button("DNS settings…", self.edit_dns, admin=True),
                     self.button("Proxy settings", lambda: self.launch("kcmshell6", "kcm_proxy")))
        self.ethernet.currentIndexChanged.connect(self.connection_details)
        self.mtu_button = self.button("Advanced…", self.edit_mtu, "configure", True)
        self.actions(form, self.mtu_button,
                     self.button("VPN && DNS", lambda: self.show_setting("VPN"), "network-vpn"))
        for term in ("MTU", "Network speed", "Bandwidth", "Advanced network settings", "Ethernet", "DHCP", "IP address", "Wired network"):
            self.destinations[term] = (PAGES.index("network"), form.parentWidget())
        self.wifi_form = wifi = self.group(body, "Wi-Fi")
        self.radio_button = self.button("Enable Wi-Fi…", self.enable_radio, "network-wireless", True)
        wifi.addRow(self.radio_button)
        self.wifi = QComboBox()
        self.wifi.currentIndexChanged.connect(self.wifi_details)
        wifi.addRow("Interface", self.wifi)
        self.data(wifi, "Connection", "wifi")
        self.data(wifi, "Access point", "bssid")
        self.portal_button = self.button("Check sign-in…", self.check_portal)
        wifi.addRow("Captive portal", self.portal_button)
        start = len(self.admin_controls)
        self.actions(wifi,
                     self.button("Join network…", lambda: self.wifi_action("nearby"), admin=True),
                     self.button("Saved networks…", lambda: self.wifi_action("saved"), admin=True),
                     self.button("Hidden network…", self.hidden_network, admin=True))
        self.actions(wifi,
                     self.button("Switch access point…", lambda: self.wifi_action("access-points"), admin=True),
                     self.button("Reconnect", lambda: self.wifi_action("reconnect"), "view-refresh", True))
        self.actions(wifi,
                     self.button("Scan", lambda: self.wifi_action("scan"), "network-wireless", True),
                     self.button("Scan 6 GHz", lambda: self.wifi_action("scan6"), admin=True))
        self.actions(wifi,
                     self.button("Wi-Fi manager", lambda: self.launch("wifimgr"), "preferences-system-network"),
                     self.button("Capabilities", lambda: self.wifi_action("capabilities"), admin=True),
                     self.button("Recover interface", lambda: self.wifi_action("recover"), admin=True))
        self.wifi_controls = self.admin_controls[start:]
        # Leave connection status and the independent Wi-Fi manager visible.
        self.wifi_rows = [wifi.getWidgetPosition(widget)[0]
                          for widget in (self.wifi, self.fields["bssid"], self.portal_button)]
        self.wifi_rows.extend(range(self.wifi_rows[-1] + 1, wifi.rowCount() - 1))
        self.ble_form = bluetooth = self.group(body, "Bluetooth")
        self.ble = QComboBox()
        bluetooth.addRow("Controller", self.ble)
        self.data(bluetooth, "Controller status", "ble")
        self.ble.currentIndexChanged.connect(self.ble_details)
        start = len(self.admin_controls)
        self.actions(bluetooth,
                     self.button("Scan LE devices", lambda: self.ble_action("ble-scan", "auto"), "preferences-system-bluetooth", True),
                     self.button("Controller details", lambda: self.ble_action("ble-status"), admin=True),
                     self.button("Link information", self.link_info, admin=True))
        classic_row = bluetooth.rowCount()
        self.actions(bluetooth, self.button("Pair classic device", self.pair, "preferences-system-bluetooth"),
                     self.button("Pair LE device…", self.pair_le, "preferences-system-bluetooth", True))
        self.actions(bluetooth,
                     self.button("Resolve on controller…", lambda: self.le_device("controller-add"), admin=True),
                     self.button("Remove from controller…", lambda: self.le_device("controller-remove"), admin=True))
        self.actions(bluetooth,
                     self.button("Connect LE input…", lambda: self.le_device("hid-input"), "input-keyboard", True),
                     self.button("Connect LE playback…", lambda: self.le_device("audio-playback"), "audio-headphones", True))
        self.actions(bluetooth,
                     self.button("Connect LE microphone…", lambda: self.le_device("audio-capture"), "audio-input-microphone", True),
                     self.button("Connect LE headset…", lambda: self.le_device("audio-duplex"), "audio-headset", True))
        self.actions(bluetooth,
                     self.button("Inspect LE audio…", lambda: self.le_device("audio-info"), "audio-headphones", True),
                     self.button("LE audio session…", lambda: self.le_device("audio-session"), "audio-card", True))
        self.ble_controls = self.admin_controls[start:]
        status_row = bluetooth.getWidgetPosition(self.fields["ble"])[0]
        self.ble_rows = [i for i in range(bluetooth.rowCount()) if i not in (status_row, classic_row)]

    def keys_page(self, body):
        keys = self.group(body, "GnuPG keys")
        group = keys.parentWidget()
        for term in ("GPG", "PGP", "GnuPG", "Keys", "Encryption"):
            self.destinations[term] = (PAGES.index("keys"), group)
        self.data(keys, "GnuPG", "gpg_status")
        self.data(keys, "Key storage", "gpg_storage")
        self.gpg_keys = QListWidget()
        self.gpg_keys.setAccessibleName("GnuPG keys")
        self.gpg_keys.setMinimumHeight(140)
        self.gpg_installed = False
        self.gpg_keys.itemSelectionChanged.connect(self.gpg_selection)
        keys.addRow(self.gpg_keys)
        self.gpg_generate = self.button("Create key…", self.generate_gpg_key, "list-add")
        self.gpg_import = self.button("Import public key…", self.import_gpg_key, "document-open")
        self.gpg_export = self.button("Export public key…", self.export_gpg_key, "document-save")
        self.gpg_delete = self.button("Delete public key…", self.delete_gpg_key, "user-trash")
        self.gpg_refresh = self.button("Reload keys", self.refresh_gpg, "view-refresh")
        self.actions(keys, self.gpg_generate, self.gpg_import, self.gpg_export)
        self.actions(keys, self.gpg_refresh, self.gpg_delete)
        keys.addRow(note("Keys belong only to your user account. Secret key material and passphrases "
                         "are never displayed, logged, or sent to privileged services."))
        for control in (self.gpg_generate, self.gpg_import, self.gpg_export, self.gpg_delete):
            control.setEnabled(False)


    def akita_page(self, body):
        body.setSpacing(10)
        hub = QWidget()
        heading = QHBoxLayout(hub)
        heading.setContentsMargins(10, 4, 10, 6)
        heading.addLayout(akita_brand_row(46), 1)
        licenses = self.button("Licenses", lambda: AppLicenses(self).exec(), "text-x-generic")
        licenses.setToolTip("Read the evaluation license and the original app notices")
        heading.addWidget(licenses)
        self.destinations["App licenses"] = (PAGES.index("akita"), licenses)
        body.addWidget(hub)
        for term in ("Akita", "Akita Labs"):
            self.destinations[term] = (PAGES.index("akita"), hub)
        summaries = {
            "wais": "Search and share a catalog from a local console.",
            "ospreyvr": "Stream your Plasma desktop to a VR headset.",
            "supermodem": "Manage your modem and transfers.",
            "decepticon": "Read Decepticon files offline.",
            "t150": "Connect a T150 or TMX wheel. Restart required.",
        }
        terms = {
            "wais": ("WAIS", "WAIS Catalog"),
            "ospreyvr": ("OspreyVR", "VR"),
            "supermodem": ("Supermodem", "Akita Supermodem", "Modem"),
            "decepticon": ("Decepticon", "Akita Decepticon"),
            "t150": ("T150", "T150 Wheel Driver", "Thrustmaster", "Force feedback",
                     "Wheel", "Driving wheel"),
        }
        for app_id in AKITA_ORDER:
            group = QFrame()
            group.setObjectName("hardwarePanel")
            body.addWidget(group)
            form = QFormLayout(group)
            form.setContentsMargins(16, 13, 16, 13)
            form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
            form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
            form.setVerticalSpacing(9)
            self.akita_forms[app_id] = form
            for term in terms[app_id]:
                self.destinations[term] = (PAGES.index("akita"), group)
            row = QHBoxLayout()
            row.setSpacing(14)
            mark = QLabel()
            mark.setPixmap(QIcon.fromTheme("akita-" + app_id, akita_icon()).pixmap(42, 42))
            row.addWidget(mark)
            description = QVBoxLayout()
            description.setSpacing(3)
            title = label(AKITA_NAMES[app_id])
            font = title.font()
            font.setBold(True)
            title.setFont(font)
            description.addWidget(title)
            description.addWidget(note(summaries[app_id]))
            row.addLayout(description, 1)
            status = label()
            status.setWordWrap(False)
            self.fields[f"akita_{app_id}_status"] = status
            self.akita_status_fields[app_id] = status
            row.addWidget(status)
            manuals = self.button("Manuals…", lambda app_id=app_id: AppManuals(
                self, app_id, self.akita_apps.get(app_id, {}).get("installed")).exec())
            manuals.setAccessibleName("Manuals for " + AKITA_NAMES[app_id])
            manuals.setToolTip("Read the setup guide and user manual offline")
            self.destinations[AKITA_NAMES[app_id] + " manuals"] = (PAGES.index("akita"), manuals)
            row.addWidget(manuals)
            install = self.button("Install…", lambda app_id=app_id: self.install_akita(app_id),
                                  "download")
            install.setAccessibleName("Install " + AKITA_NAMES[app_id])
            self.akita_install_controls[app_id] = install
            row.addWidget(install)
            form.addRow(row)
            self.akita_path_fields[app_id] = self.data(
                form, "Location", f"akita_{app_id}_path")
            if app_id == "wais":
                self.akita_wais_service = self.data(
                    form, "Service", "akita_wais_service")
                open_console = self.button(
                    "Open web console", self.open_akita_wais, "internet-web-browser")
                self.akita_web_stop = self.button(
                    "Stop console", lambda: self.privileged("akita", "wais-web", "stop"),
                    "media-playback-stop")
                self.akita_wais_open_controls = [open_console]
                controls = []
                for text, action, icon in (
                        ("Enable service", "enable", "media-playback-start"),
                        ("Disable service", "disable", "media-playback-stop"),
                        ("Start service", "start", "media-playback-start"),
                        ("Stop service", "stop", "media-playback-stop")):
                    controls.append(self.button(
                        text, lambda action=action: self.akita_wais_action(action), icon))
                self.akita_wais_controls = controls
                uninstall = self.button(
                    "Uninstall…", lambda: self.uninstall_akita("wais"), "user-trash")
                self.akita_uninstall_controls["wais"] = uninstall
                self.actions(form, open_console, self.akita_web_stop)
                self.actions(form, *controls[2:])
                self.actions(form, *controls[:2], uninstall)
            elif app_id == "t150":
                first_wheel_row = form.rowCount()
                self.akita_t150_unit = QComboBox()
                self.akita_t150_unit.setAccessibleName("T150 wheel unit")
                self.akita_t150_unit.currentIndexChanged.connect(
                    self.akita_t150_unit_changed)
                form.addRow("Wheel unit", self.akita_t150_unit)
                self.data(form, "Firmware", "akita_t150_firmware")
                self.data(form, "Maximum rotation", "akita_t150_max_range")
                self.akita_t150_preset = QComboBox()
                self.akita_t150_preset.addItems(AKITA_T150_PRESETS)
                self.akita_t150_preset.setAccessibleName("T150 preset")
                form.addRow("Preset", self.akita_t150_preset)
                for key, text, low, high, step in AKITA_T150_FIELDS:
                    if key == "enable_autocenter":
                        box = QCheckBox("Keep autocenter enabled while a game uses the wheel")
                        box.toggled.connect(self.akita_t150_edited)
                    else:
                        box = QSpinBox()
                        box.setRange(low, high)
                        box.setSingleStep(step)
                        box.setKeyboardTracking(False)
                        box.valueChanged.connect(self.akita_t150_edited)
                    box.setAccessibleName(text)
                    self.akita_t150_setting_boxes[key] = box
                    form.addRow(text, box)
                self.akita_t150_controls = [
                    self.button("Apply preset", self.akita_t150_apply_preset,
                                "dialog-ok-apply"),
                    self.button("Apply wheel settings", self.akita_t150_apply,
                                "dialog-ok-apply"),
                    self.button("Test force feedback",
                                lambda: self.akita_t150_test("on"),
                                "media-playback-start"),
                    self.button("Stop test", lambda: self.akita_t150_test("off"),
                                "media-playback-stop"),
                ]
                uninstall = self.button(
                    "Uninstall…", lambda: self.uninstall_akita("t150"), "user-trash")
                self.akita_uninstall_controls["t150"] = uninstall
                self.actions(form, *self.akita_t150_controls[:2])
                self.actions(form, *self.akita_t150_controls[2:])
                form.addRow(note("Test force feedback changes the selected wheel's test mode."))
                self.akita_wheel_rows = range(first_wheel_row, form.rowCount())
                self.actions(form, uninstall)
            else:
                launch = self.button(
                    f"Launch {AKITA_NAMES[app_id]}",
                    lambda app_id=app_id: self.launch_akita(app_id),
                    "media-playback-start")
                self.akita_launch_controls[app_id] = launch
                uninstall = self.button(
                    "Uninstall…", lambda app_id=app_id: self.uninstall_akita(app_id),
                    "user-trash")
                self.akita_uninstall_controls[app_id] = uninstall
                self.actions(form, launch, uninstall)

    def install_akita(self, app_id):
        app = self.akita_apps.get(app_id, {})
        if not app.get("available") or app.get("installed") or not self.admin_ready():
            return
        message = (f"Install {AKITA_NAMES[app_id]} for all users?\n\n" + AKITA_NOTES[app_id] +
                   f"\n\nLicense: /usr/local/share/adamantium/akita/{app_id}/LICENSE")
        if QMessageBox.question(
                self, "Install from Workstation media", message,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self.privileged("akita", "install", app_id)

    def akita_wais_action(self, action):
        if action not in ("enable", "disable", "start", "stop"):
            return
        app = self.akita_apps.get("wais")
        if not isinstance(app, dict) or not app.get("installed"):
            return
        if self.admin_ready():
            self.privileged("akita", "wais", action)

    def open_akita_wais(self):
        url_text = self.akita_wais.get("url")
        if not isinstance(url_text, str):
            return
        url = QUrl(url_text, QUrl.ParsingMode.StrictMode)
        if (not url.isValid() or url.scheme() != "http" or
                url.host() != "127.0.0.1" or url.port() != 5000 or
                url.userInfo() or url.path() not in ("", "/") or
                url.query() or url.fragment()):
            return
        if self.akita_wais.get("web_managed") and not self.akita_wais.get("web_running"):
            if self.admin_ready():
                self.akita_console_pending = True
                self.privileged("akita", "wais-web", "start")
        elif self.akita_wais.get("web_running"):
            self.launch("akita-labs-launch", "console", "wais")
        else:
            QDesktopServices.openUrl(url)

    def launch_akita(self, app_id):
        if app_id not in ("ospreyvr", "supermodem", "decepticon"):
            return
        app = self.akita_apps.get(app_id)
        if not isinstance(app, dict) or not app.get("launchable"):
            return
        if self.job.state() == QProcess.ProcessState.NotRunning:
            self.launch("akita-labs-launch", "launch", app_id)

    def uninstall_akita(self, app_id):
        app = self.akita_apps.get(app_id)
        if not isinstance(app, dict) or not app.get("uninstallable"):
            return
        name = app.get("name") or AKITA_NAMES.get(app_id, app_id)
        message = f"Uninstall {name}?"
        notes = AKITA_UNINSTALL_NOTES.get(app_id)
        if notes:
            message += "\n\n" + notes
        if QMessageBox.question(
                self, "Uninstall Akita Labs application", message,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        if app.get("uninstall_admin"):
            if self.admin_ready():
                self.privileged("akita", "uninstall", app_id)
        elif self.job.state() == QProcess.ProcessState.NotRunning:
            self.run("/usr/local/bin/python3", "-I", AKITA, "uninstall", app_id)

    def akita_t150_unit_values(self, unit):
        values = self.akita_t150.get("values")
        if isinstance(values, dict):
            current = values.get(unit)
            if isinstance(current, dict):
                return current
        return {}

    def akita_t150_update_unit(self, load_values):
        unit = self.akita_t150_unit.currentText()
        values = self.akita_t150_unit_values(unit)
        firmware = values.get("firmware_version")
        maximum = values.get("max_range")
        self.fields["akita_t150_firmware"].setText(
            str(firmware) if isinstance(firmware, int) else "Unavailable")
        self.fields["akita_t150_max_range"].setText(
            f"{maximum}°" if isinstance(maximum, int) else "Unavailable")
        if load_values:
            self.akita_t150_load(values)

    def akita_t150_load(self, values):
        self.akita_t150_populating = True
        try:
            for key, _text, low, high, _step in AKITA_T150_FIELDS:
                widget = self.akita_t150_setting_boxes[key]
                raw = values.get(key)
                if key == "enable_autocenter":
                    widget.setChecked(raw == 1)
                elif isinstance(raw, int) and low <= raw <= high:
                    widget.setValue(raw)
            preset = values.get("preset")
            if isinstance(preset, str) and preset in AKITA_T150_PRESETS:
                self.akita_t150_preset.setCurrentText(preset)
        finally:
            self.akita_t150_populating = False
        self.akita_t150_dirty = False

    def akita_t150_edited(self, *_args):
        if not self.akita_t150_populating:
            self.akita_t150_dirty = True

    def akita_t150_unit_changed(self, *_args):
        if self.akita_t150_populating:
            return
        self.akita_t150_dirty = False
        self.akita_t150_update_unit(True)
        self.update_controls()

    def akita_t150_arguments(self):
        unit = self.akita_t150_unit.currentText()
        if re.fullmatch(r"[0-9]", unit) is None:
            return None
        values = {}
        for key, _text, low, high, _step in AKITA_T150_FIELDS:
            widget = self.akita_t150_setting_boxes[key]
            if key == "enable_autocenter":
                values[key] = "1" if widget.isChecked() else "0"
            else:
                number = widget.value()
                if not low <= number <= high:
                    return None
                values[key] = str(number)
        return [unit, *[values[key] for key in AKITA_T150_ORDER]]

    def akita_t150_apply(self):
        app = self.akita_apps.get("t150")
        if not isinstance(app, dict) or not app.get("installed"):
            return
        if not self.admin_ready():
            return
        arguments = self.akita_t150_arguments()
        if arguments is None:
            return
        self.akita_t150_pending = True
        self.privileged("akita", "t150-apply", *arguments)

    def akita_t150_apply_preset(self):
        app = self.akita_apps.get("t150")
        if not isinstance(app, dict) or not app.get("installed"):
            return
        if not self.admin_ready():
            return
        unit = self.akita_t150_unit.currentText()
        preset = self.akita_t150_preset.currentText()
        if re.fullmatch(r"[0-9]", unit) is None or preset not in AKITA_T150_PRESETS:
            return
        self.akita_t150_pending = True
        self.privileged("akita", "t150-preset", unit, preset)

    def akita_t150_test(self, state):
        app = self.akita_apps.get("t150")
        if not isinstance(app, dict) or not app.get("installed"):
            return
        if not self.admin_ready():
            return
        unit = self.akita_t150_unit.currentText()
        if re.fullmatch(r"[0-9]", unit) is None or state not in ("on", "off"):
            return
        self.privileged("akita", "t150-test", unit, state)

    def update_akita_inventory(self, data):
        if not isinstance(data, dict) or data.get("version") != 1:
            data = {}
        raw_apps = data.get("apps")
        if not isinstance(raw_apps, dict):
            raw_apps = {}
        self.akita_apps = {
            app_id: row for app_id, row in raw_apps.items()
            if app_id in AKITA_ORDER and isinstance(row, dict)
        }
        wais = data.get("wais")
        self.akita_wais = wais if isinstance(wais, dict) else {}
        t150 = data.get("t150")
        self.akita_t150 = t150 if isinstance(t150, dict) else {}
        for app_id in AKITA_ORDER:
            row = self.akita_apps.get(app_id, {})
            installed = bool(row.get("installed"))
            available = bool(row.get("available"))
            self.akita_status_fields[app_id].setText(
                "Installed" if installed else "Available offline" if available else "Not installed")
            form = self.akita_forms[app_id]
            self.akita_install_controls[app_id].setVisible(available and not installed)
            for index in range(1, form.rowCount()):
                if app_id == "t150" and index in self.akita_wheel_rows:
                    continue
                form.setRowVisible(index, installed)
            detail = row.get("detail") or row.get("path") or "Not installed"
            self.akita_path_fields[app_id].setText(str(detail))
        wais = self.akita_apps.get("wais", {})
        wais_installed = bool(wais.get("installed") or self.akita_wais.get("installed"))
        if wais_installed:
            running = bool(self.akita_wais.get("running"))
            enabled = bool(self.akita_wais.get("enabled"))
            state = ("Running" if running else
                     "Stopped (enabled at boot)" if enabled else "Stopped (disabled)")
            self.fields["akita_wais_status"].setText("Installed · service " + state.lower())
            self.fields["akita_wais_service"].setText(state)
        else:
            self.fields["akita_wais_service"].setText("Unavailable")
        t150 = self.akita_apps.get("t150", {})
        t150_installed = bool(t150.get("installed") or self.akita_t150.get("installed"))
        raw_units = self.akita_t150.get("units")
        units = [unit for unit in raw_units if isinstance(unit, str)
                 and re.fullmatch(r"[0-9]", unit)] if isinstance(raw_units, list) else []
        wheel_form = self.akita_forms["t150"]
        for index in self.akita_wheel_rows:
            wheel_form.setRowVisible(index, t150_installed and bool(units))
        if t150_installed:
            self.fields["akita_t150_status"].setText(
                "Installed · " + (f"{len(units)} wheel unit{'s' if len(units) != 1 else ''} detected"
                                  if units else "no wheel detected"))
        previous = self.akita_t150_unit.currentText()
        current = [self.akita_t150_unit.itemText(i)
                   for i in range(self.akita_t150_unit.count())]
        changed = False
        if current != units:
            self.akita_t150_populating = True
            self.akita_t150_unit.blockSignals(True)
            self.akita_t150_unit.clear()
            self.akita_t150_unit.addItems(units)
            if previous in units:
                self.akita_t150_unit.setCurrentText(previous)
            elif units:
                self.akita_t150_unit.setCurrentIndex(0)
            else:
                self.akita_t150_unit.setCurrentIndex(-1)
            self.akita_t150_unit.blockSignals(False)
            self.akita_t150_populating = False
            changed = self.akita_t150_unit.currentText() != previous
        load_values = (not self.akita_t150_pending and
                       (changed or not self.akita_t150_dirty))
        self.akita_t150_update_unit(load_values)

    def update_akita_controls(self, admin=None):
        if admin is None:
            admin = self.admin_ready()
        idle = self.job.state() == QProcess.ProcessState.NotRunning
        for app_id in AKITA_ORDER:
            app = self.akita_apps.get(app_id)
            if not isinstance(app, dict):
                app = {}
            self.akita_install_controls[app_id].setEnabled(
                bool(app.get("available")) and not app.get("installed") and admin and idle)
            launch = self.akita_launch_controls.get(app_id)
            if launch is not None:
                launch.setEnabled(bool(app.get("launchable")) and idle)
            uninstall = self.akita_uninstall_controls.get(app_id)
            if uninstall is not None:
                needs_admin = bool(app.get("uninstall_admin"))
                uninstall.setEnabled(bool(app.get("uninstallable")) and
                                     (admin if needs_admin else idle))
        wais = self.akita_apps.get("wais")
        wais_installed = isinstance(wais, dict) and bool(wais.get("installed"))
        enabled = self.akita_wais.get("enabled", False)
        running = self.akita_wais.get("running", False)
        for control, active in zip(self.akita_wais_controls,
                                   (not enabled, enabled, enabled and not running, running)):
            control.setEnabled(wais_installed and admin and active)
        web = self.akita_wais.get("web_running", False)
        managed = self.akita_wais.get("web_managed", False)
        self.akita_web_stop.setVisible(wais_installed and managed and web)
        self.akita_web_stop.setEnabled(admin and idle)
        for control in self.akita_wais_open_controls:
            control.setEnabled(wais_installed and idle and (web or not managed or admin))
        t150 = self.akita_apps.get("t150")
        t150_installed = isinstance(t150, dict) and bool(t150.get("installed"))
        unit_ok = re.fullmatch(r"[0-9]", self.akita_t150_unit.currentText()) is not None
        for control in self.akita_t150_controls:
            control.setEnabled(t150_installed and unit_ok and admin)
        self.akita_t150_unit.setEnabled(t150_installed)
        self.akita_t150_preset.setEnabled(t150_installed and unit_ok and idle)
        for widget in self.akita_t150_setting_boxes.values():
            widget.setEnabled(t150_installed and unit_ok and idle)

    def selected_gpg_key(self):
        items = self.gpg_keys.selectedItems()
        if not items:
            return None
        value = items[0].data(Qt.ItemDataRole.UserRole)
        return value if isinstance(value, dict) else None

    def gpg_selection(self):
        key = self.selected_gpg_key()
        ready = bool(self.gnupg_installed())
        self.gpg_export.setEnabled(ready and bool(key))
        self.gpg_delete.setEnabled(ready and bool(key))
        self.gpg_delete.setText("Delete key pair…" if key and key.get("secret") else "Delete public key…")

    def gnupg_installed(self):
        return bool(getattr(self, "gpg_installed", False))

    def update_gpg_controls(self, info):
        if not isinstance(info, dict):
            info = {}
        installed = bool(info.get("installed"))
        modern = bool(info.get("modern", installed))
        version = info.get("version") or ""
        keys = info.get("keys") if installed and isinstance(info.get("keys"), list) else []
        keys = [key for key in keys if isinstance(key, dict)]
        error = info.get("error") or ""
        if not installed:
            status = error or "GnuPG is not installed"
        else:
            count = len(keys)
            secret = int(info.get("secret_keys") or 0)
            status = f"GnuPG {version}".strip()
            status += f" · {count} key{'s' if count != 1 else ''}"
            if secret:
                status += f" · {secret} with private key{'s' if secret != 1 else ''}"
            if error:
                status += f" · {error}"
        if not installed:
            storage = "Unavailable"
        elif not info.get("homedir_exists"):
            storage = "Not created yet (created when you add a key)"
        elif info.get("permissions_ok"):
            storage = "Private keyring directory (0700)"
        else:
            storage = "Permissions need tightening (fixed when changing keys)"
        self.set_fields({"gpg_status": status, "gpg_storage": storage})
        previous = self.selected_gpg_key()
        previous_fingerprint = previous.get("fingerprint") if previous else None
        self.gpg_keys.blockSignals(True)
        self.gpg_keys.clear()
        selected_row = -1
        for key in keys[:256]:
            fingerprint = str(key.get("fingerprint") or "")
            uid = str(key.get("uid") or "Unnamed key")
            algorithm = str(key.get("algorithm") or "Unknown")
            bits = key.get("bits")
            detail = f"{algorithm} {bits}" if bits else algorithm
            kind = "private key" if key.get("secret") else "public key"
            text = f"{uid} — {detail} · {kind} · {fingerprint[:16]}…"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, key)
            tooltip = [uid, f"Fingerprint: {fingerprint}", f"Type: {kind}",
                       f"Algorithm: {detail}"]
            if key.get("created"):
                tooltip.append(f"Created: {key['created']}")
            if key.get("expires"):
                tooltip.append(f"Expires: {key['expires']}")
            if key.get("subkeys"):
                tooltip.append(f"Subkeys: {len(key['subkeys'])}")
            item.setToolTip("\n".join(tooltip))
            self.gpg_keys.addItem(item)
            if fingerprint and fingerprint == previous_fingerprint:
                selected_row = self.gpg_keys.count() - 1
        if selected_row >= 0:
            self.gpg_keys.setCurrentRow(selected_row)
            self.gpg_keys.item(selected_row).setSelected(True)
        self.gpg_keys.blockSignals(False)
        self.gpg_installed = installed
        self.gpg_generate.setEnabled(installed and modern)
        self.gpg_generate.setToolTip("" if installed and modern else
                                     "Creating Ed25519 keys requires GnuPG 2.1 or newer.")
        self.gpg_import.setEnabled(installed)
        self.gpg_refresh.setEnabled(True)
        self.gpg_selection()

    def refresh_gpg(self):
        try:
            info = gnupgsettings.inventory()
        except (OSError, ValueError) as error:
            info = {"installed": False, "version": "", "modern": False,
                    "homedir_exists": False, "permissions_ok": False,
                    "keys": [], "secret_keys": 0, "error": str(error)}
        self.update_gpg_controls(info)

    def generate_gpg_key(self):
        dialog = GenerateKeyDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            name, email, expire, passphrase = dialog.values()
            fingerprint = gnupgsettings.generate_key(name, email, expire, passphrase)
        except (ValueError, OSError) as error:
            QMessageBox.warning(self, "Could not create key", str(error))
            return
        finally:
            dialog.passphrase.clear()
            dialog.confirm.clear()
            dialog.deleteLater()
        self.statusBar().showMessage(
            f"Created GnuPG key {fingerprint[-16:] if fingerprint else ''}".strip())
        self.refresh_gpg()

    def import_gpg_key(self):
        path, _selected = QFileDialog.getOpenFileName(
            self, "Import public key", "",
            "PGP public keys (*.asc *.pub *.pgp *.gpg);;All files (*)")
        if not path:
            return
        try:
            with open(path, "rb") as handle:
                data = handle.read(gnupgsettings.MAX_IMPORT + 1)
            if len(data) > gnupgsettings.MAX_IMPORT:
                raise ValueError("The public key file is too large.")
            result = gnupgsettings.import_key(data)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Could not import public key", str(error))
            return
        self.statusBar().showMessage(result or "Public key imported")
        self.refresh_gpg()

    def export_gpg_key(self):
        key = self.selected_gpg_key()
        if not key:
            return
        fingerprint = str(key.get("fingerprint") or "")
        try:
            data = gnupgsettings.export_key(fingerprint)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Could not export public key", str(error))
            return
        path, _selected = QFileDialog.getSaveFileName(
            self, "Export public key", f"{fingerprint}.asc",
            "PGP public keys (*.asc);;All files (*)")
        if not path:
            return
        try:
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC |
                                 getattr(os, "O_NOFOLLOW", 0), 0o600)
            try:
                os.fchmod(descriptor, 0o600)
                handle = os.fdopen(descriptor, "w", encoding="ascii")
            except Exception:
                os.close(descriptor)
                raise
            with handle:
                handle.write(data)
        except OSError as error:
            QMessageBox.warning(self, "Could not save public key", str(error))
            return
        self.statusBar().showMessage(f"Exported public key {fingerprint[-16:]}")

    def delete_gpg_key(self):
        key = self.selected_gpg_key()
        if not key:
            return
        fingerprint = str(key.get("fingerprint") or "")
        secret = bool(key.get("secret"))
        what = "key pair including its private key" if secret else "public key"
        uid = str(key.get("uid") or fingerprint)
        if QMessageBox.question(
                self, "Delete GnuPG key",
                f"Permanently delete this {what}?\n\n{uid}\n{fingerprint}\n\n"
                "This cannot be undone.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        try:
            result = gnupgsettings.delete_key(fingerprint, secret=secret, confirm=True)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Could not delete key", str(error))
            return
        self.statusBar().showMessage(result or "GnuPG key deleted")
        self.refresh_gpg()

    def audio_page(self, body):
        form = self.group(body, "Session audio")
        self.data(form, "Audio server", "audio")
        self.data(form, "Default output", "sink")
        self.data(form, "Default input", "source")
        self.actions(form, self.button("Sound settings", lambda: self.launch("kcmshell6", "kcm_pulseaudio"), "audio-volume-high"),
                     self.button("Audio diagnostics", lambda: self.run(CTL, "audio-stats")))
        latency = self.group(body, "PipeWire latency")
        self.quantum = QComboBox()
        self.quantum.addItems(["auto", "64", "128", "256", "512", "1024"])
        latency.addRow("Graph quantum (frames)", self.quantum)
        self.data(latency, "Session override", "quantum")
        self.apply_quantum = self.button("Apply", lambda: self.run(CTL, "audio-latency", self.quantum.currentText()))
        self.actions(latency, self.apply_quantum,
                     self.button("Current settings", lambda: self.run(CTL, "audio-latency")))
        latency.addRow(label("Auto lets PipeWire choose. Smaller buffers reduce delay. "
                             "If sound breaks up, choose a larger buffer or return to auto."))

    def power_page(self, body):
        power = self.group(body, "Host power")
        self.data(power, "Sleep support", "suspend")
        self.data(power, "Hibernate support", "hibernate")
        self.data(power, "Wake history", "wake")
        self.data(power, "PCI DMA rehearsal", "dma_rehearsal")
        self.sleep_button = self.button("Sleep", lambda: self.host_power("sleep"), "system-suspend", True)
        self.hibernate_button = self.button("Hibernate", lambda: self.host_power("hibernate"), "system-suspend-hibernate", True)
        self.actions(power, self.sleep_button, self.hibernate_button,
                     self.button("Power settings", lambda: self.launch("kcmshell6", "kcm_powerdevilprofilesconfig"), "preferences-system-power-management"))
        self.actions(power,
                     self.button("Sleep transaction", lambda: self.privileged("sleep-status"), admin=True),
                     self.button("Wake report", lambda: self.privileged("wake-report"), admin=True),
                     self.button("Recover devices and guests", lambda: self.privileged("wake-recover"), "view-refresh", True))
        storage = self.group(body, "Hibernation storage")
        self.data(storage, "Partition", "storage")
        self.data(storage, "Partition identifier", "storage_uuid")
        self.data(storage, "Required capacity", "required")
        self.data(storage, "Polled writer", "writer")
        self.claim_button = self.button("Select partition…", self.claim, admin=True)
        self.release_button = self.button("Release partition", lambda: self.privileged("hibernate-storage", "off"), admin=True)
        self.actions(storage, self.claim_button, self.release_button,
                     self.button("Disk Manager", lambda: self.launch("desktop-disks"), "drive-harddisk"))
        self.storage_test = self.button("Test storage", lambda: self.test_storage("sector"), admin=True)
        self.image_test = self.button("Test image integrity", lambda: self.test_storage("image"), admin=True)
        self.actions(storage, self.storage_test, self.image_test)

    def set_fields(self, values):
        for key, value in values.items():
            self.fields[key].setText(str(value) if value not in (None, "") else "Unavailable")

    @staticmethod
    def choices(combo, values):
        current = combo.currentText()
        if [combo.itemText(i) for i in range(combo.count())] != values:
            combo.clear()
            combo.addItems(values)
            combo.setCurrentIndex(max(0, combo.findText(current)))

    def show_inventory(self, data):
        if data.get("version") != 1:
            raise ValueError("Unsupported workstation inventory")
        previous_vpn = self.inventory.get("connections", {}).get("vpn", {}).get("active")
        previous = {r["interface"]: r.get("traffic") for r in self.inventory.get("connections", {}).get("links", [])}
        self.traffic = {r["interface"]: traffic_summary(previous.get(r["interface"]), r.get("traffic"))
                        for r in data.get("connections", {}).get("links", [])}
        self.inventory = data
        mem, power, graphics, audio = (data[key] for key in ("memory", "power", "graphics", "audio"))
        frames = audio.get("forced_quantum")
        self.set_fields({"quantum": "Automatic" if frames == 0 else f"{frames} frames" if frames else None})
        total = mem.get("total")
        available = sum(mem[key] for key in ("free", "inactive")) if all(mem.get(key) is not None for key in ("free", "inactive")) else None
        self.memory_bar.setRange(0, 100 if total and available is not None else 0)
        if total and available is not None:
            self.memory_bar.setValue(max(0, min(100, round(100 * (total - available) / total))))
            self.memory_bar.setFormat("%p% used or active")
        self.set_fields({"release": data.get("release"), "cpu": data.get("cpu"), "cpus": data.get("cpus"),
                         "memory": size(total), "available": size(available), "wired": size(mem.get("wired")), "arc": size(mem.get("arc")),
                         "graphics": ("Renderer-owned Vulkan memory" if graphics.get("renderer_memory") else
                                      "Shared guest memory" if graphics.get("mapped_memory") else "Basic graphics"),
                         "audio": audio.get("server"), "sink": audio.get("sink"), "source": audio.get("source"),
                         "suspend": "Available" if power.get("suspend") else "Unavailable",
                         "hibernate": "Available" if power.get("hibernate") else "Unavailable",
                         "wake": (f"{power.get('successes')} successful, {power.get('failures')} failed, {power.get('pending')} devices pending"
                                  if power.get("successes") is not None else "Unavailable"),
                         "dma_rehearsal": (f"{power.get('dma_cycles')} cycles, {power.get('dma_endpoints')} endpoints checked"
                                           if power.get("dma_cycles") is not None else "Unavailable"),
                         "storage": power.get("storage") or "Unconfigured", "storage_uuid": power.get("storage_uuid"),
                         "required": size(power.get("required_bytes")),
                         "writer": (f"Available ({power.get('storage_transport', 'PCI')})"
                                    if power.get("polled_writer") else
                                    f"Unavailable ({power.get('storage_transport', 'none')})")})
        vpn = data.get("connections", {}).get("vpn", {})
        self.choices(self.profiles, sorted(vpn.get("profiles", {})))
        if vpn.get("active") and vpn["active"] != previous_vpn:
            self.profiles.setCurrentText(vpn["active"])
        self.choices(self.ethernet, [row["interface"] for row in data.get("connections", {}).get("links", [])])
        self.ethernet.setEnabled(self.ethernet.count() > 0)
        self.choices(self.queues, data.get("devices", {}).get("queues", []))
        self.jobs.setEnabled(bool(self.queues.currentText()) and bool(self.queue_viewer))
        self.set_fields({key: data.get("devices", {}).get(key) for key in ("printing", "cameras", "media")})
        self.choices(self.wifi, [row["interface"] for row in data.get("wifi", [])])
        self.choices(self.ble, [row["node"] for row in data.get("bluetooth", [])])
        self.wifi_details()
        self.ble_details()
        self.radio_summary()
        zfs = data.get("zfs")
        if not isinstance(zfs, dict):
            zfs = {}
        if zfs.get("available"):
            pools = [row for row in zfs.get("pools", []) if isinstance(row, dict) and row.get("name")]
            lines = []
            for row in pools:
                parts = [row["name"], row.get("health") or "UNKNOWN"]
                if row.get("cap") is not None:
                    parts.append(f"{row['cap']}% used")
                if row.get("alloc") is not None or row.get("size") is not None:
                    parts.append(f"{self.zfs_size(row.get('alloc'))} / {self.zfs_size(row.get('size'))} allocated")
                if row.get("free") is not None:
                    parts.append(f"{self.zfs_size(row.get('free'))} free")
                if row.get("frag") is not None:
                    parts.append(f"frag {row['frag']}%")
                if row.get("dedup"):
                    parts.append(f"dedup {row['dedup']}")
                if row.get("scan"):
                    parts.append(f"scan: {row['scan']}")
                if row.get("errors"):
                    parts.append(f"errors: {row['errors']}")
                lines.append(" · ".join(parts))
            self.fields["zfs_pools"].setText("\n".join(lines) if lines else "No ZFS pools imported")
            root = zfs.get("root") or ""
            environments = zfs.get("boot_environments") or []
            root_text = zfs.get("root_error") or root or "Unavailable"
            if root and environments:
                count = len(environments)
                root_text += f" · {count} boot environment{'s' if count != 1 else ''}"
            self.fields["zfs_root"].setText(root_text)
            self.choices(self.zfs_pool, [row["name"] for row in pools])
            self.choices(self.zfs_dataset, [
                row["name"] for row in zfs.get("datasets", [])
                if isinstance(row, dict) and row.get("name")])
            self.choices(self.zfs_snapshot, [
                row["name"] for row in zfs.get("snapshots", [])
                if isinstance(row, dict) and row.get("name")])
        else:
            error = zfs.get("error") or ""
            self.fields["zfs_pools"].setText(
                f"ZFS unavailable: {error}" if error else "ZFS unavailable")
            self.fields["zfs_root"].setText("Unavailable")
            self.choices(self.zfs_pool, [])
            self.choices(self.zfs_dataset, [])
            self.choices(self.zfs_snapshot, [])
        self.zfs_details()
        self.update_akita_inventory(data.get("akita"))
        self.update_controls()
        self.update_gpg_controls(data.get("gnupg"))

    def wifi_details(self):
        current = next((row for row in self.inventory.get("wifi", []) if row["interface"] == self.wifi.currentText()), {})
        state = current.get("state", "")
        status = {"COMPLETED": "Connected", "associated": "Connected", "DISCONNECTED": "Disconnected",
                  "SCANNING": "Searching", "ASSOCIATING": "Connecting",
                  "4WAY_HANDSHAKE": "Authenticating"}.get(state, state)
        frequency = current.get("frequency")
        summary = " · ".join(filter(None, (status, current.get("ssid"),
                                           f"{frequency} MHz" if frequency else "", current.get("security"))))
        radios = self.inventory.get("connections", {}).get("radios")
        self.set_fields({"wifi": summary or ("Enable a radio to join a network" if radios else
                                              "No Wi-Fi interface detected")})
        pmf = {"1": "PMF enabled", "2": "PMF required"}.get(current.get("pmf"), "")
        self.set_fields({"bssid": " · ".join(filter(None, (current.get("bssid"), pmf)))})
        portal = current.get("portal")
        self.portal_button.setText("Check sign-in…" if self.portal_host() else portal or "None advertised")
        self.portal_button.setEnabled(bool(self.portal_host()) and self.job.state() == QProcess.ProcessState.NotRunning)
        for control in self.wifi_controls:
            control.setEnabled(bool(current) and self.admin_ready())

    def portal_host(self):
        for row in self.inventory.get("wifi", []):
            if row["interface"] == self.wifi.currentText() and row.get("state") in ("COMPLETED", "associated"):
                host = row.get("portal", "")
                if host != "Unrestricted" and " " not in host:
                    return host
        return ""

    def check_portal(self):
        iface, host = self.wifi.currentText(), self.portal_host()
        if not host or self.job.state() != QProcess.ProcessState.NotRunning:
            return
        if QMessageBox.question(self, "Check network sign-in",
                                f"Contact {host} over HTTPS on {iface} to check sign-in status?",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        if (iface, host) != (self.wifi.currentText(), self.portal_host()):
            return
        self.portal_request = (iface, host)
        self.wifi_query = (iface, "portal")
        self.wifi_results = ""
        self.run("/usr/local/libexec/freebsd-desktop/hoststate", "--portal", iface, host)

    def show_portal(self, iface, output):
        request = self.portal_request
        if request != (self.wifi.currentText(), self.portal_host()) or request[0] != iface:
            return
        try:
            result = json.loads(output)
            if type(result["captive"]) is not bool:
                raise ValueError
            if not result["captive"]:
                self.details.appendPlainText("The network reports that no sign-in is required.")
                return
            if not result.get("url"):
                self.details.appendPlainText("Sign-in required. The network provided no sign-in page.")
                return
            url = QUrl(result["url"], QUrl.ParsingMode.StrictMode)
            if not url.isValid() or url.scheme() != "https" or not url.host() or url.userInfo():
                raise ValueError
        except (KeyError, TypeError, ValueError):
            self.details.appendPlainText("The network provided an invalid sign-in response.")
            return
        if QMessageBox.question(self, "Network sign-in", f"Open {url.authority()} in your browser?",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            if request == (self.wifi.currentText(), self.portal_host()):
                QDesktopServices.openUrl(url)

    def ble_details(self):
        current = next((row for row in self.inventory.get("bluetooth", []) if row["node"] == self.ble.currentText()), {})
        self.set_fields({"ble": "Ready" if current.get("available") else "Authentication required" if current else "No controller detected"})
        for control in self.ble_controls:
            control.setEnabled(bool(current) and self.admin_ready())

    def admin_ready(self):
        return self.job.state() == QProcess.ProcessState.NotRunning and os.access(ADMIN, os.X_OK)

    def update_controls(self):
        self.apply_quantum.setEnabled(bool(self.inventory.get("audio", {}).get("pipewire"))
                                      and self.job.state() == QProcess.ProcessState.NotRunning)
        self.linux_check.setEnabled(self.linux_available()
                                    and self.linux_process.state() == QProcess.ProcessState.NotRunning)
        for form, device, rows in ((self.wifi_form, self.wifi, self.wifi_rows),
                                   (self.ble_form, self.ble, self.ble_rows)):
            present = bool(device.currentText())
            for row in rows:
                if form.isRowVisible(row) != present:
                    form.setRowVisible(row, present)
        admin = self.admin_ready()
        self.portal_button.setEnabled(bool(self.portal_host()) and self.job.state() == QProcess.ProcessState.NotRunning)
        for control in self.admin_controls:
            control.setEnabled(admin)
        self.radio_button.setVisible(bool(self.inventory.get("connections", {}).get("radios")))
        self.connection_details()
        self.vpn_controls()
        for control in self.wifi_controls:
            control.setEnabled(admin and bool(self.wifi.currentText()))
        for control in self.ble_controls:
            control.setEnabled(admin and bool(self.ble.currentText()))
        power = self.inventory.get("power", {})
        self.sleep_button.setEnabled(admin and power.get("suspend", False))
        self.hibernate_button.setEnabled(admin and power.get("hibernate", False))
        self.claim_button.setEnabled(admin and power.get("storage_supported", False))
        self.release_button.setEnabled(admin and bool(power.get("storage")))
        self.storage_test.setEnabled(admin and bool(power.get("polled_writer")))
        self.image_test.setEnabled(admin and bool(power.get("polled_writer")))
        zfs = self.inventory.get("zfs") or {}
        available = isinstance(zfs, dict) and bool(zfs.get("available"))
        pools = zfs.get("pools", []) if available else []
        datasets = zfs.get("datasets", []) if available else []
        snapshots = zfs.get("snapshots", []) if available else []
        protected = set(zfs.get("protected", [])) if available else set()
        pool = self.zfs_row(pools, self.zfs_pool.currentText())
        dataset = self.zfs_row(datasets, self.zfs_dataset.currentText())
        snapshot = self.zfs_row(snapshots, self.zfs_snapshot.currentText())
        for control in self.zfs_controls:
            control.setEnabled(admin and available)
        self.zfs_details_button.setEnabled(admin and available)
        self.zfs_scrub_start.setEnabled(
            admin and available and bool(pool) and not pool.get("resilver_active") and
            not (pool.get("scrub_active") and not pool.get("scrub_paused")))
        self.zfs_scrub_stop.setEnabled(
            admin and available and bool(pool) and bool(pool.get("scrub_active")))
        self.zfs_clear.setEnabled(admin and available and bool(pool))
        self.zfs_snapshot_name.setEnabled(admin and available and bool(dataset))
        self.zfs_snapshot_create.setEnabled(admin and available and bool(dataset))
        be_parent = inside_boot_environment(
            dataset.get("name", ""), zfs.get("root") or "", datasets)
        root_verified = available and not zfs.get("root_error")
        can_copy = (admin and root_verified and bool(snapshot)
                    and bool(self.zfs_row(datasets, snapshot.get("dataset"))))
        other_pool = any(p.get("name") != snapshot.get("dataset", "").split("/")[0] for p in pools)
        self.zfs_backup.setEnabled(can_copy and other_pool)
        self.zfs_backup.setToolTip("Send this snapshot to another pool." if other_pool else
                                   "Import a second ZFS pool to store independent backups.")
        self.zfs_restore.setEnabled(can_copy)
        can_create = admin and root_verified and dataset.get("type") == "filesystem" and not be_parent
        self.zfs_new_dataset.setEnabled(can_create)
        self.zfs_dataset_create.setEnabled(can_create)
        self.zfs_snapshot_destroy.setEnabled(
            admin and available and bool(snapshot) and
            "%" not in snapshot.get("snapshot", "") and
            not any((row.get("origin") or "") == snapshot.get("name") for row in datasets))
        names = {row.get("name", "") for row in datasets if isinstance(row, dict)}
        self.zfs_snapshot_rollback.setEnabled(
            admin and root_verified and snapshot.get("dataset") in names and
            snapshot.get("dataset") not in protected)
        name = dataset.get("name", "")
        destroyable = (
            bool(dataset) and "/" in name and name not in protected and
            not dataset.get("mounted") and
            not any(item.startswith(name + "/") for item in names if item) and
            not any(row.get("dataset") == name for row in snapshots) and
            not any((row.get("origin") or "").startswith(name + "@") for row in datasets))
        self.zfs_dataset_destroy.setEnabled(admin and root_verified and destroyable)
        self.update_akita_controls(admin)

    def radio_summary(self):
        wifi = self.inventory.get("wifi", [])
        ssid = next((row["ssid"] for row in wifi if row.get("ssid") and
                     row.get("state") == "COMPLETED"), None)
        devices = self.hardware.get("wireless", [])
        wireless = "Wi-Fi connected" if ssid else "Wi-Fi detected" if devices or wifi else "No Wi-Fi detected"
        bluetooth = self.inventory.get("bluetooth", [])
        if not self.inventory:
            text = "Radio status unavailable"
        else:
            bt = "Bluetooth detected" if bluetooth else "No Bluetooth detected"
            text = wireless + " · " + bt
        self.hardware_fields["radios"].setText(text)

    def refresh_hardware(self):
        if (self.tabs.currentIndex() == PAGES.index("hardware") and
                self.hardware_process.state() == QProcess.ProcessState.NotRunning):
            self.hardware_process.start(CTL, ["hardware-json"])

    @staticmethod
    def read_report(process, code, status):
        raw = bytes(process.readAllStandardOutput())
        process.readAllStandardError()
        if code or status != QProcess.ExitStatus.NormalExit:
            raise ValueError("Hardware check failed")
        report = json.loads(raw)
        if not isinstance(report, dict) or report.get("version") != 1:
            raise ValueError("Unsupported hardware inventory")
        return report

    def hardware_ready(self, code, status):
        try:
            data = self.read_report(self.hardware_process, code, status)
            self.show_hardware(data)
        except (ValueError, TypeError, KeyError, AttributeError):
            self.clear_hardware()

    def hardware_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.clear_hardware()

    def clear_hardware(self):
        self.hardware = {}
        self.graphics_identity = None
        self.probed_adapters = None
        self.linux_current = False
        for field in self.hardware_fields.values():
            field.setText("Unavailable")
        self.test_vulkan.setEnabled(False)
        self.linux_check.setEnabled(False)
        self.hardware_fields["platform"].setText("Hardware details unavailable. Try Refresh.")

    def show_hardware(self, data):
        values = hardware_text(data)
        adapters = [row for row in data.get("pci") or [] if row["kind"] == "graphics"]
        changed = not self.hardware or self.graphics_identity != adapters
        if changed:
            self.probed_adapters = None
            self.hardware_fields["vulkan"].setText("Check which adapters Vulkan can use.")
        self.hardware = data
        self.graphics_identity = adapters
        if changed or not self.linux_available():
            self.linux_current = False
            self.hardware_fields["compatibility"].clear()
        for key, value in values.items():
            self.hardware_fields[key].setText(value)
        self.radio_summary()
        self.test_vulkan.setEnabled(self.graphics_process.state() == QProcess.ProcessState.NotRunning)
        self.update_controls()

    def check_vulkan(self):
        if not self.hardware or self.graphics_process.state() != QProcess.ProcessState.NotRunning:
            return
        self.test_vulkan.setEnabled(False)
        self.probed_adapters = self.graphics_identity
        self.hardware_fields["vulkan"].setText("Checking Vulkan…")
        self.graphics_process.start(CTL, ["vulkan-json"])

    def graphics_ready(self, code, status):
        try:
            report = self.read_report(self.graphics_process, code, status)
            result = vulkan_label(report["devices"])
        except (ValueError, TypeError, KeyError, AttributeError):
            result = vulkan_label(None)
        if self.hardware and self.probed_adapters == self.graphics_identity:
            self.hardware_fields["vulkan"].setText(result)
        self.test_vulkan.setEnabled(bool(self.hardware))

    def graphics_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.hardware_fields["vulkan"].setText(vulkan_label(None))
            self.test_vulkan.setEnabled(bool(self.hardware))

    def linux_available(self):
        return all(self.hardware.get(key) for key in ("linux64", "userland", "linux_python"))

    def check_linux(self):
        if not self.linux_check.isEnabled():
            return
        self.linux_current = True
        self.linux_check.setEnabled(False)
        self.hardware_fields["compatibility"].setText("Checking the Linux runtime…")
        self.linux_process.start("/usr/local/bin/linuxbox", ["doctor", "native", "--json"])

    def linux_ready(self, code, status):
        data = bytes(self.linux_process.readAllStandardOutput())
        self.linux_process.readAllStandardError()
        try:
            if code or status != QProcess.ExitStatus.NormalExit:
                raise ValueError("Linux check failed")
            result = linux_label(json.loads(data))
        except (ValueError, TypeError, AttributeError):
            result = "Check failed. Run linuxbox doctor native for details."
        if self.linux_current and self.linux_available():
            self.hardware_fields["compatibility"].setText(result)
        self.linux_check.setEnabled(self.linux_available())

    def linux_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.linux_ready(1, None)

    def poll(self):
        if not self.isMinimized() and self.status_process.state() == QProcess.ProcessState.NotRunning:
            self.refresh()

    def refresh(self):
        self.refresh_hardware()
        if self.status_process.state() == QProcess.ProcessState.NotRunning:
            self.refresh_pending = False
            self.status_process.start(CTL, ["workstation-json"])
        else:
            # An action can complete during a probe. Coalesce requests and
            # discard stale data before it can re-enable the old actions.
            self.refresh_pending = True

    def status_ready(self, code, status):
        if self.refresh_pending:
            self.status_process.readAllStandardOutput()
            self.status_process.readAllStandardError()
            self.refresh()
            return
        try:
            if code or status != QProcess.ExitStatus.NormalExit:
                raise ValueError("Host inventory unavailable")
            report = json.loads(bytes(self.status_process.readAllStandardOutput()))
            if not isinstance(report, dict):
                raise ValueError("Invalid Workstation inventory")
            self.show_inventory(report)
            if self.job.state() == QProcess.ProcessState.NotRunning:
                self.statusBar().showMessage("Ready")
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            self.clear_inventory(str(error))
        self.status_process.readAllStandardError()

    def status_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.clear_inventory("Desktop tools are unavailable")

    def clear_inventory(self, message):
        self.inventory = {}
        self.radio_summary()
        self.memory_bar.setRange(0, 0)
        self.set_fields(dict.fromkeys(self.fields))
        self.choices(self.queues, [])
        self.jobs.setEnabled(False)
        self.choices(self.profiles, [])
        self.choices(self.ethernet, [])
        self.choices(self.wifi, [])
        self.choices(self.ble, [])
        self.choices(self.zfs_pool, [])
        self.choices(self.zfs_dataset, [])
        self.choices(self.zfs_snapshot, [])
        self.zfs_details()
        self.update_akita_inventory({})
        self.update_controls()
        self.update_gpg_controls({})
        self.statusBar().showMessage(message)

    def run(self, program, *args, input_data=None):
        if self.job.state() != QProcess.ProcessState.NotRunning:
            return
        self.details.clear()
        self.details.show()
        self.statusBar().showMessage("Operation in progress…")
        self.job.start(program, list(args))
        if input_data is not None:
            self.job.write(input_data)
            self.job.closeWriteChannel()
        self.update_controls()

    def privileged(self, *args, input_data=None):
        if os.access(ADMIN, os.X_OK):
            self.run("pkexec", "--disable-internal-agent", ADMIN, *args, input_data=input_data)

    def job_output(self):
        data = bytes(self.job.readAllStandardOutput()).decode("utf-8", "replace")
        if self.vpn_query:
            self.vpn_output += data
        elif self.wifi_query:
            self.wifi_results += data
        elif self.tailscale_login_pending:
            self.tailscale_login_output += data
            if not self.tailscale_login_opened:
                url = tailscale_sign_in_url(self.tailscale_login_output)
                if url:
                    self.tailscale_login_opened = True
                    QDesktopServices.openUrl(QUrl(url, QUrl.ParsingMode.StrictMode))
                    self.statusBar().showMessage("Complete Tailscale sign-in in your browser")
        elif data:
            self.details.appendPlainText(data.rstrip())

    def job_finished(self, code, status):
        self.job_output()
        tailscale_pending = self.tailscale_login_pending
        tailscale_opened = self.tailscale_login_opened
        tailscale_output = self.tailscale_login_output
        if tailscale_pending and not tailscale_opened:
            url = tailscale_sign_in_url(tailscale_output, final=True)
            if url:
                tailscale_opened = True
                QDesktopServices.openUrl(QUrl(url, QUrl.ParsingMode.StrictMode))
        self.tailscale_login_pending = False
        self.tailscale_login_opened = False
        self.tailscale_login_output = ""
        success = code == 0 and status == QProcess.ExitStatus.NormalExit
        if self.akita_console_pending:
            self.akita_console_pending = False
            if success:
                self.launch("akita-labs-launch", "console", "wais")
        if self.akita_t150_pending:
            self.akita_t150_pending = False
            if success:
                self.akita_t150_dirty = False
        self.statusBar().showMessage("Completed" if success else "Operation failed or was cancelled")
        query, output = self.wifi_query, self.wifi_results
        self.wifi_query, self.wifi_results = None, ""
        self.update_controls()
        self.refresh()
        if tailscale_pending:
            if tailscale_opened:
                self.statusBar().showMessage("Complete Tailscale sign-in in your browser")
                self.details.appendPlainText(
                    "Complete Tailscale sign-in in your browser. The panel refreshes automatically.")
            else:
                message = tailscale_login_message(tailscale_output)
                if not message:
                    message = ("Tailscale sign-in request completed." if success else
                               "Could not start Tailscale sign-in. Ensure the daemon is running and try again.")
                self.details.appendPlainText(message)
            return
        if self.vpn_query:
            name, output = self.vpn_query, self.vpn_output
            self.vpn_query, self.vpn_output = None, ""
            if success:
                self.wireguard_dialog(name, output)
            else:
                self.details.appendPlainText(output.rstrip())
            return
        if query and success:
            iface, action = query
            if action == "portal":
                self.show_portal(iface, output)
            elif action == "access-points":
                self.switch_access_point(iface, output)
            else:
                self.select_network(iface, action == "saved", output)
        elif query:
            self.details.appendPlainText(output.rstrip())

    def job_error(self, error):
        self.akita_console_pending = False
        if error == QProcess.ProcessError.FailedToStart:
            self.wifi_query, self.wifi_results = None, ""
            self.vpn_query, self.vpn_output = None, ""
            self.akita_t150_pending = False
            self.tailscale_login_pending = False
            self.tailscale_login_opened = False
            self.tailscale_login_output = ""
            self.details.appendPlainText(self.job.errorString())
            self.update_controls()

    def wifi_action(self, action):
        iface = self.wifi.currentText()
        if iface and self.admin_ready():
            if action in ("nearby", "saved", "access-points"):
                self.wifi_query = (iface, action)
            self.privileged("wifi", action, iface)

    def switch_access_point(self, iface, output):
        choices = access_point_choices(output)
        if not choices:
            self.details.appendPlainText("No other compatible access points found for the current network.")
            return
        selected, ok = QInputDialog.getItem(
            self, "Switch access point", f"Access point on {iface} (the connection may pause briefly)",
            list(choices), 0, False)
        if ok and selected in choices and iface == self.wifi.currentText():
            self.privileged("wifi", "roam", iface, input_data=choices[selected])

    def select_network(self, iface, saved, output):
        choices = wifi_choices(output, saved)
        if not choices:
            self.details.appendPlainText("No desktop networks saved on this interface." if saved else
                                         "No supported networks found.")
            return
        selected, ok = QInputDialog.getItem(self, "Saved networks" if saved else "Join network",
                                            f"Network on {iface}", list(choices), 0, False)
        if not ok:
            return
        ssid, mode = choices[selected]
        if not saved:
            self.join_network(iface, ssid, mode)
            return
        action, ok = QInputDialog.getItem(self, "Saved network", "Action",
                                          ["Connect", "Forget"], 0, False)
        if not ok:
            return
        if action == "Forget" and QMessageBox.question(
                self, "Forget network", "Remove the selected desktop profile and its credentials?",
                defaultButton=QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        if iface == self.wifi.currentText():
            self.privileged("wifi", action.lower(), iface, input_data=f"{ssid}\n".encode())

    def hidden_network(self):
        iface = self.wifi.currentText()
        name, ok = QInputDialog.getText(self, "Hidden network", "Network name (SSID)")
        if not ok:
            return
        if not 1 <= len(name.encode()) <= 32:
            QMessageBox.warning(self, "Hidden network", "Enter a name of 1 to 32 UTF-8 bytes.")
            return
        modes = {title: mode for mode, title in WIFI_MODES.items()}
        title, ok = QInputDialog.getItem(self, "Hidden network", "Security", list(modes), 0, False)
        if ok:
            self.join_network(iface, name.encode().hex(), modes[title], hidden=True)

    def join_network(self, iface, ssid, mode, hidden=False):
        if mode in ("enterprise", "enterprise6"):
            dialog = EnterpriseNetwork(self, mode)
            try:
                while dialog.exec() == QDialog.DialogCode.Accepted:
                    try:
                        credentials = dialog.credentials()
                    except (OSError, ValueError) as exc:
                        QMessageBox.warning(self, "Enterprise Wi-Fi", str(exc))
                        continue
                    if credentials and iface == self.wifi.currentText():
                        payload = f"{ssid} {mode} {int(hidden)}\n{credentials}".encode()
                        self.privileged("wifi", "join", iface, input_data=payload)
                    break
            finally:
                dialog.password.clear()
                dialog.deleteLater()
            return
        secret = ""
        if mode == "open":
            if QMessageBox.question(self, "Open network", "Connect without wireless encryption?",
                                   defaultButton=QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
        elif mode != "owe":
            secret, ok = QInputDialog.getText(self, "Join network", f"{WIFI_MODES[mode]} password",
                                              QLineEdit.EchoMode.Password)
            if not ok:
                return
            if not secret or any(char in secret for char in "\r\n\0"):
                QMessageBox.warning(self, "Join network", "Enter a single-line password.")
                return
        if iface == self.wifi.currentText():
            payload = f"{ssid} {mode} {int(hidden)}\n{secret}\n".encode()
            self.privileged("wifi", "join", iface, input_data=payload)

    def ble_action(self, action, *args):
        if self.ble.currentText():
            self.privileged(action, self.ble.currentText(), *args)

    def link_info(self):
        handle, ok = QInputDialog.getInt(self, "LE connection", "Connection handle", 0, 0, 0xeff)
        if ok:
            self.ble_action("ble-link", str(handle))

    def claim(self):
        provider, ok = QInputDialog.getText(self, "Hibernation partition", "Dedicated GPT provider (for example nda0p5)")
        if ok and provider.strip():
            self.privileged("hibernate-storage", provider.strip().removeprefix("/dev/"))

    def test_storage(self, mode):
        partition = self.inventory.get("power", {}).get("storage")
        description = "a synthetic hibernation image" if mode == "image" else "a reserved sector"
        if QMessageBox.question(self, "Hibernation storage", f"Temporarily suspend the storage driver, test {description} on {partition}, and restore its original contents?") == QMessageBox.StandardButton.Yes:
            self.privileged("hibernate-test", mode)

    def host_power(self, mode):
        if QMessageBox.question(self, "Host power", f"Gracefully stop the managed guests and {mode} this host?") == QMessageBox.StandardButton.Yes:
            self.privileged(mode)

    def launch(self, program, *args):
        executable = shutil.which(program)
        if not executable:
            self.statusBar().showMessage(f"{program} is unavailable")
            return
        if not QProcess.startDetached(executable, list(args))[0]:
            self.statusBar().showMessage(f"Unable to start {program}")

    def pair(self):
        # Limit discovery to the selected radio. With no active node the
        # classic setup tool can still bring up a newly attached adapter.
        node = self.ble.currentText()
        options = ["-n", node] if node else []
        self.launch("konsole", "--hold", "-e", "/usr/local/bin/sudo",
                    "/usr/sbin/bluetooth-config", "scan", *options)

    def pair_le(self):
        self.le_device("pair")

    def le_device(self, operation):
        node = self.ble.currentText()
        if not node:
            return
        title = {"pair": "Pair LE device", "hid-input": "Connect bonded LE input",
                 "controller-add": "Enable controller address resolution for a bond",
                 "controller-remove": "Remove a controller entry and keep the bond",
                 "audio-playback": "Connect LE playback", "audio-capture": "Connect LE microphone",
                 "audio-duplex": "Connect LE headset",
                 "audio-info": "Inspect bonded LE audio", "audio-session": "LE audio session"}[operation]
        address, ok = QInputDialog.getText(self, title, "Device address (from the LE scan)")
        address = address.strip()
        if not ok:
            return
        if re.fullmatch(r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}", address) is None:
            self.statusBar().showMessage("Enter a Bluetooth device address")
            return
        address_type, ok = QInputDialog.getItem(
            self, title, "Remote address type",
            ["Public", "Static random", "Resolvable private (current scan address)"], 0, False)
        if not ok:
            return
        security = ["Numeric Comparison", "Just Works (unauthenticated)"] if operation == "pair" else [
            "Authenticated bond", "Just Works bond (unauthenticated)"]
        method, ok = QInputDialog.getItem(self, title, "LE Secure Connections", security, 0, False)
        if not ok:
            return
        if operation == "controller-add" and QMessageBox.question(
                self, title, "Load the saved peer identity and enable address resolution on this controller?",
                defaultButton=QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        if operation in ("audio-playback", "audio-capture", "audio-duplex"):
            args = [node, address, "--direction", operation.removeprefix("audio-"),
                    "--default", "--reconnect"]
            if address_type != "Public":
                args.append("--random")
            if method.startswith("Just Works"):
                args.append("--just-works")
            self.launch("konsole", "--hold", "-e", "/usr/local/bin/desktop-leaudio", *args)
            return
        args = ["-n", node, "-t", "90"]
        if operation != "pair":
            args.append("-b")
        if address_type != "Public":
            args.append("-r")
        if method.startswith("Just Works"):
            args.append("-j")
        self.launch("konsole", "--hold", "-e", "/usr/local/bin/sudo", "/usr/sbin/btgatt", *args, address, operation)

    def review_packages(self):
        if os.access(PORTS, os.X_OK):
            self.run("pkexec", "--disable-internal-agent", PORTS, "preview")
        else:
            self.privileged("updates")

    def upgrade(self):
        # Use the same confirmation and remember the trial name whichever
        # page started the update. The privileged tools recheck the root.
        if bytes(QStorageInfo.root().fileSystemType()).lower() == b"zfs":
            self.tabs.setCurrentIndex(PAGES.index("control"))
            self.boot_action("stage")
            return
        if QMessageBox.question(self, "Review app updates",
                                "App updates require a ZFS boot environment. "
                                "Review available app updates without changing the running system?",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self.review_packages()

    def closeEvent(self, event):
        if self.gallery.busy or self.job.state() != QProcess.ProcessState.NotRunning:
            event.ignore()
            self.statusBar().showMessage("Wait for the current operation to complete")
            return
        self.timer.stop()
        self.refresh_pending = False
        self.settings.setValue("geometry", self.saveGeometry())
        for process in (self.status_process, self.hardware_process, self.graphics_process, self.linux_process):
            if process.state() != QProcess.ProcessState.NotRunning:
                process.kill()
                process.waitForFinished(300)
        super().closeEvent(event)


def settings_application():
    app = QApplication(["freebsd-host-settings", "-name", "freebsd-host-settings"])
    plasma_fallback(app)
    app.setDesktopFileName("freebsd-host-settings")
    app.setApplicationDisplayName("Workstation Settings")
    return app


def parse_args(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--page", choices=PAGES, default="system")
    return parser.parse_args(argv)


def main():
    args = parse_args()
    app = settings_application()
    window = Workstation(args.page)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
