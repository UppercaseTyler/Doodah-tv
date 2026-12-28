"""Preview worker exit codes. Only fixed messages cross into the editor."""
from enum import IntEnum


class Issue(IntEnum):
    UNSUPPORTED = 20
    PRIVATE = 21
    OFFLINE = 22
    ENDED = 23
    UPCOMING = 24
    RECORDING = 25
    RESOLUTION = 26
    DECODE = 27
    TIMEOUT = 28
    TOOL = 29
    RESTRICTED = 30


MESSAGES = {
    Issue.UNSUPPORTED: "Ozolio offered no HLS or MJPEG video. Try another camera or check again later.",
    Issue.PRIVATE: "Private right now. Some cameras go private overnight. Retry during viewing hours.",
    Issue.OFFLINE: "Camera offline right now. Check its operating hours and try again later.",
    Issue.ENDED: "Broadcast ended. Check the operator’s page for the current live camera.",
    Issue.UPCOMING: "Broadcast scheduled for later. Try again after it starts.",
    Issue.RECORDING: "YouTube identifies this as a recording. Check the operator’s live camera link.",
    Issue.RESOLUTION: "Could not resolve a stream. Check the source, camera link and network.",
    Issue.DECODE: "Could not decode a frame. Check whether the stream plays, then retry.",
    Issue.TIMEOUT: "Camera test timed out. Check your connection and retry.",
    Issue.TOOL: "A preview tool is missing. Check yt-dlp and FFmpeg.",
    Issue.RESTRICTED: "Access restricted. Check for a publicly available camera link.",
}
