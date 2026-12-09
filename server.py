from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse
import atexit
import mimetypes
import re

import yaml

from offline_manager import OfflineManager
from mjpeg_manager import MJPEGManager
from providers.hls import HLSProvider
from providers.ozolio import OzolioProvider
from providers.youtube import YouTubeProvider


OUTPUT_DIR = Path("output")
LOGO_DIR = Path("assets/logos")
OFFLINE_OUTPUT_DIR = Path("output/offline")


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


class DoodahRequestHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed_path = urlparse(self.path).path
        log(f"GET {self.path}")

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
        relative_path = path.removeprefix("/offline/")
        file_path = OFFLINE_OUTPUT_DIR / relative_path

        try:
            file_path.resolve().relative_to(
                OFFLINE_OUTPUT_DIR.resolve()
            )
        except ValueError:
            self.send_error(403, "Invalid offline path")
            return

        content_type = (
            mimetypes.guess_type(file_path.name)[0]
            or "application/octet-stream"
        )

        if file_path.suffix == ".m3u8":
            content_type = "application/vnd.apple.mpegurl"

        self.serve_file(
            file_path,
            content_type,
        )

    def serve_mjpeg_file(self, path: str) -> None:
        playlist = re.fullmatch(r"/mjpeg/(\d+)/playlist\.m3u8", path)
        if playlist:
            # Resolve a fresh Ozolio session if the encoder died or stalled.
            self.serve_channel(f"/channel/{playlist[1]}", managed_playlist=True)
            return
        segment = re.fullmatch(r"/mjpeg/(\d+)/([a-f0-9]{32})/(segment_\d+\.ts)", path)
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
        match = re.fullmatch(r"/channel/(\d+)", path)
        if not match:
            self.send_error(404, "Invalid channel")
            return
        channel_number = int(match[1])

        config = load_config()

        for channel in config["channels"]:
            if channel["number"] != channel_number:
                continue
            if not channel.get("enabled", True):
                MJPEG_MANAGER.stop(channel_number)
                self.send_error(404, "Channel disabled")
                return

            try:
                playlist_path = MJPEG_MANAGER.existing_playlist(channel_number)
                stream = None
                if playlist_path is None:
                    provider = PROVIDERS[channel["source"]]
                    stream = provider.resolve(channel)
                    if stream.media_format == "MJPEG":
                        playlist_path = MJPEG_MANAGER.get_or_start(
                            channel_number, stream.url, stream.session_info_url)

                if playlist_path is not None:
                    if managed_playlist:
                        content = MJPEG_MANAGER.playlist_content(channel_number, playlist_path)
                        self.send_media(content.encode("utf-8"), "application/vnd.apple.mpegurl")
                    else:
                        self.send_response(302)
                        self.send_header("Location", f"http://{config['server']['host']}:"
                                         f"{config['server']['port']}/mjpeg/{channel_number}/playlist.m3u8")
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                    return

                log(
                    f"channel={channel_number} "
                    f"name={channel.get('name', 'unknown')} "
                    f"source={channel['source']} "
                    f"resolved={stream.url}"
                )

                if stream.hls_manifest is not None:
                    content = stream.hls_manifest.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/vnd.apple.mpegurl")
                    self.send_header("Content-Length", str(len(content)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(content)
                    return

                self.send_response(302)
                self.send_header("Location", stream.url)
                self.end_headers()
                return

            except Exception as error:
                log(
                    f"channel={channel_number} "
                    f"name={channel.get('name', 'unknown')} "
                    f"unavailable "
                    f"{type(error).__name__}: {error}"
                )

                try:
                    playlist_path = OFFLINE_MANAGER.get_or_start(
                        channel_number
                    )

                    fallback_url = (
                        f"http://{config['server']['host']}:"
                        f"{config['server']['port']}"
                        f"/offline/{channel_number}/"
                        f"{playlist_path.name}"
                    )

                    log(
                        f"channel={channel_number} "
                        f"fallback={fallback_url}"
                    )

                    self.send_response(302)
                    self.send_header(
                        "Location",
                        fallback_url,
                    )
                    self.end_headers()
                    return

                except Exception as fallback_error:
                    log(
                        f"channel={channel_number} "
                        f"fallback_failed "
                        f"{type(fallback_error).__name__}: "
                        f"{fallback_error}"
                    )

                    self.send_response(503)
                    self.send_header(
                        "Content-Type",
                        "text/plain",
                    )
                    self.end_headers()
                    self.wfile.write(
                        b"Channel and fallback unavailable"
                    )
                    return

        log(
            f"channel={channel_number} "
            "not_found"
        )
        self.send_error(404, "Channel not found")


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
    log("  /offline/<channel>/<filename>")

    log("  /mjpeg/<channel>/playlist.m3u8 (on-demand MJPEG conversion)")
    try:
        server.serve_forever()
    finally:
        server.server_close()
        MJPEG_MANAGER.stop_all()
        OFFLINE_MANAGER.stop_all()
