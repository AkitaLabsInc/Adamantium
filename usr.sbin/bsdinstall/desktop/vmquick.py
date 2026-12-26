# SPDX-License-Identifier: BSD-2-Clause
"""Quick Launch and cloud deployment dialogs for the Plasma session."""

from pathlib import Path
import os
import time

from PyQt6.QtCore import QEvent, QProcess, QSize, Qt, QTimer, pyqtSlot
from PyQt6.QtGui import QIcon, QPalette
from PyQt6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu,
    QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QToolButton, QVBoxLayout,
)

from vmworkspace import (CLOUDS, HELPER, LinuxApp, applications, clean_command,
                         guest_id, pin)


def identity(item):
    return item.key if isinstance(item, LinuxApp) else guest_id(item)


def pin_to_dock(parent, item):
    try:
        pin(item)
    except (OSError, ValueError, ImportError) as exc:
        QMessageBox.information(parent, "Pin to Dock", str(exc))
        return False
    return True


def heading(text):
    label = QLabel(text)
    label.setProperty("role", "title")
    return label


GIB = 1024 ** 3
SYSCTLS = ["hw.physmem", "hw.pagesize", "vm.stats.vm.v_free_count",
           "vm.stats.vm.v_wire_count", "kern.cp_time", "kstat.zfs.misc.arcstats.size"]


def host_metrics(process, previous):
    values = {}
    for line in bytes(process.readAllStandardOutput()).decode(errors="replace").splitlines():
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
        if len(cpu) == 5 and previous:
            total_ticks = sum(cpu) - sum(previous)
            idle_ticks = cpu[-1] - previous[-1]
            if total_ticks > 0 and 0 <= idle_ticks <= total_ticks:
                items.insert(0, f"CPU {100 * (total_ticks - idle_ticks) / total_ticks:.0f}%")
        return items, cpu if len(cpu) == 5 else None
    except (ValueError, KeyError):
        return ["Host metrics unavailable"], None


class SystemHealth(QDialog):
    """Read-only monitoring never takes over a guest console."""

    def __init__(self, discovery):
        super().__init__()
        self.discovery = discovery
        self.setWindowTitle("System Health")
        self.setMinimumSize(500, 360)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)
        self.metrics = QLabel("Reading host counters…")
        self.metrics.setWordWrap(True)
        self.listing = QListWidget()
        self.listing.setAccessibleName("Guest health")
        self.listing.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.summary = QLabel()
        for w in (heading("System Health"), self.metrics, self.summary, self.listing):
            layout.addWidget(w)
        self.last_cpu = None
        self.host = QProcess(self)
        self.host.finished.connect(self.update_metrics)
        self.host.errorOccurred.connect(self.metrics_failed)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)

    def showEvent(self, event):
        super().showEvent(event)
        self.last_cpu = None
        self.timer.start(3000)
        self.refresh()

    def refresh(self):
        if not self.timer.isActive() or self.isMinimized():
            return
        guests = self.discovery()
        self.summary.setText(f"{sum(g.present for g in guests)} running   ·   "
                             f"{sum(g.can_tile for g in guests)} local displays   ·   "
                             f"{sum(g.phase == 'recovering' for g in guests)} recovering")
        self.listing.clear()
        for g in guests:
            label = "  ·  Guest agent configured" if g.agent else ""
            self.listing.addItem(f"{g.vm}    {g.status}{label}")
        if self.host.state() == QProcess.ProcessState.NotRunning:
            self.host.start("/sbin/sysctl", SYSCTLS)

    @pyqtSlot()
    def metrics_failed(self):
        if self.timer.isActive():
            self.metrics.setText("Host metrics unavailable")

    @pyqtSlot()
    def update_metrics(self):
        if not self.timer.isActive():
            return
        items, self.last_cpu = host_metrics(self.host, self.last_cpu)
        self.metrics.setText("   ·   ".join(items))

    def hideEvent(self, event):
        # Also cover hiding without QDialog.done(). A hidden dialog must
        # never start another sysctl while Qt tears down its children.
        self.timer.stop()
        if self.host.state() != QProcess.ProcessState.NotRunning:
            self.host.kill()
            self.host.waitForFinished(100)
        super().hideEvent(event)


