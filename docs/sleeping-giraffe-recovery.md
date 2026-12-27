# Sleeping Giraffe recovery

December 26, 2026 · Gandalf development tests · Opt-in

**Five consecutive isolated Dispatcharr trials recovered moving video and
audio on a single downstream connection.** MPEG-TS timestamps jumped back
during each handoff. Leave recovery off by default until a Plex client test
shows how that player handles the switch. Elrond was not changed.

## Implementation trials

The development server used its real fallback, request handling, provider
check subprocesses and handoff code in the isolated Dispatcharr 0.33.0 setup
described below. The test provider forced the initial resolution failure.
A local moving 360p pattern with a 460 Hz tone started after the first
fallback bytes. A plain HLS redirect in normal use cannot detect upstream
failure after a tune. The fixture injected the outage specifically to test
recovery.

Only the lab changed cooldowns to 6, 10 and 15 seconds. It preserved the
five-second minimum spacing. In each successful trial an early check failed,
then three advancing segments passed. The control kept returning HTTP 503.
A second tune in the control received the same sleeping playlist, which never
ended during the capture. Unit tests use a simulated clock for the actual
60, 300 and 600 second schedule, including failures after partial success.

Times below are in seconds. Confirmation is measured from the trial start.
Video and audio delays start at confirmation, including the time the bridge
took to read the terminal playlist and reopen the channel. Arrival times
come from the 16 KiB response chunks containing the decoded media. The
sustained column gives the shorter span of moving video and tone.

| Trial | Confirmation | Video delay | Audio delay | Sustained | Video DTS reset |
| --- | ---: | ---: | ---: | ---: | ---: |
| 951 | 31.072 | 2.490 | 2.491 | 20.698 | −31.288 |
| 952 | 30.845 | 2.476 | 2.476 | 20.702 | −31.755 |
| 953 | 30.818 | 2.555 | 2.556 | 20.744 | −31.255 |
| 954 | 30.776 | 2.611 | 2.611 | 20.727 | −31.255 |
| 955 | 31.174 | 2.502 | 2.502 | 20.689 | −31.188 |

All five had 225 distinct frames in the last 15 seconds. A non-seekable pipe
decoder found the expected tone in each. FFmpeg reported backward timestamps
and H.264 errors in abruptly stopped captures. These results establish a
bridge reconnect and decodable media. Visible pauses, player buffering and
actual Plex or Apple TV playback remain unverified.

The bundled fallback now includes silent 48 kHz stereo AAC. The original
video packets matched byte for byte. The file grew from 4,194,024 to
4,225,374 bytes (0.75%). Both tracks are copied at runtime.

### Resource checks on Gandalf

The loopback fallback test used macOS arm64 FFmpeg 9.0, a synthetic resolution
failure and the bundled clip. The first playlist took 1.52 seconds. After the
initial window, one reader consumed 1.05 Mbit/s for 16.11 seconds. Two readers
consumed 2.03 Mbit/s combined for 16.16 seconds. They shared one FFmpeg PID,
and sampled file sizes peaked at 2.10 MB in both phases. The writer used
0.144 CPU seconds in about 65 seconds including idle time, with peak RSS
20.17 MiB. Cleanup removed the files and worker 32.41 seconds after the
last read.

Three spaced checks on a synthetic, single-track loopback HLS source took
100–109 ms each. They made six GETs for 12,507 response-body bytes in total
and used 0.293 child CPU seconds with peak child RSS of 33.55 MiB. Real
requests can cost more, particularly extraction, separate audio and servers
that ignore ranges. The 4 KiB sample is a read limit per track. MJPEG
confirmation runs the regular software encoder and consumes camera bandwidth.

### Provider coverage and remaining checks

- Oakland Zoo’s public giraffe feed passed three spaced Ozolio HLS checks
  with one session, advancing media and readable segment samples. These
  checks cannot identify a replay, a slate or an animal on screen.
- A synthetic MJPEG camera produced advancing segments with real FFmpeg.
  The channel tune reused that encoder. YouTube selection, signed parameters,
  timeout and separate audio were tested with fixtures.
- Before enabling widely, test Plex and a physical client, including a long
  outage, different audio layouts, repeated failures and exhausted bridge
  retries. Confirm video and sound separately. No bridge or mapping changes
  were made to production.

## Earlier research on the baseline

December 25, 2026 · Doodah commit `901e73a`

### What we checked

- The deployed `server.py` and `offline_manager.py` matched the baseline development files.
  `server.py` redirects a failed resolution to local HLS. The offline file route
  serves files directly. The manager loops a video-only clip, omits the end
  marker, and leaves its playlist on disk when stopped. It has no idle timeout.
