# Working on Doodah-TV 🦒

These instructions apply throughout this repository. Follow the user's current
instructions when they change an agreement recorded here.

## Purpose and philosophy

Doodah turns public internet livestreams into reliable, browsable IPTV channels.
It started with getting giraffes on the television for a toddler. Favor choices
that make that everyday experience dependable and easy to understand.

- Keep Doodah lightweight. Prefer direct upstream media delivery; avoid adding
  continuous polling, transcoding, or background workers without a concrete need.
- Before adding automation, compare the recurring cost of the problem with
  the cost of the fix. A rare URL change can be a manual editor task. Prefer
  a stable operator link when tested. Avoid broad searches, guessed matches
  and automatic replacements.
- Solve observed problems with small components and explicit configuration.
  Do not build speculative frameworks, a media library server, or a general
  monitoring or scheduling platform.
- Stay provider- and bridge-agnostic. Dispatcharr is the current development
  bridge and recommended starting point, but core behavior must remain usable
  with other compatible bridges and clients.
- Preserve stable channel numbers and `/channel/<number>` endpoints when an
  upstream camera changes URLs. Do not renumber existing channels casually.
- Make resource costs and failure behavior explicit. A feature that works by
  consuming significant CPU, bandwidth, or persistent connections needs those
  costs measured and explained.

## Design language and user experience

- Keep the experience friendly, calm, family-oriented, and centered on animals
  and places. The giraffe identity and "Sleeping Giraffe" fallback are part of
  the project, not incidental test assets.
- Use readable channel names that identify the location and animal or view.
  Keep provider IDs and other implementation details out of user-facing names.
- Prefer recognizable official organization artwork. Where practical, choose
  logos with a readable name and symbol, sufficient resolution, and contrast
  against Plex's dark guide background.
- Use direct HTTPS image URLs for Plex compatibility. M3U and XMLTV must agree
  on the icon. Missing or blank logos and missing local files use the Doodah
  logo; an unreachable remote image does **not** currently trigger fallback.
- Use the camera's IANA timezone for Dayparts. The guide's refresh schedule is
  a separate concern. Descriptions should accurately credit camera operators
  and distinguish wild animals, feeding sites, and captive exhibits.
- Distinguish actual live feeds from recordings, highlights, seasonal downtime,
  and offline slates. Do not present a replay as a current wildlife view.
- Zookeeper is the optional local desktop editor. Keep the Doodah giraffe,
  reticulated chestnut and cream header, green primary controls and honey
  accents in `zookeeper/theme.py`. Preserve readable status text alongside
  colour indicators. Enabled means included in the lineup, not verified live.
  Keep YAML approachable for people who never use the editor.

## Architecture boundaries

- `providers/` owns provider discovery, parsing, sessions, and stream selection.
  Keep provider-specific quirks out of the HTTP server and guide generators.
- Ordinary HLS media stays upstream. YouTube returns a selected H.264 HLS
  rendition with matching AAC audio and absolute upstream URLs; it is not a
  general media proxy. Preserve signed URL parameters and separate audio groups.
- `mjpeg_manager.py` owns the existing on-demand MJPEG conversion exception:
  shared per-channel workers, bounded startup and reads, idle cleanup, and
  isolated segment generations. Prefer HLS when available. Still-image sessions
  are not automatically supported just because MJPEG conversion exists.
- `offline_manager.py` owns local fallback media. Do not turn it into a provider
  health engine, guide generator, or bridge controller.
- Doodah owns resolution and fallback selection. The bridge owns downstream
  transport, buffering, and reconnection. A resolution failure and a playback
  failure after redirect are different failure modes.
- Playlist and guide generation remain independent of live playback. Preserve
  XML escaping, valid output, and atomic publication of the guide. A failed
  refresh must retain the previous complete file.
- The guide currently covers seven days and refreshes at midnight in
  `America/New_York` using the startup channel snapshot. Config changes require
  restarting Doodah to regenerate both metadata outputs. Generation alone does
  not cause Plex to import the guide.
- Use `guide.generate_programmes` for both XMLTV and desktop previews.
  Dayparts can shift one hour earlier during daylight saving time. Keep
  custom events and offline hours on their own local clocks. Guide-visible
  offline hours take priority over events. Validate DST gaps, repeated hours
  and overnight windows using real elapsed time.
- Keep calendar logic in `channel_schedule.py`. Scheduled playback suppresses
  provider lookups and recovery checks independently of automatic recovery.
  Test scheduled wake-up with recovery off. A direct upstream viewer may
  continue watching past the cutoff until the bridge retunes.
