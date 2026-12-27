"""Exercise real FFmpeg and HTTP delivery with a local, synthetic MJPEG camera."""
import concurrent.futures
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

import requests

from mjpeg_manager import MJPEGManager
from providers.base import ResolvedStream
from server import DoodahRequestHandler


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg integration requires FFmpeg/ffprobe")
class MJPEGIntegrationTests(unittest.TestCase):
    def test_delivery_shared_worker_restart_and_idle_cleanup(self):
        # Produce valid camera frames without contacting an external service.
        jpeg = subprocess.check_output([
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
            "-i", "testsrc2=size=320x180:rate=10", "-frames:v", "1",
            "-threads", "1", "-c:v", "mjpeg", "-f", "image2pipe", "pipe:1",
        ], timeout=10)
        stop = threading.Event()

        class Camera(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.end_headers()
                try:
                    while not stop.is_set():
                        self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(jpeg)).encode() + b"\r\n\r\n" + jpeg + b"\r\n")
                        self.wfile.flush()
                        stop.wait(.1)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        camera = ThreadingHTTPServer(("127.0.0.1", 0), Camera)
        threading.Thread(target=camera.serve_forever, daemon=True).start()
        source = f"http://127.0.0.1:{camera.server_port}/camera"
        api = ThreadingHTTPServer(("127.0.0.1", 0), DoodahRequestHandler)
        base = f"http://127.0.0.1:{api.server_port}"
        channel = dict(name="Synthetic camera", number=207, enabled=True, source="ozolio", url=source)
        config = dict(channels=[channel], server=dict(host="127.0.0.1", port=api.server_port))
        provider = Mock()
        provider.resolve.return_value = ResolvedStream(
            **{k: channel[k] for k in ("name", "number", "enabled", "source")},
            url=source, guide_title="Test", guide_description="", media_format="MJPEG")
        with tempfile.TemporaryDirectory() as tmp:
            manager = MJPEGManager(Path(tmp), idle_timeout=2, reap_interval=.2)
            with patch("server.MJPEG_MANAGER", manager), patch("server.load_config", return_value=config), \
                 patch.dict("server.PROVIDERS", {"ozolio": provider}), patch("server.log"):
                threading.Thread(target=api.serve_forever, daemon=True).start()
                try:
                    with concurrent.futures.ThreadPoolExecutor(2) as pool:
                        responses = list(pool.map(lambda _: requests.get(base + "/channel/207", timeout=20), range(2)))
                    self.assertTrue(all(r.status_code == 200 for r in responses))
                    first_worker = manager._workers[207]
                    segments = [line for line in responses[0].text.splitlines() if line and not line.startswith("#")]
                    self.assertTrue(segments)
                    data = requests.get(base + segments[-1], timeout=5)
                    self.assertEqual(data.status_code, 200)
                    segment = Path(tmp) / "check.ts"
                    segment.write_bytes(data.content)
                    probe = json.loads(subprocess.check_output([
                        "ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height",
                        "-of", "json", str(segment)], timeout=10))
                    self.assertIn("h264", {s["codec_name"] for s in probe["streams"]})
                    self.assertIn("aac", {s["codec_name"] for s in probe["streams"]})
                    self.assertEqual(first_worker.process.poll(), None)
                    # A crashed encoder is recreated through the stable playlist URL.
                    first_worker.process.kill()
                    first_worker.process.wait(timeout=5)
                    renewed = requests.get(base + "/mjpeg/207/playlist.m3u8", timeout=20)
                    self.assertEqual(renewed.status_code, 200)
                    second_worker = manager._workers[207]
                    self.assertNotEqual(first_worker.generation, second_worker.generation)
                    self.assertEqual(requests.get(base + segments[-1], timeout=5).status_code, 404)
                    # No viewer requests: terminate encoder and delete its generation.
                    deadline = time.monotonic() + 7
                    # The reaper waits for FFmpeg before deleting its files.
                    # An exited process alone does not mean both steps finished.
                    while time.monotonic() < deadline:
                        if (second_worker.process.poll() is not None
                                and not second_worker.playlist_path.parent.exists()):
                            break
                        time.sleep(.1)
                    self.assertIsNotNone(second_worker.process.poll())
                    self.assertFalse(second_worker.playlist_path.parent.exists())
                    # Recover using the real encoder. The next tune must claim
                    # that same advancing session without resolving a fourth URL.
                    manager.idle_timeout = 30
                    stream = provider.resolve.return_value
                    sample = manager.recovery_sample(207, stream, None, lambda: True, 2)
                    recovering = manager._workers[207]
                    self.assertIn(207, manager._warming)
                    for _ in range(2):
                        time.sleep(5)
                        new = manager.recovery_sample(207, stream, sample, lambda: True, 2)
                        self.assertEqual(new[0], sample[0])
                        self.assertNotEqual(new[1], sample[1])
                        sample = new
                    provider.resolve.reset_mock()
                    result = requests.get(base + "/channel/207", timeout=5)
                    self.assertIn(recovering.generation, result.text)
                    self.assertIs(manager._workers[207], recovering)
                    self.assertFalse(manager._warming)
                    provider.resolve.assert_not_called()
                finally:
                    manager.stop_all()
                    api.shutdown()
                    api.server_close()
                    stop.set()
                    camera.shutdown()
                    camera.server_close()


if __name__ == "__main__":
    unittest.main()