- Read-only inspection found Dispatcharr 0.33.0, revision `e71bd6cd`, with
  FFmpeg 8.1.2. The sibling checkout was older (0.28.2). Of 29 matching channel
  mappings, 28 used the default FFmpeg profile and one used explicit video and
  optional audio mapping. Each had one stream. Neither active profile used
  FFmpeg HTTP reconnect flags.
- In that bridge version, `apps/proxy/live_proxy/input/manager.py` builds the
  command from the configured URL (line 834). Pipe EOF closes the input
  (2087–2092). The retry loop (536–644) counts it as a failure and retries
  the configured URL if budget remains. The third failure can exhaust the
  budget. The counter resets after 1,800 seconds without failure, subject to
  other reset paths. The 30-second stable threshold resets stream rotation
  bookkeeping, not that failure counter (198–221). Downstream TS keepalives
  are conditional and bounded (`output/ts/generator.py`, 311–406).
- A direct FFmpeg client on Gandalf reloaded the frozen playlist until killed
  at the 19-second test deadline. A terminal playlist and an HTTP 410 both
  ended their readers. Neither reader reopened the channel by itself. A new
  client could tune the recovered stream. Prefer the explicit end marker so
  readers can consume the advertised tail.

### Isolated bridge experiment

Gandalf ran the same arm64 Dispatcharr image as production, digest
`sha256:96bc548978c68e684677da7895692eeeefb7f0b2edfa38311dac2b702c61d236`.
The disposable container had no external networking, published ports, production
data or host mounts. It was stopped and removed. The image remains cached.
The untracked experiment scripts are in `output/recovery-lab/` on Gandalf.
They are lab fixtures only. Never point them at an existing bridge.

1. Create a new synthetic channel per trial in an empty lab database. Use
   the stock FFmpeg profile or replace `-map 0` with `-map 0:v:0 -map 0:a:0?`.
2. Make a single GET to the bridge's `/proxy/ts/stream/<uuid>`. Record the
   MPEG-TS response with monotonic arrival times for each 16 KiB chunk.
3. A loopback fixture emulates Doodah's channel redirect. It starts the real
   OfflineManager with the bundled 720p clip. Separately run an advancing
   360p H.264 test pattern at 15 fps with 460 Hz AAC over two-second HLS.
4. Once fallback is flowing, simulate confirmed recovery. Stop the offline
   writer, retain its files, append one `#EXT-X-ENDLIST` to responses for that
   playlist and redirect subsequent channel requests to the moving source.
   No retry logic runs in the downstream client. This fixture substitutes for
   provider checks and the proposed handoff handler.
5. Correlate source requests with decoded frame offsets. For the audio variant
   add a silent 48 kHz stereo AAC track to a temporary copy of the clip and
   copy both tracks into HLS. In the final trial return HTTP 503 on the first
   channel reopen. Record a further 20 seconds after live segment requests begin.

Times below start when the terminal playlist is served. “Video” is the arrival
of the captured chunk containing the first subsequently decoded 360p frame.
Neither time includes provider detection, the wait for playlist refresh,
real upstream latency or a player's buffer.

| Trial | Profile | Fallback audio | First reopen | Video | Video DTS reset |
| --- | --- | --- | ---: | ---: | ---: |
| 900 | Default | None | 397 ms | 672 ms | −11.10 s |
| 901 | Explicit maps | None | 381 ms | 655 ms | −11.13 s |
| 902 | Default | None | 384 ms | 562 ms | −12.60 s |
| 903 | Explicit maps, long sleep | None | 374 ms | 465 ms | −33.23 s |
| 904 | Default | None | 386 ms | 557 ms | −12.60 s |
| 905 | Explicit maps, long sleep | Silent AAC | 392 ms | 506 ms | −33.72 s |
| 906 | Default | Silent AAC | 387 ms | 509 ms | −12.63 s |
| 908 | Default, first reopen 503 | Silent AAC | 389 ms | 1,072 ms | −11.13 s |

All eight responses contained sleeping and moving video. Each had over 18
seconds of moving video by arrival time. In trial 908 the second reopen came
1,012 ms after the terminal playlist. The experiment did not test what happens
after all retries are consumed or if resolution returns another sleeping clip.

**Audio.** A non-seekable FFmpeg input selecting audio at startup failed to
map audio in all five video-only trials. A seekable read of trial 900 found
the tone. With silent AAC, the same pipe decoder recovered at least 22 full
seconds of the tone in each trial. The temporary clip grew from 4,194,024
to 4,225,387 bytes (0.75%). Both tracks can be stream-copied at runtime.
This does not establish client behavior for mono, alternate sample rates,
video-only live sources or separate YouTube audio.

