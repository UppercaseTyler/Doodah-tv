import hashlib
import os
import tempfile
import warnings
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, time, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from xml.sax.saxutils import escape, quoteattr

from channel_schedule import DEFAULT_TIMEZONE, offline_zone, validate_schedule, windows
from logos import channel_logo_url


OUTPUT_DIR = "output"
GUIDE_FILE = os.path.join(OUTPUT_DIR, "guide.xml")

GUIDE_DAYS = 7


DAYPARTS = [
    {
        "id": "overnight",
        "start": time(22, 0),
        "stop": time(7, 0),
    },
    {
        "id": "morning",
        "start": time(7, 0),
        "stop": time(11, 0),
    },
    {
        "id": "midday",
        "start": time(11, 0),
        "stop": time(15, 0),
    },
    {
        "id": "afternoon",
        "start": time(15, 0),
        "stop": time(18, 0),
    },
    {
        "id": "evening",
        "start": time(18, 0),
        "stop": time(20, 0),
    },
    {
        "id": "twilight",
        "start": time(20, 0),
        "stop": time(22, 0),
    },
]


DAYPARTS_THEMES = {
    "standard": {
        "overnight": "Overnight at {name}",
        "morning": "Morning at {name}",
        "midday": "Midday at {name}",
        "afternoon": "Afternoon at {name}",
        "evening": "Evening at {name}",
        "twilight": "Twilight at {name}",
    },
    "fantasy": {
        "overnight": "Night watch over {name}",
        "morning": "Dawn breaks over {name}",
        "midday": "High sun over {name}",
        "afternoon": "The day turns at {name}",
        "evening": "Evening settles over {name}",
        "twilight": "The light fades at {name}",
    },
    "poetic": {
        "overnight": "A quiet night at {name}",
        "morning": "A beautiful morning at {name}",
        "midday": "A bright midday at {name}",
        "afternoon": "A peaceful afternoon at {name}",
        "evening": "A gentle evening at {name}",
        "twilight": "A soft twilight at {name}",
    },
    "aquarium": {
        "overnight": "Night beneath the surface at {name}",
        "morning": "Morning light through the water at {name}",
        "midday": "Midday beneath the waves at {name}",
        "afternoon": "Afternoon in the blue at {name}",
        "evening": "Evening glows beneath the surface at {name}",
        "twilight": "The water darkens at {name}",
    },
    "bananas": {
        "overnight": "It's banana time at {name}",
        "morning": "It's banana time at {name}",
        "midday": "It's banana time at {name}",
        "afternoon": "Time for a banana at {name}",
        "evening": "It's banana time at {name}",
        "twilight": "It's banana time at {name}",
    },
}


RANDOM_DAYPARTS_THEMES = (
    "standard",
    "fantasy",
    "poetic",
)


def xmltv_time(dt: datetime) -> str:
    return dt.strftime("%Y%m%d%H%M%S %z")


def get_channel_timezone(channel: dict) -> ZoneInfo:
    channel_id = str(channel["number"])
    timezone_name = channel.get("timezone") or DEFAULT_TIMEZONE

    try:
        return ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError:
        warnings.warn(
            f"Invalid timezone '{timezone_name}' for channel {channel_id}; "
            f"using '{DEFAULT_TIMEZONE}'",
            stacklevel=2,
        )
        return ZoneInfo(DEFAULT_TIMEZONE)


def get_guide_style(channel: dict) -> str:
    channel_id = str(channel["number"])
    guide_style = channel.get("guide_style") or "simple"

    if guide_style in {"simple", "dayparts"}:
        return guide_style

    warnings.warn(
        f"Unknown guide style '{guide_style}' for channel {channel_id}; "
        "using 'simple'",
        stacklevel=2,
    )
    return "simple"


def get_dayparts_theme(channel: dict) -> str:
    channel_id = str(channel["number"])
    theme = channel.get("dayparts_theme") or "standard"

    if theme == "random" or theme in DAYPARTS_THEMES:
        return theme

    warnings.warn(
        f"Unknown dayparts theme '{theme}' for channel {channel_id}; "
        "using 'standard'",
        stacklevel=2,
    )
    return "standard"


def choose_random_theme(current_date, channel_number, daypart_id) -> str:
    seed = f"{current_date.isoformat()}:{channel_number}:{daypart_id}"
    digest = hashlib.sha256(seed.encode("utf-8")).digest()
    choice_index = int.from_bytes(digest[:4], "big") % len(RANDOM_DAYPARTS_THEMES)

    return RANDOM_DAYPARTS_THEMES[choice_index]


def render_dayparts_title(
    channel: dict,
    daypart_id: str,
    current_date,
    theme: str,
) -> str:
    dayparts_name = channel.get("dayparts_name") or channel["name"]

    if theme == "random":
        theme = choose_random_theme(
            current_date=current_date,
            channel_number=channel["number"],
            daypart_id=daypart_id,
        )

    template = DAYPARTS_THEMES[theme][daypart_id]
    return template.format(name=dayparts_name)


def has_guide_schedule(channel):
    return bool(channel.get("guide_blocks")) or channel.get("offline_hours", {}).get("mode") in ("guide", "both")


