"""On-demand Sleeping Giraffe media, independent of provider recovery checks."""

from dataclasses import dataclass, field
import logging
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
from uuid import uuid4


logger = logging.getLogger(__name__)


@dataclass
class OfflineWorker:
    process: subprocess.Popen
    playlist_path: Path
    last_request: float

    @property
    def generation(self):
        return self.playlist_path.parent.name


@dataclass
class OfflineChannel:
    lock: threading.Lock = field(default_factory=threading.Lock)
    worker: OfflineWorker | None = None
    # Finished playlists and their segments remain readable for a fixed grace period.
    tails: dict[str, float] = field(default_factory=dict)


class OfflineManager:
    def __init__(self, source_path=Path("assets/offline/offline.mp4"),
                 output_root=Path("output/offline"), idle_timeout=30,
                 startup_timeout=15, reap_interval=5, tail_timeout=30,
                 ffmpeg="ffmpeg"):
        self.source_path = Path(source_path)
        self.output_root = Path(output_root)
        self.idle_timeout = idle_timeout
        self.startup_timeout = startup_timeout
        self.reap_interval = reap_interval
        self.tail_timeout = tail_timeout
        self.ffmpeg = ffmpeg
        self._channels = {}
        self._guard = threading.Lock()
        self._shutdown = threading.Event()
        self._reaper = None

    def _channel(self, number):
        with self._guard:
            return self._channels.get(number)

    def _live(self, worker):
        return (worker is not None and worker.process.poll() is None
                and time.monotonic() - worker.last_request < self.idle_timeout
                and not self._shutdown.is_set())

    def get_or_start(self, number) -> Path:
        with self._guard:
            if self._shutdown.is_set():
                raise RuntimeError("Offline manager is shutting down")
            channel = self._channels.setdefault(number, OfflineChannel())
            if self._reaper is None:
                self._reaper = threading.Thread(target=self._reap_loop,
                                                name="offline-cleanup", daemon=True)
                self._reaper.start()

        with channel.lock:
            if self._shutdown.is_set():
                raise RuntimeError("Offline manager is shutting down")
            if self._live(channel.worker):
                channel.worker.last_request = time.monotonic()
                return channel.worker.playlist_path

            self._discard_worker(channel)
            root = self.output_root / str(number)
            # Remove abandoned generations after a crash, preserving draining viewers.
            if not channel.tails and root.exists():
                for path in root.iterdir():
                    if re.fullmatch(r"[a-f0-9]{32}", path.name):
                        shutil.rmtree(path, ignore_errors=True)
            directory = root / uuid4().hex
            directory.mkdir(parents=True)
            playlist = directory / "playlist.m3u8"
            try:
                process = subprocess.Popen(
                    self._command(playlist), stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                channel.worker = OfflineWorker(process, playlist, time.monotonic())
                deadline = time.monotonic() + self.startup_timeout
                while time.monotonic() < deadline:
                    if self._shutdown.is_set():
                        raise RuntimeError("Offline manager is shutting down")
                    if process.poll() is not None:
                        raise RuntimeError(f"Offline FFmpeg exited for channel {number}")
                    if playlist.exists() and b"#EXTINF:" in playlist.read_bytes():
                        channel.worker.last_request = time.monotonic()
                        return playlist
                    self._shutdown.wait(0.1)
                raise TimeoutError(f"Timed out waiting for offline channel {number}")
            except Exception:
                if channel.worker:
                    self._discard_worker(channel)
                else:
                    shutil.rmtree(directory, ignore_errors=True)
                raise

    def _command(self, playlist):
        return [
            self.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
            "-re", "-stream_loop", "-1", "-i", str(self.source_path),
            "-map", "0:v:0", "-map", "0:a:0", "-c", "copy",
            "-f", "hls", "-hls_time", "2", "-hls_list_size", "6",
            "-hls_flags", "delete_segments+omit_endlist+independent_segments+temp_file",
            "-hls_segment_filename", str(playlist.parent / "segment_%06d.ts"),
            str(playlist),
        ]

    def active(self, number, generation):
        channel = self._channel(number)
        if channel is None:
            return False
        with channel.lock:
            return self._live(channel.worker) and channel.worker.generation == generation

    def playlist_content(self, number, generation):
        return self._read(number, generation, "playlist.m3u8")

    def segment_content(self, number, generation, filename):
        if not re.fullmatch(r"segment_[0-9]+\.ts", filename):
            raise FileNotFoundError("Invalid offline segment")
        return self._read(number, generation, filename)

    def _read(self, number, generation, filename):
        channel = self._channel(number)
        if channel is None:
            raise FileNotFoundError("Unknown offline channel")
        with channel.lock:
            if self._live(channel.worker) and channel.worker.generation == generation:
                content = (channel.worker.playlist_path.parent / filename).read_bytes()
                channel.worker.last_request = time.monotonic()
                return content
            if generation in channel.tails and time.monotonic() < channel.tails[generation]:
                content = (self.output_root / str(number) / generation / filename).read_bytes()
                if filename == "playlist.m3u8" and b"#EXT-X-ENDLIST" not in content:
                    content = content.rstrip() + b"\n#EXT-X-ENDLIST\n"
                return content
            raise FileNotFoundError("Expired offline generation")

    def finish(self, number, generation):
        """End exactly this generation. Never terminate a newer fallback."""
        channel = self._channel(number)
        if channel is None:
            return False
        with channel.lock:
            if not self._live(channel.worker) or channel.worker.generation != generation:
                return False
            self._terminate(channel.worker.process)
            channel.worker = None
            channel.tails[generation] = time.monotonic() + self.tail_timeout
            return True

    @staticmethod
    def _terminate(process):
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)

    def _discard_worker(self, channel):
        if channel.worker:
            self._terminate(channel.worker.process)
            shutil.rmtree(channel.worker.playlist_path.parent, ignore_errors=True)
            channel.worker = None

    def _reap_loop(self):
        while not self._shutdown.wait(self.reap_interval):
            self.reap_idle()

    def reap_idle(self):
        with self._guard:
            channels = list(self._channels.items())
        for number, channel in channels:
            # Startup on another channel must not delay idle cleanup.
            if not channel.lock.acquire(blocking=False):
                continue
            try:
                if not self._live(channel.worker):
                    self._discard_worker(channel)
                for generation, expiry in list(channel.tails.items()):
                    if time.monotonic() >= expiry:
                        shutil.rmtree(self.output_root / str(number) / generation,
                                      ignore_errors=True)
                        del channel.tails[generation]
            except (OSError, subprocess.TimeoutExpired):
                logger.exception("Offline channel %s cleanup failed, will retry", number)
            finally:
                channel.lock.release()

    def stop(self, number):
        channel = self._channel(number)
        if channel is None:
            return
        with channel.lock:
            self._discard_worker(channel)
            for generation in channel.tails:
                shutil.rmtree(self.output_root / str(number) / generation, ignore_errors=True)
            channel.tails.clear()

    def stop_all(self):
        self._shutdown.set()
        with self._guard:
            numbers = list(self._channels)
        for number in numbers:
            try:
                self.stop(number)
            except (OSError, subprocess.TimeoutExpired):
                logger.exception("Could not stop offline channel %s", number)
        if self._reaper and self._reaper is not threading.current_thread():
            self._reaper.join(timeout=5)
