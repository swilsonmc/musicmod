# musicmod — research log

This is the project's working diary, oldest entry first: the original
vision, each design decision with the reasoning behind it, every measurement
as it was made, and the dead ends. It was written for whoever picks the
project up next — person or AI agent — so it is long and detailed.

It is **history, not instructions.** Details in older entries (the hardware,
file paths, which model is in use) may have changed since. For how things
are now, read [`README.md`](../README.md),
[`ARCHITECTURE.md`](ARCHITECTURE.md) and [`MODELS.md`](MODELS.md). The newest
entry is at the end.

(Until December 2026 this file was `HANDOFF.md` at the top of the
repository. Its opening section, step-by-step instructions for setting up
the original Claude Code session on the owner's machine, was removed then
as obsolete; it is still in the git history.)

## The vision

A locally-hosted web app that:

1. Takes an uploaded song (FLAC/WAV/etc) and separates it into stems
   (vocals/drums/bass/other) using AI.
2. Generates editable MIDI/piano-roll (not publication sheet music — see
   "sheet music" caveat below) for each stem.
3. Lets you edit notes freely, and re-render any stem through a different
   instrument (including swapping out vocals for an instrument).
4. Supports adding/replacing vocal performances, including AI-voice-cloned
   ones — **low priority, and planned as accepting an externally-sourced
   vocal track rather than generating one in-system.**
5. Gives a non-linear-editor-style timeline: mute/solo/volume per stem,
   cut/copy/paste, ripple delete, time-shift, time-stretch, reverse —
   across one or multiple stems/tracks, plus freely layering in new
   tracks.
6. Exports stems/MIDI/a project format for WAV, MusicXML, standard MIDI,
   and (informally) for re-import on another machine running the same
   system. Exporting directly to Ableton/Logic/GarageBand project files
   is **not realistic** (closed, undocumented formats) — not attempting
   that.

## Ground rules established so far

- **Private, personal, non-distributed experimentation.** Not planning to
  publish separated stems of copyrighted commercial songs, or distribute
  any AI-voice-cloned vocals (e.g. a Freddie-Mercury-style voice model).
  Both are fine to build and use privately; neither should leave this
  machine.
- **AI-generated vocals are a low-priority, separate module.** The system
  should support *importing* a vocal performance from an outside source
  as a replacement stem. Don't build vocal synthesis/cloning as a
  near-term feature.
- **Target machine is a low-performance laptop, CPU-only (no GPU
  confirmed).** Every architecture choice below assumes CPU inference and
  a lightweight frontend — don't introduce anything that assumes a GPU is
  available.
- **Model accuracy is measured, not eyeballed.** Separated stems get
  scored against real ground-truth stems with `museval` (SDR/ISR/SIR/SAR),
  the same metric used in the SiSEC/MDX separation challenges.

## Costs (answered, revisit if scope changes)

Everything scoped so far is free/open-source and runs on your own
hardware: Demucs, `audio-separator` + its model zoo (mostly MIT/Apache —
spot-check individual checkpoint licenses before anything beyond personal
use), Basic Pitch, `museval`, `pedalboard`, `pyrubberband`, FluidSynth,
free SoundFonts, WaveSurfer.js/peaks.js, the Signal piano-roll editor.
Optional future costs, none required for the current plan: a GPU
(local or rented) if CPU inference feels too slow, premium sample
libraries/VSTs for nicer instrument timbres, hosting if this ever gets
exposed beyond your LAN. Non-monetary risk, not a cash cost: keep
copyrighted source material and any voice-cloned output private, per the
ground rules above.

## Architecture decisions

- **Separation**: `python-audio-separator` (wraps Demucs, MDX-Net,
  VR-arch, BS-Roformer/Mel-Band-Roformer under one interface) — not
  Spleeter/Open-Unmix (outclassed), not hand-integrating each model
  separately.
- **Transcription (audio → MIDI)**: Spotify's **Basic Pitch** for general
  polyphonic content ("other" stem); dedicated pitch tracking (CREPE/pYIN)
  for monophonic bass/vocal melody; a dedicated drum transcriber for
  drums. Treat output as an editable piano roll, not sheet music —
  polyphonic AMT is still genuinely imperfect; notation rendering *from*
  MIDI (via `music21` → MusicXML, displayed with
  VexFlow/OpenSheetMusicDisplay) is the easy, solved part, bolted on top.
- **Instrument re-rendering**: FluidSynth + free SoundFonts (or `sfizz`
  for SFZ libraries) to re-render edited MIDI through a different
  instrument.
- **Audio manipulation engine**: `pedalboard` (effects/gain) +
  `pyrubberband` (pitch-preserving time-stretch; reverse is a trivial
  array flip). **Not** Ardour/Mixxx/SuperCollider/Pure Data as the engine
  — they're not designed to be puppeted by a web frontend; building the
  timeline/region model ourselves is the right call (it's standard,
  well-understood NLE logic: non-destructive regions referencing offsets
  into source files).
- **Frontend**: WaveSurfer.js or BBC's peaks.js for waveform+regions, a
  custom multitrack timeline (Konva/PixiJS), and the existing open-source
  **Signal** web piano-roll (`github.com/ryohey/signal`) for MIDI editing
  rather than building one from scratch. Keep it lightweight — target
  hardware is a low-performance laptop.
- **Backend**: FastAPI + Celery/RQ + Redis for the heavy separation/
  transcription jobs (these take real CPU time without a GPU — expect
  minutes per song, which is fine for a batch job, not for an interactive
  wait). MySQL (already available in `/var/www`) for project/track/region
  metadata; stems/MIDI as files on disk.

## Build order (each phase stands alone)

1. **Model shootout** (this repo's `stem-shootout/` — in progress, see
   below).
2. Upload → stems → simple multitrack player (mute/solo/volume only).
3. AMT pass + piano-roll view/edit on top of stems.
4. Instrument reassignment via MIDI re-synthesis.
5. Full NLE timeline (cut/copy/ripple-delete/time-shift/reverse).
6. Voice import/conversion module — last, lowest priority, opt-in.

## Current state: Phase 1 (stem-shootout) — DONE, decision made

Location: `stem-shootout/` in this repo. **The harness is built, 4 real
songs are staged, and the full shootout has run end to end across 4
models.** Full writeup and the cross-song leaderboard are in
`stem-shootout/README.md` and `stem-shootout/LEADERBOARD.md` — read the
README's "What this actually tells us" in full before building on this,
since the short version below necessarily loses nuance that mattered:

- **No single model wins at everything.** The best vocal isolator
  (Roformer, 5.28dB avg SDR) and the best instrumental isolator
  (Kim_Vocal_2, 10.69dB avg) are *different models* — Kim_Vocal_2 is
  worst of the 4 at pure vocals (2.96dB avg) despite being best at
  everything-but-vocals. A model's quality on one output doesn't predict
  the other.
- **For vocal isolation/replacement**: use the Roformer
  (`melband_roformer_instvox_duality_v2.ckpt`), not Demucs's bundled
  vocals output or Kim_Vocal_2.
- **For instrumental-only needs** (e.g. a karaoke-style backing track):
  Kim_Vocal_2 (`Kim_Vocal_2.onnx`), not Roformer.
- **For the full 4-stem split** (needed for per-instrument editing):
  Demucs is the only architecture tested that does this at all, and
  **the cheaper base `htdemucs.yaml` beats the fine-tuned `htdemucs_ft`
  on 2 of 3 stems on average** (drums, other) — `htdemucs_ft`'s ~4x
  runtime cost isn't earning its keep on this evidence unless vocals is
  what you need most from it.
- **Bass and "other" are the weak link everywhere Demucs was tested**,
  and real mastered commercial mixes (Discipline) are harder than
  synthetic ones across every model — plan phase 3+'s instrument-
  reassignment UI around that reality (e.g. don't promise clean
  guitar/synth re-rendering without caveats).
- **This conclusion already overturned an earlier one once** (the first
  3-song pass said "always prefer a dedicated vocal model" — a 4th
  model's data complicated that). Treat it as the current best evidence,
  not a settled fact; re-run `aggregate_results.py` after adding more
  songs or models and expect it might shift again.

This phase's engineering produced reusable infrastructure, not just one
result — worth knowing about going into later phases:

What exists:
- `scripts/common.py` — shared audio I/O, FFT-based cross-correlation
  alignment (90s default search window — real multitrack sessions run
  longer than the released edit), float32 WAV I/O (never the default
  16-bit PCM, which silently clips summed stems that exceed 0dBFS), and
  `gain_staging_ratio` — a sanity check that a song's raw multitrack
  files are actually gain-staged consistently with its mixdown (see the
  Perth story below for why this exists).
- `scripts/separate.py` — runs any `audio-separator` model over a
  mixdown, canonicalizes its output filenames into {vocals, drums, bass,
  other, instrumental} **by matching the parenthesized stem label
  specifically, not the whole filename** (see the Kim_Vocal_2 bug
  below), records what each model actually produced in an absolute-path
  `manifest.json`, and hard-fails if two outputs ever collide on one
  bucket instead of silently overwriting.
- `scripts/bus_reference.py` — sums per-instrument multitrack files into
  the 4 canonical buckets, per a JSON mapping (hand-written for clearly-
  labeled releases, auto-drafted for obfuscated ones — see below).
- `scripts/align.py` — cross-correlates the bussed reference against the
  official mixdown, reports the measured offset AND the gain-staging
  ratio, applies the offset to each reference bucket. `run_shootout.py`
  calls this (and `bus_reference.py`) as real subprocesses rather than
  reimplementing their logic, specifically so a sanity check added here
  can't be silently bypassed elsewhere.
- `scripts/score.py` — `museval` SDR/ISR/SIR/SAR scoring; evaluates all
  of a model's available stems together in one call (SIR needs every
  true source present at once, not one at a time), handles both 4-stem
  and 2-stem (vocals+instrumental) models.
- `scripts/run_shootout.py` — takes `--config <song>/config.json`, runs
  that one song end to end, writes `results.md`/`results.json` next to
  its config. Skips already-separated models by default (`--force` to
  redo), so adding one new model doesn't re-pay for the expensive ones.
- `scripts/aggregate_results.py` — rebuilds `LEADERBOARD.md` from every
  song's `results.json`, automatically excluding any song whose
  gain-staging ratio is implausible rather than silently averaging in
  numbers that aren't comparable.
- `scripts/zip_range_extract.py` — pulls specific files out of a huge
  remote ZIP via HTTP range requests, without downloading the rest (used
  to get one Bon Iver song out of a ~2GB full-album zip for ~87% less
  bandwidth).
- `scripts/classify_tracks.py` + `scripts/ml_vocal_check.py` — for songs
  with deliberately obfuscated track names. The cheap heuristic
  (percussive ratio, low-frequency energy) works for drums/bass but
  **cannot reliably tell vocals apart from other melodic instruments**
  (confirmed on real data — mislabeled 7 of 10 real tracks);
  `ml_vocal_check.py` fixes that specific gap using an actual
  vocal-isolation model as the judge instead of a pitch heuristic.
- `scripts/smoke_test.py` — synthetic end-to-end test of the whole
  pipeline (no real audio needed), including regression tests for both
  real bugs below. **Passing.**

**Four real bugs/issues were caught and fixed while building/testing
this** — not a complete list of risks eliminated, but a demonstrated
pattern of "test against real data, not just synthetic," worth
continuing in later phases:
1. An early decimate-then-refine alignment approach could silently
   discard the exact transients alignment depends on and lock onto the
   wrong peak — replaced with direct FFT correlation.
2. `separate.py` and `score.py` disagreed about what a manifest path was
   relative to, which the smoke test's own hand-rolled manifest masked —
   fixed with absolute paths; the smoke test now drives the real
   `separate.py`/`align.py` code instead of reimplementing their logic,
   specifically because this class of bug hides when a test uses a
   parallel implementation instead of the real one.
3. `save_audio` defaulted to 16-bit PCM, silently clipping synthetic
   mixdowns that exceeded 0dBFS when built by summing stems without a
   mix engineer's gain staging.
4. **`canonicalize()` matched a bucket pattern against the whole output
   filename, not just the stem label** — `Kim_Vocal_2.onnx`'s own model
   name contains "vocal", so its *instrumental* output also matched the
   "vocals" pattern and silently overwrote the real vocals file. The
   first run's numbers looked completely plausible and would have been
   reported as real findings; this was caught by checking the manifest,
   not by anything looking obviously wrong. Fixed by matching only the
   parenthesized stem label audio-separator actually uses, with a hard
   failure (not a silent overwrite) if two outputs ever collide again.

**A fifth issue, not a bug**: Bon Iver's Perth stems produced plausible
SDR numbers for every model that turned out to be meaningless — the raw
tracks weren't exported at mix-faithful gain levels (bass alone summed
to 195% of the mixdown's RMS). Nothing in the scoring pipeline could
have errored on this; it needed the dedicated `gain_staging_ratio`
check, which now runs automatically on every song.

