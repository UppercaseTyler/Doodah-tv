"""Local preview of the next guide generated from unsaved editor fields."""
from datetime import datetime, timedelta
from html import escape
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QComboBox, QTextBrowser

import guide


class GuidePreview(QTextBrowser):
    def __init__(self, fields, schedule, dst, preview_day):
        super().__init__()
        self.fields = fields
        self.schedule = schedule
        self.dst = dst
        self.preview_day = preview_day
        dst.toggled.connect(self.update_preview)
        preview_day.currentIndexChanged.connect(self.update_preview)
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
        channel.update(self.schedule)
        channel["dayparts_dst_shift"] = self.dst.isChecked()
        local = dayparts or guide.has_guide_schedule(channel)
        zone = (channel["timezone"] if local else "") or guide.DEFAULT_TIMEZONE
        try:
            now = datetime.now(ZoneInfo(zone))
        except (ZoneInfoNotFoundError, ValueError, OSError):
            self.setPlainText("Choose a valid camera timezone to preview the guide.")
            return
        if not channel["name"] and not (dayparts and channel["dayparts_name"]):
            self.setPlainText("Enter a channel name to preview programme titles.")
            return
        try:
            channel["number"] = int(channel["number"])
        except ValueError:
            self.setPlainText("Enter a channel number to preview the guide.")
            return
        try:
            programmes = guide.generate_programmes(channel)
        except ValueError as error:
            self.setPlainText(str(error))
            return
        offset = self.preview_day.currentIndex() - 1
        if offset < 0:
            upcoming = [p for p in programmes if p["stop"].timestamp() > now.timestamp()][:4]
        else:
            date = now.date() + timedelta(days=offset)
            upcoming = [p for p in programmes if p["start"].date() <= date
                        and (p["stop"] - timedelta(microseconds=1)).date() >= date]
        rows = []
        for programme in upcoming:
            start, stop = programme["start"], programme["stop"]
            active = start.timestamp() <= now.timestamp() < stop.timestamp()
            day = "Now" if active else ("Today" if start.date() == now.date() else start.strftime("%a %d"))
            shade = "#dceee2" if active else "#fffaf0"
            fmt = "%H:%M %Z" if start.utcoffset() != stop.utcoffset() else "%H:%M"
            title = escape(programme["title"])
            rows.append(f'<tr bgcolor="{shade}"><td width="19%"><b>{day}</b></td>'
                        f'<td width="30%">{start.strftime(fmt)} – {stop.strftime(fmt)}</td>'
                        f'<td>{title}</td></tr>')
        self.setHtml('<table width="100%" cellspacing="0" cellpadding="6">'
                     '<tr><td colspan="3"><b>Guide preview</b> &nbsp; · &nbsp; '
                     f'{escape(zone)} &nbsp; {now:%H:%M %Z}</td></tr>'
                     + "".join(rows) + "</table>")
        self.clock.start(60000 - now.second * 1000 - now.microsecond // 1000)
