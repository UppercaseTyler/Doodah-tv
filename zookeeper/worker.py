"""One short-lived desktop operation. Inputs may contain signed URLs."""
import json
import shutil
import subprocess
import sys

from zookeeper.diagnostics import Issue
from zookeeper.discovery import discover, fetch


def preview(channel):
    import m3u8
    from main import PROVIDERS

    from providers.youtube import BroadcastUnavailable
    from requests.exceptions import Timeout

    provider = PROVIDERS[channel["source"]]
    try:
        if channel["source"] == "youtube":
            stream = provider.resolve(channel, preview=True)
        else:
            stream = provider.resolve(channel)
    except BroadcastUnavailable as exc:
        raise SystemExit(Issue[exc.status.upper()]) from None
    except FileNotFoundError:
        raise SystemExit(Issue.TOOL) from None
    except Exception as exc:
        if isinstance(exc, Timeout) or isinstance(exc.__cause__, subprocess.TimeoutExpired):
            raise SystemExit(Issue.TIMEOUT) from None
        if str(exc) == "No supported HLS or MJPEG output found":
            raise SystemExit(Issue.UNSUPPORTED) from None
        raise SystemExit(Issue.RESOLUTION) from None

    binary = shutil.which("ffmpeg")
    if not binary:
        from imageio_ffmpeg import get_ffmpeg_exe
        binary = get_ffmpeg_exe()
    args = [binary, "-nostdin", "-loglevel", "error", "-protocol_whitelist",
            "https,http,tcp,tls,crypto", "-rw_timeout", "8000000"]
    # Only the selected video rendition is needed for a still frame.
    url = stream.url
    if stream.hls_manifest:
        url = m3u8.loads(stream.hls_manifest).playlists[0].uri
    args += ["-i", url]
    args += ["-an", "-frames:v", "1", "-vf", "scale=640:-2",
             "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1"]
    return subprocess.run(args, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, check=True, timeout=20).stdout


def run():
    action, value = json.load(sys.stdin)
    if action == "discover":
        result = json.dumps(discover(value)).encode()
    elif action == "logo":
        result = fetch(value, 4_000_000)[1]
    else:
        try:
            result = preview(value)
        except subprocess.TimeoutExpired:
            sys.exit(Issue.TIMEOUT)
        except (FileNotFoundError, ImportError, RuntimeError):
            sys.exit(Issue.TOOL)
        except Exception:
            sys.exit(Issue.DECODE)
        if not result:
            sys.exit(Issue.DECODE)
    sys.stdout.buffer.write(result)


if __name__ == "__main__":
    run()
