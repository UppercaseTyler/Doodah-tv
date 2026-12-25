"""Doodah's desktop colours and illustrated masthead."""
from pathlib import Path

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPen, QPainterPath, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

LOGO = Path(__file__).resolve().parents[1] / "assets/logos/doodah-logo.png"


class Masthead(QWidget):
    def __init__(self, title="Zookeeper", compact=False):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(13, 8, 16, 8)
        row.setSpacing(13)
        size = 48 if compact else 76
        self.setFixedHeight(78 if compact else 108)
        logo = QLabel()
        logo.setPixmap(QPixmap(str(LOGO)).scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        row.addWidget(logo)
        words = QVBoxLayout()
        words.setSpacing(0)
        words.addStretch()
        brand = QLabel("DOODAH TV" if not compact else "DOODAH  /  ZOOKEEPER")
        brand.setStyleSheet("color:#794217; font-size:11px; letter-spacing:2px; font-weight:700")
        words.addWidget(brand)
        heading = QLabel(title)
        heading.setStyleSheet(f"font-size:{22 if compact else 32}px; font-weight:700; color:#303e2c")
        words.addWidget(heading)
        words.addStretch()
        row.addLayout(words)
        row.addStretch()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        bounds = QPainterPath()
        bounds.addRoundedRect(QRectF(self.rect()), 14, 14)
        painter.fillPath(bounds, QColor("#ffe2a1"))
        painter.setClipPath(bounds)
        painter.translate(self.width(), 0)
        scale = min(self.height() / 92, max(0, self.width() - 280) / 315)
        if not scale:
            return
        painter.scale(scale, self.height() / 92)
        # Shared edges form a continuous network of pale lines between patches.
        painter.setPen(QPen(QColor("#fff0cb"), 4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        for color, points in (
            ("#ac5423", [(-310,-10),(-236,-10),(-229,17),(-260,43),(-310,30)]),
            ("#943d1a", [(-236,-10),(-175,-10),(-169,24),(-198,42),(-229,17)]),
            ("#bc6026", [(-175,-10),(-116,-10),(-111,14),(-137,36),(-169,24)]),
            ("#9c431b", [(-116,-10),(-61,-10),(-53,22),(-78,46),(-111,14)]),
            ("#b55421", [(-61,-10),(12,-10),(12,26),(-22,37),(-53,22)]),
            ("#b95e22", [(-310,30),(-260,43),(-249,78),(-283,115),(-310,115)]),
            ("#9e461e", [(-260,43),(-229,17),(-198,42),(-204,73),(-249,78)]),
            ("#b75522", [(-198,42),(-169,24),(-137,36),(-143,70),(-176,86),(-204,73)]),
            ("#913b19", [(-137,36),(-111,14),(-78,46),(-87,76),(-116,88),(-143,70)]),
            ("#b95b24", [(-78,46),(-53,22),(-22,37),(-27,69),(-57,84),(-87,76)]),
            ("#923d19", [(-22,37),(12,26),(12,89),(-27,69)]),
            ("#ac4c20", [(-283,115),(-249,78),(-204,73),(-176,86),(-185,115)]),
            ("#994019", [(-185,115),(-176,86),(-143,70),(-116,88),(-108,115)]),
            ("#b85221", [(-108,115),(-116,88),(-87,76),(-57,84),(-49,115)]),
            ("#a3471b", [(-49,115),(-57,84),(-27,69),(12,89),(12,115)]),
        ):
            patch = QPainterPath()
            patch.moveTo(*points[0])
            for point in points[1:]:
                patch.lineTo(*point)
            patch.closeSubpath()
            painter.setBrush(QColor(color))
            painter.drawPath(patch)

        fade = QLinearGradient(-304, 0, -95, 0)
        fade.setColorAt(0, QColor("#ffe2a1"))
        fade.setColorAt(1, QColor("#00ffe2a1"))
        painter.fillRect(QRectF(-315, -5, 320, 120), fade)


def apply_theme(app):
    app.setStyle("Fusion")
    app.setPalette(app.style().standardPalette())
    app.setWindowIcon(QIcon(str(LOGO)))
    app.setStyleSheet("""
        QWidget { color:#303d32; font-size:14px; }
        QDialog, QWidget#main { background:#fffaf0; }
        QLabel, QCheckBox { background:transparent; }
        QPushButton, QTabBar::tab {
            background:#fffdf8; border:1px solid #d8ceb9; border-radius:7px;
            font-weight:600; padding:8px 13px;
        }
        QPushButton:hover, QTabBar::tab:hover { background:#ffedc5; }
        QPushButton#primary, QTabBar::tab:selected {
            background:#295746; color:white; border-color:#295746;
        }
        QPushButton#primary:hover { background:#376e58; }
        QPushButton#accent { background:#ffc65d; color:#452b12; border-color:#eab048; }
        QPushButton#accent:hover { background:#ffd785; }
        QPushButton#remove { color:#943e26; }
        QPushButton:disabled { color:#877e71; background:#eee8db; }
        QLineEdit, QComboBox, QListWidget, QPlainTextEdit, QTabWidget::pane {
            background:#fffefa; border:1px solid #d8ceb9; border-radius:8px;
            padding:7px; selection-background-color:#295746; selection-color:white;
        }
        QComboBox QLineEdit { padding:0; border:0; }
        QComboBox QAbstractItemView { background:#fffefa; color:#303d32; }
        QTabBar::tab { margin:0 5px 7px 0; padding:8px 20px; }
        QListWidget::item { padding:10px; border-radius:6px; }
        QListWidget::item:hover { background:#fff0cc; }
        QListWidget::item:selected { background:#d8ebde; color:#174635; }
        QLineEdit:focus, QComboBox:focus, QPushButton:focus { border:1px solid #b56718; }
        QLabel#note { color:#526450; font-size:13px; }
    """)
