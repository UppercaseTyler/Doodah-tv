# Doodah-TV Architecture

## Purpose

Doodah-TV is a lightweight resolver and control layer for turning live internet streams into IPTV channels.

Its job is to:

- describe channels in one configuration file
- resolve provider-specific live stream URLs
- generate M3U and XMLTV output
- provide stable `/channel/<number>` endpoints
- choose between a live provider and Doodah's local offline fallback

Doodah is **not** intended to become a permanent live-media proxy.

## Core design principles

### Keep Doodah lightweight

Doodah should perform control-plane work: configuration, provider resolution, guide generation, and fallback decisions. Whenever possible, live video should flow directly from the upstream provider through the IPTV bridge rather than through Doodah.

### Keep provider quirks inside providers

The server should not need to understand how YouTube, Ozolio, or another source discovers its playable stream. Provider-specific logic belongs in the provider layer.

### Keep the IPTV bridge replaceable

Doodah may be used with Dispatcharr, Threadfin, another IPTV bridge, or a compatible direct client. Core Doodah behavior should not require bridge-specific failover configuration.

### Prefer simple, explicit architecture

Doodah favors small components with clear responsibilities over generic frameworks or abstractions added for hypothetical future needs.

## System overview

```text
Plex / IPTV client
        ↓
IPTV bridge
        ↓
GET /channel/<number>
        ↓
Doodah-TV
        ↓
configured provider
        ↓
resolve current playable URL
        ↓
HTTP redirect
        ↓
IPTV bridge connects to live upstream
```

The redirect is an important architectural boundary. Once Doodah has resolved the provider, it hands the playable URL to the bridge. For YouTube master playlists, it instead returns a small master playlist containing one selected H.264 rendition and its matching AAC audio group, with absolute upstream URLs. Selecting playlist metadata does not put Doodah in the live media path: the bridge fetches the media playlists and segments directly from the provider.

## Channel request flow

A channel number is a stable Doodah-facing identity even when the provider's underlying stream URL is temporary.

```text
/channel/102
    ↓
load channel 102
    ↓
source: youtube
    ↓
YouTube provider
    ↓
resolve current HLS URL
    ↓
selected HLS master with absolute URLs, or a 302 for a media playlist
```

The IPTV bridge can continue to know the channel as `/channel/102`; Doodah handles rediscovery of the current provider URL whenever that endpoint is requested.

## Provider layer

Each channel declares a `source`, such as `hls`, `youtube`, or `ozolio`.

```text
channel configuration
        ↓
provider registry
        ↓
matching provider
        ↓
provider.resolve(channel)
        ↓
playable stream URL
```

This boundary prevents provider-specific session initialization, page parsing, URL extraction, and other quirks from leaking into the HTTP server.

## MJPEG-only Ozolio cameras

`ResolvedStream.media_format` distinguishes ordinary `M3U8` delivery from
`MJPEG`. The Ozolio provider still prefers any supported HLS output; only a
camera without HLS selects its MJPEG output. The provider also supplies its
session-info URL so the generic conversion manager need not discover Ozolio IDs.

`mjpeg_manager.py` owns per-channel encoder lifecycle, not the offline manager.
Each channel has a separate lock and one shared worker. Startup is bounded;
FFmpeg network reads time out after ten seconds. Clients fetch a stable local
playlist whose segment paths contain a unique worker generation. FFmpeg writes
segments/playlists atomically, keeps a bounded rolling window, and starts HLS
sequence numbers from epoch time with a discontinuity marker after restarts.

Requests renew the worker's idle lease. A lazy cleanup thread stops unused,
failed, or stale workers and removes their media. Its session-info poll matches
the Ozolio player's ten-second cadence. Failed session checks retire the worker;
the next playlist request goes through normal provider resolution again. If
resolution or conversion fails, the existing sleeping-giraffe path handles it.
This is request-driven retry, not seamless source switching or a global health
engine. The bridge/player still needs to follow refreshed HLS and redirects.

The conversion uses software H.264 and silent AAC at source resolution/10 fps,
with the tested ultrafast/CRF28/constrained-bitrate profile. Ordinary HLS and
YouTube channels remain direct and do not start conversion workers. No new
channel config fields are required. CPU, startup buffering, and incoming MJPEG
bandwidth are explicit costs of this limited media-processing exception.

## Offline fallback

Doodah owns its offline fallback behavior.

If provider resolution fails, Doodah can return a local HLS stream generated from offline media rather than requiring the IPTV bridge to know about a separate fallback channel.

```text
GET /channel/102
        ↓
provider resolution fails
        ↓
offline manager
        ↓
local HLS for channel 102
        ↓
redirect to /offline/102/<generation>/playlist.m3u8
```

The offline media path is one intentional exception to direct upstream delivery. MJPEG-only camera conversion is the other; both produce local HLS on demand.

### `offline_manager.py`

The offline manager owns the lifecycle of local fallback media. It should not become responsible for provider health, XMLTV generation, IPTV bridge behavior, or general live-stream proxying.

## IPTV bridge responsibility

