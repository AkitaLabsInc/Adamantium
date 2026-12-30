# SPDX-License-Identifier: BSD-2-Clause
"""Per-account desktop appearance. Preview locally and apply through Plasma."""

import configparser
from dataclasses import dataclass
from pathlib import Path
import re

from PyQt6.QtCore import QProcess, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PyQt6.QtWidgets import (QApplication, QButtonGroup, QFrame, QGridLayout,
                             QHBoxLayout, QLabel, QPushButton, QSizePolicy,
                             QVBoxLayout, QWidget)

import desktoptheme


@dataclass(frozen=True)
class Theme:
    name: str
    package: str
    scheme: str
    mode: str
    description: str
    window: str
    view: str
    button: str
    accent: str
    selection: str

    @property
    def artwork(self):
        share = desktoptheme.PREFIX / "share"
        image = share / "plasma/look-and-feel" / self.package / "contents/previews/preview.png"
        if not image.is_file():
            image = Path(__file__).with_name("appearance") / f"preview-{self.name}.png"
        return image

    @property
    def wallpaper(self):
        return (desktoptheme.PREFIX / "share/wallpapers" / ("Adamantium" + self.name)
                / "contents/images/3840x2160.jpg")


def current_theme(themes):
    config = configparser.ConfigParser(strict=False, interpolation=None, delimiters=("=",))
    try:
        config.read([desktoptheme.PREFIX / "etc/xdg/kdeglobals", *desktoptheme.preferences()],
                    encoding="utf-8")
    except (configparser.Error, UnicodeError, OSError):
        return None
    package = config.get("KDE", "LookAndFeelPackage", fallback="")
    scheme = config.get("General", "ColorScheme", fallback="")
    return next((item for item in themes if item.package == package and item.scheme == scheme), None)


def picture(painter, rect, pixmap, radius):
    painter.save()
    clip = QPainterPath()
    clip.addRoundedRect(rect, radius, radius)
    painter.setClipPath(clip)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    painter.drawPixmap(rect, pixmap, QRectF(pixmap.rect()))
    painter.restore()


