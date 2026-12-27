from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse
import atexit
import mimetypes
import re

import yaml

from offline_manager import OfflineManager
from recovery import RecoveryManager
from mjpeg_manager import MJPEGManager
from providers.hls import HLSProvider
from providers.ozolio import OzolioProvider
from providers.youtube import YouTubeProvider


OUTPUT_DIR = Path("output")
LOGO_DIR = Path("assets/logos")


PROVIDERS = {
    "hls": HLSProvider(),
    "youtube": YouTubeProvider(),
    "ozolio": OzolioProvider(),
}

OFFLINE_MANAGER = OfflineManager()
MJPEG_MANAGER = MJPEGManager()
atexit.register(OFFLINE_MANAGER.stop_all)
atexit.register(MJPEG_MANAGER.stop_all)


def log(message: str) -> None:
    timestamp = datetime.now(timezone.utc).isoformat()
    print(f"{timestamp} {message}", flush=True)


def load_config(path: str = "config.yaml") -> dict:
    with open(path, "r", encoding="utf-8") as file:
        return yaml.safe_load(file)


RECOVERY = RecoveryManager(OFFLINE_MANAGER, MJPEG_MANAGER, lambda: load_config())
atexit.register(RECOVERY.stop_all)


class DoodahRequestHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed_path = urlparse(self.path).path
        log(f"GET {parsed_path}")

        if parsed_path == "/playlist.m3u":
            self.serve_file(
                OUTPUT_DIR / "playlist.m3u",
                "audio/x-mpegurl",
            )
            return

        if parsed_path == "/guide.xml":
            self.serve_file(
                OUTPUT_DIR / "guide.xml",
                "application/xml",
            )
            return

        if parsed_path.startswith("/channel/"):
            self.serve_channel(parsed_path)
            return

        if parsed_path.startswith("/mjpeg/"):
            self.serve_mjpeg_file(parsed_path)
            return

        if parsed_path.startswith("/logos/"):
            filename = unquote(parsed_path.removeprefix("/logos/"))
            logo_path = LOGO_DIR / filename
            try:
                logo_path.resolve().relative_to(LOGO_DIR.resolve())
            except ValueError:
                self.send_error(403, "Invalid logo path")
                return
            content_type = (
                mimetypes.guess_type(filename)[0]
                or "application/octet-stream"
            )
            self.serve_file(
                logo_path,
                content_type,
            )
            return

        if parsed_path.startswith("/offline/"):
            self.serve_offline_file(parsed_path)
            return

        self.send_error(404, "Not Found")

    def serve_file(
        self,
        file_path: Path,
        content_type: str,
    ) -> None:
        if not file_path.exists():
            self.send_error(404, "File not found")
            return

        content = file_path.read_bytes()

        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def serve_offline_file(self, path: str) -> None:
        match = re.fullmatch(r"/offline/([0-9]{1,18})/([a-f0-9]{32})/(playlist\.m3u8|segment_[0-9]+\.ts)", path)
        if not match:
            self.send_error(404, "Invalid fallback path")
            return
        number, generation, filename = int(match[1]), match[2], match[3]
        try:
            RECOVERY.scheduled_media(number, generation)
            if filename == "playlist.m3u8":
                content = OFFLINE_MANAGER.playlist_content(number, generation)
                content_type = "application/vnd.apple.mpegurl"
            else:
                content = OFFLINE_MANAGER.segment_content(number, generation, filename)
                content_type = "video/mp2t"
        except FileNotFoundError:
            self.send_error(404, "Expired fallback")
            return
        self.send_media(content, content_type)
        RECOVERY.requested(number, generation)

    def serve_mjpeg_file(self, path: str) -> None:
        playlist = re.fullmatch(r"/mjpeg/([0-9]{1,18})/playlist\.m3u8", path)
        if playlist:
            # Resolve a fresh Ozolio session if the encoder died or stalled.
            self.serve_channel(f"/channel/{playlist[1]}", managed_playlist=True)
            return
        segment = re.fullmatch(r"/mjpeg/([0-9]{1,18})/([a-f0-9]{32})/(segment_\d+\.ts)", path)
        if not segment:
            self.send_error(404, "Invalid MJPEG path")
            return
        try:
            content = MJPEG_MANAGER.segment_content(int(segment[1]), segment[2], segment[3])
        except FileNotFoundError:
            self.send_error(404, "MJPEG segment expired")
            return
        self.send_media(content, "video/mp2t")

    def send_media(self, content: bytes, content_type: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(content)

    def serve_channel(self, path: str, managed_playlist=False) -> None:
        match = re.fullmatch(r"/channel/([0-9]{1,18})", path)
        if not match:
            self.send_error(404, "Invalid channel")
            return
        channel_number = int(match[1])

        config = load_config()
        channel = next((c for c in config["channels"] if c["number"] == channel_number), None)
        if not channel or not channel.get("enabled", True):
            with RECOVERY.tune_lock(channel_number):
                RECOVERY.forget(channel_number)
                MJPEG_MANAGER.stop(channel_number)
            self.send_error(404, "Channel disabled" if channel else "Channel not found")
            return
        try:
            kind, payload = RECOVERY.tune(
                channel, config.get("server", {}), managed_playlist, self._tune,
            )
        except Exception as error:
            log(f"channel={channel_number} fallback_failed={type(error).__name__}")
            self.send_error(503, "Channel and fallback unavailable")
            return

        # A downstream disconnect must never create a provider outage.
        if kind == "playlist":
            self.send_media(payload.encode("utf-8"), "application/vnd.apple.mpegurl")
        else:
            self.send_response(302)
            self.send_header("Location", payload)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()

    def _tune(self, channel, settings, managed_playlist):
        number = channel["number"]
        auto = settings.get("automatic_recovery") is True
        scheduled, window = RECOVERY.scheduled_tune(channel)
        if not auto and not scheduled:
            RECOVERY.forget(number, keep_schedule=bool(window))
        if not scheduled and (not auto or not RECOVERY.sleeping(channel)):
            try:
                playlist = MJPEG_MANAGER.existing_playlist(number, channel)
                if playlist is None:
                    stream = RECOVERY.confirmed(channel) if auto else None
                    confirmed = stream is not None
                    if not confirmed:
                        stream = PROVIDERS[channel["source"]].resolve(channel)
                    if auto and not RECOVERY.allow_direct(channel, confirmed=confirmed):
                        raise RuntimeError("Direct stream unavailable on retry")
                    if stream.media_format != "MJPEG":
                        if stream.hls_manifest is not None:
                            return "playlist", stream.hls_manifest
                        return "redirect", stream.url
                    playlist = MJPEG_MANAGER.get_or_start(
                        number, stream.url, stream.session_info_url, channel,
                    )
                if managed_playlist:
                    return "playlist", MJPEG_MANAGER.playlist_content(number, playlist)
                return "redirect", (f"http://{settings['host']}:{settings['port']}"
                                    f"/mjpeg/{number}/playlist.m3u8")
            except Exception as error:
                # Resolver messages and URLs may contain signed query parameters.
                log(f"channel={number} unavailable={type(error).__name__}")

        path = (RECOVERY.fallback(channel) if auto and not scheduled
                else OFFLINE_MANAGER.get_or_start(number))
        RECOVERY.track_schedule(number, path.parent.name, window)
        return "redirect", (f"http://{settings['host']}:{settings['port']}"
                            f"/offline/{number}/{path.parent.name}/{path.name}")


def start_server(server_config: dict) -> None:
    bind = server_config["bind"]
    port = server_config["port"]

    server = ThreadingHTTPServer(
        (bind, port),
        DoodahRequestHandler,
    )

    log(f"Serving Doodah TV on {bind}:{port}")
    log("Available routes:")
    log("  /playlist.m3u")
    log("  /guide.xml")
    log("  /channel/<number>")
    log("  /offline/<channel>/<generation>/<filename>")

    log("  /mjpeg/<channel>/playlist.m3u8 (on-demand MJPEG conversion)")
    try:
        server.serve_forever()
    finally:
        server.server_close()
        RECOVERY.stop_all()
        MJPEG_MANAGER.stop_all()
        OFFLINE_MANAGER.stop_all()
