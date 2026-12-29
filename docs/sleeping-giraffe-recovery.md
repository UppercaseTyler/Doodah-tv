# Sleeping Giraffe recovery

Automatic recovery is experimental and off by default. A bridge must reopen
the configured channel URL when the fallback playlist ends. A client that
keeps reloading the ended playlist can remain on the fallback.

## What the tests established

In five isolated Dispatcharr trials, moving video and audio resumed on the
same downstream connection. MPEG-TS timestamps jumped backward at the
handoff. A client can still stall or disconnect at that boundary.

Repeated outages can exhaust bridge retries. Test two interruptions during
one viewing session before enabling this for a household. Watch the actual
client through both transitions and check that sound and video resume.
A successful provider check alone cannot establish viewer continuity.

## Resource use

Fallback requests drive the checks. Doodah shares checks across viewers,
limits concurrent checks to two and backs off after failures. A rapid repeat
tune can cause extra upstream reads. Ordinary direct playback continues
upstream. See the [recovery design](../architecture.md) for timing details.

To disable the feature, set `server.automatic_recovery` to `false` and
restart Doodah. Scheduled offline hours continue to apply independently.