**Continuity.** MPEG-TS discontinuity indicators were present, but decode
timestamps moved backwards. FFmpeg reported non-monotonic timestamps. Abrupt
capture termination produced some incomplete-frame errors. Trimming the tail
at a preceding keyframe removed the H.264 errors while timestamp warnings
remained. Test Plex with a real client before enabling this by default.
A bridge reconnect can introduce a visible pause, silence or a stopped player.

## Sprint 3B checkpoint · December 27, 2026

Two runs of the same isolated Dispatcharr 0.33.0 delayed-provider fixture
measured the arrival of chunks containing the first decoded video frame.
These are individual lab trials, with a moving local HLS source.

| Injected delay | Before | Shared lookup | Provider calls before / after |
| --- | ---: | ---: | ---: |
| 9 s | 20.250 s | 11.230 s | 2 / 1 |
| 12 s | 26.326 s | 14.303 s | 2 / 1 |

The bridge retried near eight seconds. Both responses shared one lookup.
A second recovery in a single session still ended playback. The bridge
read sleeping, live, then sleeping video. At 52.08 seconds it received
the second terminal sleeping playlist and closed at 52.21 seconds without
another tune. This used a five-second initial cooldown, real confirmation
spacing and stock bridge retry settings. Keep recovery opt-in.

In a simulated 32-channel outage with fixed request order and repeated
40-second timeouts, all channels received a check over 790 simulated seconds.
Previously ten received none. The 3,200-tune test kept its two-probe limit.
After a failed fallback startup a restored provider was retried successfully.

A disposable local Doodah image with Deno, the project’s yt-dlp 2026.12.06
and m3u8 overlaid resolved two public YouTube cameras in 1.55 and 1.83
seconds. Both selected one AVC rendition with an AAC group. This was
resolver verification only. The cached image alone lacked m3u8 and had
an older extractor. Rebuild before deployment.

### Direct HLS retries

Seven isolated Dispatcharr 0.33.0 trials used the actual direct HLS provider,
synthetic sources and the normal recovery schedule. Each row shows the arrival
of the chunk containing the first decoded frame on one downstream request.
These are individual observations. They do not set a playback deadline.

| Source behavior | First video | Result |
| --- | ---: | --- |
| Healthy | 2.596 s | Live, no Doodah media check |
| First request failed, then healthy | 3.018 s | Live |
| First request failed, then slow check | 5.662 s | Three-second check timed out, direct playback succeeded |
| Persistent HTTP 503 | 4.654 s | Sleeping Giraffe |
| HTML error page | 4.634 s | Sleeping Giraffe |
| Working playlist with unavailable segments | 12.401 s | Sleeping Giraffe |
| HTTP 503 until 15 s | 4.992 s | Sleeping Giraffe, then live at 76.634 s |

With missing segments the bridge continued fetching upstream until it
requested the channel again at 8.167 s. Doodah saw a segment 503 at 8.280 s
and redirected to the newly started fallback at 9.824 s. The three-second
limit bounds just the retry check. It cannot bound the bridge's first retry,
fallback startup or downstream buffering.

In the last trial, recovery sampled advancing segments at 61.755, 67.883 and
74.033 s. The bridge read the terminal playlist at 75.956 s and reopened the
channel at 76.593 s. The capture decoded 2,211 sleeping frames followed by
312 live frames. A second viewer within the 30-second repeat window can also
trigger a check. A player that never retries can still fail without fallback.

In a separate timing experiment a resolver taking 4 or 5 s to fail sent the
fallback redirect at 5.558 or 6.549 s respectively. At 6.5 s the redirect took
8.047 s and the bridge tried again. Aim for a 4–5 s decision when testing
fast resolvers. We did not impose a global timeout on YouTube or MJPEG.

### Load and repeated outages

With 3,200 simulated tunes over 32 channels, the coordinator made 32 initial
failed resolutions and 96 recovery checks for 32 handoffs. No stale handoff
occurred in 100 simulated disconnect cycles. With both check slots occupied,
30 other direct channels passed through. In a separate FFmpeg test, 256
requests for eight channels shared eight writers. Four previous generations
remained readable after replacement. A shortened idle cleanup left no writers
or media files.

An isolated **experimental bridge change** allowed one additional reopen
after ordinary retries ran out. The trial required sustained buffer writes
for 30 s, gaps under eight seconds and a clean FFmpeg exit. It used one fixed
source per channel and a shortened 24 s initial recovery cooldown. The opted-in
channel delivered sleeping, live, sleeping and live video on one connection.
Both live intervals contained the test tone. The second terminal playlist
arrived at 90.429 s and live frames returned at 91.079 s. The control never
returned to live video after its second fallback. Separate 503 and 1.9 s clip
controls with Doodah recovery disabled received no extra attempt.

