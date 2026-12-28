# Slow starts on Toledo Zoo cameras

This is an optional Dispatcharr 0.33.0 configuration for two low-bitrate
cameras. A Doodah checkout or YAML restore alone cannot recreate it.

## When it helps

On 27 December 2026 the Africa camera resolved in 0.53 seconds. Dispatcharr
then waited for four 255,868-byte chunks before serving video. Both Toledo
feeds offered a single 640×360 H.264 stream with AAC at roughly 180 kbps.
Filling that buffer took much longer than resolving the camera.

Before changing a bridge, check a fresh tune, confirm the upstream video
decodes and compare the redirect time with the bridge's buffer-ready time.
A private broadcast, a scheduled closure or a provider slate needs different
handling. A newer bridge may buffer differently.

## Restore the profile

1. Back up the bridge database, channel assignments and Plex tuner mappings,
   including OTA. Record the previous channel profiles. Both Toledo cameras
   originally inherited the default.
2. Check whether **Doodah Toledo 1.5 Mbps** already exists. Compare its
   settings before creating a duplicate. Use a separate FFmpeg stream
   profile with the same user agent as the stock profile. Leave the global
   default unchanged. Use command `ffmpeg` and these parameters on one line.

   ```text
   -fflags +genpts+discardcorrupt -user_agent {userAgent} -i {streamUrl} -map 0 -max_interleave_delta 100K -c copy -mpegts_flags +pat_pmt_at_frames+resend_headers+initial_discontinuity -muxrate 1500k -muxdelay 3 -f mpegts pipe:1
   ```

3. Assign it only to Toledo Zoo Africa and Red Pandas. Match the channel
   names and Doodah endpoints (originally `/channel/109` and `/channel/110`).
   Database IDs can change on migration. Preserve all existing stream links,
   channel numbers and guide mappings.
4. During camera hours, test each channel twice after the previous viewer
   disconnects and the worker exits. Check decoded video and audio. Compare
   the lineup and both tuner mappings with the backup. Also test a full
   Sleeping Giraffe loop and reopening in isolation. Watch for timestamp
   errors, retries and surviving workers. Test playback on the TV separately.

## Results and tradeoffs

Time to the first 32 KiB through the installed bridge, in seconds

| Camera | Before | First cold tune | Second cold tune |
| --- | ---: | ---: | ---: |
| Africa | 29.94 | 1.69 | 1.65 |
| Red Pandas | Unmeasured | 1.62 | 1.64 |

The profile copies encoded media and adds transport padding. About 80% of
the measured live output was padding, roughly **0.55 GB extra per viewing
hour** on the bridge path. The camera's bitrate stays unchanged. A later
Red Pandas check took 9.75 seconds with a second lookup, so these timings
are examples, not a guarantee.

Keep both output options together. Without the revised mux delay, the
fallback produced `dts < pcr` errors in the lab. The tested combination
decoded a full fallback loop and resumed live video on the same bridge
request. Recheck if the fallback clip, camera bitrate or bridge changes.
Higher-rate sources may exceed this profile's capacity.

## Rollback

Restore the previous profile selection on each affected channel, retune
and verify both routes. Remove the custom profile only after confirming
nothing else uses it. No Doodah rebuild or Plex remapping is required.
