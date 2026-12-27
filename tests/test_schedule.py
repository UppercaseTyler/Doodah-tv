from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch
import unittest
import xml.etree.ElementTree as ET

from channel_schedule import playback_window, validate_schedule
import guide
from recovery import RecoveryManager
from server import DoodahRequestHandler


CAM = dict(number=101, name="Penguins", guide_style="dayparts", timezone="America/New_York",
           source="hls", url="https://example.org/live", enabled=True)
EVENT = dict(start="10:00", end="10:15", title="Penguins Eatin’", description="Fish & fun <daily>")
SLEEP = dict(start="16:00", end="08:00", mode="both")
UTC = timezone.utc


class GuideTests(unittest.TestCase):
    def generate(self, date="2026-07-06", **fields):
        now = datetime.fromisoformat(date + "T16:00:00+00:00")
        with patch("guide.datetime", wraps=datetime) as clock:
            clock.now.side_effect = lambda zone: now.astimezone(zone)
            rows = guide.generate_programmes(dict(CAM, **fields))
        for row in rows:
            self.assertLess(row["start"].timestamp(), row["stop"].timestamp())
        for a, b in zip(rows, rows[1:]):
            self.assertEqual(a["stop"].timestamp(), b["start"].timestamp())
        return rows

    def test_dayparts_shift_only_during_camera_dst(self):
        for day, zone, hour in [
            ("2026-03-08", "America/New_York", 6), ("2026-11-01", "America/New_York", 7),
            ("2026-07-06", "America/Phoenix", 7), ("2026-01-04", "Australia/Sydney", 6),
        ]:
            rows = self.generate(day, timezone=zone, dayparts_dst_shift=True)
            self.assertEqual(rows[0]["stop"].hour, hour)
            self.assertEqual(rows[1]["stop"].hour, hour + 4)
        self.assertEqual(self.generate()[0]["stop"].hour, 7)

    def test_simple_hourly_even_at_clock_changes(self):
        for day, n in [("2026-03-08", 167), ("2026-11-01", 169)]:
            rows = self.generate(day, guide_style="simple")
            self.assertEqual(len(rows), n)
            for p in rows:
                self.assertEqual(p["stop"].timestamp() - p["start"].timestamp(), 3600)

    def test_feeding_splits_and_resumes_regular_guide(self):
        rows = self.generate(guide_blocks=[EVENT])
        self.assertEqual([(p["start"].strftime("%H:%M"), p["stop"].strftime("%H:%M"), p["title"])
                          for p in rows[1:4]], [
            ("07:00", "10:00", "Morning at Penguins"), ("10:00", "10:15", EVENT["title"]),
            ("10:15", "11:00", "Morning at Penguins")])
        for style in ("simple", "dayparts"):
            rows = self.generate(guide_style=style, guide_blocks=[EVENT], dayparts_dst_shift=True)
            events = [p for p in rows if p["title"] == EVENT["title"]]
            self.assertEqual(len(events), 7)
            self.assertTrue(all(p["start"].hour == 10 for p in events))

    def test_multiblock_weekdays_overnight_and_xml(self):
        late = dict(EVENT, start="21:00", end="08:15", days=["mon"])
        rows = self.generate(guide_blocks=[late])
        event, = [p for p in rows if p["title"] == EVENT["title"]]
        self.assertEqual(event["stop"] - event["start"], timedelta(hours=11, minutes=15))
        xml = guide.generate_xmltv([dict(CAM, guide_blocks=[EVENT])], {})
        root = ET.fromstring(xml)
        self.assertEqual([p.findtext("desc") for p in root.findall("programme")
                          if p.findtext("title")==EVENT["title"]], [EVENT["description"]]*7)

    def test_conflict_validation_and_endpoints(self):
        for blocks in [[EVENT, EVENT], [dict(EVENT, end="10:00")], [dict(EVENT, start=600)],
                       [dict(EVENT, days=[])], [dict(EVENT, start="23:00", end="11:00",
                                                    days=["sun"]), dict(EVENT, days=["mon"])]]:
            with self.assertRaises(ValueError):
                validate_schedule(dict(CAM, guide_blocks=blocks))
        self.generate(guide_blocks=[EVENT, dict(EVENT, start="10:15", end="10:45")])
        for bad in [dict(SLEEP, mode="x"), dict(SLEEP, start="10:15"), dict(SLEEP, timezone="Bad/Zone")]:
            with self.assertRaises(ValueError):
                validate_schedule(dict(CAM, offline_hours=bad))

    def test_offline_takes_priority_and_playback_only_is_invisible(self):
        rows = self.generate(offline_hours=SLEEP, guide_blocks=[dict(EVENT, start="15:45", end="16:15")])
        self.assertEqual(rows[0]["title"], "Channel Offline")
        self.assertEqual(rows[0]["stop"].hour, 8)
        idx = next(i for i, p in enumerate(rows) if p["title"] == EVENT["title"])
        self.assertEqual(rows[idx]["stop"].hour, 16)
        self.assertEqual(rows[idx + 1]["title"], "Channel Offline")
        self.assertEqual(rows[idx + 1]["stop"].hour, 8)
        self.assertEqual(self.generate(offline_hours=dict(SLEEP, mode="playback")), self.generate())
        self.assertEqual(self.generate(offline_hours=dict(SLEEP, mode="guide")), self.generate(offline_hours=SLEEP))

    def test_gap_and_fold_boundaries(self):
        gap = dict(EVENT, start="02:15", end="02:45")
        rows = self.generate("2026-03-08", guide_style="simple", guide_blocks=[gap])
        self.assertEqual(sum(p["title"] == EVENT["title"] for p in rows), 6)
        fold = dict(EVENT, start="01:00", end="01:15")
        rows = self.generate("2026-11-01", guide_style="simple", guide_blocks=[fold])
        events = [p for p in rows if p["title"] == EVENT["title"]]
        self.assertEqual(len(events), 7)
        self.assertEqual(events[0]["start"].utcoffset(), timedelta(hours=-4))
        for day in ("2026-11-01", "2026-03-08"):
            self.generate(day, offline_hours=SLEEP, dayparts_dst_shift=True)

    def test_camera_time_is_independent_of_the_viewer_and_offline_zone(self):
        rows = self.generate(guide_style="simple", timezone="America/Denver",
                             guide_blocks=[EVENT], offline_hours=dict(SLEEP, timezone="America/New_York"))
        feeding = next(p for p in rows if p["title"] == EVENT["title"])
        self.assertEqual(feeding["start"].hour, 10)
        self.assertEqual(feeding["start"].tzinfo.key, "America/Denver")
        self.assertEqual(rows[0]["stop"].hour, 6)
        self.assertEqual(rows[-1]["stop"].hour, 0)

    def test_override_zone(self):
        ch = dict(CAM, timezone="America/Denver", offline_hours=dict(SLEEP, timezone="America/New_York"))
        now = datetime(2026, 7, 6, 20, tzinfo=UTC)
        self.assertEqual(playback_window(ch, now), (now, now + timedelta(hours=16)))
        self.assertEqual(playback_window(ch, now + timedelta(hours=16))[0], now + timedelta(days=1))


class PlaybackTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 7, 6, 20, tzinfo=UTC)
        self.ch = dict(CAM, offline_hours=SLEEP)
        self.settings = dict(host="localhost", port=8090, automatic_recovery=False)
        self.path = Path("a" * 32) / "playlist.m3u8"
        self.offline = Mock()
        self.offline.get_or_start.return_value = self.path
        self.mjpeg = Mock()
        self.mjpeg.existing_playlist.return_value = None
        self.manager = RecoveryManager(
            self.offline, self.mjpeg, lambda: dict(channels=[self.ch], server=self.settings),
            probe=Mock(),
        )
        self.addCleanup(self.manager.stop_all)
        for key, value in [("server.RECOVERY", self.manager), ("server.OFFLINE_MANAGER", self.offline),
                           ("server.MJPEG_MANAGER", self.mjpeg)]:
            p = patch(key, value)
            p.start()
            self.addCleanup(p.stop)
        p = patch("recovery.datetime", wraps=datetime)
        p.start().now.side_effect = lambda zone: self.now
        self.addCleanup(p.stop)
        self.handler = object.__new__(DoodahRequestHandler)

    def tune(self):
        return self.manager.tune(self.ch, self.settings, False, self.handler._tune)[1]

    def test_bedtime_skips_provider_and_wakes_without_recovery(self):
        self.ch["offline_hours"] = dict(SLEEP, mode="playback")
        with patch("server.PROVIDERS") as providers:
            self.assertIn("/offline/101/", self.tune())
            self.mjpeg.existing_playlist.assert_not_called()
            providers.__getitem__.assert_not_called()
        self.assertFalse(self.manager.sleeping(self.ch))
        self.now += timedelta(hours=16)
        self.manager.scheduled_media(101, "b" * 32)
        self.offline.finish.assert_not_called()
        self.manager.scheduled_media(101, self.path.parent.name)
        self.offline.finish.assert_called_once_with(101, self.path.parent.name)
        self.assertEqual(self.tune(), CAM["url"])

    def test_new_tune_at_end_and_guide_only(self):
        self.settings["automatic_recovery"] = True
        self.assertIn("/offline/", self.tune())
        self.now += timedelta(hours=16)
        self.assertEqual(self.tune(), CAM["url"])
        self.offline.finish.assert_called_once()
        self.now += timedelta(days=1, hours=8)
        self.ch["offline_hours"] = dict(SLEEP, mode="guide")
        self.assertEqual(self.tune(), CAM["url"])

    def test_unscheduled_outage_crossing_start_suppresses_checks(self):
        self.settings["automatic_recovery"] = True
        self.now -= timedelta(minutes=2)
        with patch("server.PROVIDERS", {}), patch("server.log"):
            self.assertIn("/offline/", self.tune())
        self.assertTrue(self.manager.sleeping(self.ch))
        self.now += timedelta(minutes=2)
        self.manager.scheduled_media(101, self.path.parent.name)
        self.assertFalse(self.manager.sleeping(self.ch))
        self.manager.requested(101, self.path.parent.name)
        self.manager.probe.assert_not_called()

    def test_cannot_reopen_from_a_previously_confirmed_session_during_sleep(self):
        self.settings["automatic_recovery"] = True
        self.manager._ready[101] = (self.ch, float("inf"), Mock())
        self.assertIn("/offline/", self.tune())
        self.assertFalse(self.manager._ready)
        self.assertFalse(self.manager._outages)
        self.mjpeg.stop.assert_called_once_with(101)

    def test_failed_scheduled_start_does_not_create_an_outage(self):
        self.offline.get_or_start.side_effect = RuntimeError("writer failed")
        with self.assertRaises(RuntimeError):
            self.tune()
        self.assertFalse(self.manager.sleeping(self.ch))
        self.now += timedelta(hours=16)
        self.assertEqual(self.tune(), CAM["url"])