The IPTV bridge handles transport between Doodah's channel endpoints and the final TV client. Dispatcharr is used in the development setup and is the recommended starting point. Doodah remains bridge-agnostic and should work with any compatible IPTV bridge. Plex can fetch Doodah's XMLTV guide directly, independently of the bridge used for channel delivery.

The bridge is responsible for maintaining playback, buffering/transcoding when required, detecting transport failure, and reconnecting the configured channel URL.

Doodah remains responsible for provider resolution, choosing live versus fallback media, and generating its playlist and guide.

## Upstream reconnect fix

Doodah currently depends on reliable reconnection to the original configured `/channel/<number>` URL after an upstream stream failure.

A reconnect issue was identified in Dispatcharr where the health monitor could set `needs_reconnect`, while `_process_stream_data()` did not include that flag in its loop-exit conditions. This could prevent control from returning to Dispatcharr's existing reconnect path.

The issue was reported upstream with a proposed patch. The maintainer implemented the complete fix in development and closed the contribution as fixed. The temporary bundled patch and image pin have been removed from this repository; the optional Compose service uses unmodified Dispatcharr.

Reliable bridge reconnection remains a deployment requirement, not Doodah business logic.

## Guide architecture

Guide generation is separate from live playback.

`main()` generates the initial guide before starting HTTP service, then starts
one daemon worker to refresh it at midnight in `America/New_York`. The worker
uses the startup channel snapshot, recalculates the next local midnight after
each attempt, and accounts for daylight-saving transitions. An event allows
normal application exit to interrupt its wait.

`write_guide()` generates and validates XMLTV in memory, writes a temporary
file in the output directory, and publishes it with `os.replace()`. A failed
refresh preserves the previous file and is logged; the worker retries the next
midnight. This schedule is independent of downstream guide import schedules.

```text
config.yaml
    ↓
guide.py
    ↓
XMLTV
    ↓
IPTV bridge / TV client
```

Changing guide metadata does not change the video stream.

### Simple

`simple` is the current/default guide behavior and generates repeating one-hour programme blocks.

### Dayparts

Dayparts generate larger programme blocks based on the local time of the camera:

```text
07:00–11:00  Morning
11:00–15:00  Midday
15:00–18:00  Afternoon
18:00–20:00  Evening
20:00–22:00  Twilight
22:00–07:00  Overnight
```

Dayparts use the camera’s IANA timezone, defaulting to `America/New_York`.

A separate `dayparts_name` allows natural guide titles such as `Morning at Oakland Zoo` without requiring the IPTV channel name itself to use that wording.

The optional `dayparts_dst_shift` moves the six boundaries one hour
earlier while the camera observes daylight saving time. Determine each
boundary from its own local date so one overnight programme can straddle
a clock change. Simple uses elapsed hours over seven calendar days,
including the repeated hour in fall and skipping the missing hour in
spring. Its calendar uses New York by default and switches to the camera
zone for custom events or guide-visible offline hours.

### Custom guide blocks

`guide.generate_programmes` supplies XMLTV and Zookeeper's draft preview.
It builds the Simple or Dayparts baseline, overlays non-overlapping
`guide_blocks`, then overlays any guide-visible offline window. Each
replacement occupies one continuous interval, even across multiple
programmes or midnight. Preserve the original title and description on
both sides. Custom events follow the camera's wall clock independently
of the Dayparts shift.

`channel_schedule.py` validates daily or weekday-specific entries and
converts their local times to absolute instants. Compare intervals in UTC
so the repeated hour remains ordered. A repeated boundary uses its first
occurrence. A nonexistent time advances to the first valid minute. Skip
collapsed windows. Invalid schedules abort generation before publication.

### Scheduled offline hours

Each channel can have one daily half-hour-aligned window. Its IANA timezone
defaults to the camera zone and can be overridden for household time.
The start is inclusive and the end is exclusive. An earlier end means the
following day. A scheduled channel remains enabled in the lineup.

| Mode | Guide and preview | New tunes |
| --- | --- | --- |
| `guide` | Channel Offline | Resolve normally |
| `playback` | Regular listings and events | Sleeping Giraffe |
| `both` | Channel Offline | Sleeping Giraffe |

For playback schedules, check the window before provider selection,
cached handoff or encoder startup. `recovery.py` tracks the next window
against the fallback generation, including outages that start before
scheduled sleep. Drop outstanding recovery evidence when the window
starts. A read or tune after the window ends finishes that generation
so the bridge can reopen the channel. No timer polls the schedule.
The bridge may require a manual retune. Doodah cannot interrupt a live
upstream redirect that never returns to the server.

## Overlapping tunes

Concurrent requests with the same channel configuration, server settings and
response type share one pending result. Interleaved playlist and redirect
requests keep separate results for the same channel. Each handler writes its own response
after the decision. A later tune normally resolves afresh. If the fallback
writer cannot start, discard the outage so a retune can try the camera again.

## Optional fallback recovery

