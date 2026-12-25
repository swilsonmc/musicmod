# How musicmod works

A tour of the code for someone who wants to change it. For installing and
using musicmod, see the [README](../README.md); for why each AI model was
chosen, [MODELS.md](MODELS.md).

```
browser (app/static/*.js)  ──HTTP──►  web server (app/main.py)  ──►  database (app/db.py)
                                              │                         ▲
                                              ▼ queues jobs             │ progress, results
                                      job worker thread (app/jobs.py) ──┘
                                              │
                         ┌────────────────────┼─────────────────────────┐
                         ▼                    ▼                         ▼
              separation steps        transcription to MIDI        YouTube / video
           (app/separation.py →     (app/transcription.py,        (app/youtube.py →
          audio-separator program)   app/drum_transcription.py)     yt-dlp, ffmpeg)
```

Everything is one Python process (FastAPI, served by uvicorn). The heavy work
runs in one background thread inside it, one job at a time, and each AI
model runs as a separate `audio-separator` program that the thread starts and
watches.

## A song's journey

1. **Upload** (`POST /api/uploads`). The file is saved as
   `storage/uploads/<random id>/original.<ext>`, its length is read with
   `ffprobe`, and two rows are written: one in `uploads` (the song) and one in
   `jobs` (kind `separate`, with the extra splits that were ticked in its
   `params`). A video goes through `app/youtube.py` first to pull out its
   audio, then joins the same path.
2. **The worker picks it up** (`jobs._work_forever`). It claims the oldest
   queued job by flipping its status to `running` with a conditional UPDATE,
   so a job can't run twice.
3. **The two base steps run** (`jobs._do_separate` → `separation.run_step`):
   *vocals* and *instruments*, each one model run over the original file.
   While a model runs, its progress bar (audio-separator prints one) is
   parsed into the job's and the song's `progress` column, which the page
   polls every few seconds.
4. **The stems are recorded** in the `stems` table (`jobs._save_step_stems`):
   one row per stem with its file path, the step and model that made it, and
   the stem it was split from (`parent_stem`, empty for base stems).
5. **Transcription** turns every pitched stem into a `.mid` file under
   `storage/midi/<id>/` and a row in `midi_tracks`. This takes seconds.
6. **The song is marked done**, and each extra split that was asked for is
   queued as its own job (kind `step`).
7. **An extra split** (`jobs._do_step`) runs its model on a stem instead of
   on the song (the drum-kit model reads `drums`; the karaoke model reads
   `vocals`), saves the new stems as children of that stem, and transcribes
   them. After a drum-kit split the drums' MIDI is rebuilt from the kit
   pieces, which is far more reliable than guessing from the mixed drums.

## Separation steps

Defined in `app/separation.py` as `STEPS`; each names its input, the setting
that holds its model, and how the model's output files map to stem names.

| Step | Reads | Model setting | Makes |
|---|---|---|---|
| `vocals` | the song | `VOCAL_MODEL` | vocals |
| `instruments` | the song | `INSTRUMENTAL_MODEL` | drums, bass, guitar, piano, other |
| `drum_kit` (optional) | drums | `DRUM_KIT_MODEL` | kick, snare, toms, hihat, ride, crash |
| `vocal_layers` (optional) | vocals | `VOCAL_LAYERS_MODEL` | lead_vocals, backing_vocals |

Model output files are named by audio-separator after the model's own labels
(`song_(Vocals)_model.wav`). `stem-shootout/scripts/separate.py`
`canonicalize_outputs()` turns those into fixed names (`vocals.wav`,
`kick.wav`…) and writes a `manifest.json`; the app imports that same file,
so the code that is measured in the shootout is the code that runs in the app.

**Where outputs go.** Base steps write to `storage/stems/<id>/<model>/`;
splits to `storage/stems/<id>/<step>/<model>/`. A model's folder also holds
`source.json`, recording which input file (path, size, modification time)
and model produced it.

**Reuse and resume.** Before running a model, `separation.run_model` checks
that folder: if `source.json` matches the current input and model and the
outputs are there, it reuses them instead of running again. That is what
makes Retry and restarts cheap — only the step that was interrupted runs
again — and what makes re-running a song after a model change touch only the
steps whose model changed.

**On another computer** (`SEPARATION_HOST` set). `run_model` does the reuse
check here as usual. Then it checks the other computer answers over SSH and
has an install (`check_host`), copies the input there with `rsync` into
`storage/remote-runs/<hash of the local model folder>/in/`, and runs the same
`audio-separator` command there through `ssh`. That command's output, tqdm
progress included, comes back through the connection exactly as a local
process's would. The stems are then copied back into the local model folder,
and from there on nothing differs from a local run. The remote command runs
the model in the background and watches the connection's input: when the
connection closes (Cancel, musicmod stopped, network gone), it stops the
model rather than leave it running unseen. A connection failure (ssh exit
code 255, an rsync network error, the folder or install missing) raises
`HostUnavailable`, which the worker treats as "wait", not "fail" (below).

**Outdated steps.** `jobs.step_states` compares the model recorded on each
stem with the model each step is set to use now (`config.MODEL_ALIASES`
lists old names for the same model). A mismatch shows in the player as
"made with an older model", with a button to re-run that step. Re-running a
step whose stem had been split (new drums, say) deletes the rows of the old
split, because it was made from audio that no longer exists, and queues the
split again.

## The job queue

All in `app/jobs.py`, stored in the `jobs` table so nothing is lost when the
app stops.

- **Kinds:** `separate` (base steps, transcription, then queue extras),
  `step` (one separation step), `transcribe` (redo MIDI only).
