"""Camera-local wall times shared by guide generation and scheduled playback."""
from datetime import datetime, time, timedelta, timezone
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


DEFAULT_TIMEZONE = "America/New_York"
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def clock_time(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value):
        raise ValueError('Use a quoted 24-hour time such as "10:15".')
    return time.fromisoformat(value)


def window_times(rule):
    if not isinstance(rule, dict):
        raise ValueError("Each schedule entry needs a start and end time.")
    start, end = clock_time(rule.get("start")), clock_time(rule.get("end"))
    if start == end:
        raise ValueError("Start and end must be different.")
    return start, end


def wall_time(day, clock, zone):
    # Use the first occurrence of a repeated time. Clamp skipped times to
    # the first valid minute so adjoining events still share a boundary.
    value = datetime.combine(day, clock, zone)
    while value.astimezone(timezone.utc).astimezone(zone) != value:
        value += timedelta(minutes=1)
    return value


def windows(rule, zone, start, end):
    """Yield UTC intervals intersecting [start, end), including overnight carry-in."""
    first, last = window_times(rule)
    day = start.astimezone(zone).date() - timedelta(days=1)
    final = end.astimezone(zone).date()
    while day <= final:
        if WEEKDAYS[day.weekday()] in rule.get("days", WEEKDAYS):
            stop_day = day + timedelta(days=last < first)
            a = wall_time(day, first, zone).astimezone(timezone.utc)
            b = wall_time(stop_day, last, zone).astimezone(timezone.utc)
            if max(a, start) < min(b, end):
                yield max(a, start), min(b, end)
        day += timedelta(days=1)


def validate_schedule(channel):
    if not isinstance(channel.get("dayparts_dst_shift", False), bool):
        raise ValueError("Set dayparts_dst_shift to true or false.")
    if "offline_hours" in channel:
        offline = channel["offline_hours"]
        start, end = window_times(offline)
        if start.minute not in (0, 30) or end.minute not in (0, 30):
            raise ValueError("Offline hours must start and end on the hour or half hour.")
        if offline.get("mode") not in ("guide", "playback", "both"):
            raise ValueError("Choose guide, playback or both for offline hours.")
        if "days" in offline:
            raise ValueError("Offline hours repeat daily. Remove days from offline_hours.")
        offline_zone(channel)
    blocks = channel.get("guide_blocks", [])
    if not isinstance(blocks, list):
        raise ValueError("guide_blocks must be a list.")
    # Compare repeating wall times over a week including Sunday into Monday.
    intervals = []
    for block in blocks:
        start, end = window_times(block)
        if not isinstance(block.get("title"), str) or not block["title"].strip():
            raise ValueError("Give each guide block a title.")
        if not isinstance(block.get("description", ""), str):
            raise ValueError("Guide block descriptions must be text.")
        days = block.get("days", list(WEEKDAYS))
        if (not isinstance(days, list) or not days or any(d not in WEEKDAYS for d in days)
                or len(set(days)) != len(days)):
            raise ValueError("Choose at least one weekday, with no duplicates.")
        for day in days:
            i = WEEKDAYS.index(day)
            intervals.append(((i, start), (i + (end < start), end), block["title"]))
    if intervals:
        intervals.sort()
        first, last, title = intervals[0]
        intervals.append(((first[0] + 7, first[1]), (last[0] + 7, last[1]), title))
        for left, right in zip(intervals, intervals[1:]):
            if left[1] > right[0]:
                raise ValueError(f'Guide blocks “{left[2]}” and “{right[2]}” overlap.')


def offline_zone(channel):
    name = channel["offline_hours"].get("timezone") or channel.get("timezone") or DEFAULT_TIMEZONE
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, TypeError, ValueError):
        raise ValueError("Choose a valid offline hours timezone.") from None


def playback_window(channel, now):
    """Return today's active or next scheduled sleep, with absolute boundaries."""
    offline = channel.get("offline_hours")
    if not offline or offline.get("mode") not in ("playback", "both"):
        return None
    for start, end in windows(offline, offline_zone(channel), now - timedelta(days=2),
                              now + timedelta(days=3)):
        if end > now:
            return start, end
