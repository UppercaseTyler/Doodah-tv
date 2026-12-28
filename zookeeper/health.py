"""One user-initiated, sequential check of the unsaved lineup."""
from datetime import datetime, timezone
import time

from PySide6.QtCore import Qt, QTimer, QSize
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QListWidget,
                               QProgressBar, QPushButton, QVBoxLayout)

from channel_schedule import playback_window, validate_schedule
from zookeeper import config
from zookeeper.diagnostics import Issue, MESSAGES
from zookeeper.jobs import WorkerJob
from zookeeper.theme import Masthead


class LineupCheck(QDialog):
    def __init__(self, parent, channels):
        super().__init__(parent)
        self.setWindowTitle("Check Lineup")
        self.resize(720, 620)
        self.channels = channels
        self.job = None
        self.index = self.decoded = self.skipped = self.failed = 0
        self.outcomes = [None] * len(channels)
        self.single = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.step)
        layout = QVBoxLayout(self)
        layout.addWidget(Masthead("Check Lineup", compact=True))
        info = QLabel("Checks the whole draft, including filtered-out channels. Disabled cameras and "
                      "scheduled playback breaks are skipped. One frame per camera, up to 45 seconds each.")
        info.setWordWrap(True)
        layout.addWidget(info)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(9)
        self.progress.setStyleSheet("QProgressBar { background:#eee8db; border:0; border-radius:4px; }"
                                    "QProgressBar::chunk { background:#295746; border-radius:4px; }")
        self.progress.setRange(0, len(channels))
        self.progress.setValue(0)
        layout.addWidget(self.progress)
        self.summary = QLabel("No settings will change. Only check camera links you trust.")
        layout.addWidget(self.summary)
        self.results = QListWidget()
        self.results.setIconSize(QSize(88, 50))
        self.results.setSpacing(2)
        layout.addWidget(self.results)
        for i, channel in enumerate(channels):
            self.results.addItem("")
            self.row(i, "Waiting", "This camera has not been checked.")
        self.detail = QLabel()
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(Qt.PlainText)
        self.detail.setMinimumHeight(45)
        layout.addWidget(self.detail)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        self.edit = QPushButton("Edit selected…")
        self.edit.setAutoDefault(False)
        self.edit.setEnabled(False)
        self.edit.clicked.connect(self.accept)
        buttons.addWidget(self.edit)
        self.retry = QPushButton("Retest selected")
        self.retry.setObjectName("accent")
        self.retry.setAutoDefault(False)
        self.retry.setEnabled(False)
        self.retry.clicked.connect(self.retest)
        buttons.addWidget(self.retry)
        buttons.addStretch()
        self.cancel = QPushButton("Close")
        self.cancel.setAutoDefault(False)
        self.cancel.clicked.connect(self.close_or_cancel)
        buttons.addWidget(self.cancel)
        self.start = QPushButton("Start checks")
        self.start.setObjectName("primary")
        self.start.clicked.connect(self.begin)
        buttons.addWidget(self.start)
        self.results.currentRowChanged.connect(self.describe)
        self.results.setCurrentRow(0)

    def describe(self):
        item = self.results.currentItem()
        self.detail.setText(item.data(Qt.UserRole) if item else "")

    def row(self, i, label, detail):
        channel = self.channels[i]
        item = self.results.item(i)
        item.setText(f"{channel.get('number')}   ·   {label}     {channel.get('name', '')}")
        item.setData(Qt.UserRole, detail)
        if self.results.currentRow() == i:
            self.describe()

    def begin(self):
        self.start.setEnabled(False)
        self.start.hide()
        self.cancel.setText("Cancel checks")
        self.timer.start(100)
        self.step()

    def retest(self):
        index = self.results.currentRow()
        if self.timer.isActive() or index < 0:
            return
        self.index = index
        self.single = True
        self.retry.setEnabled(False)
        self.edit.setEnabled(False)
        self.cancel.setText("Cancel retest")
        self.results.item(index).setIcon(QIcon())
        self.outcomes[index] = None
        self.count_results()
        self.timer.start(100)
        self.step()

    def count_results(self):
        self.decoded = self.outcomes.count("decoded")
        self.skipped = self.outcomes.count("skipped")
        self.failed = self.outcomes.count("failed")
        self.progress.setValue(len(self.channels) - self.outcomes.count(None))

    def step(self):
        if not self.timer.isActive():
            return
        if self.job:
            outcome = self.job.poll()
            if outcome is None:
                return
            code, data = outcome
            elapsed = time.monotonic() - self.job.started
            self.job = None
            frame = QPixmap()
            if code == 0 and frame.loadFromData(data):
                self.results.item(self.index).setIcon(QIcon(frame.scaled(
                    88, 50, Qt.KeepAspectRatio, Qt.SmoothTransformation)))
                self.outcomes[self.index] = "decoded"
                self.row(self.index, f"Frame decoded · {elapsed:.1f}s",
                         "Check the image for a replay or offline slate. A frame cannot verify live status or audio.")
            else:
                issue = Issue.TIMEOUT if code is None else Issue.DECODE if code == 0 else code
                self.failure(MESSAGES.get(issue, "Camera test failed. Try again in the editor."))
        else:
            channel = self.channels[self.index]
            try:
                if channel.get("enabled", True) is False:
                    self.skip("Disabled")
                else:
                    validate_schedule(channel)
                    now = datetime.now(timezone.utc)
                    window = playback_window(channel, now)
                    if window and window[0] <= now:
                        self.skip("Scheduled offline")
                    elif (channel.get("source") not in ("hls", "youtube", "ozolio")
                          or not config.web_url(channel.get("url", ""))
                          or ("server" in channel and not config.web_url(channel["server"]))):
                        self.failure("Check the source, URL and relay settings.")
                    else:
                        item = {k: channel[k] for k in ("url", "source", "object", "server") if k in channel}
                        item.update(name="Preview", number=1, enabled=True)
                        self.job = WorkerJob("preview", item)
                        self.row(self.index, "Checking…", "Waiting for the first frame.")
                        self.summary.setText(f"Checking {self.index + 1} of {len(self.channels)}   ·   "
                                             f"{self.decoded} decoded   ·   {self.failed} need attention")
                        return
            except (ValueError, TypeError, AttributeError):
                self.failure("Check the channel settings and schedule.")
            except OSError:
                self.failure("Could not start the preview worker.")
        self.count_results()
        if self.single:
            self.finish("Retested")
            return
        self.index += 1
        if self.index == len(self.channels):
            self.finish("Complete")

    def skip(self, label):
        self.outcomes[self.index] = "skipped"
        self.row(self.index, label, "Skipped. No camera request was made.")

    def failure(self, message):
        self.outcomes[self.index] = "failed"
        self.row(self.index, message.split(".")[0], message)

    def finish(self, state):
        self.timer.stop()
        if self.job:
            self.job.stop()
            self.job = None
        for i, outcome in enumerate(self.outcomes):
            if outcome is None:
                self.row(i, "Not checked", "The check was cancelled.")
        self.summary.setText(f"{state}   ·   Decoded {self.decoded}   ·   Review {self.failed}"
                             f"   ·   Skipped {self.skipped}   ·   Unchecked {self.outcomes.count(None)}")
        self.cancel.setText("Close")
        self.edit.setEnabled(True)
        self.retry.setEnabled(True)

    def close_or_cancel(self):
        if self.timer.isActive():
            self.finish("Cancelled")
        else:
            self.reject()

    def done(self, result):
        if self.timer.isActive():
            self.finish("Cancelled")
        super().done(result)
