// SPDX-License-Identifier: BSD-2-Clause
// Render the gallery miniatures in desktop/appearance after rebuilding the
// wallpapers. c++ -std=c++17 theme-preview.cc $(pkg-config --cflags --libs
// Qt6Gui Qt6Svg) -o preview && QT_QPA_PLATFORM=offscreen ./preview
#include <QFile>
#include <QGuiApplication>
#include <QImageReader>
#include <QPainter>
#include <QSvgRenderer>

static QColor
rgb(const QByteArray &values)
{
    const auto c = values.split(',');
    return QColor(c[0].toInt(), c[1].toInt(), c[2].toInt());
}

int
main(int argc, char **argv)
{
    QGuiApplication app(argc, argv);
    QFile catalog("themes");
    if (!catalog.open(QFile::ReadOnly))
        return 1;
    while (!catalog.atEnd()) {
        const auto fields = catalog.readLine().trimmed().split('|');
        if (fields.size() != 10)
            return 1;
        const auto scene = QString::fromUtf8(fields[0]);
        const auto window = rgb(fields[5]), view = rgb(fields[6]), accent = rgb(fields[8]);
        const auto text = fields[3] == "Dark" ? QColor("#eff5ff") : QColor("#1a2131");
        QImageReader wall("Adamantium" + scene + "-3840x2160.jpg");
        wall.setScaledSize(QSize(960, 540));
        QImage desktop = wall.read();
        if (desktop.isNull())
            return 1;
        QPainter painter(&desktop);
        painter.setRenderHint(QPainter::Antialiasing);
        painter.setPen(Qt::NoPen);
        auto rect = [&](int x, int y, int w, int h, int r, QColor color, int alpha=255) {
            color.setAlpha(alpha);
            painter.setBrush(color);
            painter.drawRoundedRect(QRectF(x, y, w, h), r, r);
        };
        auto icon = [&](const QString &file, int x, int y, int size) {
            QSvgRenderer svg(file + ".svg");
            if (!svg.isValid())
                qFatal("Missing desktop icon");
            svg.render(&painter, QRectF(x, y, size, size));
        };
        rect(0, 0, 960, 25, 0, window, 225);
        icon("adamantium", 12, 3, 19);
        for (int x : {45, 98, 151, 866, 913})
            rect(x, 10, 34, 5, 2, text, 145);

        // Two surfaces, the active row, and the three window controls.
        for (int r=24; r>0; --r)
            rect(100-r, 154-r, 390+2*r, 245+2*r, 15+r, Qt::black, 3);
        rect(100, 144, 390, 245, 15, window);
        rect(224, 174, 256, 205, 8, view);
        int left=114;
        for (auto c : {"#ff6258", "#ffbd44", "#34c759"}) {
            rect(left, 155, 10, 10, 5, QColor(c));
            left+=17;
        }
        rect(110, 188, 104, 28, 7, rgb(fields[9]));
        for (int i=0; i<4; ++i) {
            rect(122, 199+i*38, 68-i*5, 6, 3, i ? text : QColor(Qt::white), i ? 115 : 218);
            rect(242, 194+i*46, 30, 30, 8, accent, 230-i*40);
            rect(286, 197+i*46, 96+i*9, 7, 3, text, 173);
            rect(286, 212+i*46, 58+i*7, 5, 2, text, 90);
        }
        rect(382, 478, 196, 51, 15, window, 218);
        left=391;
        for (auto name : {"org.kde.dolphin", "utilities-terminal", "adamantium-vm", "plasmadiscover"}) {
            icon(name, left, 483, 41);
            left+=46;
        }
        painter.end();
        if (!desktop.scaled(640, 360, Qt::IgnoreAspectRatio, Qt::SmoothTransformation)
                .save("preview-" + scene + ".png"))
            return 1;
    }
}
