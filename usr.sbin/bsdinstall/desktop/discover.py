#!/usr/local/bin/python3 -I
# SPDX-License-Identifier: BSD-2-Clause
"""Discover on Adamantium. Keep OS releases separate from the Ports catalog."""

import json
import os
import platform
import subprocess
import sys

from PyQt6.QtCore import QProcess, QTimer, Qt, QUrl
from PyQt6.QtGui import QDesktopServices, QIcon, QKeySequence, QShortcut
from PyQt6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QHeaderView, QLabel,
                             QLineEdit, QMainWindow, QMessageBox, QProgressBar,
                             QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

LIBEXEC = "/usr/local/libexec/freebsd-desktop/"
sys.path.append(LIBEXEC)
from desktoptheme import WORKSTATION_STYLE, plasma_fallback

CHECK = LIBEXEC + "releasecheck.py"
PORTS = LIBEXEC + "portsapps.py"
KDE = "/usr/local/bin/plasma-discover"
# KDE's dynamic KNewStuff categories have no command-line category ID.
# Open the installed add-ons view with the two catalogs in its sidebar.
ADDONS = ["--backends", "kns-backend", "--mode", "installed"]
POPULAR = ("firefox", "chromium", "libreoffice", "vlc", "gimp", "inkscape", "krita",
           "blender", "audacity", "thunderbird", "kdenlive", "git", "neovim", "htop")


def matches(catalog, query, limit=100):
    """Rank an exact package name ahead of prefixes, then search origin and description."""
    text = query.strip().casefold()
    if not text:
        return [catalog[name] for name in POPULAR if name in catalog] or list(catalog.values())[:limit]
    rows = [item for item in catalog.values() if text in item["search"]]
    rows.sort(key=lambda item: (item["name"].casefold() != text,
                                not item["name"].casefold().startswith(text), item["name"].casefold()))
    return rows[:limit]


def label(text="", size=0):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    if size:
        font = widget.font()
        font.setPointSize(size)
        font.setBold(True)
        widget.setFont(font)
    return widget


def button(text, icon, callback):
    widget = QPushButton(QIcon.fromTheme(icon), text)
    widget.clicked.connect(callback)
    return widget