### The song catalog — real audio already downloaded, not committed to git

`stem-shootout/data/songs/<slug>/` (gitignored — audio never goes in git,
only the small `config.json`/`reference_mapping.json` per song do, which
**are** committed):

- **`discipline`** — Nine Inch Nails, "Discipline" (*The Slip*). CC
  BY-NC-SA. Both the official mixdown (`mixdown.flac`) and the official
  multitrack stems (`reference_raw/*.flac`) are the real files — no
  synthetic mixdown needed. 14 raw tracks incl. 3 vocal layers (Lead, BV,
  Woo Voc) — bucketed in `reference_mapping.json`. The one song in the
  catalog with a genuine independently-mastered commercial mixdown, and
  the hardest for every model (negative vocals SDR across the board).
- **`nude`** — Radiohead, "Nude" (*In Rainbows*). 5 cleanly-labeled
  official stems from a 2008 remix contest (archive.org item
  [`nudestems`](https://archive.org/details/nudestems)), already public.
  Single falsetto lead, no harmony layer.
  **Not CC** — `mixdown.wav` here is a peak-normalized sum of the official
  stems (same methodology MUSDB18 itself uses for its mixtures), not an
  independently-sourced master. Easiest song in the catalog.
- **`a_light_that_never_comes`** — Linkin Park & Steve Aoki. 8
  cleanly-labeled official stems (archive.org item
  [`linkin-park-a-light-that-never-comes-remix-stems`](https://archive.org/details/linkin-park-a-light-that-never-comes-remix-stems)) including
  **separate Lead_Vocals + BG_Vocals** — the clearest harmony-vocal case
  in the set. Same non-CC/synthetic-mixdown caveat as `nude`.
- **`perth`** — Bon Iver. Official stems from the 2012 "Stems Project"
  (archive.org item [`bon-iver-bon-iver-full-album-stems`](https://archive.org/details/bon-iver-bon-iver-full-album-stems), a ~2GB
  full-album zip — only this song's files were fetched, via
  `zip_range_extract.py`). Track filenames are deliberately obfuscated
  place names; the vocals/drums/bass/other split was built automatically
  (`ml_vocal_check.py` + `classify_tracks.py`), not by listening — only 2
  of 10 tracks turned out to be vocal, a real finding against the
  album's reputation for dense vocal layering. **Excluded from
  `LEADERBOARD.md`'s averages** — see the gain-staging issue above.

A strong further candidate, found but not pursued: Radiohead's
"Reckoner" (6 official stems including separate lead+backing vocals,
same 2008 remix program as "Nude") — not mirrored under an obvious name
on archive.org the way "Nude" is; would need more digging to locate.
Other searches that came up empty as of this writing (metal band stems,
hip-hop acapella+instrumental pairs, EDM remix-contest stems) are listed
in `CONTRIBUTING.md` so they don't get re-searched from scratch. Female
lead vocalist and rap/spoken-word vocals are still gaps in the catalog.

### Next steps — phase 2

Phase 1's job (pick a model with evidence, not a guess) is done. Next:

1. Build the upload → stems → simple multitrack player (mute/solo/volume
   only, no editing yet — see "Build order" above).
2. Run separation with **two** models per upload, per the phase 1
   decision: the Roformer vocal specialist (`melband_roformer_instvox_duality_v2.ckpt`)
   for the vocals stem, Demucs `htdemucs.yaml` (the base model, not
   `htdemucs_ft`) for drums/bass/other. Don't just pick Demucs's bundled
   vocals output for the sake of simplicity — phase 1 measured a real,
   sometimes large, accuracy cost to that shortcut. If there's ever a
   mode that only needs an instrumental/backing track (no vocals at all),
   use Kim_Vocal_2 for that specifically — it beat Roformer on
   instrumental quality even though it's worse at isolating vocals.
3. `htdemucs_ft` is **not** currently worth its ~4x runtime over
   `htdemucs` by this evidence — it only won on average for vocals
   (which Roformer is already handling), and lost to the base model on
   drums and "other." Don't reach for it as a default; it's a legitimate
   option to offer as a slower "try harder" toggle, not the baseline.
4. Keep an eye on bass/"other" quality in real use — phase 1 showed these
   are the weakest, most song-dependent stems, and real mastered
   commercial mixes (not synthetic sums) are harder across every model
   tested. If that bites in practice, it's worth evaluating a dedicated
   bass-isolation model (not done here) rather than assuming Demucs'
   bundled bass/other is good enough everywhere.
5. This recommendation already changed once as more songs were added
   (see "Current state" above) — it's the best evidence so far, not a
   permanent conclusion. If phase 2 surfaces real-world cases that don't
   match it, that's a legitimate reason to add more songs to the
   shootout and re-check, not to quietly override it on a hunch.

## Phase 2 status — first slice working (2026-10-05)

Steps 1–3 of "Next steps — phase 2" above are done and running on the
target laptop: upload → two-model separation (Roformer for vocals, base
`htdemucs.yaml` for drums/bass/other) → multitrack player with
mute/solo/volume. Also built: live progress (model, percent, chunks,
elapsed time), start/finish times and file size per upload, an archive
page of every attempt, and a systemd user service started and stopped by
hand from a dashboard button. Code: `app/` (backend + static frontend),
`deploy/` (service units). Running it: `README.md` and `CLAUDE.md`.

Deliberate departures from the architecture above:

- **No Celery/RQ + Redis yet.** FastAPI's built-in background tasks plus
  an in-process lock that runs one separation at a time. One user, one
  CPU-bound job at a time — a queue service would add infrastructure
  without changing anything. Revisit if jobs need to survive a server
  restart (today a restart cancels the running job, and startup marks it
  interrupted) or run on a different machine.
- **Frontend is plain HTML/JS** with WaveSurfer.js v7 from a CDN, one
  instance per stem. No build step.

### Measured speed on the target laptop (Intel i3-6100U, 2 cores, no usable GPU)

| Song | Length | Separation time | Ratio |
|---|---|---|---|
| Morrissey — "Mr Shankley" | 2:21 | 39 min 31 s (Roformer 33:30, Demucs 6:01) | ~17× |
| 10,000 Maniacs — "Noah's Dove" | 4:34 | 81 min 7 s | ~18× |

Roughly 17–18 minutes per minute of music, ~85% of it the Roformer.

### Problems found by running it for real (all fixed — listed so nobody re-hits them)

1. **PyTorch's GPU build installs by default** even via
   `audio-separator[cpu]`: 6.1 GB venv with ~5 GB of CUDA libraries that
   can't run on an Intel iGPU. Install torch from the CPU index first
   (1.7 GB venv).
2. **`audioread` is needed but not declared** by audio-separator's
   dependency chain; it's in `requirements.txt` now.
3. **`ffmpeg` is a system package** audio-separator shells out to; pip
   can't provide it.
4. **`separate.py` runs the bare `audio-separator` command**, so whatever
   launches the server must put the venv's `bin/` first on `PATH` — the
   systemd unit does.
5. **The model cache defaulted to `/tmp`**, which reboots wipe — a silent
   1.7 GB re-download on the first separation after every restart. Now
   `storage/models/` via `--model_file_dir`.
6. **Capturing progress swallowed everything else audio-separator
   printed**, including its error messages, so a failure would have shown
   only an exit code. Non-progress output now goes to the server log, and
   the last lines are attached to the upload's error.
7. **MySQL 8.0.46 rejects `ADD COLUMN IF NOT EXISTS`** — see `app/db.py`
   for the pattern used instead.

## Next research task: split "other" further (assigned to the cloud session)

### What prompted it

Listening to the "Noah's Dove" output, the owner found piano and guitar
both inside "other" and wants each as its own stem. The stretch goal is
Queen's "Bohemian Rhapsody" separated into as many stems as possible —
its stacked vocal harmonies and many instrument layers. The owner asked
for this to be researched before anything is built into the app.

### What's available today

From `audio-separator --list_models` (version 0.47.0, checked
2026-10-05; the model list grows, so re-check):

- **`htdemucs_6s.yaml`** — Demucs v4 with six stems: vocals, drums, bass,
  **guitar, piano**, other. The only model in that list that splits
  guitar and piano. Demucs's own README cautions that its piano source
  "is not working great" — measure before trusting it.
- **Lead-vs-backing vocal models**, meant to run on an already-isolated
  vocal stem: `mel_band_roformer_karaoke_aufr33_viperx_sdr_10.1956.ckpt`,
  `mel_band_roformer_karaoke_gabox.ckpt` / `_v2`,
  `mel_band_roformer_karaoke_becruily.ckpt`,
  `bs_roformer_karaoke_frazer_becruily.ckpt`,
  `bs_roformer_karaoke_anvuew.ckpt`, `UVR_MDXNET_KARA.onnx` / `_2`,
  `5_HP-Karaoke-UVR.pth`, `6_HP-Karaoke-UVR.pth`; plus backing-vocal
  extractors `UVR-BVE-4B_SN-44100-1.pth` / `-2`.
- **Narrow specialists**: `17_HP-Wind_Inst-UVR.pth` (woodwinds), crowd
  noise models. Nothing in the list targets strings, synths, organ, or
  individual drum pieces — look beyond audio-separator if that matters.

Two traps: "karaoke" in this community usually means "keep the lead,
drop the backing vocals," and which output file is which varies by
model — check each one's actual output labels. And `canonicalize()`'s
bucket patterns don't know `lead`/`backing`/`guitar`/`piano` yet; extend
them carefully (bug #4 in Phase 1 was a model *name* colliding with a
bucket word).

### How to measure it

Keep Phase 1's rule — measured against ground truth, not judged by ear.
The shootout scores four buckets today; scoring guitar, piano, lead, or
backing needs songs whose raw multitrack has those as separate tracks.

- `discipline` has 14 raw tracks, including three vocal layers (Lead,
  BV, Woo Voc) — usable for lead vs backing. Check whether its guitars
  and keys are separate tracks.
- `a_light_that_never_comes` has separate `Lead_Vocals` and `BG_Vocals`.
- `nude` has 5 stems — check what they are.
- Gap: no song in the catalog yet with clearly separate piano and guitar
  stems. Finding one is part of the task (see `CONTRIBUTING.md` for
  searches already tried).

Likely work: 6-bucket (and lead/backing) mappings alongside the existing
4-bucket ones, `score.py` and `aggregate_results.py` taught about the
extra buckets, and a leaderboard per new split.

### Realistic limits — set expectations before building

- **Piano vs guitar:** plausible. Separation models work by telling
  sounds apart by timbre, and those two differ a lot.
- **Lead vs backing vocals:** plausible to a useful degree; models are
  trained for exactly this.
- **Each individual voice in a stacked harmony:** not realistic with
  current models when the voices sound alike. In "Bohemian Rhapsody"'s
  operatic section, Freddie Mercury, Brian May, and Roger Taylor each
  multitracked their own voices many times, and those layers were
  combined on tape long before the final mix. Separation has little to
  work with when the parts share a voice, a microphone, and a room, and
  move together in close harmony. The same applies to Brian May's
  layered guitar harmonies.
- Two cheap experiments that could recover *some* of that:
  1. **Stereo position.** Layers in that section are panned to different
     places left-to-right; pan-based extraction can pull apart parts the
     AI models can't.
  2. **Phase 3's transcription.** Polyphonic pitch transcription of a
     backing-vocal stem can return each harmony *line* as separate MIDI
     notes, which Phase 4 can re-render one voice per line — separate
     parts in the MIDI domain even where the audio can't be unmixed.

### Cost on the target hardware

Each extra model pass adds time at the rates above. A 6-minute song is
about 100 minutes with today's two models; adding a 6-stem pass on the
instrumental and a lead/backing pass on the vocals could reach 3–4 hours
per song. Make any richer pipeline an opt-in choice per upload ("more
stems, much slower"), not the default.

### Where it plugs into the app

`app/separation.py`'s `separate_upload()` picks the models and maps
their outputs to stems; model names are in `app/config.py`. The `stems`
table stores a free-text stem name and the player draws whatever stems
an upload has, so more stems need no schema or player changes.

### Addendum 2026-10-06 — fine-tuning, with cloud GPU credits available

The owner has remaining cloud-session credits and is willing to spend
them on this research specifically (not just more `--list_models`
browsing). That makes an actual fine-tuning attempt worth scoping, not
just picking an off-the-shelf model.

**Use MoisesDB, not hand-built training data.** It's a real, licensed
dataset built for exactly this: stems across roughly 11 categories
(vocals, bass, drums, **guitar, piano/keys, strings, wind, other**,
plus vocal sub-types), from [Moises.ai](https://moisesai.github.io/moisesdb/).
That's a much better foundation than trying to bootstrap training data
from scratch — check its license terms for what this project's use
(private, personal, non-distributed — see "Ground rules" above) permits,
and its size against available storage before downloading.

Audio-separator is inference-only — it runs existing checkpoints, it
doesn't train them. Fine-tuning Demucs (the `htdemucs_6s` 6-stem variant
is the natural starting point, since it already separates guitar and
piano) means using [the Demucs training code](https://github.com/facebookresearch/demucs)
directly, on a GPU, which is exactly what cloud credits buy that this
laptop can't. Scope a fine-tune (continuing from the existing
`htdemucs_6s` checkpoint on a MoisesDB subset), not training from zero —
far cheaper, and the goal is extending a working model, not replacing it.
Report back: what it cost, how long it took, and — same rule as
everywhere else in this project — **scored against real held-out stems**,
not judged by ear, before anyone trusts it over the current models.

### Addendum 2026-10-06 — a concrete failure case, and the owner's question about learning from it

Running the app on Rush's "Jacob's Ladder" (*Power Windows*), the owner
noticed the vocals stem carries audible bleed during instrumental
sections with no singing — a synthesizer in a high register, probably
mistaken for Geddy Lee's high vocal range. The question: can the system
be taught from corrections like "no vocals should exist from timecode
X to Y here — that content belongs in 'other'"?

Short answer: **not by editing one song's output** — that's real signal
worth capturing, but it's not training data by itself, and the right use
of it is different from what "teach the model" first suggests:

- **A single hand-corrected clip can't fine-tune anything safely.** A
  few seconds of one song is a tiny, unrepresentative sample; fine-tuning
  a deep model on that risks overfitting to one song's quirks and
  degrading everything else it does well (catastrophic forgetting), for
  no measurable gain this project could actually verify.
- **What the correction actually is: a labeled hard-case report.** That's
  genuinely valuable — it's the same kind of real finding the phase 1
  shootout already runs on (e.g. the Kim_Vocal_2 filename-collision bug,
  the Perth gain-staging issue). The useful next step isn't training on
  it, it's **collecting many of these** as a structured log (song,
  timecode range, stem, what's wrong) rather than acting on each one in
  isolation. A few corrections scored against one song prove nothing; a
  few dozen across many songs start to show a *pattern* (e.g. "this model
  confuses high synth leads with falsetto vocals specifically in prog
  rock/synth-heavy mixes") — that's a finding worth testing a different
  model against, the same evidence-based way phase 1 picked models in the
  first place.
- **High synth vs. falsetto vocals is a known, general hard case for
  these models**, not a bug specific to this project — most public
  separation models are trained on datasets like MUSDB18, which skews
  toward certain genres/mixes, so other genres' specific instrument
  choices (prog-rock synth leads, for instance) are underrepresented. If
  the MoisesDB fine-tune above happens, specifically check whether it
  improves this exact confusion before and after — "Jacob's Ladder"'s
  flagged time range is a ready-made before/after test case.
- **What's cheap and useful right now, independent of any training
  question**: a "mark this region as wrong" feature in the app itself —
  record (upload, stem, start, end, what's wrong) when the owner notices
  bleed like this during normal listening. That's low effort, immediately
  useful (could auto-mute/duck the flagged region in-app as a quick fix
  for that one song), and builds exactly the structured log the point
  above describes, for free, as a side effect of normal use. Not built
  yet — a real candidate for a future local-session task, separate from
  this cloud research task.

If a real multitrack release of "Jacob's Ladder" or another Rush song
ever surfaces publicly (same archive.org search method as
`CONTRIBUTING.md` describes), it would upgrade this from "one flagged
clip" to an actual scored catalog entry — worth a quick search, low
priority next to the fine-tuning work above.

## Cloud research task: results (2026-10-06)

Measured, not judged by ear, per Phase 1's rule. Short version:
**don't build either split into the app as currently available** — the
real numbers don't support it yet. Harness code was generalized first
(bus_reference.py/align.py/score.py/aggregate_results.py now discover
whatever buckets a song's mapping defines, instead of assuming exactly
4) so this kind of experiment doesn't need one-off hacks — that's a
permanent, reusable change, not just scaffolding for this task.

### Guitar/piano split (`htdemucs_6s.yaml`)

`a_light_that_never_comes` already had separate `Ac__Guitar`,
`El__Guitar`, and `Piano` raw tracks (previously folded into "other") —
exactly the gap flagged above, and it turned out to already be in the
catalog. Added a `a_light_that_never_comes_6stem` entry that re-buckets
those same tracks (guitar = both guitar tracks combined, since the
model only outputs one combined guitar stem) and scored `htdemucs_6s`
against them:

| stem | SDR | note |
|---|---|---|
| guitar | **-6.13dB** | SIR -33dB — the estimate is dominated by leaked content, not guitar |
| piano | **0.01dB** | effectively silent relative to the reference |
| other | -9.10dB | down from +0.63/+1.33 in the 4-stem version of this song — once guitar/piano are pulled out, the small Effects-only reference that's left doesn't match the model's leftover output either |
| vocals | 5.90dB | drums | 11.93dB | bass | 0.01dB | all roughly consistent with the 4-stem result |

Confirms Demucs's own README caveat about piano "not working great," and
extends it to guitar being poor too, on this song at least. Full numbers
in `data/songs/a_light_that_never_comes_6stem/results.json`.

### Lead/backing vocal split (karaoke models)

Two traps from the "what's available today" section above turned out to
be real, not just theoretical:

- `mel_band_roformer_karaoke_becruily.ckpt` (Roformer architecture) is
  genuinely, not just apparently, impractical on this CPU-only
  container: confirmed ~162 inference steps at ~24-25 seconds *each*
  (not stalled — steady, consistent per-step timing), for an estimated
  total around 66 minutes to process one ~5-minute vocal clip. That's
  roughly 15-20x slower per minute of audio than every other model
  tested in this whole project (Demucs variants: ~2s/it; MDX-Net
  Kim_Vocal_2/UVR_MDXNET_KARA_2: finish in a few minutes total). Killed
  by the background time limit at 30 minutes twice before this was
  measured precisely. Not a bug or a hang — this specific checkpoint is
  simply that much heavier. Don't default to Roformer-architecture
  karaoke checkpoints without a GPU; the MDX-Net ones are the practical
  choice on CPU-only hardware like the target laptop.
- `UVR_MDXNET_KARA_2.onnx` (MDX-Net, same speed class as `Kim_Vocal_2`)
  worked and finished quickly. But its output labels are the generic
  `(Vocals)`/`(Instrumental)` — **not** `(Lead)`/`(Backing)` — confirming
  the "karaoke usually means keep-lead-drop-backing" trap: these models
  are trained to cleanly *remove* backing vocals from the kept output,
  not to cleanly *preserve* them in the discarded one. There's no reason
  to expect the discarded signal to be a good backing-vocal stem, and it
  measured accordingly:

| song | lead SDR | backing SDR |
|---|---|---|
| A Light That Never Comes (real Lead_Vocals/BG_Vocals ground truth) | 3.69dB | **-12.00dB** |
| Discipline (real Lead vs. BV+Woo Voc ground truth, offset-corrected) | -5.93dB | **-13.41dB** |

Lead recovery is modest at best (and actually worse than not splitting
at all — this same song's plain vocals SDR was 11.60dB with the
Roformer, 7.66dB with Kim_Vocal_2; splitting lead from backing loses a
lot). Backing recovery fails outright both times. Discipline being worse
than A Light That Never Comes on both metrics tracks with Phase 1's
finding that Discipline's *first-stage* vocal extraction is already the
hardest case in the catalog — chaining a second split on top of an
already-poor extraction compounds the error, as expected.

This was scored by a one-off script, not through the generalized
harness — the same literal `(Vocals)`/`(Instrumental)` labels mean
something different here (lead vs. backing) than when the same model
runs on a full mixdown (vocals vs. everything), so forcing it through
`canonicalize()` would have mislabeled it. If lead/backing splitting
becomes worth pursuing later (e.g. a GPU and a fine-tuned model change
this conclusion), it probably deserves its own small script in
`stem-shootout/scripts/` rather than bending the mixdown-shaped harness
around it.

### Bohemian Rhapsody / stacked-harmony limits

Not re-tested — the "realistic limits" section above already reasons
through why this won't work with current separation models (shared
voice/mic/room, moving in close harmony — nothing for timbre-based
separation to grab onto), and the guitar/piano and lead/backing results
just measured are consistent with that reasoning holding up: even
*easier* splits than "each voice in a stacked harmony" are struggling.
Spending real compute confirming an already-well-reasoned "this won't
work" wasn't worth it this round. The two cheap experiments it suggests
(stereo-position panning extraction, transcription-based harmony-line
separation) remain untried and still look like the more promising paths
if this gets revisited.

### Fine-tuning scoping — blocked on both GPU and dataset access, not attempted

**This cloud session has no GPU** (`nvidia-smi` not found, 4 CPU cores
only), and this product's documented environment settings don't expose
a GPU option the way the network-access toggle used earlier in this
project did — checked before concluding this, not assumed. Whatever
"cloud GPU credits" the owner has in mind, this specific session's
compute isn't them. Actual fine-tuning needs either a different kind of
cloud compute (a rented GPU instance — AWS/GCP/Lambda/RunPod/etc., paid
for separately) or the owner's own machine if it ever gets a GPU.

**MoisesDB itself** (researched, not downloaded):
- 240 songs, ~45-47 artists, 12 genres, ~14h24m total — a real dataset
  built for exactly this (hierarchical stems beyond the usual 4,
  including guitar/piano/strings/wind categories).
- License: CC BY-NC-SA 4.0 — compatible with this project's "private,
  personal, non-distributed" ground rule.
- Access: `pip install moisesdb` gets the Python library, but the
  actual audio requires going to music.ai/research's download page and
  clicking through there — not a bare public URL. Total size isn't
  published anywhere found; a rough estimate from the stated duration
  and a hierarchical multi-stem-per-song structure puts it at tens of
  GB, plausibly more. This session has ~11GB free, nowhere near enough
  for the likely full size regardless of the GPU question.
- Deliberately not downloaded even a subset: no GPU to use it with yet,
  and the download page's click-through wasn't tried on the owner's
  behalf without them actually being present for whatever agreement
  that involves.

**What a real attempt needs, when both blockers are gone**: a GPU
environment, the owner personally completing MoisesDB's download step,
enough disk for the dataset plus checkpoints, Demucs's own training
code (not audio-separator, which is inference-only) to continue
training from the existing `htdemucs_6s` checkpoint on a MoisesDB
subset (not from scratch), and — same rule as everywhere else in this
project — scoring before/after against real held-out stems through this
same harness before trusting it over the current models. "Jacob's
Ladder"'s flagged high-synth/falsetto confusion (next section) is a
ready-made before/after test case once that's possible.

### Rush multitrack search

Checked archive.org directly (same method `CONTRIBUTING.md` describes):
zero results for "jacobs ladder multitrack" and zero for "rush
multitracks stems remix." Rush's active years mostly predate the
2000s–2010s remix-stem-release culture NIN/Radiohead/Linkin Park
participated in (this catalog's other sources) — no evidence they ever
did anything comparable. Nothing to add to the catalog from this; the
Jacob's Ladder vocal-bleed finding stays a flagged observation, not a
scored catalog entry, until/unless that changes.

## Phase 3 status — transcription working, note editing not started (2026-10-05)

Built: `app/transcription.py` converts each pitched stem to MIDI, run
automatically after separation and on demand from a **Transcribe**
button. Basic Pitch for "other", pYIN (librosa) for vocals and bass, per
the architecture above; drums are skipped and the UI says why. Results go
to `storage/midi/<upload>/<stem>.mid` and a `midi_tracks` table. The
player draws each stem's notes as a piano roll aligned under its
waveform, with a moving playhead, click-to-seek, a **Synth** toggle (plays
the notes through a simple WebAudio synth alongside the real audio, to
judge the transcription by ear), and a **MIDI ↓** download with a General
MIDI instrument set per stem. `tests/smoke_transcription.py` drives the
real code on synthetic audio with known notes.

Measured on "Noah's Dove" (4:34) on the target laptop:

| Stem | Method | Time | Notes | Range |
|---|---|---|---|---|
| bass | pYIN | 24 s | 353 | E1–F2 |
| vocals | pYIN | 25 s | 473 | F3–B5 |
| other | Basic Pitch | 13 s | 3,365 | F1–B6 |

About a minute in total, ~1% of separation time — which is why it runs
automatically rather than being opt-in.

Departure from the plan: **Basic Pitch 0.4.0 is installed with
`--no-deps`.** Its metadata requires TensorFlow < 2.15.1, which has no
Python 3.12 build, so pip falls back to a 2022 release that needs a numpy
it can't build. The package ships its model as ONNX too, and onnxruntime
is already installed for separation, so TensorFlow isn't needed at all.

Also fixed in the player while here: clicking one stem's waveform used to
seek only that stem, putting the others out of sync; and switching
uploads left the previous song's audio loaded (and playing, if it was).

### Known weaknesses, not yet addressed

- **No accuracy measurement on real music yet** — the phase 1 rule
  ("measured, not eyeballed") isn't met for transcription. It needs real
  audio with aligned ground-truth MIDI. Slakh2100 (multitrack audio
  rendered from MIDI, with stems and the source MIDI aligned) fits this
  project unusually well because it gives ground truth for separation
  *and* transcription per instrument; check its license and size first.
- **Basic Pitch over-detects**: 16 notes for 12 real ones on synthetic
  chords (likely overtones read as notes), and 3,365 notes on a dense
  "other" stem. Its thresholds are library defaults; tune only against
  ground truth.
- **pYIN shows occasional isolated high notes** on vocals (octave errors
  or breaths). A cheap sanity check that pitch numbering is right: on
  "Noah's Dove" all three stems' most common pitch classes fall in one
  seven-note scale.
- **Drums**: now transcribed by a heuristic (see the addendum below) —
  not a trained model, not measured, and the one sanity check available
  (snare count) suggests it's miscalibrated.
- **Notes aren't on a beat grid** — real seconds, tempo 120 in the MIDI
  file. Beat tracking is needed before MusicXML/notation export.

### Note editor decision — resolved 2026-10-06

Owner chose **option 1**: extend this app's own piano roll rather than
fork Signal. Built — see the next section.

## Phase 3 addendum — note editing, drums, master transport (2026-10-06)

### Note editing

`app/static/pianoroll.js`'s `createPianoRoll()` makes each stem's canvas
interactive: click empty space to add a note (default length 0.3s,
velocity 100), drag a note to move it, drag within ~7px of its right
edge to resize, click to select, Delete/Backspace to remove. Every
discrete edit (not every mid-drag frame) calls `onChange(notes)`, which PUTs
to `/api/uploads/{id}/midi/{stem}/notes` and rewrites that stem's `.mid`
file via `transcription.save_notes()` — immediate, no save button.

One real bug caught while testing this against the running server (not
just read by eye): the mouseup handler reset `selected = -1`
unconditionally after sorting the notes array by start time, which
silently broke "click to select, then press Delete" — a fresh click
would select correctly, but the very act of releasing the mouse erased
that selection before any key could use it. Fixed by capturing the note
*reference* before the sort and re-finding its new index with
`indexOf()` afterward, since sorting reorders array positions but not
object identity. Caught by driving the real running app end-to-end in
the browser (adding, saving, reloading, and confirming via direct API
calls), not by reading the code — the logic looked correct on inspection.

### Drum transcription — a heuristic, explicitly not a trained model

Spent real effort trying to avoid building this by hand first:

- **madmom** (the standard onset/beat-tracking library): unmaintained.
  `pip install` fails outright (needs Cython in the build-isolation
  environment); forcing `--no-build-isolation` gets it to install, but it
  then fails to *import* (`collections.MutableSequence`, removed from
  Python in 3.10) and, after patching that one line, fails again
  (`np.float`, removed from numpy in 1.24). Both APIs were deprecated for
  years before removal — this is a library nobody has updated for the
  Python/numpy most of this project already runs on, not a one-line fix.
  Abandoned rather than continuing to patch a dead dependency.
- **omnizart** (has a drum-transcription mode): needs `pyaudio`, which
  needs the system's PortAudio headers (not installed, needs `sudo apt`),
  and separately needs TensorFlow, which hits the exact same
  no-Python-3.12-build wall Basic Pitch did.

Built instead, in `app/drum_transcription.py`: onset detection
(`librosa.onset.onset_detect`) finds hit times, then each hit is
classified into kick/snare/closed-hi-hat by where its energy sits in the
spectrum (low-frequency-dominant → kick, high-frequency-or-noisy →
hi-hat, else → snare) — the same kind of cheap, explainable heuristic
`stem-shootout/scripts/classify_tracks.py` already uses elsewhere in this
project, not a trained classifier.

**Not measured, and the one real check available is a bad sign**: on
Mr Shankley's drum stem (364 onsets), the classifier found 346 kicks, 13
snares, and the rest hi-hats — a 13-snare count for a full rock song is
implausible (snare usually anchors beats 2 and 4 throughout) and points
at miscalibrated thresholds, specifically that too much is falling into
the kick bucket. Didn't hand-tune it: adjusting thresholds without ground
truth just moves the error somewhere else convincingly. Fix by scoring
against real drum-hit ground truth (Slakh2100 again, or any MIDI-aligned
multitrack set with a real drum part) before trusting the output, the
same rule applied everywhere else in this project.

### Master transport and the sync-drift finding

`app/static/player.js` adds Play all / Pause all / Stop all, a combined
timecode, and a click-anywhere seek bar driving every stem's
`wavesurfer.setTime()` together, plus a live per-stem timecode. Built
because the owner asked to see exactly where every stem is in time, not
just assume they match.

That turned up a real, measured finding: after 7.6 seconds of
synchronized playback (all stems started together via the existing
seek-sync code), the four stems' internal clocks had already drifted
about **1.4 milliseconds** apart (7.614967s vs 7.613537s). Each stem is
an independent `<audio>` element with its own playback clock — nothing
currently forces them to stay locked together, only to start together.
Inaudible at this scale, untested over a full song or many pause/resume
cycles. A real fix (if it ever becomes audible) is loading all stems as
`AudioBuffer`s into one shared `AudioContext` and triggering them from a
single clock, which is a bigger change than this session made — not
attempted here, flagged for whoever hits it.

### Drum synth voices

The existing WebAudio preview synth played every note as a tuned
triangle-wave oscillator, which would make drum hits sound like random
pitched beeps — GM drum note numbers (36/38/42) aren't tones. Added
`drumVoice()` in `pianoroll.js`: a pitch-dropping sine thump for kick, a
filtered noise burst for snare/hi-hat. Confirmed via the browser that
toggling a drums stem's Synth button actually creates `AudioBufferSourceNode`
and `OscillatorNode` instances, not the tonal voice path.

## Phase 3 addendum 2 — editing workflow, undo, zoom, master-bar alignment (2026-10-06)

Everything below was requested and built in the same local session, tested
live in the browser (not just read over) after a few false alarms turned
out to be the browser caching the old `/static/*.js` during iterative
testing, not real bugs — a fresh tab (not just a reload) was the reliable
way to confirm a change actually took effect. Worth remembering for
whoever edits `app/static/*.js` next.

- **Editing is no longer auto-saved on every change.** Each roll keeps a
  local in-memory buffer; **Save** (PUT to the server) and **Revert**
  (discard the buffer, reload the last-saved notes) sit to the left of
  each piano roll. The caption shows "unsaved changes" vs "saved" so it's
  never ambiguous which state you're looking at.
- **Ctrl+Z undoes the most recently edited roll**, globally — not scoped
  to whichever element has keyboard focus. Each roll keeps its own
  snapshot stack (capped at 50), pushed once per discrete action (not per
  drag frame), so one undo reverses one whole gesture, including a batch
  delete.
- **Ctrl+drag marquee-selects multiple notes**; Ctrl+click toggles one
  note in/out of the selection; Delete/Backspace removes everything
  selected in one action. Selection is tracked by note *object reference*,
  not array index — the earlier select-then-delete bug (see the previous
  addendum) was exactly an index going stale after a sort, so this time
  the data structure rules that whole bug class out rather than patching
  around it.
- **Per-roll zoom** (🔍+/🔍−, up to 24x): widens the roll's own scrollable
  inner element; the browser's native horizontal scrollbar handles
  panning, no custom pan code needed. Independent per stem, not
  synchronized across tracks — zooming vocals doesn't zoom bass.
- **Editing now makes a sound even when nothing is playing and Synth is
  off.** Investigated "adding notes doesn't change the sound" by actually
  reproducing it rather than guessing: the playback-synced synth was
  already working correctly (confirmed by instrumenting it live), the
  real problem was that edits were only ever audible if you happened to
  have Synth on *and* be actively playing past that exact point — an easy
  state to not be in. Fixed by giving every add/move/resize an instant
  one-shot preview sound of its own, independent of the transport.
- **Master seek bar now sits directly under Play/Pause/Stop, aligned
  pixel-for-pixel with the waveforms beneath it.** First attempt used a
  hardcoded CSS margin assuming the roll started right after the track's
  own padding — broken the moment the Save/Revert/zoom button column was
  added to the left of each track, since that column's width depends on
  font/emoji rendering, not a fixed number. Fixed by measuring a real
  waveform's actual rendered position in JS (`alignMasterBar()`) and
  setting the bar's margins to match exactly, redone on window resize.
  Verified with real `getBoundingClientRect()` comparisons, not by eye:
  0px difference on both edges, and a click at a given fraction of the
  bar lands within rounding of that same fraction of song duration.

Not done: zoom doesn't affect the waveform above each roll (only
WaveSurfer's own fixed-width overview), so at high zoom the roll and its
waveform stop lining up with each other — the master bar's alignment
promise above is about the *unzoomed* overview only. Synchronizing zoom
across the waveform and every stem's roll together is a bigger change
(WaveSurfer has its own zoom API that would need to be driven in lockstep
with each roll's) and wasn't attempted.

## Cloud research task continued: the hardware question (2026-10-06)

The owner asked directly: is further "other" splitting (per-instrument
classical/orchestral separation especially) blocked by hardware, or not?
Short answer, stated precisely because the honest version has two parts
that are easy to conflate: **not by this laptop's CPU vs. a GPU, for the
models already in hand — those would just run faster. It is blocked by
what those models were ever trained to recognize, and genuinely fixing
that does need a GPU, just for training, not for running what already
exists.**

### Why this isn't a speed problem

Neural network inference is deterministic: the same checkpoint run on
the same input produces the same output on a CPU or a GPU, just at
different speed. `htdemucs_6s`'s guitar/piano separation was already
measured as poor (-6.13dB SDR, -33dB SIR on guitar) running on this
container's CPU. Running that exact checkpoint on an RTX 4090 would
produce byte-identical numbers, just in under a minute instead of ~15.
A GPU does not make an existing model better at a task it wasn't trained
for — it only makes the wrong answer arrive faster.

### A real experiment: Beethoven's 5th on today's best "many stems" model

Found real orchestral ground-truth datasets exist (URMP, 12.5GB/
registration-gated with a smaller ungated sample; the brand-new Spheres
dataset, Oct 2025, Tchaikovsky/Mozart, CC BY-SA 4.0, no registration —
but its isolated-stems archive is 25.3GB, more than this session's
~11GB free disk) but getting one set up and scored was its own multi-hour
task on top of everything else here, so instead ran the one experiment
that fits in this session: downloaded a real, public-domain, full-
orchestra recording (Beethoven's Symphony No. 5, 1st movement, Musopen
recording via archive.org — see "sourcing friction" below for why
archive.org specifically) and ran `htdemucs_6s` on it. No isolated
ground truth exists for this recording, so this is **not** a scored
result like everything else in this catalog — it's a measured
*characterization* of the failure, not a SDR number:

| output bucket | % of mixdown RMS |
|---|---|
| other | 78.1% |
| guitar | 35.0% |
| piano | 19.2% |
| vocals | 12.8% |
| drums | 12.4% |
| bass | 12.0% |

(These sum past 100% because the buckets aren't energy-exclusive here —
more on that below.) Most energy correctly landing in "other" is the
*least* wrong part. The striking part: **35% of the mixdown's energy
got pulled into "guitar," 19% into "piano," 13% into "vocals"** — a
symphony orchestra has none of those. Checked whether this was just the
same content copied into multiple buckets (correlation between guitar/
vocals/piano and "other": 0.004–0.18, i.e. no) — the model is genuinely
decomposing the real orchestral signal into pieces it mistakes for
guitar, piano, and singing, each a real but wrongly-labeled slice of the
sound. That's the mechanism, concretely: **the model doesn't fail by
doing nothing; it fails by confidently mis-sorting real content into
categories that don't apply**, because sustained legato strings/winds
share enough timbral territory with "vocals," certain string textures
with "guitar," and so on. This is the same failure mode already flagged
for Jacob's Ladder's high-synth/falsetto confusion — now shown to
generalize to orchestral strings and winds too, not a one-song quirk.

### What's actually needed for real per-instrument separation

Researched the current state of the art looking specifically for
anything beyond today's fixed 4-6-stem taxonomy:

- **Banquet** (`github.com/kwatcharasupat/query-bandit`, Watcharasupat &
  Lerch, 2024) — a genuinely different approach: one small (24.9M
  parameter) model takes a *query* (an example audio clip of the target
  instrument) instead of a fixed output list, so it can separate
  "clean acoustic guitars," "reeds," "organs" — arbitrary classes, not
  just what a training run happened to include as named outputs. Per
  its paper, it already *outperforms* 6-stem Hybrid Transformer Demucs
  on guitar and piano specifically, at a fraction of the parameters.
  Pretrained weights are published (Zenodo, CC BY-NC-SA 4.0 — compatible
  with this project), and its own code confirms CPU inference is a real
  supported path (`accelerator="gpu" if torch.cuda.is_available() else
  "cpu"`, `use_cuda=False` does `system.cpu()`), not a GPU-only tool.
  **This is the most promising concrete next step, and it does not need
  a GPU to try.** It is, however, a real integration task: no
  `requirements.txt`/packaging, a custom architecture with its own
  dependencies (a PaSST audio-tagging submodel among them) — cloned the
  repo and confirmed this firsthand rather than assuming it from the
  README. Didn't attempt the full dependency setup this round (the
  research task above already used most of this session's time) — a
  fair estimate is a few focused hours for someone able to iterate on
  its actual dependency list, not a GPU-bound effort.
- **AudioSep** (`github.com/Audio-AGI/AudioSep`) — the more general
  cousin: text-query separation ("separate anything you describe"),
  published results include 10.51dB SDR improvement specifically on a
  music-instrument benchmark. Explicitly supports CPU ("can run on CPU
  with reduced performance"), though its checkpoint and conda-based
  setup looked heavier than Banquet's — worth trying second, not first.
- **Training data for a real fine-tune, if Banquet/AudioSep aren't
  enough on their own**: MoisesDB (scoped already, two sessions ago —
  registration-gated, CC BY-NC-SA 4.0), the new **Spheres** dataset
  (orchestral-specific, Tchaikovsky/Mozart, CC BY-SA 4.0, no
  registration, 25.3GB for real isolated-stem ground truth), and
  **URMP** (classical chamber pieces specifically, 12.5GB full set
  registration-gated, a single ungated sample piece available). All
  three now exist and weren't on anyone's radar before this round of
  research — write this down so a future session doesn't have to
  rediscover them.

**This is where a GPU is a genuine, not optional, requirement**: training
or fine-tuning any of these architectures at a usable speed needs one —
not because this laptop's CPU is unusually weak, but because deep-model
training is structurally GPU-bound industry-wide (the Banquet paper
itself cites training batches sized for an RTX 4090). Running inference
on an already-published checkpoint (Banquet, AudioSep, or even today's
`htdemucs_6s`) does not have that requirement; it's purely an engineering/
integration task, and CPU-only hardware like this laptop is a real option
for it, just a slower one.

### Bottom line, directly

- **Buying a GPU and running today's existing checkpoints on it would
  not fix per-instrument/orchestral separation.** The numbers would be
  identical to what's already been measured on CPU, just faster to get.
- **The actual path to more stems is**: try Banquet (and/or AudioSep)
  first — real engineering time, no GPU required, could genuinely
  deliver more stem categories than today's fixed taxonomy without any
  training. If that's not sufficient, fine-tune on Spheres/URMP/MoisesDB
  — **this step does need a GPU**, as a hard practical requirement, not
  a nice-to-have. If the owner wants to invest in a GPU machine, that's
  the point where it would actually pay off — not for making the current
  app faster, but for enabling that fine-tune.
- Scored, not guessed: the next time either Banquet or a fine-tune gets
  tried, run it through this same harness (`score.py`/
  `aggregate_results.py`, already generalized to handle arbitrary
  bucket sets) against real ground truth (Spheres/URMP once staged, or
  the catalog's existing guitar/piano cases) before trusting it — same
  rule as everywhere else in this project.

### Sourcing friction (a smaller, secondary finding)

Asked to find classical source material from somewhere other than
archive.org specifically. Tried, in order: Wikimedia Commons (upload
servers returned a genuine rate-limit error naming the shared egress
IP, not a guess — confirmed by reading the actual response body),
Musopen.org directly (blocked outright), IMSLP (served a JS-based bot
CAPTCHA challenge page), the Library of Congress's National Jukebox
(403). Four different platforms, four different automated-access
protections, zero successes. archive.org — which also hosts enormous
amounts of genuinely public-domain classical/orchestral material,
including Musopen's own professionally-recorded symphonies — has never
once blocked anything in this entire project. Owner approved falling
back to archive.org for this one file given that pattern. Worth knowing
going forward: sourcing classical ground-truth test material from
"somewhere else" is a real, repeated point of friction, not a one-off;
budget for it, or expect to end up back at archive.org anyway.

## Phase 3 addendum 3 — shared-clock playback engine, replacing per-stem drift (2026-10-06)

Rebuilt how audio actually plays, to fix the drift documented in the
first Phase 3 addendum (four stems measured ~1.4ms apart after 7.6s of
"synced" playback). Root cause: each stem was its own WaveSurfer
instance, each backed by its own `<audio>` element, each with its own
independent playback clock — nothing kept them locked together, only
started together.

**New: `app/static/audioengine.js`.** Every stem is fetched and decoded
once into an `AudioBuffer`; `engine.play()` creates one
`AudioBufferSourceNode` per stem and starts every one of them with the
exact same `when` and the exact same buffer offset, in one synchronous
loop, against one shared `AudioContext`. That's not a measured
improvement, it's a structural guarantee — confirmed directly by
intercepting every `createBufferSource().start()` call during a real
play: all four stems' `when` and `offset` were bit-for-bit identical
(`51.18533333333333`, both times). There's no longer a per-stem clock to
compare, which is the actual fix, not just a smaller version of the
old problem.

WaveSurfer instances stay, muted (`setVolume(0)`), purely to draw each
waveform and handle click-to-seek — `engine` is what produces sound and
owns the transport. The synth (note-preview audio from the piano roll)
now shares the same `AudioContext` via `engine.ensureContext()` instead
of creating its own, so there's exactly one audio clock on the page, not
two. Mute/solo/volume now route through `engine.setMuted/setSoloed/setVolume`.
Decoding all four stems takes under 3 seconds on the target laptop; the
transport is disabled with a "Loading audio engine…" message until that
finishes.

Verified live, not just by construction: sample-accurate scheduling
(above), mute/solo/volume gain routing, pause holding position exactly
with zero drift while paused, resume continuing correctly, and waveform
click-to-seek.

### A real, reproducible bug found while testing this — not the engine's fault

Testing waveform click-to-seek with synthetic DOM events initially
produced nothing, then investigating piano-roll note creation the same
way produced a note with **pitch -112** — 112 semitones below MIDI's
valid range, corrupting that stem's displayed pitch range to "NaN" (a
second, smaller bug: `noteName()` didn't handle negative pitches, since
JS's `%` keeps the dividend's sign — fixed alongside).

Root cause, confirmed by instrumenting the actual code path and
reproducing it twice identically: `createPianoRoll`'s mousedown handler
called `canvas.focus()` *before* computing the click's position from
`canvas.getBoundingClientRect()`. If the roll wasn't already fully
scrolled into view, focusing it made the browser auto-scroll the page —
which moved the canvas between when the click was dispatched and when
the handler read its position, so the position was computed against the
*post-scroll* rect while the original screen coordinates were now
pointing somewhere else entirely. A real, reachable bug: any click that
also happens to scroll the roll into view is enough to trigger it,
not something synthetic about the test.

Fixed three ways, not just the proximate one: positions are now read via
`e.offsetX`/`e.offsetY` (computed by the browser at dispatch time,
immune to any later layout shift) instead of re-deriving them from a
fresh `getBoundingClientRect()` call; `canvas.focus()` moved to *after*
position is read, as defense in depth; and `xyToTimePitch()` now clamps
pitch to \[0, 127] unconditionally, so even an unforeseen variant of this
bug class can't write a nonsensical note into the data again.

### Not done

Zoom still doesn't extend to the waveform (per the previous addendum).
Decoding duplicates work WaveSurfer already does internally for its own
waveform rendering — each stem's audio is now fetched and decoded twice
(once by WaveSurfer for display, once by the engine for playback). Fine
on localhost with files this size; would be worth revisiting if stems
get much larger or this ever serves more than one user at a time.

## MuScriptor (multi-instrument transcription) — measured, mixed result (2026-10-08)

Investigated whether transcribing "other" with per-instrument labels
(rather than trying to separate it as audio) could sidestep the poor
guitar/piano audio-separation numbers above. Found
[MuScriptor](https://ai.miraheze.org/wiki/MuScriptor) (Kyutai/Mirelo/IRCAM,
July 2026) — transcribes mixed audio directly into instrument-labeled
MIDI events in one pass. Real, pip-installable (`pip install muscriptor`),
weights gated on Hugging Face (free account + accept the model's license
page + a token — none of that is pip's problem, it's a one-time manual
step per machine).

**Speed, small/CPU model**: ~1.6x real-time (273.6s audio in ~445-450s)
on the target laptop — far better than the karaoke Roformer model's
~15-20x. One warning in 55 chunks ("didn't emit EOS within budget"),
handled gracefully, didn't crash.

**Measured classification accuracy, isolated ground truth** (the real
`Ac__Guitar`/`El__Guitar`/`Piano` tracks from `a_light_that_never_comes`'s
archive.org source, transcribed alone — a direct test of instrument
labeling, not full-mix separation):

| Track | Ground truth | Result |
|---|---|---|
| Ac__Guitar.flac | acoustic guitar | **100%** labeled `acoustic_guitar` |
| El__Guitar.flac | electric guitar | **100%** labeled an electric-guitar subtype (60% clean, 40% distorted) |
| Piano.flac | piano | **0%** correct — 99.4% labeled `clean_electric_guitar`, rest `electric_bass` |

Guitar acoustic-vs-electric: essentially perfect. **Piano vs. guitar: a
real, complete failure on this test**, not noise — not "mostly right with
some confusion," confidently wrong almost every time. This directly
undercuts an earlier, less rigorous read from running it on Noah's
Dove's "other" stem (which reported a plausible-looking ~2,251
piano-labeled / ~110 guitar-labeled split) — that result can no longer be
trusted without re-checking, since the same model aced guitar and failed
piano on known-clean input.

**Likely explanation, not confirmed**: only the "small" (103M param)
model is documented to run on CPU; the published Multi F1 48.2 benchmark
was measured on "large" (1.4B params), which needs a GPU. Plausible the
small model simply lacks the capacity for this specific distinction —
untested here. If this gets picked up again, the medium or large variant
on a GPU (the cloud session may have one, worth checking) is the next
real test, not writing this method off entirely from one small-model
result.

**Not done / open**: re-running MuScriptor directly on Noah's Dove's
"other" stem now that piano-labeling specifically is suspect; testing
whether running on isolated tracks (clean signal) vs. a blended "other"
stem (post-separation, already-degraded signal) changes accuracy at all;
medium/large model variants.

## MuScriptor on real orchestral multi-instrument audio (2026-10-08, corrected same day)

> **Correction.** The first version of this section (commit `abe84af`)
> reported 6.3% note recall. That number was wrong — a bug in *our*
> ground-truth parser, not the model: Slakh's MIDI files keep the tempo
> map in track 0 and the notes in track 1, and the parser iterated each
> track separately, so it assumed the default 120 BPM and misplaced every
> ground-truth note (the flute's first note is at 94.9s; we had it at
> 49.5s). Fixed by iterating the merged file (`for msg in MidiFile(...)`),
> which is tempo-aware. Everything below is re-scored. **Lesson for any
> future MIDI ground truth here: never walk per-track with a default
> tempo.**

Source: [BabySlakh](https://zenodo.org/records/4603870) (Zenodo, CC-BY
4.0) — 20 research tracks rendered from MIDI with professional sample
libraries, exact aligned MIDI per instrument. `Track00006` has the most
acoustic-orchestral instrumentation in the set: 2× trumpet, French horn,
trombone, alto sax, flute, 2× string ensemble — 729 notes over 4m6s.
Summed those 8 stems (no drums/bass/guitar/piano, mirroring an "other"
stem) and transcribed the mix. Scoring matches notes by pitch (±1
semitone) and onset (±150ms), like `mir_eval`, then separately checks the
instrument label of each matched note.

| Method | Note recall | Note precision | Instrument label correct (matched notes) |
|---|---|---|---|
| Basic Pitch (what the app uses for "other" today) | 45.1% | 21.6% | n/a — no labels |
| MuScriptor small, unconstrained | 50.1% | 14.0% | **0%** — every note → `acoustic_piano`; plus 1,857 phantom `drums` notes |
| **MuScriptor small, `--instruments` = the 6 true classes** | **58.8%** | **34.1%** | **51%** overall |
| MuScriptor small, solo flute stem alone, unconstrained | 41.9% | 30.7% | 0% (→ `acoustic_piano`) |

Per-instrument accuracy in the constrained run: trumpet 82% (182/223),
French horn 60%, alto sax 27%, trombone 21%, strings 15%, flute 0% (mostly
called sax or trumpet).

What this means:
- **Note detection is fine; naming is the problem.** Unconstrained, the
  small model hears the notes (better than Basic Pitch) but collapses
  every orchestral timbre to piano and hallucinates a drum part —
  the "instrument leakage" failure the 2025 AMT Challenge names.
- **`--instruments` is a big lever.** Forbidding classes that aren't
  there removed the phantom drums, more than doubled precision, and took
  label accuracy from 0% to 51%. Caveat: this run was given the exact
  true list (a best case). In the app that list would come from the user
  ("this song has horns and strings") or from an instrument-detection
  pass — still to be measured.
- Constrained MuScriptor-small **beats the app's current Basic Pitch path
  on note recall and precision while also labeling instruments** —
  a genuine positive, not just a less-bad negative.
- Still not established: the medium model (`MuScriptor/muscriptor-medium`
  has its *own* Hugging Face license gate, separate from small's; the
  owner needs to accept it once before it can download), and whether the
  piano→guitar confusion in the Linkin Park test above also clears up
  with `--instruments`.

Model weights verified intact (393MB once HF cache symlinks are
followed). Speed: ~1.05× real time (small), Basic Pitch ~0.13× real time.
Artifacts (session scratch, not in repo): `orchestral_gt.json`,
`build_orchestral_test.py` (fixed parser), `score_orchestral_test.py`.

## Field survey: who else is splitting "other", and how (2026-10-08)

Prompted by the MuScriptor failure above — the owner asked not to give up,
and to find out what everyone else is doing. Researched the same day;
nothing below has been *run* here yet. Sources are linked so the next
session can verify rather than trust.

### The headline: our 6-stem baseline is five years behind the leaderboard

The project's only guitar/piano separation test so far was `htdemucs_6s`
(Demucs, 2022): **-6.13 dB** guitar, **0.01 dB** piano. The public
[MVSEP guitar leaderboard](https://mvsep.com/quality_checker/leaderboard/guitar/?sort=guitar)
and [piano leaderboard](https://mvsep.com/quality_checker/leaderboard/piano)
— the community benchmark the whole open-source separation scene scores
against — have **BS-RoFormer-SW** at **+9.01 dB guitar / +7.80 dB piano**,
ahead of Apple's Logic Pro 11.2 Stem Splitter (9.00 / 7.79). Same six
stems as `htdemucs_6s` (vocals, drums, bass, guitar, piano, other), open
weights (~700 MB, `jarredou/BS-ROFO-SW-Fixed` on Hugging Face; community-
trained, weight license not formally stated), and a pip package that runs
it on CPU: [`bs-roformer-infer`](https://github.com/openmirlab/bs-roformer-infer)
(MIT, `device="cpu"` supported, SHA-verified auto-download). Not in
`audio-separator`'s model list, which is why the earlier survey missed it.
Caveat from the lead/backing test above: Roformer checkpoints ran 15-20x
slower than MDX-Net on this CPU — budget an hour or two per song.

### The rest of the landscape

- **MVSep Mega 53-stem** ([release](https://github.com/ZFTurbo/Music-Source-Separation-Training/releases/tag/v1.0.21),
  [HF mirror](https://huggingface.co/noblebarkrr/BS-Roformer-MVSep-Mega-53-stems),
  [MVSEP page](https://mvsep.com/algorithms/135)) — BS-RoFormer, 53 output
  classes including trumpet, trombone, french-horn, flute, oboe, clarinet,
  bassoon, violin, viola, cello, strings, timpani, harp, organ… Detects
  which instruments are present and only emits those. Upstream: "at least
  16 GB VRAM", stems don't sum to the mix, and per-instrument quality is
  below dedicated single-instrument models — MVSEP itself recommends it as
  a *discovery* pass, then specialist models per detected instrument.
  This laptop has 11 GB RAM total; likely infeasible here without a
  rented GPU. Weight license/training-data provenance is an open question
  ([issue #255](https://github.com/ZFTurbo/Music-Source-Separation-Training/issues/255),
  unanswered as of 2026-10-02).
- **Cascades on top of SW**: the SJTU X-LANCE system that won the
  [MSR Challenge 2025](https://arxiv.org/html/2602.09042v1) runs frozen
  BS-Rofo-SW, then fine-tuned models that split "other" into synthesizer /
  percussion / orchestral elements. Code + checkpoints:
  [ModistAndrew/xlance-msr](https://github.com/ModistAndrew/xlance-msr) (MIT).
- **Query-based separation** (describe or demonstrate the target instead
  of a fixed stem list): Banquet (above, still untried; a text-query
  variant exists, [Language-Audio-Banquet](https://huggingface.co/spaces/chenxie95/Language-Audio-Banquet),
  GPU-oriented); [AudioSep](https://arxiv.org/html/2308.05037); Meta's
  [SAM Audio](https://ai.meta.com/research/samaudio/) (Dec 2025, text /
  visual / time-span prompts, 500M–3B params, open weights under a custom
  "SAM License", GPU-focused, own paper admits text-queried instrument
  separation "significantly lags" Demucs-class specialists).
- **Transcription side**: the [2025 AMT Challenge](https://arxiv.org/html/2603.27528)
  (8 teams, 8 orchestral instruments) — best multi-instrument F1 **0.60**
  vs MT3's 0.39, and *every* system lost ~0.3 F1 going from 1 to 3
  simultaneous instruments; "instrument leakage" (hallucinating absent
  instruments — exactly our drums result) named as a core failure mode.
  Winner built on [YourMT3+](https://github.com/mimbres/YourMT3).
  [Harmonica](https://arxiv.org/html/2609.04640) (Sept 2026): a 26K-param
  instrument-agnostic note detector beating Basic Pitch by +0.21 frame F1
  on Slakh stems at 1,600x real-time — code not yet found.
  **MuScriptor has an `--instruments` flag** that forbids decoding any
  class not listed — never used in our tests; cheap to retry with it.
- **Orchestral ground truth now exists**: [Spheres](https://zenodo.org/records/17347681)
  — real orchestra, every instrument recorded in isolation, CC BY-SA 4.0,
  no registration; the **2.8 GB stereo subset** has per-instrument stems
  plus mixes. Its baseline (X-UMX) got strings from 4.5 → 9.4 dB SDR.
  Fixes the "no orchestral ground truth in the catalog" gap cheaply.
- **A near-twin project**: [SteMidi-Studio](https://github.com/DigitLib/SteMidi-Studio)
  — Mega-53 separation → MuScriptor (medium/large) → web piano roll.
  Alpha, 0 stars, 3 commits, GPU-first (6 GB VRAM minimum). Same idea as
  this app, different bets: they assume a GPU and the biggest models; we
  assume a CPU and measure everything. Its README notes instrument
  conditioning "reduces hallucinated notes" — consistent with the
  `--instruments` idea above.
- **Commercial proof it's doable**: LALAL.AI (10 source types incl.
  strings/wind/synth), Moises, AudioShake, Logic Pro — all closed, all
  shipping guitar/piano stems today.

### Ideas nobody in that list is doing, that this project is positioned for

- **Score-informed separation using our own edited piano roll as the
  score.** Published as a research direction
  ([arXiv 2503.07352](https://arxiv.org/html/2503.07352v1), classical
  music) but no shipping tool lets a user *correct* the score and re-run.
  We already have the editor.
- **Stereo-position extraction** for the Bohemian-Rhapsody-style cases
  (flagged earlier, still untried) — not a neural model at all.
- **Publishing measured results, including negatives.** Our MuScriptor-small and
  `htdemucs_6s`-on-orchestra results don't exist anywhere else in
  measured form; the MVSEP quality checker accepts submissions, and the
  MuScriptor repo would benefit from an issue with the numbers.

## BS-RoFormer-SW tested on our own guitar/piano ground truth — real improvement on piano, guitar still broken (2026-10-31)

Step 1 of the "keep exploring" follow-up: integrated
[bs-roformer-infer](https://github.com/openmirlab/bs-roformer-infer) (MIT,
CPU-capable) into the shootout harness (`scripts/separate.py` gained
`EXTERNAL_MODELS`/`run_external_model()` for tools outside
`audio-separator`'s CLI) and ran its default checkpoint,
**BS-RoFormer-SW** (jarredou's community-trained 6-stem model — same
vocals/drums/bass/guitar/piano/other split as `htdemucs_6s`, ~700MB,
auto-downloaded + SHA-256 verified), through the exact same scoring
pipeline as the `htdemucs_6s` result above, on the same song
(`a_light_that_never_comes`, real official stems vs. a peak-normalized
sum used as the synthetic mixdown).

| stem | htdemucs_6s SDR | BS-RoFormer-SW SDR | htdemucs_6s SIR | BS-RoFormer-SW SIR |
|---|---|---|---|---|
| vocals | 5.85 | **9.23** | 14.11 | 21.18 |
| drums | 12.08 | **14.41** | 22.75 | 26.18 |
| bass | -0.01 | **3.32** | 7.45 | 12.16 |
| **piano** | 0.01 (silent) | **4.18** | 9.58 | **15.74** |
| **guitar** | -7.42 | **0.00** | -32.96 | -23.56 |

Every stem improved, confirming the public MVSEP leaderboard numbers
translate to a real gain on our own test case, not just their benchmark.
**Piano crossed from "doesn't work" to "actually works"**: SDR 0.01→4.18,
and SIR (how much real piano vs. leaked other content) went from +9.58 to
+15.74 — the piano stem is now genuinely piano-dominated, not noise that
happens to average out near zero. **Guitar is still broken on this song
with both models** — SIR -23.56 means the "guitar" output is still mostly
leaked content, just less overwhelmingly so than htdemucs_6s's -32.96.
Whatever makes this song's guitar hard (likely: two guitar parts,
Ac__Guitar + El__Guitar, summed into one ground-truth bucket because the
model only outputs one combined guitar stem — a real mismatch between
what's being asked for and what either model was trained to produce)
isn't fixed by a better architecture alone.

Took ~76 minutes wall-clock on this CPU (vs. htdemucs_6s's ~8 minutes) —
consistent with the earlier Roformer-architecture speed finding. Weight
license is community-trained and not formally stated by the uploader;
fine for this project's private/personal use, worth a real license check
before any redistribution.

**Where this leaves the "split other further" thread**: piano is no
longer a model-architecture dead end — swap `htdemucs_6s` for
`bs_roformer_sw` in `app/separation.py`'s model list and piano separation
becomes usable. Guitar needs a different fix (see Banquet/query-based
approaches above, or accept it as a known limitation). Full numbers in
`stem-shootout/data/songs/a_light_that_never_comes_6stem/results.json`.

## Creative Commons ground truth: source survey + six new scored test songs (2026-11-01)

The owner asked for more CC-licensed stems to test "other" separation
against, naming four sources to check.

### What each source actually offers

| Source | Usable as ground truth? | Why |
|---|---|---|
| **Freesound.org** | **Yes, the best of the four** | Isolated CC0 instrument recordings *and* whole-song stem packs. Public pages expose HQ MP3 previews without an account; original files need an account + OAuth. |
| Europeana | No (stems), marginal (solos) | Open-license search for "multitrack/stems/isolated" returns bird calls and a luggage belt. Some openly licensed historical solo recordings exist (158 "solo piano", 57 "solo violin"), quality unvetted. Public API works with the demo key `api2demo`. |
| LoC Citizen DJ | No | Short clips cut from full *mixed* recordings (filenames encode the offset, e.g. `_001_00-03-37.mp3`). Free to use, but nothing isolated. |
| LoC National Jukebox | No | 1900–1925 mono 78rpm recordings, fully mixed; site returns 403 to automated requests (same as October). |
| ccMixter (not on the list) | Lead only | API works (`ccmixter.org/api/query?f=json&tags=...`). Its only "multitrack" uploads are 9 CC-BY **drum** multitracks (boxboy333) — a candidate for scoring the still-unverified drum transcriber. Broader stem queries errored; not pursued. |

**Freesound's "solo" tag is unreliable — read every description.** Of 15
"solo" candidates, 3 weren't isolated: two jazz "rhythm_changes"
recordings are full quartets, "Funky guitar solo" is a MIDI render with
bass and drums, and the archtop jazz guitar is AI-generated (Suno).

### New tooling

`stem-shootout/scripts/build_freesound_mix.py` builds a catalog entry from
a `freesound_recipe.json` (sound IDs → buckets): downloads previews,
trims to a common length, and writes `reference_raw/` + `mixdown.wav` so
the stems sum to the mix exactly. Two modes: `"level_sources": true`
evens unrelated solos to equal loudness (the literature's "random mix"
test); `false` keeps a real song's own balance. Anyone can rebuild any
entry from its recipe — audio is never committed.

### Six new catalog entries, scored (BS-RoFormer-SW vs htdemucs_6s, SDR dB)

Random mixes of real CC0 solo recordings (equal loudness, 28–33s):

| Test | Model | Guitar | Piano | Other |
|---|---|---|---|---|
| A: piano + acoustic guitar | htdemucs_6s | 10.56 | 8.17 | — |
| | BS-RoFormer-SW | **16.74** | **16.78** | — |
| B: piano + electric guitar | htdemucs_6s | 15.35 | 8.45 | — |
| | BS-RoFormer-SW | **24.23** | **22.88** | — |
| C: + violin + alto sax | htdemucs_6s | 6.62 | 5.23 | 8.32 |
| | BS-RoFormer-SW | **13.76** | **14.29** | **17.68** |

Coherent song loops, the producer's own balance (deadrobotmusic's CC0
"song construction kits", 15–19s; 10 kits exist, 3 used):

| Kit | Model | Guitar | Piano | Other |
|---|---|---|---|---|
| KTHNXBYE | htdemucs_6s | — | 0.10 | 9.32 |
| | BS-RoFormer-SW | — | **8.06** | **14.53** |
| In The Clouds | htdemucs_6s | 2.80 | 0.01 | 0.53 |
| | BS-RoFormer-SW | **9.36** | 1.86 | 1.00 |
| City Dreams | htdemucs_6s | 2.00 | -0.42 (e-piano) | 1.51 |
| | BS-RoFormer-SW | 4.54 | -2.53 (e-piano) | 2.47 |

BS-RoFormer-SW beats htdemucs_6s on 17 of 18 guitar/piano/other
comparisons (all six new songs plus A Light That Never Comes); the one
loss is City Dreams' electric piano, which both models fail.

### The finding: loudness in the mix predicts success, not instrument type

Across all 18 scored guitar/piano/other stems (these six + A Light That
Never Comes), each stem's level relative to the whole mix correlates
**0.80** with BS-RoFormer-SW's SDR. Stems within ~9 dB of the mix separate
well (9–24 dB SDR); stems 15+ dB below it mostly fail (≤4 dB). The
Linkin Park guitar (-15.6 dB) and the two kit pianos (-20 dB) are exactly
the quiet ones. So "guitar is broken" from the 2026-10-31 entry is better
read as "quiet parts are broken" — a real limitation, but a different one,
and one random-mix tests (everything equally loud) completely hide.

Two failure modes, checked by measuring the output levels rather than
assumed from the SDR:
1. **Wrong content at the right volume.** Linkin Park's "guitar" output is
   as loud as the real guitar (-33.4 vs -32.8 dBFS) but is mostly other
   instruments (SIR -23.6). An SDR near 0 does *not* by itself mean silence.
2. **Unrecognized timbre.** In The Clouds' chopped/processed vocal samples
   produced a genuinely silent vocals output (-82 dBFS vs -31 real), and
   its loud synths (-4.3 dB) scored only 1.0 dB in "other" — their energy
   went into the wrong buckets. City Dreams' electric piano wasn't treated
   as "piano" at all.

Caveats: kits are short electronic loops built from virtual instruments,
not live recordings; previews are 128 kbps-class MP3s (fair, since mix
and references come from the same decoded audio, but it caps the best
achievable score); and the leaderboard's per-model *averages* cover
different song sets per model (BS-RoFormer/htdemucs_6s only ran on the
6-stem entries), so compare models within a song column, not across
averages.

### Housekeeping found along the way

- A reboot on 2026-10-28 wiped `/tmp` (the session scratchpad), taking the
  BS-RoFormer/MuScriptor venvs and BabySlakh with it. Research venvs now
  live in `/var/www/projects/musicmod/tools/` (see CLAUDE.md).
- Regenerating `LEADERBOARD.md` on this laptop silently put **Perth** back
  into the averages, because its exclusion check needs audio that only
  exists on the cloud machine. Fixed: `aggregate_results.py` now falls
  back to a `measured_gain_ratio` recorded in the song's `config.json`
  (Perth: 2.41).

### Next steps this points to

- Quiet-part recovery is the real gap for "other". Two cheap ideas:
  re-separate the "other" output a second time (a cascade — what the MSR
  2025 winner does), or let the user boost a quiet part's region before
  separating.
- The 7 untested deadrobotmusic kits and the CC-BY "Let Me Get a Drink"
  stem pack (organ, Moog, synths) are ready-made next test songs.
- For a true live-recording test, Freesound originals (needs the owner's
  free account) or the Spheres orchestral set (2.8 GB stereo subset, no
  registration).

## Cloud session: UI round 3 — alignment, accordion, resizable/better-labeled roll (2026-11-20)

Player/Downloads UI work, prompted by the owner's own screenshots catching
two real regressions from the previous round plus six new requests. Each
verified against the real frontend JS via a stub-server Playwright
harness (no DB/model weights in this container, so this is as close to
real as this session can get) — details in individual commit messages,
not repeated here.

- **The piano-roll playhead still wasn't aligned** after the previous
  round's fix, because that fix solved the wrong problem (made the roll's
  *own* ruler/waveform agree with each other, flush-left) instead of what
  was actually asked: the key-label column should be the same width as
  the Save/Revert/zoom button column and sit under it. Fixed by measuring
  that column's real rendered width (same technique `alignMasterBar()`
  already used) and pulling the whole roll-grid left by that amount.
  Tripped over a genuine 1px bug doing this: `.roll-grid`'s own `border`
  sits outside the grid's content box, so column 1 started 1px off from
  where JS had measured — fixed by dropping that border (the inner ruler/
  keys/viewport cells already carry their own).
- Downloads page: an empty Actions `<td>` with `display:flex` set directly
  on it (not an inner wrapper) boxed differently from its row's siblings
  and threw off the border-bottom divider — exactly the "grey bar doesn't
  stay aligned" the owner flagged. Moved flex to an inner `<div>`.
- Downloads page, player page: "video"/"audio" download links added
  (`_run_download()`/`_run_extract_only()` already keep both files on
  disk; just never linked before). Player page also gets a reverse lookup
  (`downloads.upload_id`) to link back to the source video when an upload
  came from one.
- Player page: "Player" heading hidden until something's selected;
  Uploads list is now a collapse-on-select accordion, reopenable by
  click — guarded so a manual reopen survives the upload's own 3s
  self-poll while still processing, instead of being fought shut again a
  few seconds later.
- Piano roll: a drag handle below the roll resizes it vertically, floor-
  clamped to its original height (so "restore the original size" is just
  "drag to the floor," not hunting for a magic number).
- Piano roll key labels: previously only the octave-anchor C rows ever
  labeled unless already zoomed in past a threshold — so a drum stem with
  real hits on D2/F#2 (next to an unrelated C2) showed only "C2". Now any
  pitch with an actual note always gets a bold label regardless of zoom;
  everything else stays zoom-gated and plain. Rows closer together than a
  label's own line height stagger sideways instead of stacking
  illegibly, using the (now much wider, button-column-matched) key
  column's own width.

### Where "split other further" actually stands, for the owner's question

Not new research this round — summarizing what's already measured
elsewhere in this file, since the question came up again:

- **BS-RoFormer-SW (2026-10-31, 2026-11-01 entries above) is a real,
  measured improvement over today's production model** (`htdemucs.yaml`,
  set in `app/config.py`) — piano crossed from silent (SDR 0.01) to
  genuinely usable (4.18, up to 22.88 on a clean two-instrument mix), and
  it beat `htdemucs_6s` on 17 of 18 scored guitar/piano/other comparisons.
  **It is not yet wired into the live app** — only tested in the
  stem-shootout harness. Swapping `INSTRUMENTAL_MODEL` to `bs_roformer_sw`
  in `app/config.py` is the single highest-leverage next step for this
  thread: it's a proven win, needs no training, no GPU, no new dataset —
  just integration work (the shootout's `EXTERNAL_MODELS` plumbing in
  `separate.py` already knows how to run it; `app/separation.py` would
  need the same). Trade-off: ~76 min wall-clock vs. ~8 for `htdemucs.yaml`
  on this CPU, a real cost for the "upload and wait" experience.
- **Guitar is still broken even on BS-RoFormer-SW** — but the 2026-11-01
  finding reframes *why*: it's not "guitar as an instrument class" that
  fails, it's **quiet parts relative to the mix** (0.80 correlation
  between a stem's relative level and its separation quality). That's a
  different, and arguably more tractable, problem than "train a better
  guitar model" — the next-steps list above already names two cheap ideas
  (cascade re-separation on "other", or let the user boost a quiet
  region's gain before separating) that haven't been tried yet.
- **Banquet/query-based separation (arbitrary instrument classes, not a
  fixed list) is still the real answer to "guitars, horns, etc.," and is
  still untried** — CPU-feasible per source inspection (see the
  2026-10-06 hardware-question entry) but a real integration task (no
  clean packaging), not attempted this round either.

Bottom line to relay: the "do today's app's separations actually improve"
question has a concrete, cheap, already-proven answer (swap the
instrumental model) that just hasn't been done yet; "split into named
instrument classes" is still the open research thread.

### Discussed, not built: resynthesizing a drawn note in the stem's own timbre

The owner asked how feasible it'd be for a hand-drawn piano-roll note to
sound like the actual separated instrument (the drum's own tone, the
singer's own voice) instead of the generic synth. Assessed, not
attempted — two tiers of real difference:

- **Drums: genuinely easy, no ML needed.** `drum_transcription.py`
  already locates real onsets per GM drum class in the separated audio.
  A drawn note could just trigger a short clip *lifted from one of those
  real onsets* (crop ~100-200ms starting at a detected kick/snare/hat hit
  already in this stem) instead of the synth's noise-burst voice. Minimal
  new work: reuses detection already built, no pitch-shifting needed
  (drum "pitch" in the GM map is which drum, not a tone).
- **Vocals/bass/other (sustained, pitched): harder, but a real non-ML
  path exists.** The transcribed notes already give timestamped, labeled
  examples of this stem's own timbre at known pitches. A drawn note could
  crop the *nearest already-transcribed note* from the same stem and
  pitch-shift/time-stretch it to the drawn pitch/duration — classic
  sampler/PSOLA resynthesis (not a trained model), feasible on CPU with
  existing DSP libraries (`librosa`/`rubberband`). Quality degrades with
  distance from the source pitch and fails on vibrato/sustained vowel
  changes, but it's a legitimate, buildable "phase 4" feature, not a
  research project.
- **What would NOT be reasonable short-term**: true neural timbre
  transfer/voice cloning (a model that learns "this singer's voice" and
  can generate *any* pitch/duration naturally, e.g. DDSP- or
  singing-voice-synthesis-style). That needs real training per
  singer/instrument, GPU time, and no off-the-shelf model fits an
  arbitrary separated vocal track — the same GPU-for-training-only
  distinction as the "split other further" thread above, not recommended
  as a first step.

Not scheduled; flagging as scoped (not hand-waved) for whenever it's
wanted.

## Cloud session: label stagger fix, real drum samples, bs_roformer_sw wired in (2026-11-20, same day)

Follow-up to the UI round 3 entry above, same session:

- Piano-roll key labels: the gap-based stagger heuristic from UI round 3
  didn't match what was actually wanted once seen live. Replaced with the
  literal spec: at zoom=1 (fully zoomed out) every label cycles through 3
  horizontal positions in sequence regardless of measured gap; any zoom-in
  at all goes back to flush left, unconditionally.
- Drums: a drawn note's Synth preview now plays a real ~0.25s clip cropped
  from this stem's own loudest already-detected kick/snare/closed-hat hit
  (`extract_sample_clip()` in `drum_transcription.py`, new
  `GET /api/uploads/{id}/drum-sample/{pitch}`) instead of always
  synthesizing an approximation. Falls back to the synth voice per-pitch
  for any drum type this stem genuinely has no hit of.
- **`INSTRUMENTAL_MODEL` swapped to `bs_roformer_sw` in the live app**,
  not just the shootout harness (see the 2026-10-31/11-01 entries above
  for the measured case this is based on). `app/separation.py` gained
  `run_external_model_with_progress()` since this model runs through its
  own CLI (`bs-roformer-infer`), not `audio-separator` — mirrors
  stem-shootout's `run_external_model()`/`label_bs_roformer_outputs()`.
  Its progress reporting is a rolling ETA, not a percentage (confirmed
  from its own source). `separate_upload()` also now asks for
  guitar/piano, not just drums/bass/other — a 4-stem model never produced
  them so nobody noticed the omission until swapping to a 6-stem one.
  Both transcribe via Basic Pitch (already used for "other", instrument-
  agnostic, no new code needed).

**Not done — needs the owner's own machine**: `bs-roformer-infer` only
exists today in a separate research venv
(`/var/www/projects/musicmod/tools/bsr_venv`) the shootout harness reaches
by hand-prepending `PATH`. The production systemd service's own venv
doesn't have it on `PATH` at all, so this swap won't actually take effect
on a real upload until that's installed somewhere the service can reach —
either into the main `musicmod/venv` directly, or by adding `bsr_venv/bin`
to the service's own `PATH`. Flagged to the owner as the one step this
cloud session couldn't do itself (no machine attached this session; also
exactly the kind of CPU-heavy, multi-GB install the owner asked to
approve explicitly before anything runs on their own hardware).

Verified without running the actual heavy tool (same reasoning as always
in this file: measure, don't guess) — a synthetic drum stem + MIDI with
two kicks of different velocity confirms `extract_sample_clip()` picks
the louder one; a mocked `subprocess.Popen` reproducing bs-roformer-
infer's real stdout shape (`\r`-rewritten ETA lines, confirmed from its
source, not guessed) confirms the parsing/rename/canonicalize chain runs
correctly end to end; mocking both `run_*_with_progress` functions
confirms `separate_upload()` dispatches each model through the right path
and assembles guitar/piano into its stems dict. Full frontend wiring (the
decoded-AudioBuffer fetch/fallback, and the stagger fix) verified against
the real JS via the now-usual stub-server Playwright harness.

## Fresh-eyes review: a job queue, more stems, measured drum MIDI, installable by anyone (2026-12-24)

The owner asked for a deep second look at the whole project: an honest
assessment, tools we had missed, code that could be faster, ways to split
songs into more stems, re-running the songs already in the system with
whatever is better now, and a GitHub repository a stranger could install
from. Done in one long local session on the dev laptop (the faster
`mintbox` was unreachable all day).

### What the review found

- **The measuring was the strongest part and stayed that way.** Choosing
  models by SDR against real stems caught real bugs and overturned
  plausible-sounding conclusions more than once.
- **The app had grown around one machine.** The systemd units had this
  laptop's paths in them; the instrument model ran through a second
  virtualenv (`tools/bsr_venv`) found by prepending to `PATH`; the player
  loaded WaveSurfer from a CDN, which downloaded and decoded every stem a
  second time and stopped the page working offline; there was no install
  route for anyone else, and the README was this diary.
- **Work could be lost.** A separation was a request-scoped thread: a
  restart, a logout or a crash lost it, and there was no way to add a step
  to a song already done except re-uploading.
- **Drum MIDI had never been measured.** It was an onset detector on the
  mixed drum stem with a kick/snare/hat guess from spectral shape.
- **CPU time is the real constraint**: about an hour per song for the base
  separation, and each extra step costs another 30-60 minutes.

### What changed (code)

- **Separation is a set of named steps** (vocals, instruments, and the
  optional drum_kit and vocal_layers splits) **run by a job queue stored in
  the database**, one job at a time, resumed after a restart. Each model
  run writes `manifest.json` plus `source.json` (input file signature,
  model, extra arguments) so a re-run of an identical step is skipped.
  Every stem records its step and model; a step whose model differs from
  the configured one shows as **outdated**, with a button to re-run it.
  `python -m app.cli` lists songs, the queue and steps, and queues every
  missing or outdated step for every song.
- **SQLite by default** when no MySQL settings exist, relative paths
  resolved against the repo, `python -m app` to start,
  `scripts/install.sh` (CPU PyTorch unless `--gpu`; checks Python,
  ffmpeg and, after a fresh-clone test failed without one, a C compiler),
  systemd units generated from templates for wherever the project lives.
- **audio-separator 0.49.2 ships BS-Roformer SW itself**, so the separate
  `bs-roformer-infer` path (and `bsr_venv`) is gone from app and shootout.
- **Player**: its own canvas waveforms drawn from the audio engine's
  buffers (no CDN, one download and decode per stem); split stems fold
  under their parent and play *instead of* it when unfolded; a
  separation-steps panel; a queue banner; drum rolls with named lanes,
  tom and cymbal voices, real drum samples fetched only for drums in use;
  per-stem WAV download; static files sent `no-cache` so an update isn't
  masked by a cached old script.
- **Drum MIDI from the drum-kit split**: one note per hit found in each kit
  piece's own stem, with two bleed gates (per part, and kit-wide), tuned on
  MDB Drums (below).
- `DRUM_KIT_OVERLAP` setting (audio-separator's `--mdxc_overlap` for the
  drum-kit model).

### Measurements

**BS-Roformer SW: audio-separator's packaging vs bs-roformer-infer**, same
weights, A Light That Never Comes (6-stem references), SDR dB:

| | vocals | drums | bass | guitar | piano | other |
|---|---|---|---|---|---|---|
| audio-separator (`BS-Roformer-SW.ckpt`) | **11.22** | **16.10** | **9.58** | **4.02** | 2.46 | **2.06** |
| bs-roformer-infer (`bs_roformer_sw`) | 9.23 | 14.41 | 3.32 | 0.00 | **4.18** | -0.00 |

Why is not established; audio-separator 0.49 changed how Roformer chunks
are windowed and overlapped, which may be part of it. The app now uses it; the
shootout's other SW songs are being re-scored with it.

**Vocal models**, same song (vocals SDR dB): duality v2 11.64 (in use);
Kim's and becruily's Mel-Band Roformers still running. BS-Roformer SW's own vocal output scores 11.22, within
0.4 dB of the dedicated model: if that held across songs, dropping the
separate vocal pass would save about 40% of every song's time. One song
is not enough to act on (Nude and Discipline, the other songs with real
vocal stems, have no audio on this laptop).

**Lead vs backing vocals** (new `vocal_layers_eval.py`), A Light That Never
Comes, input = the real lead + backing vocal tracks summed, SDR dB:

| | lead | backing |
|---|---|---|
| no split (lead = everything) | 3.48 | -0.01 |
| centre vs sides | 3.33 | -0.03 |
| karaoke model (becruily), overlap 8 and 2 | measured on an excerpt, see the next entry | |

The centre/sides baseline does nothing here: this song's backing vocals
are mixed in the centre too. (museval refuses an estimate whose channels
cancel at every sample, which side signals do; the script adds a -120 dB
noise floor.)

**Drum MIDI** (new `drum_eval.py`, MDB Drums, 50 ms window), first 6 of 23
recordings split, 1,630 labelled hits:

| method | F | precision | recall |
|---|---|---|---|
| old: onset detector on the mixed drum stem | 0.32 | 0.38 | 0.28 |
| kit split, gate 30 / floor 40 (first guess) | 0.69 | 0.64 | 0.75 |
| kit split, gate 30 / floor 30 (now the default) | 0.74 | 0.75 | 0.73 |

Held out: tuned on odd tracks (30/30) and scored on even, F 0.84 vs the old
method's 0.47; tuned on even (20/25) and scored on odd, 0.65 vs 0.26. The
old method finds almost no snares (F 0.02) and no toms or cymbals at all.
The part gate stops mattering above 30 dB; the kit floor is what counts.
Drum-kit model at overlap 2 instead of its default 4 (half the time): still running.

### Other tools looked at

- **DeFormer** (Meta FAIR, released this month; CC BY-NC 4.0 weights on
  Hugging Face): 12 stems including strings, wind, keys, pitched
  percussion and sound effects, the parts that all land in "other" today.
  Authors' MoisesDB figures for the larger model are modest on exactly
  those (strings 2.4 dB, keys 1.9, wind 5.0) and its small model needs
  about 140 s per 4 s of audio on a desktop CPU. Worth measuring on
  mintbox as an optional step that splits "other"; the Freesound mix C
  song (violin, alto sax) is the catalog's only string/wind ground truth.
- **SAM Audio** (Meta, December 2025, text-prompted): independent tests put
  it clearly behind dedicated separators for instruments.
- **audio-separator's catalogue**: male/female voice splitters, reverb
  removal, crowd removal, and ensemble presets (+~0.4 dB for 2-3× the time,
  not worth it on a CPU). No strings, wind or brass models.

### Re-running the songs already in the system

13 songs separated with the old 4-stem model were queued for the
`instruments` step (adds guitar and piano, better drums/bass/other). The
first ones finished during the session with six stems and six MIDI tracks
each; the queue was still working through the rest when this was written.

## The models move to a second computer (2026-12-24, evening)

**Why.** By the afternoon the laptop had sat at full CPU for about six
hours: the app's queue plus five measurement runs from the review above
(two karaoke-overlap scorings, a DrumSep overlap run, the paused MDB drum
run and the becruily vocal shootout), all at once on four cores, load
average 22. Everything was stopped. The queue (50 jobs, roughly 2-3 days
of CPU) was paused and the unfinished measurements were abandoned, to be
re-run one at a time. The lesson is now in CLAUDE.md: one heavy model run
at a time on the laptop, long batches elsewhere.

**What changed.** A new optional setting, `SEPARATION_HOST`, makes
`separation.run_model` hand each model run to another computer over SSH.
It copies the input there with rsync, runs the same `audio-separator`
command there (tqdm's progress comes back through the connection and
feeds the same progress parser), and copies the stems back into the local
model folder. Reuse, manifests, MIDI and the database don't know the
difference. Two details mattered:

- **Stopping the remote model.** Killing the local `ssh` doesn't kill
  the remote process; without a terminal it carries on. The remote script
  therefore starts the model in the background and runs `cat` on the
  connection's input. When the connection closes (Cancel, musicmod
  stopped, the laptop gone), `cat` ends and kills the model. Tested
  both Cancel and killing the server mid-run: nothing was left running
  on the other machine.
- **An unreachable computer must not fail the queue.** If it did, a
  switched-off machine would turn 50 queued jobs into 50 errors in a
  minute. `HostUnavailable` (ssh exit 255, an rsync network error, the
  folder or install missing) puts the job back in the queue with a
  "Waiting: …" note, shown in the player's banner, and the worker sleeps
  five minutes before trying again.

**The second computer** is mintbox: an Intel Core i5-6500 (4 cores, no
GPU), 38 GB RAM, Linux Mint 20. Its Python is 3.8, too old for current
PyTorch and audio-separator, and there are no admin rights there. So the
venv was built on a standalone CPython 3.12.16 (python-build-standalone
release 20261215, SHA-256 checked against the release's SHA256SUMS),
unpacked in the home folder. Its first install failed compiling diffq:
standalone Pythons are built with clang and ask for it by name, and
mintbox has only gcc. `install.sh` now falls back to the system compiler
in that case, which also helps anyone using a `uv`-installed Python.

**Speed.** On an 8-second test clip, with model loading included, mintbox
took 5.9× real time for vocals, 8.4× for instruments and 7.9× for the
drum kit. On the first full song ("Ladder", 7.6 minutes, 98 chunks)
BS-Roformer SW ran at about 33 s per chunk, 7.1× real time. The laptop
measured 8.8× when idle (README), and 20-28× that morning under
contention. So mintbox is about a fifth faster than the laptop, not
dramatically. The real gain is that the laptop stays free: during the run
its load average was about 0.5.

**mintbox is someone's everyday desktop.** It turned out to have a person
logged in at its screen, and it is shut down most evenings. So the model
runs there use the lowest CPU priority (`JOB_NICENESS=19`), and the queue
waits overnight. The 49 waiting jobs need about 47 hours of mintbox time
(instruments 5, drum kit 12, lead/backing 30), so about five days at the
hours it is usually on. Most of that is the karaoke model at its default
overlap of 8, which is why its overlap was measured next.

**Karaoke overlap: 2 is as good as 8.** On a 60-second excerpt of A Light
That Never Comes (1:35-2:35, where lead and backing vocals overlap most),
input = the real lead + backing tracks summed, SDR dB:

| | lead | backing | time on mintbox |
|---|---|---|---|
| no split (lead = everything) | 3.23 | 0.00 | |
| centre vs sides | 3.08 | -0.01 | |
| becruily karaoke, overlap 8 (its own default) | 11.97 | 5.62 | 47 min 41 s |
| becruily karaoke, overlap 2 | 12.08 | 5.62 | 12 min 54 s |

Both runs shared mintbox with the queue, so the times are long; the ratio
(3.6×) is what matters. `VOCAL_LAYERS_OVERLAP` now defaults to 2 in
`config.py`. That takes the lead/backing jobs from about 30 hours of
mintbox time to about 8, and the whole queue from about 47 hours to about
25: roughly three days at mintbox's usual hours instead of five. One
excerpt of one song is a thin test; the setting is easy to raise if a
song sounds worse. Result files: `vocal_layers_truth_ov2.json` and
`_ov8.json` in that excerpt's folder (song data, not in the repo).
