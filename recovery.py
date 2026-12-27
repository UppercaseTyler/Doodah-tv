"""Request-driven direct HLS retry checks and fallback recovery."""

from concurrent.futures import Future
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from weakref import WeakValueDictionary

from channel_schedule import playback_window
from providers.recovery import Observation

COOLDOWNS = (60, 300, 600)
CONFIRMATIONS = 3
MIN_INTERVAL = 5
PROBE_TIMEOUT = 40
MAX_PROBES = 2
RETRY_WINDOW = 30
RETRY_TIMEOUT = 3
logger = logging.getLogger(__name__)


@dataclass
class Outage:
    channel: dict
    due: float
    generation: str | None = None
    failures: int = 1
    successes: int = 0
    previous: Observation | None = None
    stalled: int = 0
    mjpeg_tail: tuple[str, str] | None = None

    def reset_evidence(self):
        self.successes = self.stalled = 0
        self.previous = self.mjpeg_tail = None

    def failed(self, now):
        self.reset_evidence()
        self.failures = min(self.failures + 1, len(COOLDOWNS))
        self.due = now + COOLDOWNS[self.failures - 1]


def _probe(channel, previous, shutdown):
    data = [channel, previous.to_dict() if previous else None]
    return Observation.from_dict(_run_check(data, shutdown, PROBE_TIMEOUT))


