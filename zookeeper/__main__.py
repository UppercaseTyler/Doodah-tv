import difflib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
from zoneinfo import available_timezones

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QMessageBox,
    QPlainTextEdit, QPushButton, QTabWidget, QVBoxLayout, QWidget,
)

from zookeeper import __version__, config
from zookeeper.diagnostics import Issue, MESSAGES
from zookeeper.lineup import Lineup
from zookeeper.preview import GuidePreview
from zookeeper.schedule import ScheduleDialog
from channel_schedule import validate_schedule
from zookeeper.theme import Masthead, apply_theme
from zookeeper.discovery import source_for

ROOT = Path(__file__).resolve().parents[1]
DEFAULT = "server:\n  bind: 0.0.0.0\n  host: localhost\n  port: 8090\nchannels: []\n"


def button(layout, label, action):
    widget = QPushButton(label.replace("&", "&&"))
    if label in ("Add / Discover", "Discover cameras"):
        widget.setObjectName("primary")
    elif label in ("Review & save…", "Test & preview frame"):
        widget.setObjectName("accent")
    elif label == "Remove":
        widget.setObjectName("remove")
    widget.setAutoDefault(False)
    widget.clicked.connect(action)
    layout.addWidget(widget)
    return widget


def controls(dialog, layout, accept):
    box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    box.accepted.connect(accept)
    box.rejected.connect(dialog.reject)
    layout.addWidget(box)
    return box


