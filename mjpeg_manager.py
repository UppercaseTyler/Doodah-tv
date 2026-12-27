"""On-demand, shared MJPEG encoders; direct HLS streams never enter this path."""

from dataclasses import dataclass
import logging
from pathlib import Path
import shutil
import subprocess
import threading
import time
from uuid import uuid4
from weakref import WeakValueDictionary

import requests


logger = logging.getLogger(__name__)


@dataclass
class MJPEGWorker:
    process: subprocess.Popen
    playlist_path: Path
    generation: str
    last_request: float
    session_info_url: str | None = None
    last_session_check: float = 0
    channel: dict | None = None


class MJPEGManager:
    def __init__(self, output_root=Path("output/mjpeg"), idle_timeout=30,
                 startup_timeout=12, stale_timeout=12, reap_interval=5):
        self.output_root = Path(output_root)
        self.idle_timeout = idle_timeout
        self.startup_timeout = startup_timeout
        self.stale_timeout = stale_timeout
        self.reap_interval = reap_interval
        self._workers = {}
        self._locks = WeakValueDictionary()
        self._warming = set()
        self._guard = threading.Lock()
        self._shutdown = threading.Event()
        self._reaper = None

    def _channel_lock(self, number):
        with self._guard:
            return self._locks.setdefault(number, threading.RLock())

    def _healthy(self, worker):
        if worker.process.poll() is not None:
            return False
        try:
            return time.time() - worker.playlist_path.stat().st_mtime < self.stale_timeout
        except FileNotFoundError:
            return False

    def existing_playlist(self, number, channel=None):
        with self._channel_lock(number):
            worker = self._workers.get(number)
            if (worker and self._healthy(worker)
                    and (channel is None or worker.channel is None or worker.channel == channel)):
                with self._guard:
                    self._warming.discard(number)
                worker.last_request = time.monotonic()
                return worker.playlist_path
            if worker:
                self._stop_locked(number)
            return None

    def recovery_sample(self, number, stream, previous, current, limit, channel=None):
        """Sample one shared encoder. Return None if all warm-up slots are busy."""
        with self._channel_lock(number):
            # A config change may have retired the outage while we waited for
            # this lock. Never start a stale encoder after that retirement.
            if not current():
                return None
            if previous is None:
                # Never reuse a session left from an older fallback generation.
                self._stop_locked(number)
                with self._guard:
                    if len(self._warming) >= limit:
                        return None
                    self._warming.add(number)
            try:
                if previous is None:
                    self.get_or_start(number, stream.url, stream.session_info_url, channel)
                worker = self._workers.get(number)
                if (not worker or not self._healthy(worker)
                        or (previous and previous[0] != worker.generation)):
                    raise RuntimeError("MJPEG recovery session expired")
                lines = worker.playlist_path.read_text().splitlines()
                tail = next(line for line in reversed(lines) if line.endswith(".ts"))
                if not self.segment_content(number, worker.generation, tail):
                    raise ValueError("Empty MJPEG segment")
                return worker.generation, tail
            except Exception:
                if number in self._warming:
                    self._stop_locked(number)
                raise

    def get_or_start(self, number, source_url, session_info_url=None, channel=None):
        with self._channel_lock(number):
            if self._shutdown.is_set():
                raise RuntimeError("MJPEG manager is shutting down")
            existing = self.existing_playlist(number, channel)
            if existing:
                return existing
            # A new directory prevents clients confusing old and new segment names.
            generation = uuid4().hex
            channel_dir = self.output_root / str(number)
            # Remove files left by a previous container/process crash too.
            shutil.rmtree(channel_dir, ignore_errors=True)
            directory = channel_dir / generation
            directory.mkdir(parents=True, exist_ok=True)
            playlist = directory / "playlist.m3u8"
            try:
                process = subprocess.Popen(
                    self._command(source_url, directory),
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
            except Exception:
                shutil.rmtree(directory, ignore_errors=True)
                raise
            worker = MJPEGWorker(process, playlist, generation, time.monotonic(),
                                 session_info_url, time.monotonic(), channel)
            with self._guard:
                self._workers[number] = worker
            try:
                deadline = time.monotonic() + self.startup_timeout
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        raise RuntimeError(f"MJPEG encoder exited with status {process.returncode}")
                    if playlist.exists() and "#EXTINF:" in playlist.read_text():
                        worker.last_request = time.monotonic()
                        self._start_reaper()
                        logger.info("MJPEG channel %s started (source resolution retained, 10 fps)", number)
                        return playlist
                    if self._shutdown.wait(0.1):
                        raise RuntimeError("MJPEG manager is shutting down")
                raise TimeoutError(f"MJPEG channel {number} did not produce HLS in time")
            except Exception:
                self._stop_locked(number)
                raise

    @staticmethod
    def _command(source_url, directory):
        return [
            "ffmpeg", "-hide_banner", "-loglevel", "error",
            "-rw_timeout", "10000000", "-use_wallclock_as_timestamps", "1",
            "-f", "mpjpeg", "-i", source_url,
            "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
            "-map", "0:v:0", "-map", "1:a:0",
            "-vf", "setpts=PTS-STARTPTS,fps=10,scale=trunc(iw/2)*2:trunc(ih/2)*2",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
            "-maxrate", "4M", "-bufsize", "8M", "-threads", "2",
            "-pix_fmt", "yuv420p", "-g", "20", "-sc_threshold", "0",
            "-c:a", "aac", "-b:a", "96k",
            "-f", "hls", "-hls_time", "2", "-hls_list_size", "6",
            "-hls_start_number_source", "epoch",
            "-hls_delete_threshold", "2",
            "-hls_flags", "delete_segments+omit_endlist+independent_segments+temp_file+discont_start",
            "-hls_segment_filename", str(directory / "segment_%09d.ts"),
            str(directory / "playlist.m3u8"),
        ]

    def playlist_content(self, number, playlist):
        with self._channel_lock(number):
            worker = self._workers.get(number)
            if not worker or worker.playlist_path != playlist or not self._healthy(worker):
                raise RuntimeError("MJPEG playlist is no longer live")
            worker.last_request = time.monotonic()
            lines = playlist.read_text().splitlines()
            return "\n".join(
                f"/mjpeg/{number}/{worker.generation}/{line}"
                if line and not line.startswith("#") else line
                for line in lines
            ) + "\n"

    def segment_content(self, number, generation, filename):
        with self._channel_lock(number):
            worker = self._workers.get(number)
            if not worker or worker.generation != generation:
                raise FileNotFoundError("Expired MJPEG session")
            # The HTTP handler restricts filenames; enforce this boundary here too.
            if not filename.startswith("segment_") or not filename.endswith(".ts") or Path(filename).name != filename:
                raise FileNotFoundError("Invalid MJPEG segment")
            content = (worker.playlist_path.parent / filename).read_bytes()
            worker.last_request = time.monotonic()
            return content

    def _start_reaper(self):
        with self._guard:
            if self._reaper is None:
                self._reaper = threading.Thread(target=self._reap_loop,
                                                name="mjpeg-cleanup", daemon=True)
                self._reaper.start()

    def _reap_loop(self):
        while not self._shutdown.wait(self.reap_interval):
            self.reap_idle()

    def reap_idle(self):
        with self._guard:
            numbers = list(self._workers)
        for number in numbers:
            heartbeat = None
            with self._channel_lock(number):
                worker = self._workers.get(number)
                if worker and (time.monotonic() - worker.last_request > self.idle_timeout
                               or not self._healthy(worker)):
                    self._stop_locked(number)
                elif worker and worker.session_info_url and time.monotonic() - worker.last_session_check >= 10:
                    worker.last_session_check = time.monotonic()
                    heartbeat = worker
            if heartbeat:
                # Match the public player's session-info poll without blocking
                # playlist/segment requests on the camera's network response.
                try:
                    response = requests.get(heartbeat.session_info_url, timeout=5)
                    response.raise_for_status()
                    info = response.json()
                    if (info.get("session", {}).get("state") != "Active"
                            or info.get("output", {}).get("state") != "Active"):
                        raise RuntimeError("Ozolio MJPEG session is no longer active")
                except Exception:
                    logger.warning("MJPEG channel %s session check failed; next request will resolve again", number)
                    with self._channel_lock(number):
                        if self._workers.get(number) is heartbeat:
                            self._stop_locked(number)

    def _stop_locked(self, number):
        with self._guard:
            self._warming.discard(number)
            worker = self._workers.pop(number, None)
        if not worker:
            return
        if worker.process.poll() is None:
            worker.process.terminate()
            try:
                worker.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                worker.process.kill()
                worker.process.wait()
        shutil.rmtree(worker.playlist_path.parent, ignore_errors=True)
        logger.info("MJPEG channel %s stopped; output removed", number)

    def stop(self, number):
        with self._channel_lock(number):
            self._stop_locked(number)

    def stop_all(self):
        self._shutdown.set()
        with self._guard:
            numbers = list(self._workers)
        for number in numbers:
            self.stop(number)
        if self._reaper and self._reaper is not threading.current_thread():
            self._reaper.join(timeout=5)
