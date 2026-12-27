"""Staged guide exceptions and scheduled sleep for one camera."""
from copy import deepcopy
from html import escape
from zoneinfo import available_timezones

from PySide6.QtCore import QTime
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QPushButton, QRadioButton,
    QTimeEdit, QVBoxLayout,
)
from ruamel.yaml.scalarstring import DoubleQuotedScalarString

from channel_schedule import DEFAULT_TIMEZONE, WEEKDAYS, validate_schedule
from zookeeper.theme import Masthead


def buttons(layout, save, cancel):
    status = QLabel()
    status.setWordWrap(True)
    status.setStyleSheet("color:#943e26")
    layout.addWidget(status)
    box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    box.accepted.connect(save)
    box.rejected.connect(cancel)
    layout.addWidget(box)
    return status


def time_picker(value):
    picker = QTimeEdit(QTime.fromString(value, "HH:mm"))
    picker.setDisplayFormat("h:mm AP")
    return picker


def half_hours(value):
    picker = QComboBox()
    for minutes in range(0, 1440, 30):
        clock = QTime(minutes // 60, minutes % 60)
        picker.addItem(clock.toString("h:mm AP"), clock.toString("HH:mm"))
    picker.setCurrentIndex(picker.findData(value))
    return picker


class BlockDialog(QDialog):
    def __init__(self, parent, block):
        super().__init__(parent)
        self.block = deepcopy(block)
        self.setWindowTitle("Custom guide block")
        layout = QVBoxLayout(self)
        layout.addWidget(Masthead(self.windowTitle(), compact=True))
        form = QFormLayout()
        layout.addLayout(form)
        self.title = QLineEdit(block.get("title", ""))
        self.title.setPlaceholderText("Penguins Eatin’")
        form.addRow("Title", self.title)
        self.description = QLineEdit(block.get("description", ""))
        self.description.setPlaceholderText("Use the channel description")
        form.addRow("Description", self.description)
        self.start = time_picker(block.get("start", "10:00"))
        self.end = time_picker(block.get("end", "10:15"))
        times = QHBoxLayout()
        times.addWidget(self.start)
        times.addWidget(QLabel("to"))
        times.addWidget(self.end)
        form.addRow("Camera time", times)
        days = QHBoxLayout()
        self.days = {}
        for day in WEEKDAYS:
            check = QCheckBox(day.title())
            check.setChecked(day in block.get("days", WEEKDAYS))
            self.days[day] = check
            days.addWidget(check)
        form.addRow("Starts on", days)
        layout.addWidget(QLabel("An earlier end time means the following day."))
        self.status = buttons(layout, self.apply, self.reject)

    def apply(self):
        block = self.block
        block["title"] = self.title.text().strip()
        for key, picker in (("start", self.start), ("end", self.end)):
            block[key] = DoubleQuotedScalarString(picker.time().toString("HH:mm"))
        days = [day for day, check in self.days.items() if check.isChecked()]
        if len(days) < 7 or "days" in block:
            block["days"] = days
        description = self.description.text().strip()
        if description:
            block["description"] = description
        else:
            block.pop("description", None)
        try:
            validate_schedule({"guide_blocks": [block]})
        except ValueError as error:
            self.status.setText(str(error))
            return
        self.accept()


class ScheduleDialog(QDialog):
    def __init__(self, parent, draft, zone):
        super().__init__(parent)
        self.setWindowTitle("Advanced schedule")
        self.resize(610, 605)
        self.draft = deepcopy(draft)
        self.blocks = self.draft.get("guide_blocks", [])
        layout = QVBoxLayout(self)
        layout.addWidget(Masthead(self.windowTitle(), compact=True))
        layout.addWidget(QLabel(f"<b>Custom guide blocks</b>  ·  {escape(zone or DEFAULT_TIMEZONE)}"))
        self.list = QListWidget()
        self.list.setMinimumHeight(105)
        self.list.itemDoubleClicked.connect(lambda: self.edit(False))
        layout.addWidget(self.list)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        add = QPushButton("Add block…")
        add.setObjectName("primary")
        add.clicked.connect(lambda: self.edit(True))
        self.change = QPushButton("Edit…")
        self.change.clicked.connect(lambda: self.edit(False))
        self.remove = QPushButton("Remove")
        self.remove.setObjectName("remove")
        self.remove.clicked.connect(self.remove_block)
        for btn in (add, self.change, self.remove):
            btn.setAutoDefault(False)
            actions.addWidget(btn)
        actions.addStretch()
        self.list.currentRowChanged.connect(self.selection)
        self.refresh(0)
        offline = self.draft.get("offline_hours", {})
        self.sleep = QGroupBox("Scheduled offline hours")
        self.sleep.setCheckable(True)
        self.sleep.setChecked(bool(offline))
        layout.addWidget(self.sleep)
        form = QFormLayout(self.sleep)
        self.start = half_hours(offline.get("start", "16:00"))
        self.end = half_hours(offline.get("end", "08:00"))
        times = QHBoxLayout()
        times.addWidget(self.start)
        times.addWidget(QLabel("to"))
        times.addWidget(self.end)
        form.addRow("Every day", times)
        self.zone = QComboBox()
        self.zone.addItem(f"Camera time  ·  {zone or DEFAULT_TIMEZONE}", "")
        for name in sorted(available_timezones()):
            self.zone.addItem(name, name)
        selected = offline.get("timezone") or ""
        if self.zone.findData(selected) < 0:
            self.zone.addItem(selected, selected)
        self.zone.setCurrentIndex(self.zone.findData(selected))
        form.addRow("Schedule timezone", self.zone)
        modes = QHBoxLayout()
        self.modes = {}
        for value, text in (("guide", "Guide only"), ("playback", "Playback only"), ("both", "Both")):
            radio = QRadioButton(text)
            radio.setChecked(value == offline.get("mode", "both"))
            self.modes[value] = radio
            modes.addWidget(radio)
        form.addRow("Apply to", modes)
        note = QLabel("Guide shows “Channel Offline” over any events. Playback sends new tunes "
                      "to the Sleeping Giraffe. A camera already playing may continue until retuned.")
        note.setWordWrap(True)
        form.addRow(note)
        self.status = buttons(layout, self.apply, self.reject)

    def selection(self, index):
        self.change.setEnabled(index >= 0)
        self.remove.setEnabled(index >= 0)

    def refresh(self, index):
        self.list.clear()
        for item in self.blocks:
            days = item.get("days", WEEKDAYS)
            label = "Daily" if len(days) == 7 else " ".join(day.title() for day in days)
            overnight = " (+1 day)" if item["end"] < item["start"] else ""
            self.list.addItem(f'{item["start"]} – {item["end"]}{overnight}   ·   {item["title"]}   ·   {label}')
        self.list.setCurrentRow(min(index, len(self.blocks)-1))
        self.selection(self.list.currentRow())

    def edit(self, new):
        index = len(self.blocks) if new else self.list.currentRow()
        editor = BlockDialog(self, {} if new else self.blocks[index])
        if editor.exec():
            if new:
                self.blocks.append(editor.block)
            else:
                self.blocks[index] = editor.block
            self.refresh(index)

    def remove_block(self):
        index = self.list.currentRow()
        if index >= 0:
            del self.blocks[index]
            self.refresh(index)

    def apply(self):
        if self.blocks:
            self.draft["guide_blocks"] = self.blocks
        else:
            self.draft.pop("guide_blocks", None)
        if self.sleep.isChecked():
            offline = self.draft.setdefault("offline_hours", {})
            offline["start"] = DoubleQuotedScalarString(self.start.currentData())
            offline["end"] = DoubleQuotedScalarString(self.end.currentData())
            offline["mode"] = next(key for key, radio in self.modes.items() if radio.isChecked())
            if self.zone.currentData():
                offline["timezone"] = self.zone.currentData()
            else:
                offline.pop("timezone", None)
        else:
            self.draft.pop("offline_hours", None)
        try:
            validate_schedule(self.draft)
        except ValueError as error:
            self.status.setText(str(error))
            return
        self.accept()
