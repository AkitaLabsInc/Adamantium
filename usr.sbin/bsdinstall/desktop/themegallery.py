# SPDX-License-Identifier: BSD-2-Clause
"""Per-account desktop appearance. Preview locally and apply through Plasma."""

import configparser
from dataclasses import dataclass
from pathlib import Path
import re
import shutil

from PyQt6.QtCore import QProcess, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtDBus import QDBusConnection, QDBusMessage, QDBusPendingCallWatcher, QDBusPendingReply
from PyQt6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PyQt6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QComboBox,
                             QDialog, QFrame, QGridLayout, QHBoxLayout, QHeaderView,
                             QLabel, QLineEdit, QMenu, QPushButton, QSizePolicy,
                             QStyle, QStyledItemDelegate, QTableWidget,
                             QTableWidgetItem, QVBoxLayout, QWidget)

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
    scene: str = ""

    @property
    def artwork(self):
        share = desktoptheme.PREFIX / "share"
        image = share / "plasma/look-and-feel" / self.package / "contents/previews/preview.png"
        if not image.is_file():
            image = Path(__file__).with_name("appearance") / f"preview-{self.name}.png"
        return image

    @property
    def wallpaper(self):
        return (desktoptheme.PREFIX / "share/wallpapers" / ("Adamantium" + (self.scene or self.name))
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


@dataclass(frozen=True)
class IconStyle:
    name: str
    description: str
    themes: tuple

    def package(self, light):
        family = "" if self.name == "Studio" else self.name
        return "Adamantium" + family + ("Light" if light else "")

    def directory(self, light):
        return desktoptheme.PREFIX / "share/icons" / self.package(light)

    def samples(self, light):
        apps = self.directory(light) / "scalable/apps"
        if (apps / "falkon.svg").is_file():
            names = ("org.kde.dolphin", "falkon", "utilities-terminal", "akita-wais", "spotify",
                     "adamantium-vm", "github", "chatgpt", "blender", "preferences-system")
        else:
            names = ("org.kde.dolphin", "utilities-terminal", "adamantium-vm", "plasmadiscover",
                     "preferences-system", "utilities-system-monitor", "adamantium-appearance",
                     "accessories-calculator", "multimedia-audio-player", "image-viewer")
        return [QIcon(str(apps / (name + ".svg"))) for name in names]


def icon_styles():
    path = desktoptheme.PREFIX / "share/adamantium/icon-styles"
    if not path.is_file():
        path = Path(__file__).with_name("appearance") / "icon-styles"
    styles = []
    for line in path.read_text(encoding="utf-8").splitlines():
        name, description, scenes = line.split("|")
        if not re.fullmatch("[A-Za-z]+", name):
            raise ValueError("Invalid icon family")
        styles.append(IconStyle(name, description, tuple(scenes.split())))
    return styles


def current_icons():
    config = configparser.ConfigParser(strict=False, interpolation=None, delimiters=("=",))
    try:
        config.read([desktoptheme.PREFIX / "etc/xdg/kdeglobals", *desktoptheme.preferences()],
                    encoding="utf-8")
        return config.get("Icons", "Theme", fallback="")
    except (configparser.Error, UnicodeError, OSError):
        return ""


class IconRow(QPushButton):
    """A real button so the preview also works with Tab, arrows and Space."""
    def __init__(self, style):
        super().__init__(style.name)
        self.family = style
        self.samples = []
        self.active = False
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleDescription(style.description)
        self.setToolTip(style.description)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(max(60, self.fontMetrics().height()*2 + 20))

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = self.palette()
        area = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        p.setBrush(pal.base() if self.underMouse() else pal.button())
        p.setPen(QPen(pal.link().color(), 2) if self.isChecked() else Qt.PenStyle.NoPen)
        p.drawRoundedRect(area, 12, 12)
        if self.hasFocus():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(pal.link().color(), 1, Qt.PenStyle.DotLine))
            p.drawRoundedRect(area.adjusted(4, 4, -4, -4), 9, 9)
        p.setPen(pal.buttonText().color())
        font = p.font()
        font.setBold(True)
        p.setFont(font)
        h = self.fontMetrics().height()
        y = (self.height()-2*h-2)//2
        p.drawText(18, y, 195, h, Qt.AlignmentFlag.AlignVCenter, self.family.name)
        p.setFont(self.font())
        p.setPen(pal.placeholderText().color())
        p.drawText(18, y+h+2, 220, h, Qt.AlignmentFlag.AlignVCenter, self.family.description)
        if self.active:
            p.setPen(pal.link().color())
            p.drawText(self.width()-34, 0, 24, self.height(), Qt.AlignmentFlag.AlignVCenter, "✓")
        count = min(len(self.samples), max(0, (self.width()-262)//44))
        left = self.width()-46-count*44
        for i, icon in enumerate(self.samples[:count]):
            icon.paint(p, left+44*i, (self.height()-32)//2, 32, 32)


class AppIconDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        if not index.column():
            return super().paint(painter, option, index)
        # Keep the artwork centered and in normal mode even on the selected row.
        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(option.rect, option.palette.base())
            tint = option.palette.highlight().color()
            tint.setAlpha(36)
            painter.fillRect(option.rect, tint)
        rect = QStyle.alignedRect(option.direction, Qt.AlignmentFlag.AlignCenter,
                                  option.decorationSize, option.rect)
        index.data(Qt.ItemDataRole.DecorationRole).paint(painter, rect)


class AppIconBrowser(QDialog):
    """Compare installed artwork without applying an icon theme or launching apps."""
    def __init__(self, catalog, styles, light, parent=None):
        super().__init__(parent)
        self.setWindowTitle("App icons")
        self.resize(780, 580)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 16)
        layout.setSpacing(12)
        filters = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setObjectName("search")
        self.search.setPlaceholderText("Find an app or launcher icon…")
        self.search.setAccessibleName("Search app icons")
        self.search.setClearButtonEnabled(True)
        self.category = QComboBox()
        self.category.setAccessibleName("Icon category")
        self.category.addItem("All categories")
        self.category.addItems(sorted({group for _, _, group in catalog}))
        filters.addWidget(self.search, 1)
        filters.addWidget(self.category)
        layout.addLayout(filters)

        self.catalog = catalog
        self.table = table = QTableWidget(len(catalog), 1 + len(styles))
        table.setAccessibleName("App icons by style")
        table.setItemDelegate(AppIconDelegate(table))
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        table.setShowGrid(False)
        table.setAlternatingRowColors(True)
        table.setIconSize(QSize(40, 40))
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(54)
        table.setHorizontalHeaderLabels(["Application"] + [s.name for s in styles])
        header = table.horizontalHeader()
        header.setMinimumSectionSize(62)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        paths = [s.directory(light) / "scalable/apps" for s in styles]
        for row, (names, title, group) in enumerate(catalog):
            label = QTableWidgetItem(title)
            label.setToolTip(group + "\n" + names)
            table.setItem(row, 0, label)
            filename = names.split()[0] + ".svg"
            for col, path in enumerate(paths, 1):
                icon = QIcon(str(path / filename))
                item = QTableWidgetItem(icon, "")
                item.setToolTip(title + " · " + styles[col - 1].name)
                item.setData(Qt.ItemDataRole.AccessibleTextRole, item.toolTip())
                table.setItem(row, col, item)
        layout.addWidget(table)

        footer = QHBoxLayout()
        self.count = QLabel()
        self.name = QLabel()
        self.name.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.copy = QPushButton("Copy icon name")
        self.copy.clicked.connect(lambda: QApplication.clipboard().setText(self.name.text()))
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        for button in (self.copy, close):
            button.setAutoDefault(False)
        footer.addWidget(self.count)
        footer.addStretch()
        footer.addWidget(self.name)
        footer.addWidget(self.copy)
        footer.addWidget(close)
        layout.addLayout(footer)
        self.search.textChanged.connect(self.filter_rows)
        self.category.currentIndexChanged.connect(self.filter_rows)
        table.currentCellChanged.connect(self.selection_changed)
        self.filter_rows()

    def filter_rows(self):
        query = self.search.text().casefold().strip()
        group = self.category.currentText() if self.category.currentIndex() else ""
        visible = []
        for row, (names, title, category) in enumerate(self.catalog):
            show = (not group or group == category) and query in (title + " " + names).casefold()
            self.table.setRowHidden(row, not show)
            if show:
                visible.append(row)
        self.count.setText(f"{len(visible)} of {len(self.catalog)} apps" if visible else "No matching icons")
        self.table.setCurrentCell(visible[0] if visible else -1, 0)
        self.table.scrollToTop()

    def selection_changed(self, row):
        self.copy.setEnabled(row >= 0)
        self.name.setText(self.catalog[row][0].split()[0] if row >= 0 else "")


class IconGallery(QWidget):
    applyRequested = pyqtSignal(object)

    def __init__(self, styles):
        super().__init__()
        self.active = self.previous = self.selected = None
        self.rows = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        header = QFrame()
        header.setObjectName("hardwarePanel")
        top = QHBoxLayout(header)
        top.setContentsMargins(16, 14, 16, 14)
        self.samples = []
        for index in range(5):
            sample = QLabel()
            sample.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.samples.append(sample)
            top.addWidget(sample)
        top.addStretch()
        self.apply = QPushButton("Apply icons")
        self.apply.setObjectName("applyTheme")
        self.apply.clicked.connect(lambda: self.applyRequested.emit(self.selected))
        self.undo = QPushButton("Undo")
        self.undo.clicked.connect(lambda: self.applyRequested.emit(self.previous))
        top.addWidget(self.apply)
        top.addWidget(self.undo)
        layout.addWidget(header)
        layout.addSpacing(6)
        self.group = QButtonGroup(self)
        for style in styles:
            row = IconRow(style)
            self.rows[style.name] = row
            self.group.addButton(row)
            layout.addWidget(row)
        self.group.buttonClicked.connect(lambda row: self.select(row.family))
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setForegroundRole(QPalette.ColorRole.PlaceholderText)
        footer = QHBoxLayout()
        footer.addWidget(self.message, 1)
        self.browse = QPushButton("Browse app icons…")
        self.browse.clicked.connect(self.browse_icons)
        self.browse.setVisible((desktoptheme.PREFIX / "share/adamantium/app-icons").is_file())
        footer.addWidget(self.browse)
        layout.addLayout(footer)

    def browse_icons(self):
        path = desktoptheme.PREFIX / "share/adamantium/app-icons"
        try:
            catalog = []
            for line in path.read_text(encoding="utf-8").splitlines():
                names, title, group = line.split("|")
                if not title or not group or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._ -]*", names):
                    raise ValueError
                catalog.append((names, title, group))
            if not catalog:
                raise ValueError
        except (OSError, ValueError):
            self.message.setText("The app icon catalog is unavailable.")
            return
        dialog = AppIconBrowser(catalog, [row.family for row in self.rows.values()], self.light, self)
        dialog.exec()
        dialog.deleteLater()

    def sync(self, theme):
        self.light = (theme.mode == "Light" if theme else
                      self.palette().window().color().lightness() >= 128)
        package = current_icons()
        self.active = None
        for row in self.rows.values():
            row.samples = row.family.samples(self.light)
            row.active = package == row.family.package(self.light)
            if row.active:
                self.active = row.family
            row.setAccessibleName(row.family.name + (" (current)" if row.active else ""))
            row.update()
        self.select(self.active or next(iter(self.rows.values())).family)

    def select(self, style):
        self.selected = style
        row = self.rows[style.name]
        row.setChecked(True)
        self.apply.setEnabled(style != self.active)
        self.apply.setText("Current icons" if style == self.active else "Apply icons")
        self.undo.setVisible(self.previous is not None)
        if self.previous:
            self.undo.setToolTip("Return to " + self.previous.name)
        self.message.setText("Changes icons only. Applying a desktop theme loads its matching icons.")
        self.update_samples()

    def update_samples(self):
        if not self.selected:
            return
        size = min(64, max(28, (self.width()-290)//5))
        for label, icon in zip(self.samples, self.rows[self.selected.name].samples):
            label.setPixmap(icon.pixmap(QSize(size, size), self.devicePixelRatioF()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_samples()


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
        # Two rows of five previews fit alongside the Settings sidebar.
        caption = self.fontMetrics().height() + 12
        w = min(self.width()-12, (self.height()-caption-6)*16/9)
        frame = QRectF((self.width()-w)/2, 6, w, w*9/16)
        picture(p, frame, self.image, 8)
        label = QRectF(10, self.height()-caption-1, self.width()-20, caption)
        p.setPen(pal.buttonText().color())
        font = p.font()
        font.setBold(True)
        p.setFont(font)
        align = Qt.AlignmentFlag.AlignVCenter
        room = label.width() - p.fontMetrics().horizontalAdvance(self.theme.name) - 6
        p.drawText(label, align | Qt.AlignmentFlag.AlignLeft, self.theme.name)
        p.setFont(self.font())
        p.setPen(pal.link().color() if self.active else pal.placeholderText().color())
        detail = "Default" if self.theme.name == "Original" else self.theme.mode
        if self.active:
            detail = "✓ In use" if p.fontMetrics().horizontalAdvance("✓ In use") <= room else "✓"
        if p.fontMetrics().horizontalAdvance(detail) <= room:
            p.drawText(label, align | Qt.AlignmentFlag.AlignRight, detail)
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

    def __init__(self, launch=None):
        super().__init__()
        self.cards = {}
        self.tools = None
        self.icons = None
        self.previous_icons = None
        self.restoring_icons = None
        self.changing_icons = False
        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.process.finished.connect(self.finished)
        self.process.errorOccurred.connect(self.error)
        self.timeout = QTimer(self)
        self.timeout.setSingleShot(True)
        self.timeout.timeout.connect(self.process.kill)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        try:
            themes = [Theme(*row) for row in desktoptheme.catalog()]
            styles = icon_styles()
            if sorted(t.name for t in themes) != sorted(name for style in styles for name in style.themes):
                raise ValueError
            if not themes or not all(re.fullmatch(r"org\.adamantium\.desktop(?:\.[a-z]+)?", t.package)
                                     and re.fullmatch("[A-Za-z]+", t.name)
                                     and re.fullmatch("[A-Za-z]+", t.scene or t.name) for t in themes):
                raise ValueError
        except (OSError, ValueError, TypeError):
            layout.addWidget(QLabel("The desktop theme collection is unavailable."))
            return
        self.active = current_theme(themes)
        tabs = QHBoxLayout()
        tabs.setSpacing(4)
        self.switch = QButtonGroup(self)
        self.themes_tab = QPushButton("Themes")
        self.icons_tab = QPushButton("Icons")
        for tab in (self.themes_tab, self.icons_tab):
            tab.setCheckable(True)
            tab.setCursor(Qt.CursorShape.PointingHandCursor)
            tab.setMinimumWidth(96)
            tab.setStyleSheet("""
                QWidget#workstation QPushButton:checked {
                    background: palette(highlight); color: palette(highlighted-text); font-weight: 600;
                }
            """)
            self.switch.addButton(tab)
            tabs.addWidget(tab)
        self.themes_tab.setChecked(True)
        self.themes_tab.clicked.connect(lambda: self.show_icons(False))
        self.icons_tab.clicked.connect(lambda: self.show_icons(True))
        tabs.addStretch()
        self.summary = QLabel()
        self.summary.setForegroundRole(QPalette.ColorRole.PlaceholderText)
        tabs.addWidget(self.summary)
        if launch:
            menu = QMenu(self)
            if shutil.which("plasmathemeexplorer"):
                menu.addAction("Plasma Theme Explorer").triggered.connect(
                    lambda: launch("plasmathemeexplorer", "--theme", "adamantium"))
            if shutil.which("lookandfeelexplorer"):
                # Inspect the preview without applying it or changing the user's layout.
                menu.addAction("Plasma Global Theme Explorer").triggered.connect(
                    lambda: launch("lookandfeelexplorer", "--lookandfeel", self.selected.package))
            if shutil.which("iconexplorer"):
                menu.addAction("Icon Explorer").triggered.connect(lambda: launch("iconexplorer"))
            if not menu.isEmpty():
                self.tools = QPushButton("Tools")
                self.tools.setMenu(menu)
                self.tools.setToolTip("Inspect Plasma styles, global themes and icons")
                tabs.addSpacing(8)
                tabs.addWidget(self.tools)
        layout.addLayout(tabs)
        self.icons = IconGallery(styles)
        self.icons.sync(self.active)
        self.icons.applyRequested.connect(self.start_icons)
        self.icons.hide()
        layout.addWidget(self.icons)
        self.hero = QFrame()
        self.hero.setObjectName("hardwarePanel")
        header = QHBoxLayout(self.hero)
        header.setContentsMargins(14, 10, 18, 10)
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
        self.icons.apply.setStyleSheet(self.apply.styleSheet())
        self.apply.clicked.connect(lambda: self.start(self.selected))
        self.undo = QPushButton("Undo")
        self.undo.clicked.connect(lambda: self.start(self.previous, self.previous_icons))
        actions.addWidget(self.apply)
        actions.addWidget(self.undo)
        actions.addStretch()
        info.addLayout(actions)
        info.addStretch()
        header.addLayout(info, 5)
        layout.addWidget(self.hero)
        self.grid = QGridLayout()
        self.grid.setSpacing(7)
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
        columns = min(5, max(1, (self.width()+self.grid.spacing())//(132+self.grid.spacing())))
        width = (self.width()-(columns-1)*self.grid.spacing())//columns
        self.summary.setVisible(self.width() >= 465 + (self.tools.sizeHint().width() + 16 if self.tools else 0))
        self.preview.setMinimumHeight(min(172, max(112, int((self.width()-52)*.202))))
        for index, card in enumerate(self.cards.values()):
            if columns != self.columns:
                self.grid.removeWidget(card)
                self.grid.addWidget(card, *divmod(index, columns))
            card.setFixedHeight(min(106, round((width-12)*9/16))+card.fontMetrics().height()+18)
        self.columns = columns

    def show_icons(self, visible):
        if not self.icons or self.busy:
            return
        self.icons.setVisible(visible)
        self.icons_tab.setChecked(visible)
        self.themes_tab.setChecked(not visible)
        for item in (self.hero, self.message, *self.cards.values()):
            item.setVisible(not visible)
        if visible:
            self.icons.sync(self.active)
            self.update_summary()

    def update_summary(self):
        self.summary.setText("  ·  ".join(s for s in (
            self.active.name if self.active else "",
            self.icons.active.name + " icons" if self.icons.active else "") if s))

    def start_icons(self, style):
        if self.busy or not style:
            return
        panel = self.icons
        if not (style.directory(panel.light) / "index.theme").is_file():
            panel.message.setText("This icon set is missing. Check the Workstation installation.")
            return
        panel.select(style)
        self.busy = self.changing_icons = True
        self.setEnabled(False)
        panel.message.setText(f"Applying {style.name} icons…")
        self.change_icons(style.package(panel.light))

    def change_icons(self, package):
        self.timeout.start(20000)
        self.process.start(str(desktoptheme.PREFIX / "lib/libexec/plasma-changeicons"), [package])

    def refresh_icons(self):
        # On Plasma LTS the icon loader updates applications, but the running
        # shell keeps old textures until its applets are refreshed. Ask Plasma
        # to reload its current configuration without resetting the layout.
        self.timeout.stop()
        msg = QDBusMessage.createMethodCall("org.kde.plasmashell", "/PlasmaShell",
                                             "org.kde.PlasmaShell", "refreshCurrentShell")
        call = QDBusConnection.sessionBus().asyncCall(msg, 12000)
        watcher = QDBusPendingCallWatcher(call, self)
        label = self.icons.message if self.changing_icons else self.message
        label.setText("Refreshing the top bar and dock…")

        def done(reply):
            error = QDBusPendingReply(reply).isError()
            reply.deleteLater()
            self.complete(True)
            if error:
                label.setText("Icons saved. If a panel still shows the previous icons, sign out and back in.")

        watcher.finished.connect(done)

    def select(self, theme):
        self.selected = theme
        self.title.setText(theme.name)
        kind = "Default" if theme.name == "Original" else theme.mode
        self.description.setText(f"{kind} · {theme.description}")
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
        self.update_summary()
        family = next(row.family.name for row in self.icons.rows.values() if theme.name in row.family.themes)
        self.message.setText(f"Includes {family} icons. Your panels and shortcuts stay in place.")

    def start(self, theme, restore_icons=None):
        if self.busy or theme is None:
            return
        if not theme.wallpaper.is_file():
            self.message.setText(f"The {theme.name} wallpaper is missing. Check the Workstation installation.")
            return
        self.select(theme)
        self.restoring_icons = restore_icons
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
        if (ok and self.restoring_icons and self.process.program().endswith("plasma-apply-wallpaperimage")
                and current_icons() != self.restoring_icons.package(self.selected.mode == "Light")):
            self.change_icons(self.restoring_icons.package(self.selected.mode == "Light"))
            return
        if ok and self.process.program().endswith("plasma-changeicons"):
            self.refresh_icons()
            return
        self.complete(ok)

    def complete(self, ok):
        self.timeout.stop()
        self.busy = False
        self.setEnabled(True)
        restore = self.restoring_icons
        self.restoring_icons = None
        if self.changing_icons:
            self.changing_icons = False
            panel = self.icons
            before, wanted = panel.active, panel.selected
            panel.sync(self.active)
            if panel.active != before:
                panel.previous = before
                if panel.active:
                    QIcon.setThemeName(panel.active.package(panel.light))
                self.themeChanged.emit()
                self.update_summary()
            panel.select(wanted)
            if not ok or panel.active != wanted:
                panel.message.setText("Could not apply these icons. Check your Plasma session and try again.")
            return
        actual = current_theme(item.theme for item in self.cards.values())
        if self.active != actual:
            self.previous, self.active = self.active, actual
            self.previous_icons = self.icons.active
            self.icons.previous = None
            self.icons.sync(actual)
            desktoptheme.plasma_fallback(QApplication.instance(), refresh=True)
            self.themeChanged.emit()
        self.select(self.selected)
        if not ok or self.active != self.selected or (restore and self.icons.active != restore):
            self.message.setText(f"Could not finish applying {self.selected.name}. "
                                 "Check your Plasma session and try again.")
            self.apply.setText("Try again")
            self.apply.setEnabled(True)
