import os
import subprocess
import tempfile
import threading
import time
import unittest
from functools import partial
from unittest.mock import patch
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from imageio_ffmpeg import get_ffmpeg_exe
from PySide6.QtWidgets import QApplication
from zookeeper.__main__ import Editor, Window, DEFAULT, apply_theme
from zookeeper import config
from zookeeper.schedule import BlockDialog, ScheduleDialog
from zookeeper.discovery import parse_page, source_for


SAMPLE = DEFAULT.replace("channels: []", """channels:
  - {name: First, number: 101, enabled: false, source: hls, url: https://example.org/live.m3u8}
  - name: Second
    number: 102
    enabled: false
    source: ozolio
    # Select a specific camera
    url: https://example.org/player
    dayparts_theme: standard
    guide_style: dayparts
    timezone: America/New_York""")


def write_logo(path, color):
    from PySide6.QtGui import QImage
    image = QImage(16, 16, QImage.Format_RGB32)
    image.fill(color)
    if not image.save(str(path)):
        raise RuntimeError("Could not write test logo")


class Tests(unittest.TestCase):
    def test_empty_starter(self):
        for text in (DEFAULT, Path("config.example.yaml").read_text()):
            data = config.load(text)
            config.validate(data)
            self.assertEqual(data["channels"], [])


    def test_preview_diagnostics(self):
        from zookeeper.diagnostics import Issue, MESSAGES
        from zookeeper.worker import preview
        channel = dict(source="youtube", url="https://example.org/?signature=secret",
                       name="Test", number=103)
        before = channel.copy()
        with patch("providers.youtube.subprocess.run") as run:
            for text, expected in [("Private video", Issue.PRIVATE),
                                   ("This live event will begin in 2 hours", Issue.UPCOMING),
                                   ("This live stream recording is not available", Issue.ENDED),
                                   ("This live event is offline", Issue.OFFLINE),
                                   ("Members-only content", Issue.RESTRICTED),
                                   ("Video unavailable", Issue.RESOLUTION)]:
                with self.subTest(text=text):
                    run.side_effect = subprocess.CalledProcessError(
                        1, ["yt-dlp"], stderr=f"WARNING: Private video\nERROR: {text} {channel['url']}")
                    with self.assertRaises(SystemExit) as result:
                        preview(channel)
                    self.assertEqual(result.exception.code, expected)
                    self.assertNotIn("secret", MESSAGES[expected])
            run.side_effect = subprocess.TimeoutExpired(["yt-dlp"], 25)
            with self.assertRaises(SystemExit) as result:
                preview(channel)
            self.assertEqual(result.exception.code, Issue.TIMEOUT)
        self.assertEqual(channel, before)
        self.assertEqual(set(Issue), set(MESSAGES))

    def test_discovery(self):
        page = "https://example.org/cams"
        items = parse_page(page, """
        <h2>Otters</h2><iframe src="//www.youtube-nocookie.com/embed/abc"></iframe>
        <iframe src="https://youtube.com/embed/abc"></iframe>
        <iframe title="Giraffes" src="https://relay.ozolio.com/pub.api?cmd=embed&amp;oid=EMB_A"></iframe>
        <script>let options = {object:"CID_B", file:"/a.m3u8?x=1&y=2"}</script>""")
        self.assertEqual(len(items), 4)
        self.assertEqual(items[0]["url"], "https://www.youtube.com/watch?v=abc")
        self.assertEqual(items[1], dict(name="Giraffes", source="ozolio", url=page, object="EMB_A"))
        self.assertIn("https://example.org/a.m3u8?x=1&y=2", [i["url"] for i in items])
        self.assertEqual(source_for("https://notyoutube.com/"), "")

    def test_stable_camera_redirect(self):
        from zookeeper.discovery import discover
        link = "https://camstreamer.com/redirect/Camera_1"
        self.assertEqual(source_for(link), "youtube")
        self.assertEqual(source_for("https://fakecamstreamer.com/redirect/Camera_1"), "")
        self.assertEqual(source_for("https://camstreamer.com/other/Camera_1"), "")
        self.assertEqual(discover(link)[0]["url"], link)
        page = f'<h2>Indoor</h2><a href="{link}">Watch</a><iframe src="{link.replace("redirect", "embed")}"></iframe>'
        self.assertEqual(parse_page("https://example.org", page),
                         [dict(name="Indoor", source="youtube", url=link)])

    def test_camera_card_headings(self):
        cards = "".join(
            f'<div><iframe title="Ozolio Media Player" src="https://relay.ozolio.com/?oid=EMB_{i}"></iframe>'
            f'<h3>{animal}</h3></div>'
            for i, animal in enumerate(["Sea Lion", "Brown Bears", "Red Panda"])
        )
        items = parse_page("https://example.org/live", "<h1>Zoo</h1>" + cards)
        self.assertEqual([item["name"] for item in items], ["Sea Lion", "Brown Bears", "Red Panda"])
        page = '<h1>Giraffe Cam</h1><section><iframe title="Ozolio Media Player" src="https://relay.ozolio.com/?oid=EMB_A"></iframe></section>'
        self.assertEqual(parse_page("https://example.org/", page)[0]["name"], "Giraffe Cam")

    def test_backup(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.yaml"
            old = (DEFAULT + "# keep\nextra: preserved\n").encode()
            path.write_bytes(old)
            data = config.load(old.decode())
            data["server"]["port"] = 8000
            config.save(path, old, config.render(data))
            self.assertEqual(next(path.parent.glob("*.backup-*")).read_bytes(), old)
            self.assertIn("# keep\nextra: preserved", path.read_text())
            with self.assertRaises(ValueError):
                config.save(path, old, DEFAULT)
            with self.assertRaises(ValueError):
                config.load(DEFAULT + "server: {}\n")

    def test_duplicate_keys(self):
        self.assertEqual(config.load(DEFAULT + "extra: a\nextra: a\n")["extra"], "a")
        with self.assertRaises(ValueError):
            config.load(DEFAULT + "extra: a\nextra: b\nextra: a\n")

    def test_server_recovery_opt_in(self):
        app = QApplication.instance() or QApplication([])
        data = config.load(DEFAULT)
        editor = Editor(None, data)
        self.assertFalse(editor.automatic_recovery.isChecked())
        editor.automatic_recovery.setChecked(True)
        editor.fields["port"].setText("0")
        editor.apply()
        self.assertEqual(editor.result(), 0)
        editor.automatic_recovery.setChecked(False)
        editor.fields["port"].setText("8091")
        editor.apply()
        self.assertEqual(editor.result(), 1, editor.status.text())
        self.assertNotIn("automatic_recovery", data["server"])
        for initial, choice in [(False, True), (True, False), (False, False)]:
            editor = Editor(None, data)
            self.assertEqual(editor.automatic_recovery.isChecked(), initial)
            editor.automatic_recovery.setChecked(choice)
            editor.apply()
            self.assertEqual(editor.result(), 1, editor.status.text())
            data = config.load(config.render(data))
            self.assertIs(data["server"]["automatic_recovery"], choice)

    def test_recovery_requires_yaml_boolean(self):
        for value in ('"false"', '1', 'null'):
            text = DEFAULT.replace("  port:", f"  automatic_recovery: {value}\n  port:")
            with self.assertRaisesRegex(ValueError, "automatic_recovery"):
                config.validate(config.load(text))

    def test_lineup_requires_routable_numbers_and_boolean_enabled(self):
        data = config.load(SAMPLE)
        channel = data["channels"][0]
        del channel["enabled"]
        channel["number"] = 10**18 - 1
        config.validate(data)
        for number in ("101", True, 1.5, None, 0, -1, 10**18):
            channel["number"] = number
            with self.subTest(number=number), self.assertRaisesRegex(ValueError, "channel number"):
                config.validate(data)
        channel["number"] = 101
        for enabled in ("false", 1, None):
            channel["enabled"] = enabled
            with self.subTest(enabled=enabled), self.assertRaisesRegex(ValueError, "enabled"):
                config.validate(data)

    def test_failed_save_preserves_original(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "camera.yaml"
            config.save(path, None, DEFAULT)
            old = path.read_bytes()
            with patch("zookeeper.config.os.replace", side_effect=OSError("failed")):
                with self.assertRaises(OSError):
                    config.save(path, old, DEFAULT.replace("8090", "8091"))
            self.assertEqual(path.read_bytes(), old)
            self.assertEqual(len(list(path.parent.iterdir())), 2)
            link = path.with_name("alias.yaml")
            link.symlink_to(path)
            with self.assertRaises(ValueError):
                config.save(link, old, DEFAULT)
            self.assertTrue(link.is_symlink())

    def test_edit_preserves_untouched_fields(self):
        app = QApplication.instance() or QApplication([])
        data = config.load(SAMPLE)
        channel = data["channels"][0]
        del channel["enabled"]
        channel.update(logo="", custom="keep", server="https://example.org", guide_description=" spaced ")
        original = dict(channel)
        editor = Editor(None, data, channel)
        editor.fields["number"].setText("102")
        editor.enabled.setChecked(False)
        editor.apply()
        self.assertEqual(editor.result(), 0)
        editor.enabled.setChecked(True)
        editor.fields["number"].setText("101")
        editor.name.setText("New name")
        editor.apply()
        self.assertEqual(editor.result(), 1, editor.status.text())
        self.assertEqual(config.load(config.render(data))["channels"][0], dict(original, name="New name"))

    def test_guide_preview(self):
        app = QApplication.instance() or QApplication([])
        apply_theme(app)
        data = config.load(SAMPLE)
        channel = data["channels"][1]
        editor = Editor(None, data, channel)
        editor.tabs.setCurrentIndex(2)
        editor.show()
        app.processEvents()
        preview = editor.guide_preview
        self.assertTrue(preview.clock.isActive())
        editor.fields["dayparts_name"].setText("Zoo & <Friends>")
        editor.fields["dayparts_theme"].setCurrentText("bananas")
        self.assertIn("banana", preview.toPlainText())
        self.assertEqual(preview.toPlainText().count("Zoo & <Friends>"), 4)
        editor.fields["timezone"].setCurrentText("Invalid/Place")
        self.assertIn("valid camera timezone", preview.toPlainText())
        editor.fields["timezone"].setCurrentText("Pacific/Auckland")
        self.assertIn("Pacific/Auckland", preview.toPlainText())
        editor.style.setCurrentText("simple")
        self.assertIn("America/New_York", preview.toPlainText())
        self.assertEqual(preview.toPlainText().count(channel["name"]), 4)
        self.assertEqual(channel["dayparts_theme"], "standard")
        editor.tabs.setCurrentIndex(0)
        self.assertFalse(preview.clock.isActive())
        editor.reject()

    def test_guide_schedule_roundtrip_and_preview(self):
        app = QApplication.instance() or QApplication([])
        data = config.load(SAMPLE)
        channel = data["channels"][1]
        editor = Editor(None, data, channel)
        editor.tabs.setCurrentIndex(2)
        editor.show()
        self.addCleanup(editor.close)
        editor.dst.setChecked(True)
        editor.preview_day.setCurrentIndex(1)
        schedule = ScheduleDialog(editor, {}, "America/New_York")
        self.assertEqual(schedule.start.count(), 48)
        event = BlockDialog(schedule, {})
        event.title.setText("Penguins Eatin’")
        event.description.setText("Lunch & a swim")
        event.apply()
        self.assertEqual(event.result(), 1)
        schedule.blocks.append(event.block)
        schedule.sleep.setChecked(True)
        schedule.modes["playback"].setChecked(True)
        schedule.apply()
        self.assertEqual(schedule.result(), 1, schedule.status.text())
        with patch("zookeeper.__main__.ScheduleDialog", return_value=schedule), \
             patch.object(schedule, "exec", return_value=1):
            editor.edit_schedule()
        app.processEvents()
        preview = editor.guide_preview.toPlainText()
        self.assertIn("Penguins Eatin’", preview)
        self.assertNotIn("Channel Offline", preview)
        self.assertNotIn("guide_blocks", channel)
        editor.apply()
        self.assertEqual(editor.result(), 1, editor.status.text())
        text = config.render(data)
        saved = config.load(text)["channels"][1]
        self.assertIs(saved["dayparts_dst_shift"], True)
        self.assertEqual(saved["offline_hours"], dict(start="16:00", end="08:00", mode="playback"))
        self.assertEqual(saved["guide_blocks"][0]["end"], "10:15")
        self.assertIn("Lunch & a swim", text)
        self.assertIn("# Select a specific camera", text)

    def test_schedule_conflicts_cancellation_and_unknown_fields(self):
        app = QApplication.instance() or QApplication([])
        block = dict(title="Snack", start="10:00", end="10:15", extra="keep")
        draft = dict(guide_blocks=[block])
        dialog = ScheduleDialog(None, draft, "America/Denver")
        dialog.blocks.append(block.copy())
        dialog.apply()
        self.assertIn("overlap", dialog.status.text())
        dialog.refresh(1)
        dialog.remove_block()
        edit = BlockDialog(dialog, dialog.blocks[0])
        edit.title.setText("Lunch")
        edit.days["sat"].setChecked(False)
        edit.apply()
        self.assertEqual(edit.block["extra"], "keep")
        self.assertEqual(len(edit.block["days"]), 6)
        dialog.remove_block()
        dialog.reject()
        self.assertEqual(draft["guide_blocks"][0]["title"], "Snack")

    def test_lineup(self):
        app = QApplication.instance() or QApplication([])
        apply_theme(app)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name).resolve() / "sample.yaml"
        path.write_text(SAMPLE)
        window = Window(path)
        window.search.setText("ozolio")
        self.assertEqual(window.list.count(), 1)
        from PySide6.QtCore import Qt
        self.assertEqual(window.list.item(0).data(Qt.UserRole), 1)
        window.search.setText("disabled")
        self.assertEqual(window.list.count(), 2)
        logos = window.lineup
        with patch("zookeeper.lineup.LOGO", path.parent / "default.png"):
            write_logo(path.parent / "white.png", 0xffffff)
            write_logo(path.parent / "black.png", 0)
            self.assertTrue(logos.logo("white.png")[1])
            self.assertFalse(logos.logo("black.png")[1])
        self.assertIs(logos.logo("missing.png"), logos.fallback)

    def test_lineup_check_skips_and_cancels(self):
        from zookeeper.health import LineupCheck
        from zookeeper.diagnostics import Issue
        from datetime import datetime, timedelta, timezone
        app = QApplication.instance() or QApplication([])
        base = dict(name="Zoo", url="https://example.org/stream?secret=test", source="hls")
        channels = [dict(base, number=n) for n in range(6, 11)]
        channels[0]["enabled"] = False
        channels[1]["offline_hours"] = dict(start="12:00", end="15:00", mode="both")
        channels[2]["offline_hours"] = dict(start="12:00", end="15:00", mode="guide")
        now = datetime.now(timezone.utc)
        before = repr(channels)
        check = LineupCheck(None, channels)
        with patch("zookeeper.health.WorkerJob") as job, patch(
                "zookeeper.health.playback_window",
                side_effect=[(now - timedelta(hours=1), now + timedelta(hours=1)), None, None]):
            check.begin()
            check.step()
            job.assert_not_called()
            check.step()
            job.return_value.started = time.monotonic()
            job.return_value.poll.return_value = (Issue.PRIVATE, b"")
            check.step()
            self.assertIn("Private", check.results.item(2).text())
            self.assertNotIn("secret", check.results.item(2).text())
            check.step()
            check.cancel.click()
            check.step()
            self.assertEqual(job.call_count, 2)
            job.return_value.stop.assert_called_once()
            self.assertEqual((check.skipped, check.failed, check.index), (2, 1, 3))
            self.assertFalse(check.timer.isActive())
            self.assertIn("Not checked", check.results.item(4).text())
            self.assertEqual(before, repr(channels))

    def test_lineup_result_opens_correct_draft(self):
        app = QApplication.instance() or QApplication([])
        window = Window(None)
        data = config.load(DEFAULT)
        data["channels"] = [dict(name=name, number=i, source="hls", url="https://example.org")
                            for i, name in enumerate(("North", "South"), 1)]
        window.text = config.render(data)
        window.search.setText("North")
        with patch("zookeeper.__main__.LineupCheck") as dialog, patch.object(window, "edit") as edit:
            dialog.return_value.exec.return_value = 1
            dialog.return_value.results.currentRow.return_value = 1
            window.check_lineup()
            self.assertEqual(len(dialog.call_args.args[1]), 2)
            edit.assert_called_once_with("edit")
            self.assertIn("South", window.list.currentItem().text())
            self.assertEqual(config.load(window.text), data)

    def test_lineup_timeout_and_close(self):
        from zookeeper.health import LineupCheck
        app = QApplication.instance() or QApplication([])
        for close in (False, True):
            dialog = LineupCheck(None, [dict(number=1, name="Zoo", source="hls",
                                             url="https://example.invalid/test.m3u8")])
            dialog.begin()
            job = dialog.job
            if close:
                dialog.reject()
            else:
                job.deadline = 0
                dialog.step()
                self.assertIn("timed out", dialog.results.item(0).text())
            self.assertIsNotNone(job.process.poll())
            self.assertTrue(job.output.closed)
            self.assertFalse(dialog.timer.isActive())

    def test_editor(self):
        app = QApplication.instance() or QApplication([])
        apply_theme(app)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "sample.yaml"
        path.write_text(SAMPLE)
        window = Window(path)
        data = config.load(window.text)
        channel = {}
        data["channels"].append(channel)
        editor = Editor(window, data, channel)
        editor.changed("https://youtu.be/example")
        self.assertEqual(editor.source.currentText(), "youtube")
        editor.source.setCurrentText("hls")
        editor.choose_source()
        editor.changed("https://youtube.com/watch?v=abc")
        self.assertEqual(editor.source.currentText(), "hls")

        def wait():
            end = time.monotonic() + 25
            while editor.job and time.monotonic() < end:
                app.processEvents()
                time.sleep(.02)
            self.assertIsNone(editor.job)

        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            (base / "index.html").write_text('<iframe title="First" src="first.m3u8"></iframe>'
                                             '<video title="Second" src="second.m3u8"></video>')
            subprocess.run([get_ffmpeg_exe(), "-loglevel", "error", "-f", "lavfi",
                            "-i", "color=c=red:s=320x180:r=10", "-t", "2", "-c:v", "libx264",
                            "-f", "hls", "second.m3u8"], cwd=base, timeout=10, check=True)
            with ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=folder)) as server:
                threading.Thread(target=server.serve_forever, daemon=True).start()
                try:
                    url = f"http://127.0.0.1:{server.server_port}/"
                    write_logo(base / "logo.png", 0xffffff)
                    logos = window.lineup
                    logos.logo(url + "logo.png")
                    logos.logo(url + "logo.png")
                    self.assertEqual(len(logos.pending), 1)
                    editor.url.setText(url)
                    editor.discover()
                    wait()
                    self.assertTrue(logos.logo(url + "logo.png")[1])
                    self.assertEqual(editor.cameras.count(), 3, editor.status.text())
                    editor.select(1)
                    editor.select(2)
                    before = channel.copy()
                    editor.url.setText(url + "missing.m3u8")
                    editor.test()
                    wait()
                    self.assertIn("Could not decode", editor.status.text())
                    self.assertEqual(channel, before)
                    editor.url.setText(url + "second.m3u8")
                    editor.test()
                    wait()
                    self.assertEqual(channel, before)
                    self.assertFalse(editor.frame.pixmap().isNull(), editor.status.text())
                    from zookeeper.health import LineupCheck
                    checks = [dict(number=i, name="Test", source="hls", url=url + name)
                              for i, name in enumerate(("missing.m3u8", "second.m3u8"), 1)]
                    dialog = LineupCheck(window, checks)
                    dialog.begin()
                    end = time.monotonic() + 25
                    while dialog.timer.isActive() and time.monotonic() < end:
                        app.processEvents()
                        time.sleep(.02)
                    self.assertEqual((dialog.failed, dialog.decoded, dialog.progress.value()), (1, 1, 2))
                    self.assertFalse(dialog.results.item(1).icon().isNull())
                    self.assertTrue(dialog.edit.isEnabled())
                    dialog.results.setCurrentRow(0)
                    (base / "missing.m3u8").write_bytes((base / "second.m3u8").read_bytes())
                    dialog.retry.click()
                    self.assertFalse(dialog.retry.isEnabled())
                    end = time.monotonic() + 15
                    while dialog.timer.isActive() and time.monotonic() < end:
                        app.processEvents()
                        time.sleep(.02)
                    self.assertEqual(dialog.outcomes, ["decoded", "decoded"])
                    self.assertEqual((dialog.decoded, dialog.failed, dialog.progress.value()), (2, 0, 2))
                    self.assertTrue(dialog.retry.isEnabled())
                    dialog.retry.click()
                    dialog.cancel.click()
                    self.assertEqual(dialog.outcomes, [None, "decoded"])
                    self.assertIsNone(dialog.job)
                    editor.apply()
                    self.assertEqual(editor.result(), 1, editor.status.text())
                    self.assertEqual(channel["name"], "Second")
                    self.assertEqual(channel["number"], 103)
                    channel["number"] = 101
                    with self.assertRaises(ValueError):
                        config.validate(data)
                finally:
                    editor.stop()
                    server.shutdown()
