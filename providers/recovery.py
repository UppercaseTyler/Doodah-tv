"""Bounded HLS samples for recovery and direct-stream retries."""
from dataclasses import asdict, dataclass
from urllib.parse import urljoin, urlsplit

import m3u8
import requests

from providers.base import Provider, ResolvedStream


class _Unavailable(ValueError):
    """Clear evidence of missing media, distinct from unsupported HLS features."""


@dataclass(frozen=True)
class Track:
    url: str
    sequence: int
    explicit_sequence: bool
    tail: tuple
    interval: float


@dataclass(frozen=True)
class Observation:
    stream: ResolvedStream
    interval: float
    advanced: bool
    tracks: tuple[Track, ...] = ()

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, data):
        tracks = tuple(Track(**{**item, "tail": tuple(item["tail"])}) for item in data["tracks"])
        return cls(ResolvedStream(**data["stream"]), data["interval"], data["advanced"], tracks)


def read_manifest(url):
    with requests.get(url, timeout=(4, 6), stream=True) as response:
        response.raise_for_status()
        data = bytearray()
        for chunk in response.iter_content(16384):
            data.extend(chunk)
            if len(data) > 1024 * 1024:
                raise ValueError("Oversized HLS playlist")
        content = data.decode("utf-8-sig")
        if not content.strip().startswith("#EXTM3U"):
            raise _Unavailable("Invalid HLS header")
        return content, response.url


def _byte_range(segments):
    # An omitted offset continues the preceding range on the same resource.
    end = None
    previous_uri = None
    for segment in segments:
        if not segment.byterange:
            end = None
            continue
        length, separator, offset = segment.byterange.partition("@")
        if separator:
            start = int(offset)
        elif previous_uri == segment.uri and end is not None:
            start = end
        else:
            raise ValueError("Ambiguous segment byte range")
        if start < 0 or int(length) <= 0:
            raise ValueError("Invalid segment byte range")
        end = start + int(length)
        previous_uri = segment.uri
    return start, end - start


def _sample(segments, url):
    start = 0
    size = 4096
    if segments[-1].byterange:
        start, length = _byte_range(segments)
        size = min(size, length)
    headers = {"Range": f"bytes={start}-{start + size - 1}", "Accept-Encoding": "identity"}
    with requests.get(url, headers=headers, timeout=(4, 6), stream=True) as response:
        response.raise_for_status()
        if start and not response.headers.get("Content-Range", "").startswith(f"bytes {start}-"):
            raise ValueError("Segment byte range unavailable")
        kind = response.headers.get("Content-Type", "").lower()
        if response.status_code not in (200, 206):
            raise ValueError("Invalid segment response")
        if kind.startswith(("text/html", "application/json")):
            raise _Unavailable("Non-media segment response")
        if kind.startswith("text/"):
            raise ValueError("Unexpected segment content type")
        sample = next(response.iter_content(size), b"")
        prefix = sample.lstrip().lower()
        if not sample or prefix.startswith((b"<!doctype html", b"<html", b"#extm3u")):
            raise _Unavailable("Missing media bytes")
        if prefix.startswith((b"<", b"{")):
            # Encrypted bytes can also start with punctuation.
            raise ValueError("Ambiguous media bytes")


def _track(url, content, base):
    playlist = m3u8.loads(content, uri=base)
    if playlist.is_endlist:
        raise _Unavailable("Ended HLS media")
    if (playlist.is_variant or not playlist.segments
            or not playlist.target_duration or playlist.target_duration <= 0):
        raise ValueError("Expected live HLS media")
    segment = playlist.segments[-1]
    if not segment.uri or segment.duration <= 0 or segment.gap_tag:
        raise ValueError("Invalid live segment")
    segment_url = urljoin(base, segment.uri)
    _sample(playlist.segments, segment_url)
    return Track(url, playlist.media_sequence + len(playlist.segments) - 1,
                 "#EXT-X-MEDIA-SEQUENCE:" in content,
                 (urlsplit(segment_url).path, segment.byterange), playlist.target_duration / 2)


def _media(url):
    content, base = read_manifest(url)
    return _track(url, content, base)


def _initial_tracks(stream):
    if stream.hls_manifest:
        content, base = stream.hls_manifest, stream.url
    else:
        content, base = read_manifest(stream.url)
    return _tracks(stream.url, content, base)


def _tracks(url, content, base, *, direct=False):
    playlist = m3u8.loads(content, uri=base)
    if not playlist.is_variant:
        return (_track(url, content, base),)
    if direct and len(playlist.playlists) != 1:
        # The bridge may select a different variant. Don't condemn the master
        # based on one rendition, or walk every alternative on a retry.
        return ()
    variant = max(playlist.playlists, key=lambda item: item.stream_info.bandwidth)
    urls = [urljoin(base, variant.uri)]
    if variant.stream_info.audio:
        group = [item for item in playlist.media
                 if item.type == "AUDIO" and item.group_id == variant.stream_info.audio]
        if not group:
            raise ValueError("Missing HLS audio group")
        audio = next((item for item in group if item.default == "YES"), group[0])
        if audio.uri and (not direct or len(group) == 1):
            urls.append(urljoin(base, audio.uri))
    return tuple(_media(url) for url in urls)


def verify_direct(channel: dict) -> bool:
    """Allow direct delivery unless a retry shows a definite failure.

    The caller bounds wall time. Read at most one master and two media tracks,
    preserving the bridge's choice of alternate video and audio renditions.
    """
    try:
        url = channel["url"]
        content, base = read_manifest(url)
        _tracks(url, content, base, direct=True)
    except _Unavailable:
        return False
    except requests.HTTPError as error:
        return error.response is None or error.response.status_code not in (404, 410, 503)
    except Exception:
        # A timeout, unsupported range or parser failure isn't proof of outage.
        return True
    return True


def check(provider: Provider, channel: dict, previous: Observation | None = None) -> Observation:
    """Resolve once per attempt. The caller verifies MJPEG through its conversion worker."""
    stream = previous.stream if previous else provider.resolve(channel)
    if stream.media_format == "MJPEG":
        return Observation(stream, 2.0, True)
    if stream.media_format != "M3U8":
        raise ValueError("Unsupported recovery format")
    if previous:
        tracks = tuple(_media(track.url) for track in previous.tracks)
        for old, new in zip(previous.tracks, tracks):
            if new.sequence < old.sequence:
                raise ValueError("Live sequence regressed")
            if new.sequence == old.sequence and (old.explicit_sequence or new.tail == old.tail):
                # Keep the last complete baseline until every track has advanced.
                return Observation(stream, previous.interval, False, previous.tracks)
    else:
        tracks = _initial_tracks(stream)
    interval = max(track.interval for track in tracks)
    return Observation(stream, max(1.0, interval), True, tracks)