class Discover(QMainWindow):
    def __init__(self, updates=False):
        super().__init__()
        self.setWindowTitle("Adamantium Updates" if updates else "Discover")
        self.setWindowIcon(QIcon.fromTheme("plasmadiscover"))
        self.resize(880, 635)
        self.catalog = {}
        self.action = ""
        self.release = None
        self.checker = QProcess(self)
        self.checker.finished.connect(self.release_ready)
        self.checker.errorOccurred.connect(self.release_error)
        self.job = QProcess(self)
        self.job.finished.connect(self.job_done)
        self.job.errorOccurred.connect(self.start_error)

        content = QWidget()
        content.setObjectName("workstation")
        content.setStyleSheet(WORKSTATION_STYLE)
        self.setCentralWidget(content)
        body = QVBoxLayout(content)
        body.setContentsMargins(24, 20, 24, 20)
        body.setSpacing(14)
        card = QFrame()
        card.setObjectName("system")
        card.setStyleSheet("#system { background: rgba(110, 145, 195, 25); border-radius: 12px; }")
        row = QHBoxLayout(card)
        row.setContentsMargins(18, 16, 18, 16)
        row.setSpacing(16)
        mark = label()
        mark.setPixmap(QIcon.fromTheme("adamantium").pixmap(42, 42))
        row.addWidget(mark)
        status = QVBoxLayout()
        self.system = label("Adamantium", 15)
        try:
            info = platform.freedesktop_os_release()
            if info.get("ADAMANTIUM_VERSION"):
                self.system.setText(f'Adamantium {info["ADAMANTIUM_VERSION"]}')
        except OSError:
            pass
        self.message = label()
        self.message.setWordWrap(True)
        status.addWidget(self.system)
        status.addWidget(self.message)
        row.addLayout(status, 1)
        self.review = button("View release", "internet-web-browser", self.show_release)
        row.addWidget(self.review)
        self.check = button("Check again", "view-refresh", self.check_updates)
        row.addWidget(self.check)
        body.addWidget(card)

        title = QHBoxLayout()
        title.addWidget(label("Applications", 16))
        title.addStretch()
        title.addWidget(button("App updates", "system-software-update", self.settings))
        title.addWidget(button("Plasma add-ons", "preferences-desktop", self.addons))
        self.refresh = button("Refresh catalog", "view-refresh", lambda: self.run("refresh"))
        title.addWidget(self.refresh)
        body.addLayout(title)
        self.search = QLineEdit()
        self.search.setObjectName("search")
        self.search.setAccessibleName("Find applications")
        self.search.addAction(QIcon.fromTheme("edit-find"), QLineEdit.ActionPosition.LeadingPosition)
        QShortcut(QKeySequence.StandardKey.Find, self, activated=self.focus_search)
        self.search.setPlaceholderText("Search applications and tools")
        self.search.setClearButtonEnabled(True)
        self.filter_timer = QTimer(self, singleShot=True, interval=135)
        self.filter_timer.timeout.connect(self.filter)
        self.search.textChanged.connect(lambda: self.filter_timer.start())
        body.addWidget(self.search)
        self.listing = QTreeWidget()
        self.listing.setAccessibleName("Applications")
        self.listing.setAlternatingRowColors(True)
        self.listing.setRootIsDecorated(False)
        self.listing.setUniformRowHeights(True)
        self.listing.setHeaderLabels(["Package", "Description", "Version", "Status"])
        self.listing.setColumnWidth(0, 165)
        self.listing.header().setStretchLastSection(False)
        self.listing.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.listing.setStyleSheet("QTreeView::item { padding: 6px 2px; }")
        self.listing.itemSelectionChanged.connect(self.selection)
        self.listing.itemActivated.connect(self.confirm)
        body.addWidget(self.listing, 1)
        self.empty = QFrame()
        self.empty.setObjectName("catalogPrompt")
        self.empty.setStyleSheet("#catalogPrompt { background: palette(base); border-radius: 14px; }")
        prompt = QVBoxLayout(self.empty)
        prompt.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        icon = label()
        icon.setPixmap(self.windowIcon().pixmap(56, 56))
        prompt.addWidget(icon, 0, Qt.AlignmentFlag.AlignHCenter)
        prompt.addWidget(label("Get the application catalog", 14), 0, Qt.AlignmentFlag.AlignHCenter)
        message = label("Connect to the internet, then select Refresh catalog to browse signed FreeBSD packages.")
        message.setWordWrap(True)
        message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        prompt.addWidget(message)
        self.empty.hide()
        body.addWidget(self.empty, 1)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setMaximumHeight(5)
        body.addWidget(self.progress)
        footer = QHBoxLayout()
        self.detail = label()
        self.detail.setWordWrap(True)
        footer.addWidget(self.detail, 1)
        self.install = button("Install…", "download", self.confirm)
        footer.addWidget(self.install)
        body.addLayout(footer)
        if not updates:
            self.search.setFocus()
        self.check_updates()
        self.run("list")

    def focus_search(self):
        self.search.setFocus()
        self.search.selectAll()

    def check_updates(self):
        self.release = None
        self.review.hide()
        self.check.setEnabled(False)
        self.message.setText("Checking for Adamantium releases…")
        self.checker.start(CHECK, [])

    def release_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.message.setText("The Adamantium release checker is unavailable.")
            self.check.setEnabled(True)

    def release_ready(self, code, status):
        self.check.setEnabled(True)
        output = bytes(self.checker.readAllStandardOutput())
        error = bytes(self.checker.readAllStandardError()).decode(errors="replace").strip()
        if code or status != QProcess.ExitStatus.NormalExit:
            self.message.setText("Couldn’t check for releases. Check your connection and try again.")
            self.message.setToolTip(error)
            return
        try:
            data = json.loads(output)
            identity = f'Adamantium {data["version"]}  ·  {data["channel"].title()}'
            update = data["update"]
            if update is not None and not all(isinstance(update[k], str) and update[k] for k in ("version", "url")):
                raise ValueError("Incomplete update")
        except (ValueError, TypeError, KeyError, AttributeError):
            self.message.setText("Couldn’t read release information. Try checking again.")
            return
        self.message.setToolTip("")
        self.system.setText(identity)
        self.release = update
        if self.release:
            self.message.setText(f'Adamantium {self.release["version"]} is available.')
            self.review.show()
        else:
            self.message.setText("No newer Adamantium release on this channel.")

    def show_release(self):
        if self.release:
            QDesktopServices.openUrl(QUrl(self.release["url"]))

    def addons(self):
        if not QProcess.startDetached(KDE, ADDONS)[0]:
            self.detail.setText("KDE Discover could not start.")

    def settings(self):
        if not QProcess.startDetached("/usr/local/bin/desktop-settings", ["--page", "system"])[0]:
            self.detail.setText("Workstation Settings could not start.")

    def filter(self):
        self.listing.clear()
        results = matches(self.catalog, self.search.text())
        for app in results:
            row = QTreeWidgetItem([app["name"], app["comment"], app["version"],
                                   "Installed" if app["installed"] else ""])
            row.setToolTip(1, app["comment"])
            row.setToolTip(0, app["origin"])
            self.listing.addTopLevelItem(row)
        if results:
            self.listing.setCurrentItem(self.listing.topLevelItem(0))
        elif self.catalog:
            self.detail.setText("No matching applications. Try another search or refresh the catalog.")

    def selection(self):
        selected = self.listing.selectedItems()
        app = self.catalog.get(selected[0].text(0)) if selected else None
        self.install.setEnabled(bool(app and not app["installed"] and not self.action))
        if app and not self.action:
            self.detail.setText(f'{app["origin"]}  ·  FreeBSD Ports  ·  {len(self.catalog):,} packages')

    def confirm(self):
        selected = self.listing.selectedItems()
        if not self.install.isEnabled() or not selected:
            return
        name = selected[0].text(0)
        if QMessageBox.question(self, "Install application",
                                f"Install {name} and any new dependencies from signed FreeBSD Ports?",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                QMessageBox.StandardButton.Cancel) == QMessageBox.StandardButton.Yes:
            self.run("install", name)

    def run(self, action, name=""):
        self.action = action
        self.progress.show()
        self.install.setEnabled(False)
        self.refresh.setEnabled(False)
        self.search.setEnabled(action == "list")
        if action == "list":
            self.detail.setText("Opening the application catalog…")
            self.job.start(PORTS, ["list"])
        else:
            self.detail.setText("Refreshing the signed app catalog…" if action == "refresh" else f"Installing {name}…")
            args = ["--disable-internal-agent", PORTS, action] + ([name] if name else [])
            self.job.start("/usr/local/bin/pkexec", args)

    def start_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.job_done(1, QProcess.ExitStatus.CrashExit)

    def job_done(self, code, status):
        output = bytes(self.job.readAllStandardOutput())
        error = bytes(self.job.readAllStandardError()).decode(errors="replace").strip()
        action, self.action = self.action, ""
        self.progress.hide()
        if action == "list" and not code and status == QProcess.ExitStatus.NormalExit:
            try:
                rows = json.loads(output)
                if not isinstance(rows, list) or not rows:
                    raise ValueError("Empty application catalog")
                catalog = {}
                for app in rows:
                    if (not isinstance(app["installed"], bool) or
                            not all(isinstance(app[key], str) for key in ("name", "origin", "comment", "version"))):
                        raise ValueError("Invalid application details")
                    app["search"] = " ".join((app["name"], app["origin"], app["comment"])).casefold()
                    catalog[app["name"]] = app
            except (ValueError, TypeError, KeyError) as exc:
                code, error = 1, str(exc)
        self.search.setEnabled(bool(self.catalog) or (action == "list" and not code))
        self.refresh.setEnabled(True)
        self.selection()
        if code or status != QProcess.ExitStatus.NormalExit:
            if action == "list":
                self.detail.setText("Showing the previous catalog. Refresh to try again." if self.catalog
                                    else "No local catalog available.")
                self.empty.setVisible(not self.catalog)
                self.listing.setVisible(bool(self.catalog))
            elif code == 126:
                self.detail.setText("Authorization cancelled.")
            elif code == 127:
                self.detail.setText("Administrator authorization failed. Check your local Plasma session.")
            else:
                self.detail.setText(error.splitlines()[-1][:220] if error else "Couldn’t complete the request.")
            self.detail.setToolTip(error[-2000:])
            return
        self.detail.setToolTip("")
        if action != "list":
            self.run("list")
            return
        self.empty.hide()
        self.listing.show()
        self.catalog = catalog
        self.filter()
        self.search.setFocus()

    def closeEvent(self, event):
        if self.action in ("install", "refresh"):
            self.detail.setText("Wait for the package operation to finish before closing.")
            event.ignore()
            return
        for job in (self.checker, self.job):
            if job.state() != QProcess.ProcessState.NotRunning:
                job.kill()
                job.waitForFinished(1000)
        super().closeEvent(event)


def main(args):
    # Preserve KDE's add-on browser and appstream: URL handler. Never pass
    # arbitrary command-line options to a package manager.
    if args == ["--addons"] or (args and all(arg.startswith("appstream:") for arg in args)):
        subprocess.Popen([CHECK, "--notify"], start_new_session=True)
        os.execv(KDE, [KDE, *(ADDONS if args == ["--addons"] else args)])
    if args not in ([], ["--updates"], ["--mode", "update"]):
        sys.exit("Open Discover to install applications from the signed Ports catalog.")
    app = QApplication([sys.argv[0]])
    plasma_fallback(app)
    app.setDesktopFileName("org.kde.discover")
    window = Discover(updates=bool(args))
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