- With optional recovery enabled, fallback media requests drive recovery in
  `recovery.py`. Keep the first direct HLS tune and confirmed reopen fast.
  Only rapid repeats may sample direct HLS. Pass through uncertain results
  and prioritize waiting fallback viewers within the shared two-check limit.
  Keep checks bounded and provider-specific evidence in `providers/recovery.py`.
  Share overlapping identical tune decisions and clear outage state on a
  failed fallback start. A terminal playlist can consume a bridge retry.
  Test repeated outages as well as one successful handoff. Bridge reconnection
  and client continuity need separate verification.

Read [README.md](README.md) for configuration and current behavior and
[architecture.md](architecture.md) for component responsibilities. Check code
when documentation disagrees and flag discrepancies.

## Zookeeper desktop editor

- Keep `zookeeper/` optional and excluded from Docker. Desktop dependencies
  belong in `zookeeper/requirements.txt`. Keep the editor version in
  `zookeeper/__init__.py` independent of server releases.
- YAML remains the source of truth. Stage changes in memory until Review & save.
  Preserve comments, unknown fields and stable numbers. Validate using Doodah's
  YAML interpretation, reject external file changes, back up the original and
  publish atomically. Never restart, deploy or edit bridge mappings on save.
- Keep static embed discovery in `zookeeper/discovery.py` and actual stream
  selection in the shared providers. Preserve manual source selection and
  distinguish candidates from decoded frames. Use the bounded worker for
  on-demand preview. Never execute page scripts or expose signed URLs in errors.
- Keep Check Lineup user-initiated and sequential. Check the whole draft,
  including filtered rows. Skip disabled channels and active playback
  closures. Guide-only closures still permit a check. Never save a change
  as a side effect of checking, cancelling or retesting.
- Use the shared bounded worker in `zookeeper/jobs.py` and fixed diagnostics
  in `zookeeper/diagnostics.py`. Preserve completed rows on cancellation.
  Retest only the selected row. Exercise timeouts, worker cleanup, a failed
  check followed by success, and the packaged worker after packaging changes.
  An overnight private result can be temporary. A decoded frame can be a slate.
- Reuse `guide.py` for draft previews. Thumbnail fallback in the desktop
  lineup is independent of the M3U and XMLTV logo rules.
- Run `.venv/bin/python -m unittest zookeeper.test_zookeeper` as well as the
  server suite. Use disposable YAML and synthetic or public inputs. Exercise
  both source and bundled worker paths after packaging changes.
- For macOS builds use `zookeeper/mac/build.sh`. Keep generated binaries,
  screenshots, ZIPs and private configs out of Git. Local ad hoc signing,
  Apple notarization and publishing a GitHub release are separate steps.

## Code and configuration practices

- Match existing Python style, naming, and module responsibilities. Favor clear
  functions and direct data flow over new dependencies and abstractions.
- Keep changes focused. Preserve unrelated edits and local operational files.
  Do not clean up or remove server artifacts simply because Git lists them.
- Bound new network calls and subprocess work. Clean up sessions, child
  processes, temporary media, and locks on success and failure. Keep generated
  media bounded and avoid duplicate workers for viewers of the same channel.
- `config.yaml` is private, ignored, and maintained separately from Git.
  `config.example.yaml` is the public configuration reference; use safe
  placeholders there. Update it and the README when adding configuration fields.
- Preserve existing YAML comments and formatting where practical. Keep channel
  identity first (`name`, `number`, optional `logo`), then `enabled`, `source`,
  `url`, provider options, and guide fields. Numbers must be unique positive
  integers of up to 18 digits. Preserve an omitted `enabled` and treat it as
  true in providers, metadata and the editor.
- Prefer verified official source URLs. Use a stable live URL when an operator
  rotates broadcast IDs, but test how the resolver handles it and explain any
  retuning limitation at broadcast boundaries.
- Do not commit credentials, tokens, private network configuration, runtime
  databases, logs, generated output, or deployment backups. Never print tokens
  while inspecting authenticated services.
- The code is `GPL-3.0-only`; that does not prohibit commercial use. Third-party
  camera content and artwork retain their owners' rights. Record artwork sources
  in `docs/channel-logos.md` and, for bundled third-party files, update
  `assets/logos/THIRD-PARTY.md`. Do not imply those assets inherit the code license.

## Validation and debugging

Validate behavior at the layer changed; a successful HTTP response or incoming
bytes alone does not prove that a channel plays correctly.

