"""Demand, cooldown and handoff behavior without wall-clock sleeps or live cameras."""
from concurrent.futures import Future, ThreadPoolExecutor
import io
from pathlib import Path
import threading
import unittest
from unittest.mock import Mock, patch

from providers.hls import HLSProvider
from providers.recovery import Observation
from recovery import RecoveryManager, _probe
from server import DoodahRequestHandler


CHANNEL = dict(name="Camera", number=101, enabled=True, source="hls", url="https://example.org/live")
GEN = "a" * 32
GOOD = Observation(HLSProvider().resolve(CHANNEL), 2, True)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.clock = Mock(return_value=0)
        self.config = dict(server=dict(automatic_recovery=True, host="localhost", port=8090),
                           channels=[CHANNEL.copy()])
        self.offline, self.mjpeg = Mock(), Mock()
        self.mjpeg.existing_playlist.return_value = None
        self.offline.get_or_start.return_value = Path(GEN) / "playlist.m3u8"
        self.offline.active.return_value = self.offline.finish.return_value = True
        self.probe = Mock(return_value=GOOD)
        self.manager = RecoveryManager(self.offline, self.mjpeg, lambda: self.config,
                                       self.probe, self.clock)
        self.addCleanup(self.manager.stop_all)
        self.manager.fallback(CHANNEL)

    def tick(self, now, generation=GEN):
        self.clock.return_value = now
        self.manager.requested(101, generation)
        with self.manager._guard:
            worker = self.manager._running.get(101)
        if worker:
            worker.join(timeout=2)
            self.assertFalse(worker.is_alive())

    @patch("recovery._run_check", return_value=True)
    def test_direct_checks_only_identical_rapid_tunes(self, check):
        self.manager.forget(101)
        self.assertTrue(self.manager.allow_direct(CHANNEL))
        self.clock.return_value = 30
        self.assertTrue(self.manager.allow_direct(CHANNEL))
        changed = dict(CHANNEL, url="https://example.org/other?sig=one%2Btwo")
        self.assertTrue(self.manager.allow_direct(changed))
        check.assert_not_called()
        self.clock.return_value = 59.99
        self.assertTrue(self.manager.allow_direct(changed))
        check.assert_called_once_with({"url": changed["url"]}, self.manager._shutdown, 3)
        self.assertTrue(self.manager.allow_direct(changed, confirmed=True))
        self.assertTrue(self.manager.allow_direct(dict(changed, source="youtube")))
        self.assertTrue(self.manager.allow_direct(changed))
        self.manager.forget(101)
        self.assertTrue(self.manager.allow_direct(changed))
        check.assert_called_once()

    @patch("recovery._run_check", return_value=False)
    def test_direct_retry_failure_starts_sleep_and_respects_cooldown(self, check):
        self.manager.forget(101)
        settings = self.config["server"]
        handler = object.__new__(DoodahRequestHandler)
        with patch("server.RECOVERY", self.manager), patch("server.MJPEG_MANAGER", self.mjpeg), \
             patch("server.log"):
            for _ in range(2):
                self.assertEqual(handler._tune(CHANNEL, {}, False), ("redirect", CHANNEL["url"]))
            self.assertEqual(handler._tune(CHANNEL, settings, False), ("redirect", CHANNEL["url"]))
            check.assert_not_called()
            for _ in range(3):
                self.assertIn("/offline/101/", handler._tune(CHANNEL, settings, False)[1])
            check.assert_called_once()
            self.tick(59)
            self.probe.assert_not_called()
            for now in (60, 65, 70):
                self.tick(now)
            self.assertEqual(handler._tune(CHANNEL, settings, False), ("redirect", CHANNEL["url"]))
            check.assert_called_once()

    @patch("recovery._run_check")
    def test_direct_inconclusive_and_busy_leave_url_usable(self, check):
        self.manager.forget(101)
        self.manager.allow_direct(CHANNEL)
        for error in (TimeoutError("secret"), RuntimeError("secret"), OSError("secret")):
            check.side_effect = error
            with self.assertLogs("recovery") as logs:
                self.assertTrue(self.manager.allow_direct(CHANNEL))
            self.assertNotIn("secret", str(logs.output))
            self.assertFalse(self.manager._direct)
        self.manager._running.update({102: Mock(), 103: Mock()})
        self.assertTrue(self.manager.allow_direct(CHANNEL))
        self.manager._running.clear()
        self.assertEqual(check.call_count, 3)

    @patch("recovery._run_check")
    def test_two_direct_checks_share_capacity_with_recovery_and_stop(self, check):
        started = threading.Barrier(3, timeout=3)

        def block(payload, shutdown, timeout):
            started.wait()
            shutdown.wait(3)
            raise TimeoutError()

        check.side_effect = block
        others = [dict(CHANNEL, number=n) for n in (102, 103, 104)]
        self.clock.return_value = 60
        for channel in others:
            self.manager.allow_direct(channel)
        with ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(self.manager.allow_direct, c) for c in others[:2]]
            started.wait()
            self.assertTrue(self.manager.allow_direct(others[2]))
            self.tick(60)
            self.probe.assert_not_called()
            self.manager.stop_all()
            self.assertTrue(all(job.result(timeout=2) for job in jobs))
        self.assertEqual(check.call_count, 2)
        self.assertFalse(self.manager._direct)
        self.assertFalse(self.manager._recent)

    def test_earlier_handoff_expiry_preserves_newer_direct_tune(self):
        with patch("recovery.threading.Timer", side_effect=[Mock(), Mock(), Mock()]) as timer:
            self.tick(60)
            self.tick(65)
            self.manager.allow_direct(dict(CHANNEL, number=102))
            original = self.manager._expiry
            self.tick(70)
            original.cancel.assert_called_once()
            with patch("recovery.threading.current_thread", return_value=original):
                self.manager._expire()
            self.assertIn(101, self.manager._ready)
            for deadline in (85, 95):
                self.clock.return_value = deadline
                with patch("recovery.threading.current_thread", return_value=self.manager._expiry):
                    self.manager._expire()
                self.assertFalse(self.manager._ready)
                self.assertEqual(102 in self.manager._recent, deadline == 85)
            self.assertEqual(timer.call_count, 3)

    def test_failed_writer_does_not_trap_next_tune_in_fallback(self):
        self.manager.forget(101)
        handler = object.__new__(DoodahRequestHandler)
        provider = Mock()
        provider.resolve.side_effect = [RuntimeError(), GOOD.stream]
        self.offline.get_or_start.side_effect = TimeoutError()
        with patch("server.RECOVERY", self.manager), patch("server.MJPEG_MANAGER", self.mjpeg), \
             patch.dict("server.PROVIDERS", {"hls": provider}), patch("server.log"):
            with self.assertRaises(TimeoutError):
                handler._tune(CHANNEL, self.config["server"], False)
            self.assertFalse(self.manager.sleeping(CHANNEL))
            self.assertEqual(handler._tune(CHANNEL, self.config["server"], False),
                             ("redirect", GOOD.stream.url))

    def test_overlapping_tunes_share_result_then_later_tune_resolves_again(self):
        waiting = threading.Event()
        entered = threading.Event()

        class Waiter(Future):
            def result(self, timeout=None):
                waiting.set()
                return super().result(timeout=2)

        def resolve(*args):
            entered.set()
            self.assertTrue(waiting.wait(2))
            return "redirect", GOOD.stream.url

        lookup = Mock(side_effect=resolve)
        args = (CHANNEL, self.config["server"], False, lookup)
        with patch("recovery.Future", Waiter), ThreadPoolExecutor(2) as pool:
            first = pool.submit(self.manager.tune, *args)
            self.assertTrue(entered.wait(2))
            second = pool.submit(self.manager.tune, *args)
            self.assertEqual(first.result(timeout=3), second.result(timeout=3))
        lookup.assert_called_once()
        self.manager.tune(*args)
        self.assertEqual(lookup.call_count, 2)
        self.assertFalse(self.manager._tunes)

    def test_interleaved_playlist_and_redirect_share_their_own_pending_decisions(self):
        first_started = threading.Event()
        second_queued = threading.Event()
        joined = threading.Event()
        release = threading.Event()
        original_lock = self.manager.tune_lock

        def tune_lock(number):
            if first_started.is_set():
                second_queued.set()
            return original_lock(number)

        class Waiter(Future):
            def result(self, timeout=None):
                joined.set()
                return super().result(timeout=3)

        def resolve(channel, settings, managed):
            first_started.set()
            self.assertTrue(release.wait(3))
            return "playlist" if managed else "redirect"

        lookup = Mock(side_effect=resolve)
        with patch("recovery.Future", Waiter), patch.object(self.manager, "tune_lock", tune_lock), \
             ThreadPoolExecutor(3) as pool:
            def submit(managed):
                return pool.submit(self.manager.tune, CHANNEL.copy(), {}, managed, lookup)

            try:
                first = submit(False)
                self.assertTrue(first_started.wait(1))
                playlist = submit(True)
                self.assertTrue(second_queued.wait(1))
                repeat = submit(False)
                self.assertTrue(joined.wait(1))
            finally:
                release.set()
            self.assertEqual([job.result(timeout=3) for job in (first, playlist, repeat)],
                             ["redirect", "playlist", "redirect"])
        self.assertEqual(lookup.call_count, 2)
        self.assertFalse(self.manager._tunes)

    def test_expiry_discards_unclaimed_session_even_without_retune(self):
        with patch("recovery.threading.Timer") as timer:
            for now in (60, 65, 70):
                self.tick(now)
            timer.assert_called_once_with(15, self.manager._expire)
            self.clock.return_value = 85
            with patch("recovery.threading.current_thread", return_value=timer.return_value):
                timer.call_args.args[1]()
            self.assertFalse(self.manager._ready)

    def test_busy_slots_give_recent_waiter_priority_but_never_launch_it_idle(self):
        for n in (102, 103):
            channel = dict(CHANNEL, number=n)
            self.config["channels"].append(channel)
            self.manager.fallback(channel)
        self.clock.return_value = 60
        self.manager._running.update({1: Mock(), 2: Mock()})
        self.manager.requested(103, GEN)
        self.manager._running.pop(1)
        self.tick(61)
        self.probe.assert_not_called()
        self.tick(66)
        self.probe.assert_called_once()
        self.assertEqual(self.probe.call_args.args[0]["number"], 101)
        self.manager._running.clear()

    def test_only_demand_triggers_three_spaced_checks_then_one_cached_tune(self):
        self.tick(59)
        self.tick(60, "stale")
        self.probe.assert_not_called()
        self.tick(60)
        self.tick(64)
        self.assertEqual(self.probe.call_count, 1)
        self.tick(65)
        self.tick(69)
        self.offline.finish.assert_not_called()
        self.tick(70)
        self.tick(71)
        self.assertEqual(self.probe.call_count, 3)
        self.assertEqual(self.probe.call_args.args[1], GOOD)
        self.offline.finish.assert_called_once_with(101, GEN)
        self.assertFalse(self.manager.sleeping(CHANNEL))
        self.assertEqual(self.manager.confirmed(CHANNEL), GOOD.stream)
        self.assertIsNone(self.manager.confirmed(CHANNEL))
        self.manager.fallback(CHANNEL)
        self.tick(130)
        self.assertEqual(self.probe.call_count, 3)
        self.tick(131)
        self.assertEqual(self.probe.call_count, 4)

    def test_partial_success_and_retune_do_not_reset_penalty(self):
        self.probe.side_effect = [GOOD, TimeoutError(), GOOD, ValueError(), ValueError()]
        for now in (60, 65):
            self.tick(now)
        self.manager.fallback(CHANNEL)
        self.tick(364)
        self.assertEqual(self.probe.call_count, 2)
        self.tick(365)
        self.assertIsNone(self.probe.call_args.args[1])
        self.tick(370)
        self.tick(969)
        self.assertEqual(self.probe.call_count, 4)
        self.tick(970)
        self.assertEqual(self.manager._outages[101].due, 1570)
        self.offline.finish.assert_not_called()

    def test_stalled_playlist_waits_then_backs_off(self):
        self.probe.return_value = Observation(GOOD.stream, 8, False)
        for now in (60, 65, 68, 76, 84):
            self.tick(now)
        self.assertEqual(self.probe.call_count, 3)
        self.assertEqual(self.manager._outages[101].due, 376)

    def test_new_generation_discards_old_evidence_and_keeps_deadline(self):
        self.tick(60)
        self.tick(65)
        self.offline.get_or_start.return_value = Path("new/playlist.m3u8")
        self.manager.fallback(CHANNEL)
        self.tick(69, "new")
        self.tick(70)
        self.tick(71, "new")
        self.assertIsNone(self.probe.call_args.args[1])
        self.assertEqual(self.probe.call_count, 3)
        self.offline.finish.assert_not_called()

    def test_changed_config_or_idle_worker_cannot_finish(self):
        self.tick(60)
        self.tick(65)
        self.offline.active.return_value = False
        self.tick(70)
        self.offline.active.return_value = True
        self.config["server"]["automatic_recovery"] = False
        self.tick(71)
        self.config["server"]["automatic_recovery"] = True
        self.config["channels"][0]["enabled"] = False
        self.tick(101)
        self.assertEqual(self.probe.call_count, 2)
        self.config["channels"][0]["enabled"] = True

        def edit_during_probe(*args):
            self.config["channels"][0]["url"] += "/other"
            return GOOD

        self.probe.side_effect = edit_during_probe
        self.tick(131)
        self.offline.finish.assert_not_called()
        self.assertFalse(self.manager.sleeping(self.config["channels"][0]))
        self.offline.stop.assert_called_once_with(101)

    def test_multiple_readers_share_check_and_two_channel_limit(self):
        for number in (102, 103):
            channel = dict(CHANNEL, number=number)
            self.config["channels"].append(channel)
            self.manager.fallback(channel)
        self.clock.return_value = 60
        started = threading.Barrier(3, timeout=3)

        def block(channel, previous, shutdown):
            started.wait()
            shutdown.wait(3)
            return GOOD

        self.probe.side_effect = block
        for number in (101, 101, 102, 103):
            self.manager.requested(number, GEN)
        started.wait()
        self.manager.stop_all()
        self.manager.requested(103, GEN)
        self.assertEqual(self.probe.call_count, 2)
        self.assertFalse(self.manager._running)
        self.offline.finish.assert_not_called()

    def test_mjpeg_waits_for_available_encoder_then_requires_advancing_segments(self):
        stream = HLSProvider().resolve(CHANNEL)
        stream.media_format = "MJPEG"
        self.probe.return_value = Observation(stream, 2, True)
        self.mjpeg.recovery_sample.side_effect = [None, ("g", "1"), ("g", "1"),
                                                  ("g", "2"), ("g", "3")]
        for now in (60, 65, 70, 75):
            self.tick(now)
        self.offline.finish.assert_not_called()
        self.tick(80)
        self.probe.assert_called_once()
        self.offline.finish.assert_called_once()
        self.assertIsNone(self.manager.confirmed(CHANNEL))

    def test_retunes_cannot_bypass_cooldown_and_opt_out_restores_normal_tune(self):
        handler = object.__new__(DoodahRequestHandler)
        provider = Mock()
        provider.resolve.side_effect = RuntimeError("private-url")
        with patch("server.RECOVERY", self.manager), patch("server.MJPEG_MANAGER", self.mjpeg), \
             patch("server.OFFLINE_MANAGER", self.offline), patch("server.log") as log, \
             patch.dict("server.PROVIDERS", {"hls": provider}):
            settings = self.config["server"]
            for _ in range(2):
                self.assertEqual(handler._tune(CHANNEL, settings, False),
                                 ("redirect", f"http://localhost:8090/offline/101/{GEN}/playlist.m3u8"))
            provider.resolve.assert_not_called()
            del settings["automatic_recovery"]
            handler._tune(CHANNEL, settings, False)
            provider.resolve.assert_called_once()
            self.assertNotIn("private-url", str(log.call_args))
            self.assertFalse(self.manager.sleeping(CHANNEL))

    @patch("server.RECOVERY")
    @patch("server.OFFLINE_MANAGER")
    def test_only_successfully_served_fallback_media_counts(self, offline, recovery):
        handler = object.__new__(DoodahRequestHandler)
        handler.wfile = io.BytesIO()
        for method in ("send_response", "send_header", "end_headers", "send_error"):
            setattr(handler, method, Mock())
        offline.playlist_content.return_value = b"#EXTM3U\n"
        offline.segment_content.side_effect = FileNotFoundError
        prefix = f"/offline/101/{GEN}/"
        for filename in ("../config.yaml", "segment_1.ts", "playlist.m3u8"):
            handler.serve_offline_file(prefix + filename)
        self.assertEqual(handler.send_error.call_count, 2)
        handler.send_header.assert_any_call("Cache-Control", "no-store")
        recovery.requested.assert_called_once_with(101, GEN)

    @patch("recovery.os.killpg")
    @patch("recovery.subprocess.Popen")
    def test_expired_deadline_kills_probe_group(self, popen, kill):
        process = popen.return_value.__enter__.return_value
        process.returncode = None
        with patch("recovery.PROBE_TIMEOUT", 0), self.assertRaises(TimeoutError):
            _probe(CHANNEL, None, threading.Event())
        self.assertTrue(popen.call_args.kwargs["start_new_session"])
        kill.assert_called_once()