class Card(QPushButton):
    def __init__(self, theme):
        super().__init__(theme.name)
        self.theme = theme
        self.active = False
        self.image = QPixmap(str(theme.artwork))
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(120)
        self.setToolTip(f"{theme.name} · {theme.mode}\n{theme.description}")
        self.setAccessibleDescription(self.toolTip())

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = self.palette()
        bounds = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        marked = self.isChecked() or self.hasFocus()
        p.setPen(QPen(pal.link().color(), 2) if marked else Qt.PenStyle.NoPen)
        surface = pal.button().color()
        if self.underMouse():
            surface = surface.lighter(120) if surface.lightness() < 128 else surface.darker(105)
        p.setBrush(surface)
        p.drawRoundedRect(bounds, 12, 12)
        inset = 6
        frame = QRectF(inset, inset, self.width()-2*inset, (self.width()-2*inset)*9/16)
        picture(p, frame, self.image, 8)
        label = QRectF(13, frame.bottom(), self.width()-26, self.height()-frame.bottom()-2)
        p.setPen(pal.buttonText().color())
        font = p.font()
        font.setBold(self.isChecked())
        p.setFont(font)
        p.drawText(label, Qt.AlignmentFlag.AlignVCenter, self.theme.name)
        if self.active:
            p.setPen(pal.link().color())
            p.drawText(label, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "✓")
        if self.hasFocus():
            p.setPen(QPen(pal.link().color(), 1, Qt.PenStyle.DotLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(bounds.adjusted(3, 3, -3, -3), 10, 10)


class Preview(QWidget):
    def __init__(self):
        super().__init__()
        self.image = QPixmap()
        self.setMinimumWidth(170)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def paintEvent(self, event):
        w = min(self.width(), self.height()*16/9)
        h = w*9/16
        picture(QPainter(self), QRectF((self.width()-w)/2, (self.height()-h)/2, w, h), self.image, 11)


class AppearanceGallery(QWidget):
    themeChanged = pyqtSignal()
    busy = False
    previous = None
    selected = None
    columns = 0

    def __init__(self):
        super().__init__()
        self.cards = {}
        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.process.finished.connect(self.finished)
        self.process.errorOccurred.connect(self.error)
        self.timeout = QTimer(self)
        self.timeout.setSingleShot(True)
        self.timeout.timeout.connect(self.process.kill)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        try:
            themes = [Theme(*row) for row in desktoptheme.catalog()]
            if not themes or not all(re.fullmatch(r"org\.adamantium\.desktop(?:\.[a-z]+)?", t.package)
                                     and re.fullmatch("[A-Za-z]+", t.name) for t in themes):
                raise ValueError
        except (OSError, ValueError, TypeError):
            layout.addWidget(QLabel("The desktop theme collection is unavailable."))
            return
        self.active = current_theme(themes)
        self.hero = QFrame()
        self.hero.setObjectName("hardwarePanel")
        header = QHBoxLayout(self.hero)
        header.setContentsMargins(14, 14, 18, 14)
        header.setSpacing(24)
        self.preview = Preview()
        header.addWidget(self.preview, 5)
        info = QVBoxLayout()
        info.setSpacing(6)
        info.addStretch()
        self.title = QLabel()
        font = self.title.font()
        font.setPointSizeF(max(16, font.pointSizeF()+7))
        font.setBold(True)
        self.title.setFont(font)
        info.addWidget(self.title)
        self.description = QLabel()
        self.description.setWordWrap(True)
        info.addWidget(self.description)
        self.swatches = QLabel()
        info.addWidget(self.swatches)
        info.addSpacing(4)
        actions = QHBoxLayout()
        self.apply = QPushButton("Apply theme")
        self.apply.setObjectName("applyTheme")
        self.apply.setStyleSheet("""
            QWidget#workstation QPushButton#applyTheme:enabled {
                background: palette(highlight); color: palette(highlighted-text); font-weight: 600;
            }
            QWidget#workstation QPushButton#applyTheme:focus,
            QWidget#workstation QPushButton#applyTheme:hover { border-color: palette(link); }
        """)
        self.apply.clicked.connect(lambda: self.start(self.selected))
        self.undo = QPushButton("Undo")
        self.undo.clicked.connect(lambda: self.start(self.previous))
        actions.addWidget(self.apply)
        actions.addWidget(self.undo)
        actions.addStretch()
        info.addLayout(actions)
        info.addStretch()
        header.addLayout(info, 5)
        layout.addWidget(self.hero)
        self.grid = QGridLayout()
        self.grid.setSpacing(10)
        self.group = QButtonGroup(self)
        for theme in themes:
            card = Card(theme)
            self.cards[theme.name] = card
            self.group.addButton(card)
            self.grid.addWidget(card)
        self.group.buttonClicked.connect(lambda card: self.select(card.theme))
        layout.addLayout(self.grid)
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setForegroundRole(QPalette.ColorRole.PlaceholderText)
        layout.addWidget(self.message)
        self.select(self.active or themes[0])

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self.cards:
            return
        columns = 4 if self.width() >= 580 else 2
        width = (self.width()-(columns-1)*self.grid.spacing())//columns
        self.preview.setMinimumHeight(min(180, max(120, int((self.width()-52)*.235))))
        for index, card in enumerate(self.cards.values()):
            if columns != self.columns:
                self.grid.removeWidget(card)
                self.grid.addWidget(card, *divmod(index, columns))
            card.setFixedHeight(round((width-12)*9/16)+self.fontMetrics().height()+24)
        self.columns = columns

    def select(self, theme):
        self.selected = theme
        self.title.setText(theme.name)
        self.description.setText(f"{theme.mode} · {theme.description}")
        card = self.cards[theme.name]
        card.setChecked(True)
        self.preview.image = card.image
        self.preview.update()
        colors = QPixmap(134, 24)
        colors.fill(Qt.GlobalColor.transparent)
        painter = QPainter(colors)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QColor(137, 144, 155, 110))
        for i, rgb in enumerate((theme.view, theme.window, theme.button, theme.selection, theme.accent)):
            painter.setBrush(QColor(*map(int, rgb.split(","))))
            painter.drawEllipse(1+i*27, 2, 19, 19)
        painter.end()
        self.swatches.setPixmap(colors)
        for item in self.cards.values():
            item.active = item.theme == self.active
            item.setAccessibleName(item.theme.name + (" (current)" if item.active else ""))
            item.update()
        self.apply.setText("Current theme" if self.active == theme else "Apply theme")
        self.apply.setEnabled(self.active != theme)
        self.undo.setVisible(self.previous is not None)
        if self.previous:
            self.undo.setToolTip("Return to " + self.previous.name)
        self.message.setText("Applies colors and wallpaper. Your panels and shortcuts stay in place.")

    def start(self, theme):
        if self.busy or theme is None:
            return
        if not theme.wallpaper.is_file():
            self.message.setText(f"The {theme.name} wallpaper is missing. Check the Workstation installation.")
            return
        self.select(theme)
        self.busy = True
        self.setEnabled(False)
        self.message.setText(f"Applying {theme.name}…")
        self.run("plasma-apply-lookandfeel", ["-a", theme.package])

    def run(self, program, arguments):
        self.timeout.start(20000)
        self.process.start(str(desktoptheme.PREFIX / "bin" / program), arguments)

    def error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.complete(False)

    def finished(self, code, status):
        ok = status == QProcess.ExitStatus.NormalExit and code == 0
        if ok and self.process.program().endswith("plasma-apply-lookandfeel"):
            # Plasma can keep a previously chosen wallpaper when switching
            # packages. Apply the scene to the current desktops explicitly.
            self.run("plasma-apply-wallpaperimage", [str(self.selected.wallpaper)])
            return
        self.complete(ok)

    def complete(self, ok):
        self.timeout.stop()
        self.busy = False
        self.setEnabled(True)
        actual = current_theme(item.theme for item in self.cards.values())
        if self.active != actual:
            self.previous, self.active = self.active, actual
            desktoptheme.plasma_fallback(QApplication.instance(), refresh=True)
            self.themeChanged.emit()
        self.select(self.selected)
        if not ok or self.active != self.selected:
            self.message.setText(f"Could not finish applying {self.selected.name}. "
                                 "Check your Plasma session and try again.")
            self.apply.setText("Try again")
            self.apply.setEnabled(True)
