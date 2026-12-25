"""Local preview of the next guide generated from unsaved editor fields."""
from datetime import datetime
from html import escape
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QComboBox, QTextBrowser

import guide


class GuidePreview(QTextBrowser):
    def __init__(self, fields):
        super().__init__()
        self.fields = fields
        self.setMinimumHeight(178)
        self.setStyleSheet("background:#fffaf0; border:1px solid #eadfc8; border-radius:9px; padding:5px")
        self.clock = QTimer(self)
        self.clock.setSingleShot(True)
        self.clock.timeout.connect(self.update_preview)
        for key in ("name", "number", "guide_style", "dayparts_name", "dayparts_theme", "timezone"):
            widget = fields[key]
            signal = widget.currentTextChanged if isinstance(widget, QComboBox) else widget.textChanged
            signal.connect(self.update_preview)

    def showEvent(self, event):
        super().showEvent(event)
        self.update_preview()

    def hideEvent(self, event):
        self.clock.stop()
        super().hideEvent(event)

    def update_preview(self):
        if not self.isVisible():
            return
        self.clock.stop()
        channel = {key: (field.currentText() if isinstance(field, QComboBox) else field.text()).strip()
                   for key, field in self.fields.items()}
        dayparts = channel["guide_style"] == "dayparts"
        zone = (channel["timezone"] if dayparts else "") or guide.DEFAULT_TIMEZONE
        try:
            now = datetime.now(ZoneInfo(zone))
        except (ZoneInfoNotFoundError, ValueError, OSError):
            self.setPlainText("Choose a valid camera timezone to preview Dayparts.")
            return
        if not channel["name"] and not (dayparts and channel["dayparts_name"]):
            self.setPlainText("Enter a channel name to preview programme titles.")
            return
        try:
            channel["number"] = int(channel["number"])
        except ValueError:
            self.setPlainText("Enter a channel number to preview the guide.")
            return
        generate = guide.generate_dayparts_programmes if dayparts else guide.generate_simple_programmes
        upcoming = [p for p in generate(channel) if p["stop"] > now][:4]
        rows = []
        for i, programme in enumerate(upcoming):
            start, stop = programme["start"], programme["stop"]
            day = "Now" if not i else ("Today" if start.date() == now.date() else "Tomorrow")
            shade = "#dceee2" if not i else "#fffaf0"
            title = escape(programme["title"])
            rows.append(f'<tr bgcolor="{shade}"><td width="19%"><b>{day}</b></td>'
                        f'<td width="26%">{start:%H:%M} – {stop:%H:%M}</td>'
                        f'<td>{title}</td></tr>')
        self.setHtml('<table width="100%" cellspacing="0" cellpadding="6">'
                     '<tr><td colspan="3"><b>Guide preview</b> &nbsp; · &nbsp; '
                     f'{escape(zone)} &nbsp; {now:%H:%M %Z}</td></tr>'
                     + "".join(rows) + "</table>")
        self.clock.start(60000 - now.second * 1000 - now.microsecond // 1000)
