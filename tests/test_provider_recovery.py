import json
import subprocess
import unittest
from unittest.mock import Mock, patch

import requests

from providers.hls import HLSProvider
from providers.recovery import Observation, check, verify_direct
from providers.youtube import YouTubeProvider


CHANNEL = dict(name="Camera", number=101, enabled=True, source="hls",
               url="https://example.org/live")
BASE = "https://cdn.example.org/path/"
MASTER = """#EXTM3U
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="en",NAME="English",DEFAULT=YES,URI="audio.m3u8?k=a%2Fb"
#EXT-X-STREAM-INF:BANDWIDTH=1000,AUDIO="en"
video.m3u8?k=1&k=2
"""


def media(sequence):
    return (f"#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXT-X-MEDIA-SEQUENCE:{sequence}\n"
            f"#EXTINF:6,\n{sequence}.ts?sig=abc%2Fxyz\n")


def response(body, url=BASE + "index.m3u8"):
    data = body.encode() if isinstance(body, str) else body
    result = Mock(url=url, headers={}, status_code=200)
    result.iter_content.return_value = iter([data])
    result.__enter__ = Mock(return_value=result)
    result.__exit__ = Mock(return_value=False)
    return result


@patch("providers.recovery.requests.get")
class RecoveryTests(unittest.TestCase):
    def test_omitted_enabled_defaults_to_live_lookup(self, get):
        channel = CHANNEL.copy()
        del channel["enabled"]
        get.side_effect = [response(media(1)), response(b"video")]
        self.assertTrue(check(HLSProvider(), channel).stream.enabled)

    def test_direct_retry_samples_signed_video_and_audio_once(self, get):
        get.side_effect = [response(MASTER), response(media(1)), response(b"video"),
                           response(media(2)), response(b"audio")]
        self.assertTrue(verify_direct(CHANNEL))
        self.assertEqual([call.args[0] for call in get.call_args_list], [
            CHANNEL["url"], BASE + "video.m3u8?k=1&k=2", BASE + "1.ts?sig=abc%2Fxyz",
            BASE + "audio.m3u8?k=a%2Fb", BASE + "2.ts?sig=abc%2Fxyz"])
        self.assertEqual(get.call_args.kwargs["headers"]["Range"], "bytes=0-4095")

    def test_direct_retry_definite_failures(self, get):
        for status in (404, 410, 503):
            error = requests.HTTPError(response=Mock(status_code=status))
            for prefix in ([], [response(media(1))],
                           [response(MASTER), response(media(1)), response(b"video")]):
                with self.subTest(status=status, depth=len(prefix)):
                    get.side_effect = [*prefix, error]
                    self.assertFalse(verify_direct(CHANNEL))
        for replies in ([response("<html>Offline</html>")],
                        [response(media(1) + "#EXT-X-ENDLIST\n")],
                        [response(media(1)), response(b"")]):
            get.side_effect = replies
            self.assertFalse(verify_direct(CHANNEL))

    def test_direct_retry_inconclusive_allows_bridge_to_try(self, get):
        for error in (requests.Timeout(), requests.ConnectionError(), requests.HTTPError(),
                      requests.HTTPError(response=Mock(status_code=403)),
                      requests.HTTPError(response=Mock(status_code=429)),
                      ValueError("Unsupported HLS feature")):
            get.side_effect = [response(media(1)), error]
            self.assertTrue(verify_direct(CHANNEL))
        get.side_effect = [response(media(1).replace("1.ts", "#EXT-X-BYTERANGE:32@128\n1.ts")),
                           response(b"Range ignored")]
        self.assertTrue(verify_direct(CHANNEL))
        get.side_effect = [response(media(1)), response(b"{\xff\x1a")]
        self.assertTrue(verify_direct(CHANNEL))

    def test_direct_retry_skips_ambiguous_variants(self, get):
        get.side_effect = [response(MASTER + "#EXT-X-STREAM-INF:BANDWIDTH=500\nlow.m3u8\n")]
        self.assertTrue(verify_direct(CHANNEL))
        get.assert_called_once()
        get.reset_mock()
        alternate = '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="en",NAME="Other",URI="other.m3u8"\n'
        get.side_effect = [response(MASTER + alternate), response(media(1)), response(b"v")]
        self.assertTrue(verify_direct(CHANNEL))
        self.assertEqual(get.call_count, 3)

    def test_redirect_and_signed_urls_across_observations(self, get):
        provider = Mock()
        provider.resolve.return_value = HLSProvider().resolve(CHANNEL)
        get.side_effect = [response(MASTER)] + [
            item for n in (1, 1, 2, 1, 2, 2)
            for item in (response(media(n)), response(b"media"))
        ]
        first = check(provider, CHANNEL)
        self.assertEqual(first.interval, 3)
        self.assertEqual(get.call_args_list[1].args[0], BASE + "video.m3u8?k=1&k=2")
        self.assertEqual(get.call_args_list[2].args[0], BASE + "1.ts?sig=abc%2Fxyz")
        self.assertEqual(get.call_args_list[3].args[0], BASE + "audio.m3u8?k=a%2Fb")
        later = check(provider, CHANNEL, Observation.from_dict(json.loads(json.dumps(first.to_dict()))))
        self.assertFalse(later.advanced)
        self.assertTrue(check(provider, CHANNEL, later).advanced)
        provider.resolve.assert_called_once_with(CHANNEL)

    def test_selected_youtube_master_requires_audio_bytes(self, get):
        stream = HLSProvider().resolve(CHANNEL)
        stream.hls_manifest = MASTER.replace("video.m3u8", BASE + "video.m3u8")
        get.side_effect = [response(media(1)), response(b"video"), response(media(1)), response(b"")]
        with self.assertRaises(ValueError):
            check(Mock(resolve=Mock(return_value=stream)), CHANNEL)

    def test_invalid_or_ended(self, get):
        for body in ("<html>", "#EXTM3U", media(3) + "#EXT-X-ENDLIST\n", "x" * 1048577):
            get.return_value = response(body)
            with self.assertRaises(ValueError):
                check(HLSProvider(), CHANNEL)

    def test_implicit_range_samples_latest_offset(self, get):
        body = ("#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXTINF:6,\n#EXT-X-BYTERANGE:100@0\n"
                "live.ts\n#EXTINF:6,\n#EXT-X-BYTERANGE:100\nlive.ts\n")
        segment = response(b"media")
        segment.status_code = 206
        segment.headers["Content-Range"] = "bytes 100-199/200"
        get.side_effect = [response(body), segment]
        check(HLSProvider(), CHANNEL)
        self.assertEqual(get.call_args.kwargs["headers"]["Range"], "bytes=100-199")

    def test_stale_then_regressed(self, get):
        get.side_effect = [item for n in (5, 5, 4)
                           for item in (response(media(n)), response(b"media"))]
        first = check(HLSProvider(), CHANNEL)
        self.assertFalse(check(HLSProvider(), CHANNEL, first).advanced)
        with self.assertRaises(ValueError):
            check(HLSProvider(), CHANNEL, first)

    def test_mjpeg_delegates_to_manager(self, get):
        stream = HLSProvider().resolve(CHANNEL)
        stream.media_format = "MJPEG"
        self.assertIs(check(Mock(resolve=Mock(return_value=stream)), CHANNEL).stream, stream)
        get.assert_not_called()

    @patch("providers.youtube.subprocess.run")
    def test_timeout_stops_selector_fallback(self, run, get):
        run.side_effect = subprocess.TimeoutExpired("yt-dlp", 25)
        with self.assertRaises(RuntimeError):
            check(YouTubeProvider(), CHANNEL)
        self.assertEqual(run.call_args.kwargs["timeout"], 25)
        run.assert_called_once()
        get.assert_not_called()
