# Doodah-TV 🦒

Doodah-TV is a lightweight Python application that turns live internet streams into IPTV channels for use with Plex and other IPTV clients.

It was originally built for a very important use case: putting live zoo cameras on the television for my daughter.

Doodah resolves provider-specific stream URLs, generates an M3U playlist and XMLTV guide, and provides a stable channel URL that an IPTV bridge can use. When a provider is unavailable, Doodah can serve a local offline fallback instead.

Doodah is intentionally **not** a media server and does not play a local media library.

Prefer a graphical editor? [Zookeeper](#zookeeper-desktop-editor) can discover cameras, preview programmes and edit your local configuration.

## How it works

```text
Plex / IPTV client
        ↓
IPTV bridge (Dispatcharr, Threadfin, etc)
        ↓
Doodah-TV /channel/<number>
        ↓
provider resolution
   ↙             ↘
live             unavailable
 ↓                   ↓
upstream URL      offline HLS
```

For HLS live streams, Doodah resolves the current provider URL and redirects the IPTV bridge to it. Live media then flows from the provider through the bridge. Ozolio cameras that offer only MJPEG are an on-demand conversion exception, described below.

For YouTube master playlists, Doodah returns a small HLS master playlist with
the highest-resolution H.264 rendition and its matching AAC audio group.
This handles both muxed and separate audio/video layouts without exposing all
alternate qualities to the bridge. The bridge fetches the selected playlists
and media directly from YouTube. If no compatible rendition is available,
resolution fails and the normal offline fallback is used.

### Ozolio MJPEG cameras

Ozolio resolution prefers HLS. If a camera offers MJPEG but no HLS output,
Doodah automatically starts one shared FFmpeg worker for that channel and serves
its converted HLS through `/mjpeg/<number>/playlist.m3u8`. Existing Ozolio channel
configuration works without additional fields. Still-image-only outputs remain
unsupported and use the usual sleeping fallback.

The software encoder retains source resolution (rounded down to even dimensions),
outputs 10 fps H.264 with silent stereo AAC, and uses the `ultrafast` preset,
CRF 28, and a 4 Mbps video rate-control ceiling (short bursts can exceed this).
The source provides no audio. The conversion is lossy; this is not a direct copy.

- One encoder and upstream MJPEG connection are shared by viewers of a channel.
- The first viewer waits for an HLS segment, typically about four seconds in our
  Beluga tests; startup times out after 12 seconds.
- Playlist and segment requests keep the worker alive. After 30 seconds without
  requests, cleanup stops the encoder and removes its files, normally within an
  additional five seconds. A bridge that keeps fetching counts as an active viewer.
- Ozolio session status is polled about every ten seconds while active. An expired
  session, failed encoder, or playlist stalled for 12 seconds is discarded. The
  next playlist/channel request resolves a fresh session. If that fails, the
  request follows Doodah's sleeping fallback; uninterrupted client recovery is
  dependent on the bridge/player following the refreshed playlist or redirect.
- HLS retains a short rolling window, uses atomic playlist writes, and puts each
  encoder run's segments in a separate namespace to avoid stale cached segments.

MJPEG moves live media through Doodah and consumes CPU plus provider bandwidth
only while the worker is active (including its shutdown grace period). Beluga's
1080p source measured roughly 16 Mbps incoming, even though converted HLS was much
smaller. Short Elrond tests of this encoding profile used about 24% of one CPU
core; performance and bitrate depend on hardware and camera content. This path
uses software encoding and does not require a host-specific hardware helper.

## Features

- M3U playlist generation
- XMLTV guide generation
- Stable `/channel/<number>` URLs
- Provider-specific stream resolution
- HLS streams
- YouTube livestreams
- Ozolio cameras
- Per-channel enable/disable configuration
- Local offline fallback ("Sleeping Giraffe")
- Docker deployment
- Designed to remain lightweight and bridge-agnostic

## Channel configuration

Channels are configured in a local `config.yaml`. Create it from the committed example:

```bash
cp config.example.yaml config.yaml
```

Edit the server address and replace the placeholder cameras before enabling them.
The live config and deployment backups are ignored by Git and excluded from Docker builds.
Keep a separate backup of your config; Git does not preserve it.

A typical channel looks like:

```yaml
channels:
  - name: Oakland Zoo Giraffes
    number: 101
    enabled: true
    source: ozolio
    url: https://www.ozolio.com/explore/EXAMPLE
    guide_style: simple
    guide_description: Live giraffe habitat from the Oakland Zoo.
```

Channel fields are intentionally ordered from user-facing identity to implementation details.

### Core channel fields

| Field | Required | Description |
| --- | --- | --- |
| `name` | Yes | Human-readable channel name. |
| `number` | Yes | Unique positive integer of up to 18 digits. Leave it unquoted. |
| `enabled` | No | Include the channel in the lineup. Use unquoted `true` (default) or `false`. |
| `source` | Yes | Provider used to resolve the stream. |
| `url` | Yes | Provider page or stream URL. |
| `guide_description` | No | Programme description shown in the XMLTV guide. |
| `guide_style` | No | Options: `simple` (default), `dayparts` |

### Channel logos

The M3U playlist and XMLTV guide include the same channel logo. By default,
channels use the project's Doodah logo hosted over HTTPS on GitHub so Plex Web
can display it. This requires client access to `raw.githubusercontent.com`.
For Plex, prefer a direct HTTPS PNG URL from the organization’s website:

```yaml
logo: https://www.toledozoo.org/apple-touch-icon.png
```

See [channel logo sources](docs/channel-logos.md) for the selected official artwork.

To use a zoo's logo, put an image in
`assets/logos/` and add its filename to the channel:

```yaml
logo: toledo-zoo.png
```

An omitted or blank `logo`, or a missing local image, falls back to
the same HTTPS Doodah logo. Explicitly setting `logo: doodah-logo.png` also uses
that HTTPS URL. Full HTTP/HTTPS image URLs are supported, but remote
images are used as supplied and cannot automatically fall back if their host
is unavailable. Custom local images are served over Doodah's HTTP endpoint,
which Plex Web may refuse to display; use an HTTPS image URL for those clients.
Use images you have permission
to redistribute. Local logo changes require rebuilding the Docker image;
config-only changes require restarting Doodah. Refresh your guide consumer to
import updated logo metadata; client caching can delay visible changes.

### Supported providers

Current providers:

- HLS
- YouTube
- Ozolio

Planned providers:

- EarthCam

### Guide style specific fields

| Field | Required | Description |
| --- | --- | --- |
| `dayparts_name` | No | Friendly location name used in Dayparts titles, such as `Morning at Oakland Zoo`. |
| `dayparts_theme` | No | Options: `standard` (default), `fantasy`, `poetic`, `aquarium`, `bananas`, `random` |
| `timezone` | No | Camera timezone for Dayparts and custom blocks, such as `America/Denver`. Defaults to `America/New_York`. |
| `dayparts_dst_shift` | No | Set to `true` to move Dayparts one hour earlier during daylight saving time. Defaults to `false`. |
| `guide_blocks` | No | Custom events that replace part of the regular guide. |
| `offline_hours` | No | Daily offline window for the guide, playback or both. |

## Server configuration

```yaml
server:
  bind: 0.0.0.0
  host: 192.168.1.100
  port: 8090
  automatic_recovery: false
```

`host` should be an address that your IPTV bridge can use to reach Doodah.

Doodah exposes resources including:

```text
/playlist.m3u
/guide.xml
/channel/<number>
/offline/<channel>/<generation>/<file>
/mjpeg/<channel>/playlist.m3u8
/mjpeg/<channel>/<generation>/<segment>.ts
```

## IPTV bridge

Doodah is designed to sit behind an IPTV bridge that presents its channels to Plex or another TV client.

Dispatcharr is the bridge used in Doodah's development setup and the recommended starting point. Doodah is bridge-agnostic and should work with any compatible IPTV bridge; its provider resolution and offline behavior do not depend on Dispatcharr.
Plex can fetch XMLTV directly from Doodah at `http://<host>:8090/guide.xml`, independently of the bridge used for channel delivery.

## Offline fallback

When a provider cannot resolve a channel, Doodah plays the bundled Sleeping
Giraffe clip with silent stereo audio. Viewers of the same channel share one
FFmpeg process that copies both tracks. After 30 seconds without a tune or a
successful media read, Doodah retires the writer and removes its files on the
next cleanup pass, normally within five seconds.

Overlapping identical tunes share one lookup. If both the camera and the
fallback writer fail, Doodah returns HTTP 503 and the next tune can try
the camera again.

### Automatic recovery (experimental)

Set `server.automatic_recovery` to `true` in YAML or check **Automatic recovery**
in Zookeeper’s Server settings and restart Doodah. Leave it off (the default)
to keep playing the fallback until someone retunes.

- For a plain `hls` channel, the first tune goes straight to the camera.
  If the same channel is requested again within 30 seconds, Doodah can
  spend up to three seconds checking the playlist and a small media sample.
  A second viewer can trigger this too. Clear failures such as a 503 or an
  HTML error page start the Sleeping Giraffe. If the check times out, gives
  an uncertain result or has no free slot, the bridge gets the original URL.
- While a bridge is fetching the fallback, Doodah checks for recovery after
  one minute. Another failure delays the next check for five minutes, then
  ten minutes for each subsequent failure. Retuning during an outage shares
  the fallback and keeps the same deadline.
- Doodah requires three good observations at least five seconds apart. Only
  confirmed recovery clears the penalty. An unchanged playlist gets more time,
  and three consecutive stalls count as a failure. Recovery checks stop when
  fallback requests stop. A bridge that keeps fetching still counts as a viewer.
- On confirmation, Doodah ends the fallback playlist and keeps its final
  segments available for 30 seconds. **The bridge must reopen the original
  channel URL.** Some players stop at the end or briefly pause. If playback
  stops, retune the channel. A bridge can also run out of retries.

Doodah checks for advancing media and accessible segment bytes, including
separate audio when selected. A replay or moving offline slate can still pass.
Doodah cannot see playback failures after an upstream redirect. A player that
never retries, or retries only after a long viewing session, can miss fallback.
Reopening a confirmed stream skips the extra check.

The [recovery test report](docs/sleeping-giraffe-recovery.md) covers isolated
Dispatcharr trials, resource costs and remaining Plex checks.

## Guide

Doodah generates seven days of XMLTV with two supported styles:

- `simple` — default repeating one-hour blocks titled with the channel name.
- `dayparts` — time-of-day titles using the channel's timezone and selected theme.

By default, Overnight runs continuously from 22:00 to 07:00 across midnight.
The `random` theme deterministically chooses `standard`, `fantasy`, or `poetic`
for each date/channel/daypart; `aquarium` and `bananas` are explicit-only.
See `config.example.yaml` for all Dayparts options and defaults.

### Custom blocks and scheduled offline hours

In Zookeeper, choose **Guide → Advanced schedule**. Add a feeding or keeper
talk, select its weekdays and enter its start and end in camera time. Use the
day picker next to the preview to see the whole schedule for that date.
The same options work in YAML under a channel with either guide style.

```yaml
timezone: America/New_York
dayparts_dst_shift: true
guide_blocks:
  - title: Penguins Eatin’
    start: "10:00"
    end: "10:15"
    description: Join the keepers for the morning penguin feeding.
offline_hours:
  start: "16:00"
  end: "08:00"
  mode: both
```

During standard time, Morning resumes at 10:15 and finishes at 11. With the
optional Dayparts shift, Morning normally runs from 6 to 10 during daylight
saving time. In this example offline hours hide the first two hours. The
feeding still starts at 10 and Midday resumes at 10:15. The shift
does not change event times, offline hours or the guide refresh time.

- Quote times as `"HH:MM"`. An earlier end means the next day. Equal times
  and overlapping custom blocks are invalid. Events repeat daily unless you
  add a list of start days such as `days: [mon, wed, fri]`. An omitted
  description uses the channel description.
- Set offline hours in half-hour steps. They use camera time unless the
  window has its own `timezone`, useful for a household bedtime. The start
  is inclusive and the end is exclusive. Omit the window to disable it.
- At clock changes the first occurrence of a repeated time wins. Skipped
  boundaries move to the first valid minute. An event entirely inside a
  skipped hour is omitted that day.

| Mode | Guide and preview | New tunes |
| --- | --- | --- |
| `guide` | Channel Offline replaces even custom events | Normal playback |
| `playback` | Regular programming, including events | Sleeping Giraffe |
| `both` | Channel Offline replaces even custom events | Sleeping Giraffe |

With scheduled playback, Doodah skips provider lookups and recovery probes
during the window. A camera already streaming directly can continue past
bedtime until retuned. When the window ends, an active sleeper ends on the
next media request so the bridge can reopen the channel. This works with
automatic recovery off. If the player stops or the bridge runs out of
retries, retune manually. The setting is unsuitable as a parental lock.

### Refreshing the guide

The playlist and guide are generated at startup. The guide is then regenerated
daily at midnight in `America/New_York`, independently of channel timezones.
Each refresh uses the startup channel configuration. After a config edit,
restart Doodah to regenerate both the playlist and guide with the new settings.

Guide refreshes publish a complete, validated XMLTV file using an atomic
replacement. If a scheduled refresh fails, Doodah logs the error, retains the
previous guide, and retries the next midnight. Plex and other guide consumers
fetch the file on their own schedules; generation does not trigger an import.

## Running with Docker

Doodah is intended to run with Docker Compose.

Before starting it:

1. Copy `config.example.yaml` to `config.yaml`, then edit it for your network and channels.
2. Make sure the configured host address is reachable by your IPTV bridge.
3. Start Doodah with `docker compose up -d --build doodah-tv`. The supplied Compose file also includes an optional, unmodified Dispatcharr service; it is not required to run Doodah.
4. Configure your IPTV bridge to use Doodah's playlist. Configure Plex or your guide consumer to fetch Doodah's XMLTV directly if desired.
5. Add the bridge as a tuner in Plex or your IPTV client.

## Project status

Doodah-TV is under active development.

Automatic recovery is opt-in while we verify playback across bridges and TV clients.

See `architecture.md` for the design principles and internal component responsibilities.

## Troubleshooting

### Channel doesn't appear in Plex

1. Update the playlist in your IPTV bridge.
2. Update the XMLTV source.
3. Verify the channel is assigned to the correct XMLTV source.
4. If your bridge manages the guide, regenerate its guide/XEPG.
5. Refresh the Plex guide.

### A channel resolves quickly but takes a long time to start

Compare Doodah's response time with the bridge's buffer-ready time. Very
low-bitrate streams can take longer to fill a fixed byte buffer. See the
[Toledo case study and rollback steps](docs/toledo-startup.md) before
changing any profile. The workaround adds local traffic during playback.

### Resolving the wrong video (or no video) from Ozolio

If an Ozolio page contains multiple embedded cameras, add the camera's object ID to your channel configuration:

```yaml
object: CAMERA_OBJECT_ID
```

The object ID can usually be found using your browser's developer tools.

If that still doesn't work, the stream may use an Ozolio implementation that Doodah does not support yet.

## Why "Doodah-TV"?

Scarlett, my daughter, calls giraffes "doodahs." This project started as a way to preserve one of her favorite zoo livestreams after it disappeared from YouTube, and eventually grew into the idea of turning public livestreams into a browsable television experience.

I hope it will help other families discover their favorite toddler tv channels.

## License

Copyright (c) 2026 Tyler Kimbley.

Doodah-TV is licensed under the GNU General Public License, version 3 only
(SPDX: `GPL-3.0-only`). This includes the project-created logo and offline
fallback artwork and video bundled in this repository.

You may use, modify, and redistribute Doodah-TV under the GPLv3, including
commercially. Distribution of covered modified versions must comply with the
GPLv3's source-code and licensing requirements. The software comes without
warranty. See [LICENSE](LICENSE) for the full terms.

Bundled third-party organization logos retain their owners’ rights and are
excluded from the GPL grant. See [artwork sources and notices](assets/logos/THIRD-PARTY.md).

External services, livestream content, and separately installed software such
as Dispatcharr retain their respective licenses and terms; Doodah's license
does not grant rights to that content or software.

## Zookeeper desktop editor

Zookeeper **v0.3.0** is an optional local editor for Doodah's YAML files. From the repository
root on macOS, set up Python 3.12 and run:

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r zookeeper/requirements.txt
.venv/bin/python -m zookeeper
```

After setup you can also double-click `zookeeper/Zookeeper.command` on a Mac.
The app opens `config.yaml` if present. Pass another path after `-m zookeeper`
or use Open. New file starts with an empty lineup and a localhost server.
Set the host to an address your bridge can reach before using it.

1. Choose **Add / Discover** and paste a direct URL or a trusted public zoo page.
   Recognized URLs select a source. Choose a source manually to override it.
   Select the blank entry to resume automatic detection.
2. Choose **Discover cameras** to scan static HTML for YouTube, Ozolio and HLS
   references. Choose a candidate from the dropdown to populate the editor.
   Switching candidates replaces the camera URL and Ozolio settings.
   JavaScript-only players and nested pages can require a direct link.
   Prefer stable provider links over temporary signed playlists. For CamStreamer
   cameras that redirect to YouTube, keep the camera-specific `/redirect/` link.
   Discovery also recognizes matching `/embed/` links. The existing YouTube
   extractor follows the redirect on each tune. Test the view during camera
   hours. A broadcast change may require retuning an existing viewer.
3. **Test & preview frame** uses Doodah's provider and FFmpeg to decode one
   still. Check for slates and replay labels. This does not verify live status,
   audio or downstream playback. When YouTube reports a private, offline,
   scheduled, ended or recorded broadcast, the editor explains what to check.
   A private result can be temporary. Retry during camera hours before changing
   the URL. A failed lookup and a failed frame decode have separate messages.
   Testing does not edit the channel or change server playback.
   The app uses system FFmpeg when available,
   otherwise the imageio-ffmpeg binary. YouTube may require Deno on PATH.
   The lineup automatically fetches visible remote logos once per open file
   (12 seconds and 4 MB maximum per logo). Missing or failed thumbnails show
   the giraffe in the editor only. Manual checks allow 15 seconds for discovery and logos
   and 45 seconds for preview. Only test URLs you trust.
4. Fill in Channel and Guide, then press OK to stage the edit. The Guide tab
   previews the current and next three programmes or a selected day from
   unsaved fields. Simple uses America/New_York unless custom events or
   guide-visible offline hours are set. Scheduled guides and Dayparts use
   the camera timezone. The preview
   updates each minute while visible and does not query Plex. Local logo
   filenames refer to assets/logos in the Doodah checkout.
5. **Review & save** shows a local diff that may contain private URLs.
   Check formatting and comments before saving. Equivalent duplicate keys
   can collapse to one. Existing files get a dated sibling backup before
   replacement. Keep these files private. Restart Doodah separately and
   refresh your bridge and guide as needed. Zookeeper never deploys changes.

### Check a lineup

**Check Lineup** tests the full draft, even when the list is filtered.
Press **Start checks** to request one camera at a time. Disabled channels and
scheduled playback breaks are skipped. Guide-only offline hours still allow
a check. Each preview has a 45-second limit. Times include local extraction
and frame decoding. A successful frame may still show an offline slate or
replay. **Cancel checks** stops the current worker and keeps completed rows
visible. Select a row for details. **Retest selected** repeats just that check
and replaces its result. Use **Edit selected** after the run to
open that channel. Closing the results discards the checks. Nothing is saved
or deployed by running checks.

Run desktop tests separately with `.venv/bin/python -m unittest zookeeper.test_zookeeper`.
The preview test serves a synthetic camera on loopback for the duration of the test.

### Local macOS build

After the desktop setup above, run these commands on a Mac:

```sh
.venv/bin/python -m pip install 'pyinstaller>=6.11,<7'
zookeeper/mac/build.sh
```

Double-click `output/mac/0.3.0/Zookeeper.app`. Use Open to select a YAML file.
If a config.yaml sits beside the app, it opens automatically. The build
includes Python, Qt, FFmpeg, yt-dlp and the repository logos. It excludes
your private YAML. Custom local logos added after the build require a rebuild
to appear in this copy. YouTube may require a separate Deno installation.
This is an ad hoc signed local build for the build Mac's architecture.
It has no Apple notarization. Keep configs outside the generated app and
build directories, which are replaced on rebuild.

See the [project backlog](docs/backlog.md) for outstanding checks and deferred work.

### Limitations and possible follow-ups

- Use trusted files and pages. Visible logo URLs are fetched automatically.
  Camera discovery does not run JavaScript. Browser-assisted discovery is a
  possible future option for pages that build their players dynamically.
- Saving can normalize formatting. Conflicting duplicate keys, ambiguous YAML
  and files edited externally block saving. Open symlink targets directly.
  New files need a filesystem that supports hard links. Keep private files
  outside the checkout unless they use the ignored `config.yaml` name.
- The local Mac build has been tested on Apple Silicon. Additional platform
  testing, distribution signing and notarization remain future work.