This experiment changed only a disposable bridge. A long finite clip could
also qualify for one replay. Stock Dispatcharr can still exhaust its retries.
No installed bridge settings changed. Plex and physical client playback
remain unverified.

## Sprint 4 release review · December 27, 2026

**Recommendation for a first rollout:** keep automatic recovery off. Ship
the shared tune handling, provider fixes and fallback media independently
of any bridge change. Trial automatic recovery separately with an actual
Plex client. There is no requirement to install the experimental bridge code.

### Candidate verification on Gandalf

- A fresh arm64 Doodah image built from the repository Dockerfile included
  Deno, yt-dlp 2026.12.06 and FFmpeg/ffprobe 7.1.6. The dependency check and
  all 87 server tests passed inside it. The image excluded private YAML,
  runtime output, Git history and Zookeeper. All 12 desktop tests passed
  separately from source.
- In a network-isolated container the application started from synthetic
  YAML, served M3U and XMLTV, rejected a disabled channel and redirected
  ordinary HLS twice with recovery omitted. A deliberately unavailable
  Ozolio relay triggered fallback. FFmpeg decoded video and audio from
  the first segment. A graceful shutdown removed the segments.
- One public Ozolio HLS camera and one public YouTube camera each passed
  three spaced observations in the candidate image. Both yielded decoded
  frames. The YouTube sample showed animals at a waterhole and its separate
  audio decoded. The Ozolio image was too dark to identify the scene.
  Advancing media alone cannot rule out a replay.
- Alternating two overlapping tune identities 32 times previously made
  32 lookups. The same test now made two. A separate simulated 3,200-tune
  outage across 32 channels used 32 initial lookups and 96 checks, with
  two running at most. In a real fallback load test, 256 requests shared
  eight writers. Four earlier generations stayed readable during replacement.
  No processes or media files remained after accelerated idle cleanup.
- A new seven-case isolated stock Dispatcharr 0.33.0 trial used the default
  Doodah cooldowns. After a temporary 503, one connection carried 2,246
  sleeping frames and 308 live frames. The bridge read the terminal playlist
  at 76.754 s, reopened at 77.401 s and received the first live frame at
  77.448 s. Unavailable upstream segments still delayed the first sleeping
  frame to 12.729 s. These timings describe received chunks, not TV playback.
- In a separate delayed-resolver trial the bridge repeated its request at
  about eight seconds. Each of the 8, 16 and 25 s delays caused only one
  provider lookup, but first fallback frames still took 16.188, 20.606 and
  29.174 s. Sharing requests saves work without guaranteeing a fast tune.
- The older forced-outage fixture kept returning an ended upstream playlist
  after the second outage. Doodah rejected it and scheduled another check
  in 300 s. This case verified backoff only.
- Restoring the synthetic source after its first live period let both
  recoveries pass three advancing checks. Only the initial cooldown was
  reduced to five seconds. Stock Dispatcharr reopened after the first
  terminal playlist, then closed at 52.442 s after reading the second at
  52.195 s. Decoded video went from sleeping to live to sleeping. There
  was no fourth tune. This confirms the retry limit remains relevant.

### Rollout and rollback

1. Review the complete source diff including new recovery files, tests and
   the clip with silent AAC. After authorization, publish the reviewed Git
   revision and compare the production checkout, private configuration and
   enabled channel numbers with development. Stop for unrelated changes.
2. Record the running image ID and Git revision. Keep a rollback tag for
   the existing image and dated private copies of the YAML, playlist and
   guide. Do not copy private configuration through Git. No tuner or bridge
   mapping change is planned.
3. With deployment approval, fast-forward the reviewed checkout and build
   only Doodah with `docker compose build doodah-tv`. If SSH cannot access
   the macOS keychain, perform that build from the signed-in Mac's Terminal.
   Verify the image before `docker compose up -d --no-deps doodah-tv`.
   Leave recovery disabled and the bridge running.
4. Compare the served playlist and guide to the baseline, including stable
   numbers and matching icons. Check a YouTube feed with separate audio and
   an Ozolio feed through the bridge. Confirm Plex and Apple TV playback,
   sound and retuning separately. Stop test sessions afterward.
5. If playback or metadata regresses, restore the previous image tag and any
   affected files from the dated backup. Recreate only Doodah with
   `docker compose up -d --no-deps --no-build --force-recreate doodah-tv`.
   Recheck the same endpoints and client. Record the active revision and
   reconcile the checkout before the next build.
6. Trial the optional flag on an isolated lineup first. Watch two outages
   on a single client tune and record stalls, timing, audio and whether the
   viewer must retune. The flag is server-wide. Disabling it requires a
   Doodah restart and does not change bridge retry settings.