def generate_simple_programmes(channel: dict) -> list[dict]:
    zone = get_channel_timezone(channel) if has_guide_schedule(channel) else ZoneInfo(DEFAULT_TIMEZONE)
    today = datetime.now(zone).date()
    # Step in elapsed hours so both occurrences of a repeated hour get
    # listings and a nonexistent spring hour never creates a zero-length one.
    start = datetime.combine(today, time.min, zone).astimezone(timezone.utc)
    end = datetime.combine(today + timedelta(days=GUIDE_DAYS), time.min, zone).astimezone(timezone.utc)
    programmes = []
    while start < end:
        stop = min(end, start + timedelta(hours=1))
        programmes.append({"start": start.astimezone(zone), "stop": stop.astimezone(zone),
                           "title": channel["name"]})
        start = stop
    return programmes


def generate_dayparts_programmes(channel: dict) -> list[dict]:
    zone = get_channel_timezone(channel)
    theme = get_dayparts_theme(channel)
    today = datetime.now(zone).date()
    shift = channel.get("dayparts_dst_shift", False)

    def boundary(day, clock):
        local = datetime.combine(day, clock, zone)
        if shift and local.dst():
            return local - timedelta(hours=1)
        return local

    # Each boundary uses its own date so the overnight programme can span
    # a change of offset without shifting the next morning twice.
    programmes = []
    for offset in range(-1, GUIDE_DAYS):
        day = today + timedelta(days=offset)
        for part in DAYPARTS:
            overnight = part["stop"] <= part["start"]
            if offset < 0 and not overnight:
                continue
            programmes.append({
                "start": boundary(day, part["start"]),
                "stop": boundary(day + timedelta(days=overnight), part["stop"]),
                "title": render_dayparts_title(channel, part["id"], day, theme),
            })
    return sorted(programmes, key=lambda p: p["start"])


def _overlay(programmes, replacements):
    """Cut out each replacement once, even when it spans several programmes."""
    if not replacements:
        return programmes
    result = []
    remaining = iter(programmes)
    current = next(remaining, None)
    for block in sorted(replacements, key=lambda p: p["start"]):
        while current and current["stop"] <= block["start"]:
            result.append(current)
            current = next(remaining, None)
        if current and current["start"] < block["start"]:
            result.append(dict(current, stop=block["start"]))
        result.append(block)
        while current and current["stop"] <= block["stop"]:
            current = next(remaining, None)
        if current and current["start"] < block["stop"]:
            current = dict(current, start=block["stop"])
    if current:
        result.append(current)
    result.extend(remaining)
    return result


def generate_programmes(channel):
    """One timeline for the published guide and Zookeeper's unsaved preview."""
    validate_schedule(channel)
    if get_guide_style(channel) == "dayparts":
        base = generate_dayparts_programmes(channel)
    else:
        base = generate_simple_programmes(channel)
    offline = channel.get("offline_hours", {})
    show_offline = offline.get("mode") in ("guide", "both")
    if not has_guide_schedule(channel):
        return base

    # Compare actual instants in UTC, including the two occurrences of 1 AM.
    zone = get_channel_timezone(channel)
    programmes = [dict(p, start=p["start"].astimezone(timezone.utc),
                       stop=p["stop"].astimezone(timezone.utc)) for p in base]
    start, end = programmes[0]["start"], programmes[-1]["stop"]
    events = []
    for block in channel.get("guide_blocks", []):
        for a, b in windows(block, zone, start, end):
            events.append(dict(start=a, stop=b, title=block["title"],
                               description=block.get("description")))
    programmes = _overlay(programmes, events)
    if show_offline:
        closures = [dict(start=a, stop=b, title="Channel Offline",
                         description="This channel is scheduled to be offline.")
                    for a, b in windows(offline, offline_zone(channel), start, end)]
        programmes = _overlay(programmes, closures)
    return [dict(p, start=p["start"].astimezone(zone), stop=p["stop"].astimezone(zone))
            for p in programmes]


def generate_xmltv(channels, server_config):
    lines = ['<?xml version="1.0" encoding="UTF-8"?>']
    lines.append('<tv generator-info-name="Doodah TV">')

    for channel in channels:
        channel_id = str(channel["number"])
        name = escape(channel["name"])

        lines.append(f'  <channel id="{channel_id}">')
        lines.append(f"    <display-name>{name}</display-name>")
        logo_url = channel_logo_url(channel, server_config)
        lines.append(f"    <icon src={quoteattr(logo_url)} />")
        lines.append("  </channel>")

    for channel in channels:
        channel_id = str(channel["number"])
        default_description = channel.get(
            "guide_description", f"Live stream from Doodah TV: {channel['name']}"
        )
        for programme in generate_programmes(channel):
            description = escape(programme.get("description") or default_description)
            title = escape(programme["title"])

            lines.append(
                f'  <programme '
                f'start="{xmltv_time(programme["start"])}" '
                f'stop="{xmltv_time(programme["stop"])}" '
                f'channel="{channel_id}">'
            )
            lines.append(f"    <title>{title}</title>")
            lines.append(f"    <desc>{description}</desc>")
            lines.append("  </programme>")

    lines.append("</tv>")

    return "\n".join(lines) + "\n"


def write_guide(streams, server_config):
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    guide = generate_xmltv(streams, server_config)
    ET.fromstring(guide)
    temporary_path = None

    try:
        # Same directory keeps replacement on one filesystem. Readers retain
        # the old complete file until the new complete file is published.
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=OUTPUT_DIR,
            prefix=".guide-", suffix=".xml.tmp", delete=False,
        ) as file:
            temporary_path = file.name
            file.write(guide)

        os.chmod(temporary_path, 0o644)
        os.replace(temporary_path, GUIDE_FILE)
    finally:
        if temporary_path is not None and os.path.exists(temporary_path):
            os.unlink(temporary_path)

    return GUIDE_FILE