- **Statuses:** `queued` → `running` → `done`, `error` or `cancelled`.
  `enqueue()` won't add a job identical to one already waiting or running.
- **Cancel** (`DELETE /api/jobs/{id}`): a queued job is simply marked
  cancelled; a running one has its `audio-separator` process killed.
- **After a restart** (`recover_after_restart`, at startup): jobs that were
  `running` are put back to `queued` and run again, reusing any model that had
  already finished.
- **Other computer unreachable:** a job that raises `HostUnavailable` goes
  back to `queued` with a "Waiting: …" note (shown in the player's queue
  banner), and the worker sleeps `SEPARATION_HOST_RETRY_SECONDS` (default 300)
  before trying again. Otherwise one switched-off computer would fail the
  whole queue, job by job.
- **Priority:** model processes run at a lower CPU priority
  (`JOB_NICENESS`, default 10), so the computer stays responsive.
- **Time estimates:** every model run's duration and the song's length go in
  `model_runs`; `speed_estimates()` takes the median seconds-of-work per
  second-of-music for each model, which the player shows next to each button.

## Transcription

`app/transcription.py` picks a method per stem (`METHOD_BY_STEM`):

| Stems | Method |
|---|---|
| vocals, lead_vocals, bass | pYIN pitch tracking (librosa): follows one melody line |
| guitar, piano, other, backing_vocals | Basic Pitch (Spotify), via its bundled ONNX model: handles chords |
| drums, kit split | each kit piece's stem → onsets → one General MIDI drum note per hit (`drum_transcription.transcribe_drum_parts`) |
| drums, no kit split | onset detection plus a frequency-band guess at kick / snare / hi-hat (`drum_transcription.transcribe_drums`) |

Re-transcribing keeps the previous `.mid` in `storage/midi/<id>/previous/`,
so hand edits saved from the piano roll aren't silently lost.

## The database

SQLite by default (`storage/musicmod.db`), MySQL when `MYSQL_HOST` is set.
`app/db.py` hides the difference (query placeholders, auto-increment, date types) and
creates or extends the tables at startup; adding a column means adding it to
`ADD_COLUMNS` there. File paths are stored relative to `STORAGE_ROOT`, so the
storage folder can be moved by changing one setting.

| Table | One row per |
|---|---|
| `uploads` | song: file name, length, status/progress/error of its separation and of its transcription, timestamps |
| `stems` | stem of a song: name, file, the step and model that made it, its parent stem |
| `midi_tracks` | transcribed stem: `.mid` file, method, note count |
| `jobs` | queued/running/finished job: kind, step, parameters, status, progress, error |
| `model_runs` | finished model run: model, seconds taken, seconds of audio (for estimates) |
| `downloads` | YouTube download or uploaded video: URL, files, status |

## The web API

All JSON unless noted. The pages are plain HTML in `app/static/`.

| Endpoint | What it does |
|---|---|
| `POST /api/uploads` | upload a file (form fields `file`, optional `extras`: `drum_kit,vocal_layers` or `none`) |
| `GET /api/uploads` | every song with its status |
| `GET /api/uploads/{id}` | one song: stems (with labels and parents), MIDI, and `steps` (each step's state) |
| `POST /api/uploads/{id}/retry` | re-queue a failed separation |
| `POST /api/uploads/{id}/steps/{step}` | run one step on a separated song (an extra split, or a base step with a newer model) |
| `POST /api/uploads/{id}/transcribe` | redo the MIDI |
| `GET /api/uploads/{id}/stems/{stem}` | the stem's WAV (`?download=1` to save it under the song's name) |
| `GET /api/uploads/{id}/midi/{stem}` | the stem's `.mid` file |
| `GET`/`PUT /api/uploads/{id}/midi/{stem}/notes` | the notes as `[pitch, start, end, velocity]` lists, for the piano roll; PUT saves edits |
| `GET /api/uploads/{id}/drum-sample/{pitch}` | a short clip of one real drum hit (General MIDI note number) for the drum synth |
| `GET /api/uploads/{id}/original` | the uploaded file |
| `GET /api/steps` | the steps, their models, and which extras are on by default |
| `GET /api/jobs` | the queue (`?include_finished=true` for history) and measured model speeds |
| `DELETE /api/jobs/{id}` | cancel a job |
| `/api/downloads…` | YouTube downloads and video audio extraction (Downloads page) |

FastAPI also serves interactive API documentation at
`http://127.0.0.1:8000/docs` while the app runs.

## The browser side

Plain JavaScript files, no build step, no external libraries.

| File | Does |
|---|---|
| `player.js` | the main page: upload form, song list, queue banner, the player with one track per stem, the steps panel |
| `audioengine.js` | decodes every stem once and plays them all from one `AudioContext` clock, so they stay sample-aligned; mute/solo/volume; "hidden" stems (a split stem's parent while its parts play) |
| `waveform.js` | draws a waveform on a canvas from the engine's decoded audio; click to seek |
| `pianoroll.js` | the editable piano roll, and the simple synth that plays notes (real drum samples where available) |
| `format.js` | time, size and progress formatting; note and drum names |
| `archive.js`, `downloads.js` | the Archive and Downloads pages |

## The stem shootout

[`stem-shootout/`](../stem-shootout/) is a separate command-line harness, not
part of the running app: it runs candidate models on songs with real
released stems and scores them with museval. Its README explains it; the
results feed [MODELS.md](MODELS.md). `stem-shootout/scripts/drum_eval.py`
does the same for drum transcription, against the MDB Drums dataset.
