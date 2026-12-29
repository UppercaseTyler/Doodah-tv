import io
import os
from pathlib import Path
import tempfile
from concurrent.futures import ThreadPoolExecutor
import time
import unittest
from unittest.mock import Mock, patch

from mjpeg_manager import MJPEGManager
from providers.base import ResolvedStream
from providers.ozolio import OzolioProvider
from server import DoodahRequestHandler


CHANNEL = dict(name="Sample", number=207, enabled=True, source="ozolio", url="https://camera.example")
SERVER = dict(host="192.0.2.1", port=8090)


def output(format, **kwargs):
    return dict(id="1", media="LIVE", origin="camera", type="general", formats=format, **kwargs)


class OzolioFormatTests(unittest.TestCase):
    def test_hls_preferred_even_when_mjpeg_is_listed_first(self):
        hls = output("MJPEG;M3U8;")
        self.assertEqual(OzolioProvider().find_output([output(["MJPEG"]), hls]), (hls, "M3U8"))

    def test_mjpeg_fallback_accepts_list_and_string_formats_but_not_preroll(self):
        for formats in ("MJPEG;IMAGE;", ["MJPEG", "IMAGE"]):
            live = output(formats)
            preroll = dict(output(formats), type="preroll")
            self.assertEqual(OzolioProvider().find_output([preroll, live]), (live, "MJPEG"))
        with self.assertRaises(ValueError):
            OzolioProvider().find_output([output("IMAGE;")])
        with self.assertRaises(ValueError):
            OzolioProvider().find_output([output("NOTMJPEG;")])

    def test_mjpeg_resolution_preserves_metadata_and_requests_correct_format(self):
        p = OzolioProvider()
        with patch.object(p, "resolve_object_id", return_value="CID_TEST"), \
             patch.object(p, "initialize_session", return_value={"session": {"id": "SID_TEST"}, "outputs": [output("MJPEG;")]}), \
             patch.object(p, "open_output", return_value={"output": {"source": "https://relay.example/mjpeg?session=1"}}) as opened:
            implicit = CHANNEL.copy()
            del implicit["enabled"]
            stream = p.resolve(implicit)
        self.assertTrue(stream.enabled)
        self.assertEqual(stream.media_format, "MJPEG")
        self.assertEqual(stream.number, 207)
        opened.assert_called_once_with(p.DEFAULT_SERVER, "SID_TEST", "1", "MJPEG")


class ManagerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.manager = MJPEGManager(Path(tmp.name), reap_interval=3600, startup_timeout=.05)
        self.addCleanup(self.manager.stop_all)
        self.processes = []

        def spawn(command, **kwargs):
            process = Mock()
            process.returncode = 0
            process.poll.return_value = None
            process.terminate.side_effect = lambda: setattr(process.poll, "return_value", 0)
            playlist = Path(command[-1])
            playlist.write_text("#EXTM3U\n#EXTINF:2,\nsegment_000000000.ts\n")
            (playlist.parent / "segment_000000000.ts").write_bytes(b"video")
            self.processes.append(process)
            return process

        p = patch("mjpeg_manager.subprocess.Popen", side_effect=spawn)
        p.start()
        self.addCleanup(p.stop)

    def test_concurrent_tune_ins_share_worker_and_idle_requests_extend_lease(self):
        with ThreadPoolExecutor(4) as pool:
            paths = list(pool.map(lambda _: self.manager.get_or_start(207, "https://camera.example"), range(4)))
        self.assertEqual(len(set(paths)), 1)
        self.assertEqual(len(self.processes), 1)
        worker = self.manager._workers[207]
        worker.last_request -= 100
        self.assertEqual(self.manager.segment_content(207, worker.generation, "segment_000000000.ts"), b"video")
        self.manager.reap_idle()
        self.assertIn(207, self.manager._workers)
        worker.last_request -= 100
        self.manager.reap_idle()
        self.assertFalse(paths[0].exists())
        self.processes[0].terminate.assert_called_once()

    def test_recovery_cannot_start_retired_camera_or_accumulate_encoders(self):
        m = self.manager
        stream = Mock(url="https://camera.example/live", session_info_url=None)
        self.assertIsNone(m.recovery_sample(207, stream, None, lambda: False, 2))
        self.assertFalse(self.processes)
        first = m.recovery_sample(207, stream, None, lambda: True, 2)
        self.assertEqual(first, m.recovery_sample(207, stream, first, lambda: True, 2))
        m.recovery_sample(208, stream, None, lambda: True, 2)
        self.assertIsNone(m.recovery_sample(209, stream, None, lambda: True, 2))
        self.assertEqual(len(self.processes), 2)
        self.assertEqual(m.existing_playlist(207).parent.name, first[0])
        self.assertIsNotNone(m.recovery_sample(209, stream, None, lambda: True, 2))
        self.assertEqual(m._warming, {208, 209})
        m.stop(208)
        self.assertEqual(m._warming, {209})

    def test_recovered_worker_cannot_be_claimed_by_a_replacement_camera(self):
        stream = Mock(url="https://camera.example/live", session_info_url=None)
        self.manager.recovery_sample(207, stream, None, lambda: True, 2, CHANNEL)
        changed = dict(CHANNEL, url="https://camera.example/another")
        self.assertIsNone(self.manager.existing_playlist(207, changed))
        self.assertFalse(self.manager._workers)
        self.assertFalse(self.manager._warming)

    def test_recovery_rejects_missing_segment_and_releases_slot(self):
        stream = Mock(url="https://camera.example/live", session_info_url=None)
        first = self.manager.recovery_sample(207, stream, None, lambda: True, 1)
        worker = self.manager._workers[207]
        (worker.playlist_path.parent / first[1]).unlink()
        with self.assertRaises(FileNotFoundError):
            self.manager.recovery_sample(207, stream, first, lambda: True, 1)
        self.assertFalse(self.manager._warming)
        self.assertFalse(self.manager._workers)

    def test_dead_and_stale_workers_are_replaced_with_new_segment_namespace(self):
        first = self.manager.get_or_start(207, "https://camera.example/old")
        content = self.manager.playlist_content(207, first)
        generation = self.manager._workers[207].generation
        self.assertIn(f"/mjpeg/207/{generation}/segment_000000000.ts", content)
        self.processes[0].poll.return_value = 1
        second = self.manager.get_or_start(207, "https://camera.example/new")
        self.assertNotEqual(first, second)
        self.assertFalse(first.exists())
        with self.assertRaises(FileNotFoundError):
            self.manager.segment_content(207, generation, "segment_000000000.ts")
        os.utime(second, (time.time() - 60,) * 2)
        self.assertIsNone(self.manager.existing_playlist(207))
        self.assertNotIn(207, self.manager._workers)

    def test_startup_failure_and_timeout_terminate_and_remove_output(self):
        for exits in (True, False):
            def broken(command, **kwargs):
                process = Mock()
                process.poll.return_value = 1 if exits else None
                process.returncode = 1
                self.processes.append(process)
                return process
            with self.subTest(exits=exits), patch("mjpeg_manager.subprocess.Popen", side_effect=broken):
                with self.assertRaises((RuntimeError, TimeoutError)):
                    self.manager.get_or_start(207, "https://camera.example")
                self.assertNotIn(207, self.manager._workers)
                self.assertFalse(list(self.manager.output_root.glob("207/*")))
                if not exits:
                    self.processes[-1].terminate.assert_called_once()

    @patch("mjpeg_manager.requests.get")
    def test_session_keepalive_and_expiry_force_fresh_resolution(self, get):
        path = self.manager.get_or_start(207, "https://camera.example", "https://relay.example/info")
        worker = self.manager._workers[207]
        worker.last_session_check -= 20
        get.return_value.json.return_value = {"session": {"state": "Active"}, "output": {"state": "Active"}}
        self.manager.reap_idle()
        self.assertTrue(path.exists())
        get.assert_called_once_with("https://relay.example/info", timeout=5)
        worker.last_session_check -= 20
        get.return_value.json.return_value = {"session": {"state": "Expired"}}
        self.manager.reap_idle()
        self.assertFalse(path.exists())
        self.assertIsNone(self.manager.existing_playlist(207))

    def test_segment_path_cannot_escape_and_shutdown_rejects_new_workers(self):
        self.manager.get_or_start(207, "https://camera.example")
        generation = self.manager._workers[207].generation
        with self.assertRaises(FileNotFoundError):
            self.manager.segment_content(207, generation, "../config.ts")
        self.manager.stop_all()
        with self.assertRaises(RuntimeError):
            self.manager.get_or_start(207, "https://camera.example")