class QuickLaunch(QDialog):
    """Find current targets without trusting previously saved commands."""

    def __init__(self, guests, store=None):
        super().__init__()
        self.store = store
        data = store.read() if store else {}
        self.recent = data.get("recent", [])
        self.guests = list(guests)
        self.apps = list(applications()) if store else []
        self.choice = None
        self.restore = False
        self.health = False
        self.setObjectName("quickLaunch")
        self.setWindowTitle("Quick Launch")
        self.setMinimumWidth(520)
        self.resize(580, 212 + 60 * max(2, min(6, len(self.guests) + len(self.apps))))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 16)
        layout.setSpacing(12)
        row = QHBoxLayout()
        self.title = heading("Quick Launch")
        row.addWidget(self.title)
        row.addStretch()
        count = sum(g.present for g in self.guests)
        app_count = len(self.apps)
        self.summary = QLabel(f"{count} running  ·  {app_count} Linux " +
                              ("app" if app_count == 1 else "apps"))
        row.addWidget(self.summary)
        options = QToolButton()
        options.setText("•••")
        options.setAccessibleName("Workspace options")
        options.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.menu = QMenu(options)
        self.menu.addAction("Manage virtual machines", self.manage)
        self.menu.addAction("System Health", self.system_health)
        if store:
            self.menu.addAction("Restore Workspace", self.restore_layout).setEnabled(bool(data["layout"]))
            login = self.menu.addAction("Restore running displays at login")
            login.setCheckable(True)
            login.setChecked(store.autostart.is_file())
            login.triggered.connect(lambda on: self.option(login, store.restore_at_login, on))
            adaptive = self.menu.addAction("Resource Intelligence")
            adaptive.setCheckable(True)
            adaptive.setChecked(data["adaptive"])
            adaptive.setToolTip("Defer host metrics and limit background display copies while you work")
            self.menu.setToolTipsVisible(True)
            adaptive.triggered.connect(lambda on: self.option(
                adaptive, lambda value: store.update(adaptive=value), on))
            self.menu.addSeparator()
            self.clear_action = self.menu.addAction("Clear recent items", self.clear_recent)
            self.clear_action.setEnabled(bool(self.recent))
        options.setMenu(self.menu)
        row.addWidget(options)
        layout.addLayout(row)
        self.search = QLineEdit()
        self.search.setObjectName("vmSearch")
        self.search.setPlaceholderText("Search machines, profiles and Linux apps")
        self.search.setClearButtonEnabled(True)
        self.search.installEventFilter(self)
        self.results = QListWidget()
        self.results.setAccessibleName("Environments and applications")
        self.empty = QLabel("No matches. Try another name or open a clean copy.")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.buttons = QDialogButtonBox()
        clean = self.buttons.addButton("Open a Clean Copy…", QDialogButtonBox.ButtonRole.ActionRole)
        clean.setAutoDefault(False)
        clean.clicked.connect(self.clean_copy)
        self.dock = self.buttons.addButton("Pin to Dock", QDialogButtonBox.ButtonRole.ActionRole)
        self.dock.setAutoDefault(False)
        self.dock.clicked.connect(self.pin_selected)
        self.open_button = self.buttons.addButton("Open", QDialogButtonBox.ButtonRole.AcceptRole)
        self.open_button.setProperty("primary", True)
        self.open_button.setDefault(True)
        self.open_button.clicked.connect(self.choose)
        self.results.itemActivated.connect(self.choose)
        self.results.currentRowChanged.connect(self.update_action)
        self.search.textChanged.connect(self.filter)
        for widget in (self.search, self.results, self.empty, self.buttons):
            layout.addWidget(widget)
        self.filter("")
        self.search.setFocus()

    def option(self, action, callback, value):
        try:
            callback(value)
        except OSError as exc:
            action.setChecked(not value)
            QMessageBox.warning(self, "Workspace settings", str(exc))

    def clear_recent(self):
        try:
            self.store.update(recent=[])
        except OSError as exc:
            QMessageBox.warning(self, "Recent items", str(exc))
            return
        self.recent.clear()
        self.clear_action.setEnabled(False)
        self.filter(self.search.text())

    def filter(self, text):
        self.results.clear()
        query = text.strip().casefold()
        rank = {key: i for i, key in enumerate(self.recent)}
        recent = False
        rows = []
        for item in [*self.guests, *self.apps]:
            app = isinstance(item, LinuxApp)
            title = item.title if app else item.vm
            if query not in f"{title} {item.profile or ''}".casefold():
                continue
            index = rank.get(identity(item), len(rank))
            profile = item.profile or ("Managed display" if item.managed else "Local VM")
            status = "Linux app" if app else item.status
            live = not app and item.can_tile
            icon = "adamantium" if app else "adamantium-vm" if live else "computer-laptop"
            if index < len(rank):
                recent = True
                icon = "document-open-recent"
            row = QListWidgetItem()
            row.setData(Qt.ItemDataRole.AccessibleTextRole, f"{title}, {profile}, {status}")
            row.setData(Qt.ItemDataRole.UserRole, item)
            rows.append(((index, not live, title.casefold(), identity(item)),
                         row, title, profile, status, icon))
        for _, row, title, profile, status, icon in sorted(rows, key=lambda pair: pair[0]):
            self.results.addItem(row)
            panel = QFrame()
            panel.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            line = QHBoxLayout(panel)
            line.setContentsMargins(12, 6, 14, 6)
            line.setSpacing(12)
            picture = QLabel()
            picture.setPixmap(QIcon.fromTheme(icon, self.windowIcon()).pixmap(28, 28))
            picture.setVisible(not picture.pixmap().isNull())
            line.addWidget(picture)
            caption = QVBoxLayout()
            caption.setSpacing(1)
            for value, role in ((title, "name"), (profile, "profile")):
                text = QLabel()
                text.setTextFormat(Qt.TextFormat.PlainText)
                text.setProperty("role", role)
                text.setText(text.fontMetrics().elidedText(value, Qt.TextElideMode.ElideMiddle, 280))
                caption.addWidget(text)
            line.addLayout(caption, 1)
            line.addWidget(QLabel(status))
            row.setSizeHint(QSize(0, max(58, panel.sizeHint().height())))
            self.results.setItemWidget(row, panel)
        self.title.setText("Continue Working" if recent and not query else "Quick Launch")
        self.empty.setVisible(not rows)
        self.results.setCurrentRow(0)
        self.update_action()

    def eventFilter(self, obj, event):
        if obj is self.search and event.type() == QEvent.Type.KeyPress:
            step = {Qt.Key.Key_Up: -1, Qt.Key.Key_Down: 1}.get(event.key())
            if step:
                index = self.results.currentRow() + step
                if 0 <= index < self.results.count():
                    self.results.setCurrentRow(index)
                return True
        return super().eventFilter(obj, event)

    def selected(self):
        row = self.results.currentItem()
        return row.data(Qt.ItemDataRole.UserRole) if row else None

    def update_action(self):
        item = self.selected()
        self.open_button.setEnabled(item is not None)
        self.open_button.setText(item.quick_action if item else "Open")
        self.dock.setEnabled(item is not None)
        self.dock.setText("Pin to Dock")
        for i in range(self.results.count()):
            row = self.results.item(i)
            panel = self.results.itemWidget(row)
            if panel:
                role = QPalette.ColorRole.HighlightedText if row.isSelected() else QPalette.ColorRole.Text
                for child in panel.findChildren(QLabel):
                    child.setForegroundRole(role)

    def pin_selected(self):
        item = self.selected()
        if item and pin_to_dock(self, item):
            self.dock.setText("Pinned")
            self.dock.setEnabled(False)

    def choose(self):
        if self.selected():
            self.choice = self.selected()
            self.accept()

    def manage(self):
        self.choice = None
        self.accept()

    def restore_layout(self):
        self.restore = True
        self.accept()

    def system_health(self):
        self.health = True
        self.accept()

    def clean_copy(self):
        if CleanCopy(self).exec():
            self.manage()