`server.automatic_recovery` defaults to false. With it enabled, `recovery.py`
keeps in-memory outage state per channel. A failed tune starts a 60-second
cooldown. Further failures wait 300 and then 600 seconds. Retunes share the
outage. A new fallback generation keeps the deadline and discards old evidence.
A restart clears this state.

With recovery enabled, the first plain `hls` tune goes directly upstream.
A repeat within 30 seconds of the last direct decision for the same channel
configuration can trigger a check under that channel’s tune lock. Reopening
a confirmed session skips it. One timer expires both recent tune records
and unclaimed sessions. No timer fetches media.

The retry check has a three-second process deadline, excluding fallback
startup. It shares the two check slots with fallback recovery and yields to
recently waiting fallback viewers. A busy slot, timeout or inconclusive result
allows direct playback. A 404, 410, 503, ended playlist or clear non-media
response can trigger fallback. The check samples one video rendition and
unambiguous separate audio, up to five GETs before redirects. With multiple
video choices it leaves selection to the bridge. A second viewer can look
like a retry. This check cannot detect a failure without another tune.

Successful fallback playlist and segment responses can start a due check.
There is no lineup poll. Waiters retain arrival priority while they keep
requesting media within five seconds. A check only starts on that channel’s
own request. At most two checks run at once, one per channel.
Fallback recovery I/O runs outside the tune lock. Each recovery check runs
in a disposable process group with a 40-second deadline, including YouTube
extraction. A session is resolved once per attempt.

`providers/recovery.py` checks live HLS playlists up to 1 MiB and samples up
to 4 KiB from each selected track’s latest segment. A separate audio track
must advance too. Check spacing is at least five seconds or half the longest
target duration, whichever is greater. Three unchanged observations count
as a failure. For MJPEG, `mjpeg_manager.py` verifies advancing local segments
from one encoder, with at most two unclaimed recovery encoders at once.
These incur the normal MJPEG CPU and bandwidth costs during confirmation.

After three good observations the coordinator checks activity, configuration
and generation again. `offline_manager.py` stops that writer and serves the
last playlist with one `#EXT-X-ENDLIST` for 30 seconds. Each run uses isolated
files and no-store responses. The bridge must reopen `/channel/<number>`.
One immediate retry can reuse the confirmed HLS session for up to 15 seconds
or claim the shared MJPEG encoder. Live HLS still flows directly upstream.

A bridge may exhaust its retry budget. A direct player may stop. Playback
after redirect is invisible to Doodah. See the [bridge tests and limitations](docs/sleeping-giraffe-recovery.md).

## Desktop camera checks

Zookeeper reads the staged draft on demand. Its editor and lineup check
share `zookeeper/jobs.py`, which launches a short-lived worker and bounds
preview time to 45 seconds. The lineup runs one worker at a time. It
consults `channel_schedule.playback_window` before each enabled camera,
including retests. Manual editor preview can still test a source directly.

The worker returns a JPEG or a fixed exit code. The UI maps codes to safe
messages without displaying extractor output. YouTube preview asks for
broadcast status in the existing extraction. Ordinary server tunes retain
their existing selection rules. Discovery keeps camera-specific CamStreamer
redirects so the extractor can follow them at tune time. No lineup scan
runs in the server. Preview time includes local decoding and excludes the
bridge, Plex and the viewer's device.

Bridge-specific tuning belongs in operator documentation. See the
[Toledo startup notes](docs/toledo-startup.md) for an example.

## Configuration

Channel configuration should remain readable without requiring a UI.

Zookeeper is an optional desktop client for local YAML files. It stages edits,
previews the proposed diff and writes a backup before replacing the file.
It runs outside the Doodah service. Discovery reads static page references.
An on-demand worker resolves the chosen candidate through the same providers
as Doodah and decodes a single frame. Saving never reloads the running server.

```yaml
channels:
  - name: Oakland Zoo Giraffes
    number: 101
    enabled: true
    source: ozolio
    url: https://www.ozolio.com/explore/EXAMPLE
    guide_description: Live giraffe habitat from the Oakland Zoo.
```

The README is the primary user-facing configuration reference. This document records the architectural decisions behind that configuration.

## Architecture decisions

### Configuration field order

**Decision**

Core channel configuration fields shall appear in the following order:

```text
name
number
logo (optional)
enabled
source
url
```

Use unique positive integer channel numbers of at most 18 digits to match
the HTTP routes. Omitting `enabled` defaults to true throughout the lineup,
editor and providers. Additional feature-specific fields follow the core
channel identity and source fields.

**Rationale**

The fields are ordered from user-facing identity to implementation details. This improves readability and keeps configuration files consistent across installations.

Field names should favor explicit meaning over brevity. Configuration should remain understandable to someone inspecting or debugging the repository directly, even when using Zookeeper to edit it.

## Non-goals

Doodah is not intended to become:

- a replacement for Plex
- a local-media playout server
- a permanent proxy for all live video
- a Dispatcharr-specific extension
- a generic monitoring platform
- a generic scheduling framework

Features should be added only when they support Doodah's core job of turning live internet streams into simple, reliable IPTV channels.