def _run_check(payload, shutdown, timeout):
    # An HTTP read timeout alone cannot bound a slow trickle, DNS or a chain
    # of requests. Keep the whole check, including yt-dlp, in one process group.
    deadline = time.monotonic() + timeout
    data = json.dumps(payload).encode()
    with subprocess.Popen([sys.executable, "-m", "recovery"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          start_new_session=True) as proc:
        try:
            while not shutdown.is_set():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                try:
                    raw, _ = proc.communicate(data, timeout=min(remaining, 0.5))
                    if proc.returncode:
                        raise RuntimeError("Provider check failed")
                    return json.loads(raw)
                except subprocess.TimeoutExpired:
                    data = None  # communicate retries resume the previous write
            raise TimeoutError("Recovery cancelled or timed out")
        finally:
            if proc.returncode != 0:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass


class RecoveryManager:
    def __init__(self, offline, mjpeg, load_config, probe=_probe, clock=time.monotonic):
        self.offline = offline
        self.mjpeg = mjpeg
        self.load_config = load_config
        self.probe = probe
        self.clock = clock
        self._guard = threading.Lock()
        self._locks = WeakValueDictionary()
        self._tunes = {}
        self._outages = {}
        self._schedules = {}
        self._ready = {}
        self._recent = {}
        self._direct = set()
        self._drained = threading.Condition(self._guard)
        self._running = {}
        self._waiting = {}
        self._expiry = None
        self._shutdown = threading.Event()

    def tune_lock(self, number):
        # Serialize the initial resolution and fallback decision for this channel.
        with self._guard:
            return self._locks.setdefault(number, threading.Lock())

    def tune(self, channel, settings, managed_playlist, resolve):
        """Share a decision only with identical requests already waiting for it."""
        number = channel["number"]
        key = (channel, settings, managed_playlist)
        if channel.get("offline_hours"):
            # A second viewer after the cutoff must not inherit a lookup
            # that started while the camera was still open.
            now = datetime.now(timezone.utc)
            window = playback_window(channel, now)
            key += (bool(window and window[0] <= now),)
        with self._guard:
            # A playlist request can arrive between two ordinary tunes. Keep
            # every outstanding decision visible until its own lookup finishes.
            pending = self._tunes.setdefault(number, {})
            result = next((job for job, identity in pending.items() if identity == key), None)
            owner = result is None
            if owner:
                result = Future()
                pending[result] = key
        if not owner:
            return result.result()
        try:
            with self.tune_lock(number):
                decision = resolve(channel, settings, managed_playlist)
            result.set_result(decision)
            return decision
        except BaseException as error:
            result.set_exception(error)
            raise
        finally:
            with self._guard:
                del pending[result]
                if not pending:
                    del self._tunes[number]

    def _clear_evidence(self, number):
        with self._guard:
            self._ready.pop(number, None)
            self._recent.pop(number, None)
            self._waiting.pop(number, None)
        return self._outages.pop(number, None)

    def forget(self, number, *, keep_schedule=False):
        # Called under tune_lock when a channel is disabled, removed or changed.
        if not keep_schedule:
            self._schedules.pop(number, None)
        if self._clear_evidence(number):
            self.offline.stop(number)
            self.mjpeg.stop(number)

    def _suspend(self, number):
        # Keep any existing giraffe playing, but drop live sessions and penalties.
        self._clear_evidence(number)
        self.mjpeg.stop(number)

    def scheduled_media(self, number, generation):
        """An active sleeper enters or leaves scheduled hours on its own reads."""
        entry = self._schedules.get(number)
        if not entry or entry[0] != generation:
            return
        _, start, end = entry
        now = datetime.now(timezone.utc)
        if now < start or (now < end and number not in self._outages):
            return
        with self.tune_lock(number):
            if self._schedules.get(number) != entry:
                return
            self._suspend(number)
            if now >= end:
                self.offline.finish(number, generation)
                self._schedules.pop(number, None)

    def scheduled_tune(self, channel):
        """Under tune_lock, retire an expired sleeper before a new decision."""
        number = channel["number"]
        now = datetime.now(timezone.utc)
        previous = self._schedules.get(number)
        window = playback_window(channel, now)
        if previous and previous[1:] != window:
            self.offline.finish(number, previous[0])
            self._schedules.pop(number, None)
            self._clear_evidence(number)
        active = window is not None and window[0] <= now
        if active:
            self._suspend(number)
        return active, window

    def track_schedule(self, number, generation, window):
        if window:
            self._schedules[number] = (generation, *window)

    def sleeping(self, channel):
        number = channel["number"]
        state = self._outages.get(number)
        if state and state.channel != channel:
            self.forget(number)
            return False
        return state is not None

    def confirmed(self, channel):
        # Reuse the checked session for the bridge's immediate retry. This
        # avoids an extra extraction on the time-critical reconnect path.
        with self._guard:
            ready = self._ready.pop(channel["number"], None)
        if ready and ready[0] == channel and self.clock() < ready[1]:
            return ready[2]
        return None

    def allow_direct(self, channel, *, confirmed=False):
        """Under the tune lock, check repeat HLS redirects only when capacity permits."""
        number = channel["number"]
        with self._guard:
            previous = self._recent.pop(number, None)
            if channel["source"] != "hls" or self._shutdown.is_set():
                return True
            now = self.clock()
            repeat = previous and previous[0] == channel and now < previous[1]
            # A waiting viewer on fallback takes priority over an optional
            # check on a channel which the bridge can still try directly.
            reserved = sum(now - seen < MIN_INTERVAL for seen in self._waiting.values())
            busy = len(self._running) + len(self._direct) + reserved >= MAX_PROBES
            if confirmed or not repeat or busy or number in self._running:
                self._recent[number] = (channel.copy(), now + RETRY_WINDOW)
                self._schedule_expiry()
                return True
            self._direct.add(number)
        # A rapid retune can also be a second viewer. Only explicit evidence
        # of failure should withhold the original URL from the bridge.
        allowed = True
        try:
            verdict = _run_check({"url": channel["url"]}, self._shutdown, RETRY_TIMEOUT)
            allowed = verdict is not False
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
            logger.info("Direct check inconclusive for channel %s (%s)", number, type(error).__name__)
        finally:
            with self._guard:
                self._direct.discard(number)
                self._drained.notify_all()
                if allowed and not self._shutdown.is_set():
                    self._recent[number] = (channel.copy(), self.clock() + RETRY_WINDOW)
                    self._schedule_expiry()
        return allowed

    def _schedule_expiry(self):
        # One short-lived timer for unclaimed sessions and direct tune history.
        if self._shutdown.is_set() or not (self._ready or self._recent):
            return
        deadline = min(item[1] for items in (self._ready, self._recent) for item in items.values())
        if self._expiry:
            if self._expiry_at <= deadline:
                return
            self._expiry.cancel()
        self._expiry_at = deadline
        self._expiry = threading.Timer(max(0, deadline - self.clock()), self._expire)
        self._expiry.daemon = True
        try:
            self._expiry.start()
        except RuntimeError:
            # A scheduling failure must not turn a usable camera into an outage.
            self._expiry = None
            self._recent.clear()
            self._ready.clear()
            logger.warning("Could not start session cleanup, discarded cached sessions")

    def _expire(self):
        with self._guard:
            if self._expiry is not threading.current_thread():
                return  # superseded by an earlier deadline
            self._expiry = None
            now = self.clock()
            self._recent = {n: item for n, item in self._recent.items() if item[1] > now}
            self._ready = {n: item for n, item in self._ready.items() if item[1] > now}
            self._schedule_expiry()

    def fallback(self, channel):
        number = channel["number"]
        state = self._outages.get(number)
        if state is None:
            state = Outage(channel.copy(), self.clock() + COOLDOWNS[0])
        try:
            path = self.offline.get_or_start(number)
        except Exception:
            # No media requests can drive recovery without a playable writer.
            self._outages.pop(number, None)
            raise
        generation = path.parent.name
        if generation != state.generation:
            # An idle worker may have gone away during a long cooldown.
            # Preserve the penalty, but never reuse observations from its session.
            state = Outage(state.channel, state.due, generation, state.failures)
            self._outages[number] = state
        return path

    def requested(self, number, generation):
        """After a successful media response, start at most one due check.

        Never queue work for stale viewers. If both slots are busy the next
        HLS request can try again.
        """
        state = self._outages.get(number)
        if not state or state.generation != generation or self.clock() < state.due:
            return
        with self._guard:
            if self._shutdown.is_set() or number in self._running or number in self._direct:
                return
            # Reserve priority for recently fetching viewers in arrival order.
            # Only the viewer's own next request can start its check.
            now = self.clock()
            self._waiting[number] = now
            capacity = MAX_PROBES - len(self._running) - len(self._direct)
            if capacity <= 0:
                return
            self._waiting = {n: seen for n, seen in self._waiting.items()
                             if now - seen < MIN_INTERVAL}
            if number not in list(self._waiting)[:capacity]:
                return
            del self._waiting[number]
            worker = threading.Thread(target=self._check, args=(number, state),
                                      name=f"recover-{number}", daemon=True)
            self._running[number] = worker
            try:
                worker.start()
            except RuntimeError:
                self._running.pop(number)
                logger.warning("Could not start recovery check for channel %s", number)

    def _current(self, number, state):
        if (self._shutdown.is_set() or self._outages.get(number) is not state
                or not self.offline.active(number, state.generation)):
            return False
        schedule = self._schedules.get(number)
        if schedule and datetime.now(timezone.utc) >= schedule[1]:
            return False
        config = self.load_config()
        valid = (config["server"].get("automatic_recovery") is True
                 and state.channel in config["channels"] and state.channel.get("enabled", True))
        if not valid:
            state.due = self.clock() + 30
            state.reset_evidence()
        return valid

    def _check(self, number, state):
        try:
            with self.tune_lock(number):
                if self.clock() < state.due or not self._current(number, state):
                    return
            if state.previous and state.previous.stream.media_format == "MJPEG":
                observation = state.previous  # Sample the existing encoder directly.
            else:
                observation = self.probe(state.channel, state.previous, self._shutdown)
            tail = None
            if observation.stream.media_format == "MJPEG":
                # A session URL alone is insufficient. Sample the same shared
                # encoder the next tune will use, including actual media bytes.
                tail = self.mjpeg.recovery_sample(
                    number, observation.stream, state.mjpeg_tail,
                    lambda: self._current(number, state), MAX_PROBES, state.channel,
                )
            with self.tune_lock(number):
                if not self._current(number, state):
                    return
                state.due = self.clock() + max(MIN_INTERVAL, observation.interval)
                if observation.stream.media_format == "MJPEG" and tail is None:
                    # No spare encoder. Defer without opening more provider sessions.
                    state.previous = observation
                    return
                if not observation.advanced or (tail and tail == state.mjpeg_tail):
                    # One unchanged playlist can be normal at a segment boundary.
                    state.stalled += 1
                    if state.stalled >= 3:
                        if tail:
                            self.mjpeg.stop(number)
                        state.failed(self.clock())
                    return
                state.previous = observation
                state.mjpeg_tail = tail
                state.stalled = 0
                state.successes += 1
                if state.successes == CONFIRMATIONS and self.offline.finish(number, state.generation):
                    self._outages.pop(number)
                    self._schedules.pop(number, None)
                    if not tail:
                        with self._guard:
                            if not self._shutdown.is_set():
                                self._ready[number] = (state.channel, self.clock() + 15, observation.stream)
                                self._schedule_expiry()
                    logger.info("Channel %s confirmed, ending Sleeping Giraffe", number)
        except Exception as exc:
            with self.tune_lock(number):
                if (self._outages.get(number) is state and not self._shutdown.is_set()
                        and self.offline.active(number, state.generation)):
                    state.failed(self.clock())
                    logger.info("Channel %s recovery failed (%s), cooldown %ss",
                                number, type(exc).__name__, COOLDOWNS[state.failures - 1])
        finally:
            with self._guard:
                self._running.pop(number, None)

    def stop_all(self):
        with self._guard:
            self._shutdown.set()
            self._ready.clear()
            self._recent.clear()
            self._waiting.clear()
            if self._expiry:
                self._expiry.cancel()
            workers = list(self._running.values())
            self._drained.wait_for(lambda: not self._direct, timeout=1)
        for worker in workers:
            worker.join(timeout=16)


if __name__ == "__main__":
    from providers.recovery import check, verify_direct

    payload = json.load(sys.stdin)
    if isinstance(payload, dict):
        json.dump(verify_direct(payload), sys.stdout)
    else:
        from server import PROVIDERS

        channel, previous = payload
        result = check(PROVIDERS[channel["source"]], channel,
                       Observation.from_dict(previous) if previous else None)
        json.dump(result.to_dict(), sys.stdout)
