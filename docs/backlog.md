# Doodah follow-ups

Reviewed after Sprint 8, 27 December 2026. This list records priorities
and open questions. It does not authorize deployment.

## Next discussion

**Sprint 9 · Disaster recovery.** Decide what a complete recovery must
restore and how to verify it safely. The existing developer snapshot
covers source, instructions and selected experiments. Private YAML,
Dispatcharr settings, Plex mappings and credentials live outside it.
The [Toledo profile](toledo-startup.md) is one example of that distinction.

## Open checks

- Recheck Cheyenne Indoor and Zoos Victoria during camera hours. A private
  result overnight is inconclusive. Test the operator's stable redirect
  before replacing a working URL.
- Recheck Okaukuejo's interruption notice and Kwando's on-screen clock.
  A decoded frame alone cannot distinguish current footage from a replay.
- Verify offline blocks and custom events after Plex imports the guide.
  Test scheduled reopening on a physical client. For automatic recovery,
  repeat two outages on one tune before recommending it by default.
- Revisit intermittent slow starts if they recur. Keep the low-rate
  workaround scoped to the two Toledo feeds.
- Consider shorter exhibit names in Dayparts and clearer camera credits
  during the next lineup edit. Preserve deliberate themes and timing margins.
- EarthCam support, additional desktop platforms and notarization remain
  possible future work without a release date.

## Completed or deliberately deferred

- Scheduled offline hours, custom events and optional daylight saving
  shifts shipped with the guide overhaul.
- Big Bear's Nest Cam 1 link was replaced and verified through the bridge.
- Zookeeper 0.3.0 adds camera diagnostics, sequential checks, cancellation,
  retesting and recognition of stable CamStreamer links.
- Keep occasional source replacements manual. Automatic broadcast searches,
  keyword matching, silent URL replacement and background camera polling
  are out of scope. Reconsider only with evidence of recurring failures.
- A direct stream already playing can outlast a scheduled cutoff. Enforcing
  a hard stop would require control of downstream playback.
