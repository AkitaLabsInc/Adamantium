# SPDX-License-Identifier: BSD-2-Clause
"""Quick Launch and cloud deployment dialogs for the Plasma session."""

import json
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
                         flatpak_profiles, guest_id, pin)


LINUXBOX = "/usr/local/bin/linuxbox"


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
        self.summary = QLabel()
        self.update_summary()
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
        self.search.setAccessibleName("Find a virtual machine or Linux app")
        self.search.addAction(QIcon.fromTheme("edit-find"), QLineEdit.ActionPosition.LeadingPosition)
        self.search.setPlaceholderText("Search machines, profiles and Linux apps")
        self.search.setClearButtonEnabled(True)
        self.search.installEventFilter(self)
        self.results = QListWidget()
        self.results.setAccessibleName("Environments and applications")
        self.empty = QFrame()
        self.empty.setObjectName("emptyWorkspace")
        prompt = QVBoxLayout(self.empty)
        prompt.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        image = QLabel()
        image.setPixmap(QIcon.fromTheme("adamantium-vm", self.windowIcon()).pixmap(48, 48))
        prompt.addWidget(image, 0, Qt.AlignmentFlag.AlignHCenter)
        self.empty_title = heading("")
        prompt.addWidget(self.empty_title, 0, Qt.AlignmentFlag.AlignHCenter)
        self.empty_note = QLabel()
        self.empty_note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_note.setWordWrap(True)
        prompt.addWidget(self.empty_note)
        if store:
            self.setAcceptDrops(True)
            self.search.setAcceptDrops(False)
        self.buttons = QDialogButtonBox()
        self.manager = self.buttons.addButton("Manage Virtual Machines", QDialogButtonBox.ButtonRole.ActionRole)
        self.manager.setAutoDefault(False)
        self.manager.setProperty("primary", True)
        self.manager.clicked.connect(self.manage)
        if store:
            add = self.buttons.addButton("Add Linux App…", QDialogButtonBox.ButtonRole.ActionRole)
            add.setAutoDefault(False)
            add.clicked.connect(lambda: self.add_app())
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
        self.results.currentItemChanged.connect(self.update_action)
        self.search.textChanged.connect(self.filter)
        layout.addWidget(self.search)
        layout.addWidget(self.results, 1)
        layout.addWidget(self.empty, 1)
        layout.addWidget(self.buttons)
        self.populate()
        (self.search if self.entries else self.manager).setFocus()

    def update_summary(self):
        count = sum(g.present for g in self.guests)
        parts = []
        if self.guests:
            parts.append(f"{count} VM" + ("" if count == 1 else "s") + " running")
        if self.apps:
            parts.append(f"{len(self.apps)} Linux " + ("app" if len(self.apps) == 1 else "apps"))
        self.summary.setText("  ·  ".join(parts))

    @staticmethod
    def dropped_image(data):
        urls = data.urls()
        if len(urls) == 1 and urls[0].isLocalFile():
            path = Path(urls[0].toLocalFile())
            if path.suffix.lower() == ".appimage":
                return path
        return None

    def dragEnterEvent(self, event):
        if self.store and self.dropped_image(event.mimeData()):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()

    def dropEvent(self, event):
        path = self.dropped_image(event.mimeData())
        if self.store and path:
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
            self.add_app(path)

    def add_app(self, path=None):
        dialog = AddLinuxApp(self)
        if path:
            dialog.set_path(path)
        added = bool(dialog.exec())
        if added:
            self.apps = list(applications())
            self.update_summary()
            self.search.clear()
            self.populate()
            for i in range(self.results.count()):
                item = self.results.item(i).data(Qt.ItemDataRole.UserRole)
                if isinstance(item, LinuxApp) and item.name == dialog.launcher:
                    self.results.setCurrentRow(i)
                    self.results.scrollToItem(self.results.item(i))
                    self.results.setFocus()
                    break
        dialog.deleteLater()
        return added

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
        self.populate()

    def populate(self):
        # The inventory changes only after importing a launcher or clearing
        # history. Build the sorted panels and load their icons once.
        self.results.clear()
        self.entries = []
        rank = {key: i for i, key in enumerate(self.recent)}
        self.has_recent = False
        rows = []
        for item in [*self.guests, *self.apps]:
            app = isinstance(item, LinuxApp)
            title = item.title if app else item.vm
            status = item.kind if app else item.status
            keywords = f"{title} {item.profile or ''} {status}".casefold()
            index = rank.get(identity(item), len(rank))
            profile = item.profile or ("Managed display" if item.managed else "Local VM")
            if app and item.kind == "AppImage":
                profile = "This computer"
            elif app and item.kind == "Flatpak":
                profile = f"Linux VM · {profile}"
            live = not app and item.can_tile
            icon = "adamantium" if app else "adamantium-vm" if live else "computer-laptop"
            if index < len(rank):
                self.has_recent = True
                icon = "document-open-recent"
            if app and (item.theme_icon or item.kind in ("AppImage", "Flatpak")):
                icon = item.icon
            row = QListWidgetItem()
            row.setData(Qt.ItemDataRole.AccessibleTextRole, f"{title}, {profile}, {status}")
            row.setData(Qt.ItemDataRole.UserRole, item)
            rows.append(((index, not live, title.casefold(), identity(item)),
                         row, title, profile, status, icon, keywords))
        for _, row, title, profile, status, icon, keywords in sorted(rows, key=lambda pair: pair[0]):
            self.entries.append((row, keywords))
            self.results.addItem(row)
            panel = QFrame()
            panel.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            line = QHBoxLayout(panel)
            line.setContentsMargins(12, 6, 14, 6)
            line.setSpacing(12)
            picture = QLabel()
            artwork = QIcon(icon) if icon.startswith("/") else QIcon.fromTheme(icon, self.windowIcon())
            picture.setPixmap(artwork.pixmap(28, 28))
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
        self.filter(self.search.text())

    def filter(self, text):
        query = text.strip().casefold()
        first = None
        for row, keywords in self.entries:
            hidden = query not in keywords
            if hidden != row.isHidden():
                row.setHidden(hidden)
            if not hidden and first is None:
                first = row
        self.title.setText("Continue Working" if self.has_recent and not query else "Quick Launch")
        self.results.setVisible(first is not None)
        self.empty.setVisible(first is None)
        self.manager.setVisible(not self.entries)
        self.manager.setDefault(not self.entries)
        self.open_button.setDefault(bool(self.entries))
        self.dock.setVisible(bool(self.entries))
        self.open_button.setVisible(bool(self.entries))
        self.search.setVisible(bool(self.entries))
        if not self.entries:
            self.empty_title.setText("Set up your workspace")
            self.empty_note.setText("Create a virtual machine or drop an AppImage here." if self.store
                                    else "Create a virtual machine to open it here.")
        elif first is None:
            self.empty_title.setText("No matches")
            self.empty_note.setText("Try another name or clear the search.")
        self.results.setCurrentItem(first)
        if first:
            self.results.scrollToItem(first)
        self.update_action(first)

    def eventFilter(self, obj, event):
        if obj is self.search and event.type() == QEvent.Type.KeyPress:
            step = {Qt.Key.Key_Up: -1, Qt.Key.Key_Down: 1}.get(event.key())
            if step:
                index = self.results.currentRow() + step
                while 0 <= index < self.results.count():
                    if not self.results.item(index).isHidden():
                        self.results.setCurrentRow(index)
                        break
                    index += step
                return True
        return super().eventFilter(obj, event)

    def selected(self):
        row = self.results.currentItem()
        return row.data(Qt.ItemDataRole.UserRole) if row and not row.isHidden() else None

    def update_action(self, current, previous=None):
        item = self.selected()
        self.open_button.setEnabled(item is not None)
        self.open_button.setText(item.quick_action if item else "Open")
        self.dock.setEnabled(item is not None)
        self.dock.setText("Pin to Dock")
        for row in (current, previous):
            panel = self.results.itemWidget(row) if row else None
            if panel:
                role = QPalette.ColorRole.HighlightedText if row is current else QPalette.ColorRole.Text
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