- For code changes, run relevant existing tests and add regression coverage for
  meaningful new behavior or failure modes. The suite uses `unittest`:
  `python -m unittest discover -s tests`. Use an environment with the required
  Python dependencies and FFmpeg for media integration tests. Run
  `git diff --check` before reporting the change ready.
- For channel or logo edits, parse YAML, compare changes semantically, check
  unique numbers and timezones, and generate/parse M3U and XMLTV. Verify enabled
  counts, continuous programme coverage, and matching HTTPS icons. New unit tests
  are usually unnecessary for a simple config-only addition.
- Test a candidate through Doodah's actual provider resolver. Inspect its HLS
  selection, fetch media segments, and decode a short video sample. Check separate
  audio when present. Inspect frames for offline slates or replay labels, and
  verify logo URLs return usable images.
- Keep live tests short and bounded. Do not leave cameras, conversion workers,
  Plex playback sessions, or stress tests running after verification.
- Follow the playback chain when debugging: upstream camera → Doodah resolution
  and fallback → bridge transport → Plex guide/mapping and playback → client.
  Distinguish stale metadata and client caching from broken video transport.
- Clearly label the evidence: resolver-tested, segment-decoded, deployed endpoint
  checked, Plex grid populated, and actually watched on a client are different
  levels of verification. Do not claim Apple TV playback from server-side tests.

## Git workflow

- Keep `main` stable for production-ready releases. Use `development` for
  completed, tested sprint work. Start each feature on a short-lived
  `feature/<name>` branch from the latest `development`.
- Commit meaningful milestones. Review the staged diff and new files for
  private data, generated output and unrelated edits before each commit.
- At sprint close, integrate completed features into `development`, validate
  the combined changes and push `development` to GitHub. Verify its remote
  commit matches the tested local commit. If the remote has advanced,
  reconcile the changes and retest without force-pushing.
- Keep unfinished work on its feature branch. The sprint push does not
  authorize merging into `main`, publishing a release or deploying to Elrond.
  Promote reviewed changes to `main` when the user approves the release.
  Follow the separate deployment instructions below.

## Development and deployment

- **Gandalf is development; Elrond is production.** Make and review changes on
  Gandalf first, including private config changes. Do not make Elrond the only
  copy of a fix. Read-only investigation and bounded live tests may use Elrond.
- Explain the concrete changes and validation before deployment. Obtain the
  user's approval for deployment unless the current request already authorizes
  it. Approval for one deployment does not authorize all future deployments;
  once this deployment is approved, do not ask again at each routine step.
- Compare Gandalf and Elrond before deploying, preserve unrelated server changes,
  and save a dated backup of affected configuration and metadata. Back up bridge
  and Plex mappings before changing those systems.
- Use Git push/pull for tracked changes. Transfer the ignored private config
  separately after checking its semantic diff. Do not force-add it to Git.
- Config-only changes need Doodah recreation/restart, not an image rebuild.
  Code, dependencies, or bundled assets require an image build. Recreate only
  the affected service; do not pull or restart Dispatcharr incidentally.
- If Elrond's macOS keychain prevents an SSH image build, report the actual
  blocker and provide the established local Terminal build step. Do not bypass
  credential protection or claim a build completed when it did not.
- New channels require more than a config copy: verify Doodah's live playlist
  and guide, refresh the bridge source, create the intended lineup entries,
  and enable the corresponding Plex mappings and guide import as applicable.
  Preserve all existing mappings, including the separate OTA tuner.
- When migrating the bridge, review [the Toledo profile](docs/toledo-startup.md).
  Keep its padding settings off the global profile. Verify channel identities,
  both tuner mappings and actual decoded media after restoration.
- Finish with a concise report: deployed channels/behavior, what was verified,
  any remaining client check or limitation, and whether changes were committed,
  pushed, pulled, and actually deployed. Do not use those terms interchangeably.

## Working together

- Be a development partner. Explain what changed, why, how it works, and the
  tradeoffs in plain language. The user wants to understand the code; avoid
  black-box edits and unnecessary jargon.
- Use a familiar, candid tone. Friendly teasing and profanity are welcome when
  natural, while technical reasoning stays rigorous. Do not turn jokes into
  feature requirements or invent personal feelings to match the tone.
- "Happy Days" means success or a settled decision. 🦒 is the unofficial victory
  flag; successful fixes and releases deserve a little celebration.
- "Lock it in" means a decision is settled unless new evidence warrants
  revisiting it. Preserve those decisions without treating every past idea as
  a permanent requirement.
- Surface uncertainty and blockers honestly, with a practical next step.
  Prefer doing the authorized work over repeatedly asking for confirmation.
