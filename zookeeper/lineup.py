"""Paint visible channel rows and fetch each visible logo once per file."""
from PySide6.QtCore import QRect, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import QStyle, QStyledItemDelegate

from zookeeper.theme import LOGO

MAX_BYTES = 4_000_000


def thumbnail(image):
    small = image.scaled(100, 88, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    # Some Plex logos are white on transparent. Choose a contrasting tile once.
    sample = small.toImage().scaled(16, 16, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    pixels = [sample.pixelColor(x, y) for x in range(16) for y in range(16)]
    weight = sum(c.alpha() for c in pixels)
    light = sum(c.lightness() * c.alpha() for c in pixels) > 185 * weight
    return small, light


class Lineup(QStyledItemDelegate):
    def __init__(self, view):
        super().__init__(view)
        self.view = view
        self.network = QNetworkAccessManager(self)
        self.fallback = thumbnail(QPixmap(str(LOGO)))
        self.images = {}
        self.pending = set()

    def reset_logos(self):
        for reply in list(self.pending):
            reply.abort()
        self.images.clear()

    def logo(self, value):
        if not value:
            return self.fallback
        if value in self.images:
            return self.images[value]
        self.images[value] = self.fallback
        url = QUrl(value)
        if url.scheme() in ("http", "https"):
            request = QNetworkRequest(url)
            request.setTransferTimeout(8000)
            request.setMaximumRedirectsAllowed(3)
            reply = self.network.get(request)
            self.pending.add(reply)
            reply.setReadBufferSize(MAX_BYTES + 1)
            reply.readyRead.connect(lambda: reply.abort() if reply.bytesAvailable() > MAX_BYTES else None)
            reply.finished.connect(lambda: self.finish(value, reply))
            QTimer.singleShot(12000, reply, reply.abort)
        else:
            path = (LOGO.parent / value).resolve()
            if path.is_relative_to(LOGO.parent) and path.is_file():
                image = QPixmap(str(path))
                if not image.isNull():
                    self.images[value] = thumbnail(image)
        return self.images[value]

    def finish(self, value, reply):
        self.pending.discard(reply)
        if reply.error() == QNetworkReply.NoError and reply.bytesAvailable() <= MAX_BYTES:
            image = QPixmap()
            if image.loadFromData(reply.readAll()):
                self.images[value] = thumbnail(image)
                self.view.viewport().update()
        reply.deleteLater()

    def sizeHint(self, option, index):
        return QSize(460, 62)

    def paint(self, painter, option, index):
        channel = index.data(Qt.UserRole + 1)
        if not channel:
            return
        painter.save()
        painter.setRenderHint(painter.RenderHint.Antialiasing)
        painter.setRenderHint(painter.RenderHint.SmoothPixmapTransform)
        r = option.rect
        y = r.center().y()
        selected = option.state & QStyle.State_Selected
        hover = option.state & QStyle.State_MouseOver
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#dceee2" if selected else "#fff2d8" if hover else "#fffefa"))
        painter.drawRoundedRect(r.adjusted(0, 1, 0, -1), 8, 8)
        if not selected:
            painter.fillRect(r.left()+10, r.bottom(), r.width()-20, 1, QColor("#eee9dd"))

        def label(rect, text, color, size, bold=False, align=Qt.AlignCenter):
            font = option.font
            font.setPixelSize(size)
            font.setBold(bold)
            painter.setFont(font)
            painter.setPen(QColor(color))
            painter.drawText(rect, align, painter.fontMetrics().elidedText(text, Qt.ElideRight, rect.width()))
            painter.setPen(Qt.NoPen)

        number = str(channel.get("number", ""))
        label(QRect(r.left()+3, y-14, 62, 28), number, "#73552c", 15, True)
        image, light = self.logo(channel.get("logo"))
        if light:
            painter.setBrush(QColor("#24493f"))
            painter.drawRoundedRect(QRect(r.left()+63, y-22, 60, 44), 8, 8)
        target = QRect(0, 0, image.width()//2, image.height()//2)
        target.moveCenter(QRect(r.left()+68, y-22, 50, 44).center())
        painter.drawPixmap(target, image)

        source = channel.get("source", "")
        badge, ink, fill = {
            "youtube": ("YouTube", "#90372d", "#fce5df"),
            "ozolio": ("Ozolio", "#235970", "#dceef4"),
            "hls": ("HLS", "#65502a", "#faedca"),
        }.get(source, (str(source), "#484848", "#eeeeee"))
        box = QRect(r.right()-200, y-12, 82, 25)
        painter.setBrush(QColor(fill))
        painter.drawRoundedRect(box, 12, 12)
        label(box, badge, ink, 12, True)
        enabled = channel.get("enabled", True)
        painter.setBrush(QColor("#328159" if enabled else "#969b97"))
        painter.drawEllipse(r.right()-98, y-4, 9, 9)
        label(QRect(r.right()-81, y-13, 80, 26), "Enabled" if enabled else "Disabled",
              "#23593d" if enabled else "#616861", 13, False, Qt.AlignLeft | Qt.AlignVCenter)
        label(QRect(r.left()+134, y-14, r.width()-344, 28), str(channel.get("name", "")),
              "#203c31" if enabled else "#616861", 15, True, Qt.AlignLeft | Qt.AlignVCenter)
        painter.restore()