class CleanCopy(QDialog):
    """Start a fresh catalog guest, never a copy of a running user's disk."""

    converter = "/usr/local/bin/qemu-img"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Open a Clean Copy")
        self.setObjectName("quickLaunch")
        self.setMinimumWidth(480)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(14)
        layout.addWidget(heading("A fresh environment"))
        intro = QLabel("Start a new cloud VM with your public key. The first run downloads "
                       "a verified image. Compatible ZFS storage shares its unchanged blocks. "
                       "Other storage needs a full copy. Remove the guest in Virtual Machines when done.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        self.image = QComboBox()
        for label, value in CLOUDS.items():
            self.image.addItem(label, value)
        self.name = QLineEdit(time.strftime("lab-%m%d-%H%M%S"))
        self.key = QLineEdit()
        self.key.setPlaceholderText("Choose a .pub file")
        default = Path.home() / ".ssh/id_ed25519.pub"
        if default.is_file():
            self.key.setText(str(default))
        key_row = QHBoxLayout()
        key_row.addWidget(self.key)
        browse = QPushButton("Browse…")
        browse.clicked.connect(self.browse_key)
        key_row.addWidget(browse)
        form.addRow("System", self.image)
        form.addRow("Guest name", self.name)
        form.addRow("SSH public key", key_row)
        layout.addLayout(form)
        self.status = QLabel("The manager will ask for authorization.")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.hide()
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.document().setMaximumBlockCount(120)
        self.log.hide()
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.go = self.buttons.addButton("Create and start", QDialogButtonBox.ButtonRole.AcceptRole)
        self.go.setProperty("primary", True)
        self.go.clicked.connect(self.start)
        self.buttons.rejected.connect(self.reject)
        for w in (self.status, self.progress, self.log, self.buttons):
            layout.addWidget(w)
        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.process.readyReadStandardOutput.connect(self.read_log)
        self.process.finished.connect(self.finished_deploy)
        self.process.errorOccurred.connect(self.failed_start)
        self.done_ok = False
        self.setup_needed = False
        if not all(os.access(path, os.X_OK) for path in (HELPER, "/usr/local/bin/pkexec")):
            self.go.setEnabled(False)
            self.status.setText("Install the vm-bhyve Plasma manager to deploy cloud images.")
        elif not os.access(self.converter, os.X_OK):
            self.setup_needed = True
            self.go.setText("Install cloud tools…")
            self.status.setText("Cloud images need qemu-tools. Review the package changes "
                                "in Konsole, then return here. Internet access is required.")

    def event(self, event):
        if (event.type() == QEvent.Type.WindowActivate and getattr(self, "setup_needed", False)
                and os.access(self.converter, os.X_OK)):
            self.setup_needed = False
            self.go.setText("Create and start")
            self.status.setText("Cloud tools are ready. The manager will ask for authorization.")
        return super().event(event)

    def install_tools(self):
        # Leave pkg's interactive transaction review and sudo prompt intact.
        started, _ = QProcess.startDetached("/usr/local/bin/konsole", [
            "--hold", "-e", "/usr/local/bin/sudo", "/usr/sbin/pkg", "install", "qemu-tools"])
        if not started:
            self.status.setText("Could not open Konsole. Run sudo pkg install qemu-tools "
                                "in a terminal, then return here.")

    def browse_key(self):
        path, _ = QFileDialog.getOpenFileName(self, "SSH public key", str(Path.home() / ".ssh"),
                                               "Public keys (*.pub)")
        if path:
            self.key.setText(path)

    def start(self):
        if self.done_ok:
            self.accept()
            return
        if self.setup_needed:
            self.install_tools()
            return
        try:
            command = clean_command(self.image.currentData(), self.name.text().strip(),
                                    self.key.text().strip())
        except (OSError, ValueError) as exc:
            self.status.setText(str(exc))
            return
        self.log.clear()
        self.log.show()
        self.status.setText("Authorizing deployment…")
        self.progress.show()
        for widget in self.findChildren(QPushButton) + [self.image, self.name, self.key]:
            widget.setEnabled(False)
        self.process.start(command[0], command[1:])

    def read_log(self):
        text = bytes(self.process.readAllStandardOutput()).decode(errors="replace").strip()
        if text:
            self.status.setText("Preparing the cloud guest…")
            self.log.appendPlainText(text[-4096:])

    def failed_start(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.finished_deploy(1, QProcess.ExitStatus.CrashExit)

    def finished_deploy(self, code, status):
        self.read_log()
        self.progress.hide()
        self.done_ok = code == 0 and status == QProcess.ExitStatus.NormalExit
        self.go.setText("Open Virtual Machines" if self.done_ok else "Try again")
        for widget in self.findChildren(QPushButton) + [self.image, self.name, self.key]:
            widget.setEnabled(not self.done_ok or widget in self.buttons.buttons())
        self.status.setText("Guest started. Open Virtual Machines for console and SSH access."
                            if self.done_ok else "Deployment failed. Check the log, key, guest name "
                            "and datastore. An existing guest will never be overwritten.")

    def reject(self):
        if self.process.state() == QProcess.ProcessState.NotRunning:
            super().reject()
