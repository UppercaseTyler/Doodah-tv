"""One short-lived desktop operation. Inputs may contain signed URLs."""
import json
import shutil
import subprocess
import sys

from zookeeper.discovery import discover, fetch


def preview(channel):
    import m3u8
    from main import PROVIDERS

    stream = PROVIDERS[channel["source"]].resolve(channel)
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
        except ValueError as exc:
            if str(exc) == "No supported HLS or MJPEG output found":
                sys.exit(20)
            raise
    sys.stdout.buffer.write(result)


if __name__ == "__main__":
    run()