class AddLinuxApp(QDialog):
    """No network, VM startup or app execution when this dialog opens."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add Linux App")
        self.setMinimumWidth(480)
        self.launcher = None
        self.job = QProcess(self)
        self.job.setStandardInputFile(os.devnull)
        self.job.finished.connect(self.finished_job)
        self.job.errorOccurred.connect(self.failed)
        self.source = QComboBox()
        self.source.addItem("AppImage · This computer", "")
        for profile in flatpak_profiles():
            self.source.addItem(f"Flatpak · {profile}", profile)
        self.connect_vm = QPushButton("Add VM…")
        self.connect_vm.setAutoDefault(False)
        self.connect_vm.setToolTip("Register a Linux VM for Flatpak applications")
        self.connect_vm.clicked.connect(self.register_vm)
        self.path = QLineEdit()
        self.path.setPlaceholderText("Choose a .AppImage file")
        self.packages = QComboBox()
        self.packages.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.choose = QPushButton()
        self.choose.setAutoDefault(False)
        self.choose.clicked.connect(self.browse)
        self.name = QLineEdit()
        self.name.setPlaceholderText("Name in Quick Launch and the dock")
        self.note = QLabel()
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setWordWrap(True)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setVisible(False)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        buttons.rejected.connect(self.reject)
        self.check = buttons.addButton("Check Sandbox", QDialogButtonBox.ButtonRole.ActionRole)
        self.check.setToolTip("Check the sandbox, session bus and OpenURI portal in the VM without starting the app.")
        self.check.clicked.connect(self.check_sandbox)
        self.add = buttons.addButton("Add App", QDialogButtonBox.ButtonRole.AcceptRole)
        self.add.setProperty("primary", True)
        self.add.setDefault(True)
        self.add.clicked.connect(self.submit)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 16)
        layout.setSpacing(14)
        layout.addWidget(heading("Add Linux App"))
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setSpacing(12)
        sources = QHBoxLayout()
        sources.addWidget(self.source, 1)
        sources.addWidget(self.connect_vm)
        form.addRow("Source", sources)
        pick = QHBoxLayout()
        pick.addWidget(self.path, 1)
        pick.addWidget(self.packages, 1)
        pick.addWidget(self.choose)
        form.addRow("Application", pick)
        form.addRow("Display name", self.name)
        layout.addLayout(form)
        layout.addWidget(self.note)
        layout.addWidget(self.progress)
        layout.addWidget(buttons)
        self.source.currentIndexChanged.connect(self.change_source)
        self.packages.currentIndexChanged.connect(self.select_package)
        self.path.textChanged.connect(self.refresh)
        self.name.textChanged.connect(self.refresh)
        self.busy = False
        self.change_source()

    def change_source(self):
        guest = bool(self.source.currentData())
        self.path.setVisible(not guest)
        self.packages.setVisible(guest)
        self.check.setVisible(guest)
        self.packages.clear()
        self.packages.setPlaceholderText("List installed apps first")
        self.path.clear()
        self.name.clear()
        self.choose.setText("List apps" if guest else "Browse…")
        note = ("Listing apps connects to the Linux VM and may start it. "
                "Flatpak keeps its sandbox in the VM." if guest else
                "Only add AppImages you trust. They run as your user without a sandbox. "
                "The first launch extracts a private copy.")
        if self.source.count() == 1:
            note += " For Flatpak, choose Add VM to connect an existing Linux system."
        self.note.setText(note)
        self.refresh()

    def refresh(self):
        selected = self.packages.currentData() if self.source.currentData() else self.path.text()
        self.add.setEnabled(bool(selected and self.name.text().strip()) and not self.busy)
        self.check.setEnabled(bool(self.source.currentData() and selected) and not self.busy)

    def check_sandbox(self):
        self.start(["flatpak-check", self.source.currentData(), self.packages.currentData()],
                   "Checking the VM’s sandbox and desktop portal…")

    def select_package(self):
        self.name.setText(self.packages.currentData(Qt.ItemDataRole.UserRole + 1) or "")
        if self.packages.currentData():
            self.note.setText("Check Sandbox also tests the VM’s desktop portal for opening links.")
        self.refresh()

    def browse(self):
        if self.source.currentData():
            self.packages.clear()
            self.start(["flatpaks", self.source.currentData(), "--json"], "Checking the Linux VM…")
        else:
            path, _ = QFileDialog.getOpenFileName(self, "Choose AppImage", "",
                                                   "AppImages (*.AppImage *.appimage);;All files (*)")
            if path:
                self.set_path(Path(path))

    def set_path(self, path):
        self.path.setText(str(path))
        self.name.setText(path.stem)

    def register_vm(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Connect a Linux VM")
        form = QFormLayout(dialog)
        note = QLabel("Use an existing VM with Flatpak and working SSH key access. "
                      "Saving the profile stays local. List apps connects to the VM.")
        note.setWordWrap(True)
        form.addRow(note)
        name, host, user = QLineEdit(), QLineEdit(), QLineEdit()
        name.setPlaceholderText("Studio")
        host.setPlaceholderText("Hostname or SSH alias")
        user.setPlaceholderText("Guest account")
        form.addRow("Profile name", name)
        form.addRow("SSH host", host)
        form.addRow("Username", user)
        display, manager, startup = QComboBox(), QComboBox(), QComboBox()
        display.addItem("X11 forwarding", "x11")
        display.addItem("Wayland via Waypipe", "wayland")
        if os.environ.get("WAYLAND_DISPLAY"):
            display.setCurrentIndex(1)
        manager.addItems(["apt", "dnf", "pacman"])
        startup.addItem("Connect only", "")
        for guest in getattr(self.parent(), "guests", []):
            startup.addItem(f"Start {guest.vm} if needed", guest.vm)
        form.addRow("Windows", display)
        form.addRow("Package manager", manager)
        form.addRow("Startup", startup)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save |
                                   QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec():
            args = ["add", name.text().strip(), "vm", host.text().strip(),
                    "--user", user.text().strip(), "--manager", manager.currentText(),
                    "--display", display.currentData()]
            if startup.currentData():
                args.extend(["--start-guest", startup.currentData()])
            self.start(args, "Saving LinuxBox profile…")
        dialog.deleteLater()

    def submit(self):
        if not self.add.isEnabled():
            return
        profile = self.source.currentData()
        args = (["flatpak", profile, self.packages.currentData()] if profile else
                ["appimage", str(Path(self.path.text()).expanduser().absolute())])
        self.start([*args, "--title=" + self.name.text().strip()], "Adding to Quick Launch…")

    def set_busy(self, active):
        self.busy = active
        for widget in (self.source, self.connect_vm, self.choose, self.name, self.path, self.packages):
            widget.setEnabled(not active)
        self.progress.setVisible(active)
        self.refresh()

    def start(self, args, text):
        self.command = args
        self.note.setText(text)
        self.set_busy(True)
        self.job.start(LINUXBOX, args)

    def failed(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.set_busy(False)
            self.note.setText("LinuxBox is unavailable. Check the Workstation installation.")

    def finished_job(self, code, status):
        self.set_busy(False)
        output = bytes(self.job.readAllStandardOutput()).decode(errors="replace").splitlines()
        error = bytes(self.job.readAllStandardError()).decode(errors="replace").strip()
        if code or status != QProcess.ExitStatus.NormalExit:
            self.note.setText(error[-400:] or "LinuxBox could not complete this request. Try again.")
            return
        if self.command[0] == "add":
            profile = self.command[1]
            self.source.addItem(f"Flatpak · {profile}", profile)
            self.source.setCurrentIndex(self.source.count() - 1)
            return
        if not output:
            self.note.setText("No response from LinuxBox. Try again.")
            return
        if self.command[0] == "flatpak-check":
            self.note.setText(output[-1])
            return
        if self.command[0] != "flatpaks":
            self.launcher = Path(output[-1]).stem.removeprefix("linuxbox-")
            self.accept()
            return
        try:
            names = json.loads(output[-1])
        except ValueError:
            names = None
        if not isinstance(names, dict):
            self.note.setText("Could not read the VM’s app list. Check LinuxBox and try again.")
            return
        for identity, title in sorted(names.items(), key=lambda item: str(item[1]).casefold()):
            if isinstance(title, str):
                self.packages.addItem(f"{title} · {identity}", identity)
                self.packages.setItemData(self.packages.count() - 1, title, Qt.ItemDataRole.UserRole + 1)
        if self.packages.count():
            self.packages.setCurrentIndex(0)
            self.select_package()
            self.note.setText("Choose an installed Flatpak. It will run in this Linux VM.")
        else:
            self.note.setText("No Flatpaks found. Install an app in the VM, then list apps again.")

    def reject(self):
        if self.busy:
            self.job.terminate()
            if not self.job.waitForFinished(150):
                self.job.kill()
        super().reject()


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
            self.status.setText("Cloud images need qemu-tools. Authorize the installation "
                                "in Konsole, then return here. Internet access is required.")

    def event(self, event):
        if (event.type() == QEvent.Type.WindowActivate and getattr(self, "setup_needed", False)
                and os.access(self.converter, os.X_OK)):
            self.setup_needed = False
            self.go.setText("Create and start")
            self.status.setText("Cloud tools are ready. The manager will ask for authorization.")
        return super().event(event)

    def install_tools(self):
        # Keep the password prompt and any update policy messages visible.
        command = ["/usr/local/bin/adam", "apps", "install", "qemu-tools"]
        started, _ = QProcess.startDetached("/usr/local/bin/konsole", [
            "--hold", "-e", "/usr/local/bin/sudo", *command])
        if not started:
            self.status.setText(f"Could not open Konsole. Run sudo adam {' '.join(command[1:])} "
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