class Editor(QDialog):
    def __init__(self, parent, data, channel=None):
        super().__init__(parent)
        self.data = data
        self.new_channel = channel == {}
        self.original_record = dict(channel if channel is not None else data["server"])
        self.record = data["server"] if channel is None else channel
        self.fields = {}
        self.initial = {}
        self.job = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.finished.connect(self.stop)
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        self.resize(640, 650)
        if channel is None:
            self.setWindowTitle("Server settings")
            self.section("Server")
            for key in ("bind", "host", "port"):
                self.field(key, key.title())
            self.automatic_recovery = QCheckBox("Automatic recovery")
            self.automatic_recovery.setChecked(self.record.get("automatic_recovery") is True)
            self.form.addRow(self.automatic_recovery)
            hint = QLabel("While the Sleeping Giraffe is playing, Doodah periodically checks "
                          "the camera. When it returns, your IPTV bridge must reconnect "
                          "to resume live video.")
            hint.setWordWrap(True)
            self.form.addRow(hint)
        else:
            self.setWindowTitle("Edit channel" if channel else "Add channel")
            self.section("Camera")
            self.url = self.field("url", "Camera or zoo page URL")
            self.source = self.field("source", "Source", ["", "youtube", "ozolio", "hls"])
            self.manual = False
            self.source.setPlaceholderText("Choose a source")
            self.source.activated.connect(self.choose_source)
            self.object = self.field("object", "Ozolio object ID")
            self.relay = self.field("server", "Relay override")
            self.camera_form = self.form
            self.source.currentTextChanged.connect(self.visibility)
            self.url.textEdited.connect(self.changed)
            self.url.setPlaceholderText("Paste a camera link or a page with embeds")
            button(self.form, "Discover cameras", self.discover)
            self.cameras = QComboBox()
            self.cameras.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            self.cameras.activated.connect(self.select)
            self.form.addRow("Candidates", self.cameras)
            button(self.form, "Test & preview frame", self.test)
            self.frame = QLabel()
            self.frame.setAlignment(Qt.AlignCenter)
            self.form.addRow(self.frame)
            for field in (self.object, self.relay):
                field.textChanged.connect(self.frame.clear)
            self.section("Channel")
            self.name = self.field("name", "Name")
            self.field("number", "Number", default=max(
                [int(c["number"]) for c in data["channels"] if c.get("number")] or [100]) + 1)
            self.enabled = QCheckBox("Enabled")
            self.enabled.setChecked(channel.get("enabled", True))
            self.form.addRow(self.enabled)
            self.logo = self.field("logo", "Logo URL or filename")
            self.logo.setPlaceholderText("Blank uses the Doodah logo")
            button(self.form, "Preview logo", self.preview_logo)
            self.art = QLabel()
            self.logo.textChanged.connect(self.art.clear)
            self.form.addRow(self.art)
            self.section("Guide")
            self.style = self.field("guide_style", "Guide style", ["", "simple", "dayparts"])
            self.field("guide_title", "Legacy title (unused by XMLTV)")
            self.field("guide_description", "Description")
            self.field("dayparts_name", "Location")
            self.field("dayparts_theme", "Theme", ["", "standard", "fantasy", "poetic", "aquarium", "bananas", "random"])
            self.field("timezone", "Camera timezone", [""] + sorted(available_timezones()))
            self.dst = QCheckBox("Start Dayparts one hour earlier during daylight saving time")
            self.dst.setChecked(channel.get("dayparts_dst_shift") is True)
            self.form.addRow(self.dst)
            self.schedule = {key: channel[key] for key in ("guide_blocks", "offline_hours") if key in channel}
            actions = QHBoxLayout()
            self.form.addRow(actions)
            self.advanced = button(actions, "Advanced schedule…", self.edit_schedule)
            self.advanced.setObjectName("accent")
            self.summary = QLabel()
            actions.addWidget(self.summary)
            actions.addStretch()
            self.preview_day = QComboBox()
            self.preview_day.addItems(["Now & next", "Today", "Tomorrow"] +
                                      [f"In {n} days" for n in range(2, 7)])
            actions.addWidget(self.preview_day)
            self.guide_preview = GuidePreview(self.fields, self.schedule, self.dst, self.preview_day)
            self.form.addRow(self.guide_preview)
            self.schedule_summary()
            self.style.currentTextChanged.connect(self.visibility)
            self.visibility()
        layout.insertWidget(0, Masthead(self.windowTitle(), compact=True))
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.box = controls(self, layout, self.apply)

    def section(self, title):
        page = QWidget()
        self.tabs.addTab(page, title)
        self.form = QFormLayout(page)

    def field(self, key, title, choices=None, default=""):
        value = str(self.record.get(key, default) or "")
        if choices:
            widget = QComboBox()
            widget.addItems(choices)
            widget.setEditable(key == "timezone")
            if value not in choices:
                widget.addItem(value)
            widget.setCurrentText(value)
        else:
            widget = QLineEdit(value)
        self.fields[key] = widget
        self.initial[key] = widget.currentText() if choices else widget.text()
        self.form.addRow(title, widget)
        return widget

    def visibility(self):
        for field in (self.object, self.relay):
            self.camera_form.setRowVisible(field, self.source.currentText() == "ozolio")
        for key in ("dayparts_name", "dayparts_theme"):
            self.form.setRowVisible(self.fields[key], self.style.currentText() == "dayparts")
        self.form.setRowVisible(self.dst, self.style.currentText() == "dayparts")

    def schedule_summary(self):
        count = len(self.schedule.get("guide_blocks", []))
        mode = self.schedule.get("offline_hours", {}).get("mode")
        text = f"{count} block" + ("" if count == 1 else "s")
        self.summary.setText(text + (f" · Offline ({mode})" if mode else ""))

    def edit_schedule(self):
        editor = ScheduleDialog(self, self.schedule, self.fields["timezone"].currentText().strip())
        if editor.exec():
            self.schedule.clear()
            self.schedule.update(editor.draft)
            self.schedule_summary()
            self.guide_preview.update_preview()

    def choose_source(self):
        self.manual = bool(self.source.currentText())
        self.frame.clear()

    def changed(self, text):
        self.cameras.clear()
        self.object.clear()
        self.frame.clear()
        self.status.clear()
        if not self.manual:
            try:
                self.source.setCurrentText(source_for(text.strip()))
            except ValueError:
                self.source.setCurrentIndex(0)

    def discover(self):
        self.cameras.clear()
        self.start("discover", self.url.text().strip())

    def select(self, index):
        item = self.cameras.itemData(index)
        self.url.setText(item["url"])
        self.source.setCurrentText(item["source"])
        self.manual = False
        self.object.setText(item.get("object", ""))
        self.relay.clear()
        self.frame.clear()
        if not self.name.text() or self.name.text() == getattr(self, "suggested", ""):
            self.suggested = item["name"]
            self.name.setText(self.suggested)
        if item["source"] == "hls" and "?" in item["url"]:
            self.status.setText("This playlist may expire. Check for a permanent camera link before saving.")
        else:
            self.status.setText("Selected camera. Check the frame and channel name before saving.")

    def test(self):
        item = dict(url=self.url.text().strip(), source=self.source.currentText(),
                    name="Preview", number=1, enabled=True, object=self.object.text().strip())
        if self.relay.text().strip():
            item["server"] = self.relay.text().strip()
        if not item["source"]:
            self.status.setText("Select a source or discover cameras first.")
            return
        self.start("preview", item)

    def preview_logo(self):
        logo = self.logo.text().strip() or "doodah-logo.png"
        if logo.startswith(("http://", "https://")):
            self.start("logo", logo)
        else:
            base = ROOT / "assets/logos"
            path = (base / logo).resolve()
            if path.is_relative_to(base) and path.is_file():
                self.show_image(QPixmap(str(path)), self.art)
            else:
                self.status.setText("Logo missing from assets/logos.")

    def start(self, action, value):
        try:
            url = value["url"] if isinstance(value, dict) else value
            if not config.web_url(url):
                raise ValueError("Enter an HTTP(S) URL.")
            if isinstance(value, dict) and not config.web_url(value.get("server", url)):
                raise ValueError("Check the relay URL.")
            self.output = tempfile.TemporaryFile()
            env = os.environ.copy()
            if getattr(sys, "frozen", False):
                env["ZOOKEEPER_EXECUTABLE"] = sys.executable
                command = [sys.executable, "--worker"]
            else:
                env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
                command = [sys.executable, "-m", "zookeeper.worker"]
            self.job = subprocess.Popen(command,
                                        stdin=subprocess.PIPE, stdout=self.output,
                                        stderr=subprocess.DEVNULL, start_new_session=True, env=env)
            self.job.stdin.write(json.dumps([action, value]).encode())
            self.job.stdin.close()
        except (OSError, ValueError) as exc:
            self.stop()
            self.status.setText(str(exc))
            return
        self.action = action
        self.deadline = time.monotonic() + (45 if action == "preview" else 15)
        self.tabs.setEnabled(False)
        self.box.button(QDialogButtonBox.Ok).setEnabled(False)
        self.status.setText("Working… Cancel closes the editor and stops the request.")
        self.frame.clear()
        self.timer.start(100)

    def stop(self):
        self.timer.stop()
        if self.job:
            if self.job.poll() is None:
                if os.name == "posix":
                    try:
                        os.killpg(self.job.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                else:
                    self.job.kill()
                self.job.wait(timeout=2)
            self.job = None
        if hasattr(self, "output"):
            self.output.close()

    def poll(self):
        code = self.job.poll()
        if code is None and time.monotonic() < self.deadline:
            return
        self.tabs.setEnabled(True)
        self.box.button(QDialogButtonBox.Ok).setEnabled(True)
        self.output.seek(0)
        result = self.output.read() if code == 0 else b""
        self.stop()
        if self.action == "preview" and not result:
            issue = Issue.TIMEOUT if code is None else code
            self.status.setText(MESSAGES.get(issue, "Camera test failed. Check the link and try again."))
        elif not result:
            self.status.setText("Timed out." if code is None else "No result. Check the URL, source and network connection.")
        elif self.action == "discover":
            items = json.loads(result)
            self.cameras.addItem("Choose a camera…")
            for i, item in enumerate(items, 1):
                label = item["name"] or item.get("object") or item["url"].split("?")[0]
                self.cameras.addItem(f"{i}. {label} ({item['source']})", item)
            self.status.setText(f"Found {len(items)} candidates. Select one to fill in the source." if items
                                else "No supported embeds found. Try a direct camera link.")
        else:
            image = QPixmap()
            image.loadFromData(result)
            self.show_image(image, self.art if self.action == "logo" else self.frame)

    def show_image(self, image, target):
        if image.isNull():
            self.status.setText("Could not decode image.")
            return
        target.setPixmap(image.scaled(440, 200, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.status.setText("Logo loaded." if target is self.art else "Decoded one frame. Check for replay or offline labels.")

    def apply(self):
        try:
            if hasattr(self, "name") and not self.name.text().strip():
                self.tabs.setCurrentIndex(1)
                self.name.setFocus()
                self.status.setText("Enter a channel name.")
                return
            # Retry a failed validation from the original, including hidden fields.
            for key in [*self.fields, "enabled", "automatic_recovery"]:
                if self.record.get(key) == self.original_record.get(key) and (key in self.record) == (key in self.original_record):
                    continue
                if key in self.original_record:
                    self.record[key] = self.original_record[key]
                else:
                    self.record.pop(key, None)
            if self.new_channel:
                self.record.clear()
                for key in ("name", "number", "logo", "enabled", "source", "url"):
                    self.record[key] = None
            for key, widget in self.fields.items():
                value = (widget.currentText() if isinstance(widget, QComboBox) else widget.text()).strip()
                if key in ("object", "server") and self.source.currentText() != "ozolio":
                    if self.original_record.get("source") == "ozolio":
                        self.record.pop(key, None)
                    continue
                if not self.new_channel and value == self.initial[key].strip():
                    continue
                if value:
                    self.record[key] = int(value) if key in ("number", "port") else value
                else:
                    self.record.pop(key, None)
            if hasattr(self, "enabled") and (self.new_channel or "enabled" in self.original_record
                                             or not self.enabled.isChecked()):
                self.record["enabled"] = self.enabled.isChecked()
            if hasattr(self, "schedule"):
                if self.dst.isChecked() or "dayparts_dst_shift" in self.original_record:
                    self.record["dayparts_dst_shift"] = self.dst.isChecked()
                else:
                    self.record.pop("dayparts_dst_shift", None)
                for key in ("guide_blocks", "offline_hours"):
                    if key in self.schedule:
                        self.record[key] = self.schedule[key]
                    else:
                        self.record.pop(key, None)
            if hasattr(self, "automatic_recovery"):
                checked = self.automatic_recovery.isChecked()
                if checked != (self.original_record.get("automatic_recovery") is True):
                    self.record["automatic_recovery"] = checked
            config.validate(self.data)
            config.render(self.data)
        except Exception as exc:
            self.status.setText(f"Check the channel and server fields. {exc}")
            return
        self.accept()


class Window(QWidget):
    def __init__(self, path):
        super().__init__()
        self.setObjectName("main")
        self.resize(760, 720)
        self.original = None
        self.text = DEFAULT
        self.path = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 14)
        layout.setSpacing(12)
        layout.addWidget(Masthead())
        toolbar = QHBoxLayout()
        layout.addLayout(toolbar)
        button(toolbar, "New file", lambda: self.open_file(None))
        button(toolbar, "Open…", self.browse)
        button(toolbar, "Server settings", lambda: self.edit("settings"))
        button(toolbar, "Review & save…", self.review)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter by name, number, source or status")
        self.search.textChanged.connect(self.refresh)
        layout.addWidget(self.search)
        self.list = QListWidget()
        self.lineup = Lineup(self.list)
        self.list.setItemDelegate(self.lineup)
        self.list.setUniformItemSizes(True)
        self.list.setMouseTracking(True)
        self.list.itemDoubleClicked.connect(lambda: self.edit("edit"))
        layout.addWidget(self.list)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        for label, action in (("Add / Discover", "add"), ("Edit", "edit"),
                              ("Duplicate", "duplicate"), ("Remove", "remove")):
            button(buttons, label, lambda checked, mode=action: self.edit(mode))
        self.note = QLabel()
        self.note.setObjectName("note")
        layout.addWidget(self.note)
        self.open_file(path)

    def discard(self):
        return self.text == (self.original.decode() if self.original is not None else DEFAULT) or (
            QMessageBox.question(self, "Unsaved changes", "Discard your unsaved changes?",
                                 defaultButton=QMessageBox.No) == QMessageBox.Yes)

    def closeEvent(self, event):
        if not self.discard():
            event.ignore()

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open configuration", str(self.path.parent if self.path else Path.home()), "YAML (*.yaml *.yml)")
        if path:
            self.open_file(Path(path))

    def open_file(self, path):
        if not self.discard():
            return
        try:
            original = path.read_bytes() if path else None
            text = original.decode() if path else DEFAULT
            config.load(text)
            self.lineup.reset_logos()
            self.original, self.text, self.path = original, text, path
        except Exception as exc:
            QMessageBox.warning(self, "Cannot open configuration", str(exc))
        self.search.clear()
        self.refresh()

    def refresh(self):
        self.list.clear()
        channels = config.load(self.text)["channels"]
        for index, item in enumerate(channels):
            state = 'enabled' if item.get('enabled', True) else 'disabled'
            label = f"{item.get('number')}    {item.get('name')}    ·    {item.get('source')}    ·    {state}"
            if self.search.text().casefold() in label.casefold():
                self.list.addItem(label)
                row = self.list.item(self.list.count()-1)
                row.setData(Qt.UserRole, index)
                row.setData(Qt.UserRole + 1, {k: item[k] for k in
                            ("number", "name", "source", "enabled", "logo") if k in item})
                row.setToolTip(label)
        dirty = self.text != (self.original.decode() if self.original is not None else DEFAULT)
        self.setWindowTitle(f"Zookeeper  —  {self.path or 'New configuration'}")
        enabled = sum(bool(c.get("enabled", True)) for c in channels)
        count = f"{len(channels)} channels   ·   {enabled} enabled"
        if self.search.text():
            count = f"{self.list.count()} of {len(channels)} channels shown"
        self.note.setText(count + "   ·   " + ("Unsaved changes" if dirty else "Local configuration"))

    def edit(self, mode):
        data = config.load(self.text)
        channels = data["channels"]
        record = None
        if mode not in ("add", "settings"):
            if not self.list.currentItem():
                self.note.setText("Select a channel first.")
                return
            index = self.list.currentItem().data(Qt.UserRole)
            record = channels[index]
            if mode == "remove":
                if QMessageBox.question(self, "Remove channel", f"Remove {record['name']}?",
                                        defaultButton=QMessageBox.No) != QMessageBox.Yes:
                    return
                del channels[index]
            if mode == "duplicate":
                record = dict(record)
                record["number"] = max(int(c["number"]) for c in channels) + 1
                record["name"] += " (copy)"
                channels.append(record)
        if mode == "add":
            record = {}
            channels.append(record)
        if mode != "remove":
            if record is not None:
                try:
                    validate_schedule(record)
                except ValueError as error:
                    self.note.setText(f"Check the schedule in YAML. {error}")
                    return
            if not Editor(self, data, record).exec():
                return
        if data != config.load(self.text):
            self.text = config.render(data)
            self.refresh()

    def review(self):
        try:
            config.validate(config.load(self.text))
            path = self.path
            if not path:
                name, _ = QFileDialog.getSaveFileName(self, "Create new configuration", str(Path.home() / "config.yaml"), "YAML (*.yaml)")
                if not name:
                    return
                path = Path(name)
                if path.exists():
                    raise ValueError("Choose a new filename. To edit an existing file, open it first.")
            old = (self.original or b"").decode()
            if old == self.text:
                self.note.setText("No pending changes.")
                return
            dialog = QDialog(self)
            dialog.resize(760, 500)
            dialog.setWindowTitle("Review changes")
            layout = QVBoxLayout(dialog)
            layout.addWidget(QLabel(f"Save locally to {path}?"))
            diff = QPlainTextEdit()
            diff.setReadOnly(True)
            diff.setPlainText("".join(difflib.unified_diff(old.splitlines(True), self.text.splitlines(True),
                                                         "On disk", "Proposed")))
            layout.addWidget(diff)
            controls(dialog, layout, dialog.accept).button(QDialogButtonBox.Ok).setText("Save file")
            if dialog.exec():
                config.save(path, self.original, self.text)
                self.original, self.path = self.text.encode(), path
                self.refresh()
                self.note.setText("Saved locally. Restart Doodah to apply changes.")
        except Exception as exc:
            QMessageBox.warning(self, "Could not save", str(exc))


def main():
    app = QApplication(sys.argv)
    app.setApplicationVersion(__version__)
    apply_theme(app)
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        path = Path(sys.argv[1]).resolve()
    elif getattr(sys, "frozen", False):
        path = Path(sys.executable).resolve().parents[3] / "config.yaml"
    else:
        path = Path("config.yaml").resolve()
    window = Window(path if path.is_file() else None)
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
