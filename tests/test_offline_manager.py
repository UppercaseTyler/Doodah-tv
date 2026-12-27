from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from offline_manager import OfflineManager


class OfflineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.manager = OfflineManager(output_root=self.root, reap_interval=60)
        self.addCleanup(self.manager.stop_all)
        popen = patch("offline_manager.subprocess.Popen", side_effect=self.start)
        self.popen = popen.start()
        self.addCleanup(popen.stop)

    @staticmethod
    def start(command, **kwargs):
        playlist = Path(command[-1])
        playlist.with_name("segment_000000.ts").write_bytes(b"segment")
        playlist.write_text("#EXTM3U\n#EXTINF:2,\nsegment_000000.ts\n")
        process = Mock()
        process.poll.return_value = None
        return process

    def test_shared_worker_and_independent_startup(self):
        entered = threading.Event()
        release = threading.Event()

        def slow_start(command, **kwargs):
            if Path(command[-1]).parent.parent.name == "101":
                entered.set()
                self.assertTrue(release.wait(3))
            return self.start(command)

        self.popen.side_effect = slow_start
        with ThreadPoolExecutor(3) as pool:
            first = pool.submit(self.manager.get_or_start, 101)
            try:
                self.assertTrue(entered.wait(1))
                second = pool.submit(self.manager.get_or_start, 101)
                other = pool.submit(self.manager.get_or_start, 102).result(timeout=1)
                self.assertEqual(other.parent.parent, self.root / "102")
            finally:
                release.set()
            self.assertEqual(first.result(), second.result())
        self.assertEqual(self.popen.call_count, 2)

    def test_finished_generation_is_readable_but_cannot_touch_replacement(self):
        m = self.manager
        with patch("offline_manager.time.monotonic") as clock:
            clock.return_value = 100
            old = m.get_or_start(101).parent
            self.assertRegex(old.name, r"^[0-9a-f]{32}$")
            self.assertTrue(m.finish(101, old.name))
            self.assertFalse(m.active(101, old.name))
            new = m.get_or_start(101).parent
            self.assertNotEqual(old, new)
            clock.return_value = 129
            for _ in range(2):
                final = m.playlist_content(101, old.name)
                self.assertEqual(final.count(b"#EXT-X-ENDLIST"), 1)
                self.assertTrue(final.endswith(b"#EXT-X-ENDLIST\n"))
            self.assertEqual(m.segment_content(101, old.name, "segment_000000.ts"), b"segment")
            self.assertFalse(m.finish(101, old.name))
            self.assertTrue(m.active(101, new.name))
            clock.return_value = 130
            self.assertFalse(m.active(101, new.name))
            with self.assertRaises(FileNotFoundError):
                m.playlist_content(101, old.name)
            m.reap_idle()
            self.assertFalse(old.exists())
            self.assertFalse(new.exists())

    def test_lease_only_renewed_by_valid_reads_or_tunes(self):
        m = self.manager
        with patch("offline_manager.time.monotonic") as clock:
            clock.return_value = 0
            playlist = m.get_or_start(101)
            generation = playlist.parent.name
            clock.return_value = 25
            self.assertEqual(playlist, m.get_or_start(101))
            clock.return_value = 50
            self.assertNotIn(b"ENDLIST", m.playlist_content(101, generation))
            clock.return_value = 75
            m.segment_content(101, generation, "segment_000000.ts")
            clock.return_value = 100
            for filename in ("../playlist.m3u8", "segment_999999.ts", "ffmpeg.log"):
                with self.assertRaises(FileNotFoundError):
                    m.segment_content(101, generation, filename)
            self.assertTrue(m.active(101, generation))
            clock.return_value = 105
            self.assertFalse(m.finish(101, generation))
            with self.assertRaises(FileNotFoundError):
                m.playlist_content(101, generation)
            self.assertNotEqual(m.get_or_start(101), playlist)
            self.assertFalse(playlist.exists())

    def test_crashed_worker_and_shutdown(self):
        m = self.manager
        old = m.get_or_start(101)
        m._channels[101].worker.process.poll.return_value = 1
        self.assertFalse(m.active(101, old.parent.name))
        new = m.get_or_start(101)
        self.assertNotEqual(old, new)
        self.assertFalse(old.exists())
        m.finish(101, new.parent.name)
        active = m.get_or_start(101)
        m.stop_all()
        self.assertFalse(active.exists())
        self.assertFalse(new.exists())
        self.assertFalse(m._reaper.is_alive())
        with self.assertRaises(RuntimeError):
            m.get_or_start(101)

    def test_startup_timeout_kills_and_reaps_uncooperative_process(self):
        process = Mock()
        process.poll.return_value = None
        process.wait.side_effect = [subprocess.TimeoutExpired("ffmpeg", 3), 0]
        self.popen.side_effect = None
        self.popen.return_value = process
        self.manager.startup_timeout = 0
        with self.assertRaises(TimeoutError):
            self.manager.get_or_start(101)
        process.terminate.assert_called_once()
        process.kill.assert_called_once()
        self.assertEqual(process.wait.call_count, 2)
        self.assertFalse(list((self.root / "101").iterdir()))

    def test_startup_failure_removes_files(self):
        self.popen.side_effect = FileNotFoundError("ffmpeg")
        with self.assertRaises(FileNotFoundError):
            self.manager.get_or_start(101)
        self.assertFalse(list((self.root / "101").iterdir()))

    def test_reaper_retries_cleanup_without_abandoning_other_channels(self):
        m = self.manager
        first = m.get_or_start(101)
        second = m.get_or_start(102)
        process = m._channels[101].worker.process
        process.wait.side_effect = [subprocess.TimeoutExpired("ffmpeg", 3),
                                    subprocess.TimeoutExpired("ffmpeg", 3), 0]
        m.idle_timeout = 0
        with self.assertLogs("offline_manager", level="ERROR"):
            m.reap_idle()
        self.assertTrue(first.exists())
        self.assertFalse(second.exists())
        m.reap_idle()
        self.assertFalse(first.exists())