class MJPEGRouteTests(unittest.TestCase):
    def handler(self):
        handler = object.__new__(DoodahRequestHandler)
        handler.wfile = io.BytesIO()
        for method in ("send_response", "send_header", "end_headers", "send_error"):
            setattr(handler, method, Mock())
        return handler

    @patch("server.log")
    @patch("server.load_config", return_value={"channels": [CHANNEL], "server": SERVER})
    @patch("server.MJPEG_MANAGER")
    @patch("server.PROVIDERS")
    def test_initial_request_starts_worker_and_next_playlist_request_reuses_it(self, providers, manager, config, log):
        manager.existing_playlist.return_value = None
        manager.get_or_start.return_value = Path("output/mjpeg/test/playlist.m3u8")
        providers["ozolio"].resolve.return_value = ResolvedStream(**{k: CHANNEL[k] for k in ("name", "number", "enabled", "source")}, url="https://camera.example/mjpeg", guide_title="Sample", guide_description="", media_format="MJPEG")
        h = self.handler()
        h.serve_channel("/channel/207")
        h.send_header.assert_any_call("Location", "http://192.0.2.1:8090/mjpeg/207/playlist.m3u8")
        manager.existing_playlist.return_value = manager.get_or_start.return_value
        manager.playlist_content.return_value = "#EXTM3U\n/mjpeg/207/test/segment_0.ts\n"
        h = self.handler()
        h.serve_mjpeg_file("/mjpeg/207/playlist.m3u8")
        h.send_response.assert_called_once_with(200)
        self.assertEqual(h.wfile.getvalue(), manager.playlist_content.return_value.encode())
        providers["ozolio"].resolve.assert_called_once()

    @patch("server.log")
    @patch("server.load_config", return_value={"channels": [CHANNEL], "server": SERVER})
    @patch("server.MJPEG_MANAGER")
    @patch("server.OFFLINE_MANAGER")
    @patch("server.PROVIDERS")
    def test_worker_failure_uses_existing_sleeping_fallback(self, providers, offline, manager, config, log):
        manager.existing_playlist.return_value = None
        providers["ozolio"].resolve.side_effect = RuntimeError("Source offline")
        offline.get_or_start.return_value = Path("output/offline/207/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/playlist.m3u8")
        h = self.handler()
        h.serve_mjpeg_file("/mjpeg/207/playlist.m3u8")
        h.send_header.assert_any_call("Location", "http://192.0.2.1:8090/offline/207/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/playlist.m3u8")

    @patch("server.MJPEG_MANAGER")
    def test_invalid_segment_routes_are_rejected_without_touching_worker(self, manager):
        for path in ("/mjpeg/207/../config.yaml", "/mjpeg/207/" + "a"*32 + "/%2e%2e/config.yaml"):
            h = self.handler()
            h.serve_mjpeg_file(path)
            h.send_error.assert_called_once_with(404, "Invalid MJPEG path")
        manager.segment_content.assert_not_called()


if __name__ == "__main__":
    unittest.main()