def ffmpeg_path():
    binary = shutil.which("ffmpeg")
    if binary:
        return binary
    try:
        import imageio_ffmpeg
    except ImportError:
        return None
    return imageio_ffmpeg.get_ffmpeg_exe()


class OfflineMediaTests(unittest.TestCase):
    def test_decodable_video_and_silent_aac_in_final_window(self):
        ffmpeg = ffmpeg_path()
        if not ffmpeg:
            self.skipTest("Requires FFmpeg")
        with tempfile.TemporaryDirectory() as tmp:
            m = OfflineManager(output_root=tmp, ffmpeg=ffmpeg, reap_interval=.1,
                               tail_timeout=3)
            try:
                path = m.get_or_start(101)
                generation = path.parent.name
                playlist = m.playlist_content(101, generation).decode()
                segment = next(line for line in playlist.splitlines() if line.endswith(".ts"))
                self.assertTrue(m.finish(101, generation))
                self.assertIn(b"#EXT-X-ENDLIST", m.playlist_content(101, generation))
                data = m.segment_content(101, generation, segment)
                decoded = subprocess.run([
                    ffmpeg, "-hide_banner", "-xerror", "-i", "pipe:0",
                    "-map", "0:v:0", "-frames:v", "1", "-f", "null", "-",
                    "-map", "0:a:0", "-t", "0.25", "-f", "s16le", "pipe:1",
                ], input=data, capture_output=True, timeout=10, check=True)
                self.assertRegex(decoded.stderr.decode(), r"Video: h264")
                self.assertRegex(decoded.stderr.decode(), r"Audio: aac .*48000 Hz, stereo")
                self.assertEqual(decoded.stdout, bytes(12000 * 2 * 2))
                deadline = time.monotonic() + 5
                while path.exists() and time.monotonic() < deadline:
                    time.sleep(.1)
                self.assertFalse(path.exists())
            finally:
                m.stop_all()


if __name__ == "__main__":
    unittest.main()
