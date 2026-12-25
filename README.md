# musicmod

**Take a song apart into its instruments, see each one as editable notes, and
listen to any combination of them — on your own computer, free, with no
cloud service.**

You give musicmod a song file (or a video, or a YouTube link). It uses
open-source AI models to split the recording into separate tracks called
**stems** — up to twelve of them: lead vocals, backing vocals, kick, snare,
toms, hi-hat, ride, crash, bass, guitar, piano, and "everything else". You can
then play the stems back together in perfect sync, mute or solo any of them,
and see each one transcribed into MIDI notes on a piano roll you can edit,
play through a synth, and download.

![The musicmod player: a song separated into stems, each with its waveform and piano roll](docs/images/player.png)

---

**Contents:** [What it can do](#what-it-can-do) ·
[How it works](#how-it-works) · [Install](#install) ·
[Using it](#using-it) · [How long it takes](#how-long-it-takes) ·
[How good the separation is](#how-good-the-separation-is) ·
[Settings](#settings) · [Running it as a service](#running-it-as-a-service) ·
[Project layout](#project-layout) · [Limitations](#limitations) ·
[Further reading](#further-reading) · [License](#license-and-legal-notes)

---

## What it can do

- **Separate a song into stems.** Two specialist models do the main split
  (one for vocals, one for drums/bass/guitar/piano/other), because no single
  model is best at both — this was measured, not guessed (see
  [How good the separation is](#how-good-the-separation-is)).
- **Split stems further.** The drums can be split into kick, snare, toms,
  hi-hat, ride and crash; the vocals into lead and backing vocals. Each is a
  checkbox on upload, or a button on any song you've already separated.
- **Play the stems together, in sync**, with mute, solo and volume per stem.
  Split stems fold away under the stem they came from; unfold them to hear
  the parts instead of the whole.
- **Turn each stem into notes (MIDI).** Pitched stems (vocals, bass, guitar,
  piano, other) are transcribed into notes; drums into hits per drum. Each
  shows as a piano roll under its waveform that you can **edit** (add, move,
  resize, delete, undo), **hear** through a simple synth next to the real
  audio, and **download** as a standard `.mid` file.
- **Download any stem** as a WAV file.
- **Work from video or YouTube.** Upload a video and its audio is extracted
  first; or paste a YouTube link on the Downloads page.
- **Keep working while it runs.** Separation is slow without a graphics card,
  so jobs wait in a queue, run one at a time in the background at low
  priority, and carry on from where they were if the app is restarted.
- **Re-run songs with better models.** When a model is upgraded, songs made
  with the old one are marked, with a button to redo just that step.

Not built yet (the long-term plan in
[`docs/RESEARCH_LOG.md`](docs/RESEARCH_LOG.md)): re-rendering a stem with a
different instrument, a timeline editor (cut, copy, time-stretch across
stems), and exporting a new mix.

## How it works

```mermaid
flowchart LR
    song([Your song]) --> vm[Vocal model]
    song --> im[Instrument model]
    vm --> vocals
    im --> drums & bass & guitar & piano & other
    drums -. optional .-> dk[Drum-kit model] --> kit["kick · snare · toms<br/>hi-hat · ride · crash"]
    vocals -. optional .-> kar[Karaoke model] --> layers["lead vocals<br/>backing vocals"]
    vocals & bass & guitar & piano & other & kit & layers --> tr[Transcription] --> midi([MIDI per stem])
```

1. **Separation.** Each box marked *model* is a neural network trained to
   pull one kind of sound out of a mixed recording. musicmod runs them with
   [python-audio-separator](https://github.com/nomadkaraoke/python-audio-separator),
   which downloads each model the first time it's needed. The two main
   models both read the original song; the optional ones read a stem the
   main models made (the drum-kit model listens only to the drums, the
   karaoke model only to the vocals), which is both faster and more accurate
   than asking them to find a snare in the whole mix.
2. **Transcription.** Each stem is turned into notes by the method that suits
   it: [Basic Pitch](https://github.com/spotify/basic-pitch) (Spotify's
   model) for instruments that play chords, pYIN pitch tracking for single
   melody lines like a voice or a bass, and onset detection for drums —
   which, once the kit is split, simply finds the hits in each drum's own
   stem.
3. **Playback.** The browser decodes every stem once and plays them all from
   one audio clock, so they can't drift apart.

Everything runs on your computer. Nothing is uploaded anywhere, and no
account or paid service is involved.

The technical tour — the job queue, the database, what each file does — is
in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## Install

### What you need

| | |
|---|---|
| **Operating system** | Linux or macOS. On Windows, use [WSL 2](https://learn.microsoft.com/windows/wsl/install) (a Linux environment inside Windows). Developed and tested on Ubuntu 24.04. |
| **Python** | 3.10 or newer (tested on 3.12). |
| **ffmpeg** | The standard audio/video tool. `sudo apt install ffmpeg` (Ubuntu/Debian), `brew install ffmpeg` (macOS). |
| **C compiler** | Needed to build one dependency during install. `sudo apt install build-essential python3-dev` (Ubuntu/Debian), `xcode-select --install` (macOS). The install script checks and tells you. |
| **Memory** | 8 GB RAM at least; 16 GB is comfortable. |
| **Disk** | About 6 GB for the program and its AI models, plus roughly 0.5–1 GB per separated song (stems are uncompressed WAV). |
| **Node.js** | Optional, only for the YouTube downloader: with it, yt-dlp can solve YouTube's JavaScript checks and offer every format. |
| **Graphics card** | Not needed. An NVIDIA card makes separation many times faster (see [How long it takes](#how-long-it-takes)). |

### Steps

```bash
git clone https://github.com/swilsonmc/musicmod.git
cd musicmod
./scripts/install.sh
```

The install script creates a private Python environment in `./venv` and
installs everything into it; nothing outside the folder is touched. It takes
a few minutes and uses about 1.7 GB of disk. Add `--gpu` if you have an NVIDIA
graphics card with its drivers installed. (If you'd rather do it by hand, the
script is short and every step is commented.)

### Start it

```bash
venv/bin/python -m app
```

Then open **http://127.0.0.1:8000/** in your browser. Stop it with Ctrl+C in
that terminal. It only accepts connections from your own computer.

The **first** song you separate also downloads the AI models (about 3 GB,
once), so it starts a few minutes later than the ones after it.

That's all the setup there is: with no settings file, musicmod keeps its
files in `./storage` and its database in a single file there. See
[Settings](#settings) to change that.

## Using it

1. **Upload a song** with the button at the top, or drag a file anywhere onto
   the page. Most audio formats work (WAV, FLAC, MP3, OGG, M4A…); a video
   file has its audio extracted first. Tick **Drum kit** and/or **Lead &
   backing vocals** first if you want those extra splits.
2. **Wait.** The page shows which model is running and how far it's got; a
   yellow bar at the top shows the queue. You can close the page — work
   continues — and come back. See [How long it takes](#how-long-it-takes).
3. **Listen.** When it's done, the player shows one row per stem: waveform,
   **Mute**, **Solo**, volume, and download links. **Play all** (or the space
   bar) plays everything in sync; click any waveform to jump there. A stem
   that has been split has a **▸ parts** button: unfold it to hear and see
   its parts instead.
4. **Look at the notes.** Under each transcribed stem is a piano roll. Click
   empty space to add a note, drag to move or resize, Ctrl+drag to select
   several, Delete to remove, Ctrl+Z to undo. **Save** keeps your edits;
   **Synth** plays the notes alongside the real audio so you can judge them;
   **MIDI ↓** downloads them.
5. **More stems later.** The *Separation steps* list at the top of a song
   shows what has been done to it and offers the rest — for example, split
   the drum kit of a song you separated without it, or re-run a step after a
   model upgrade.

Other pages: **Archive** lists every song with timings; **Downloads** takes
a YouTube link, fetches it with [yt-dlp](https://github.com/yt-dlp/yt-dlp),
and lets you send the audio to separation.

### From the command line

```bash
venv/bin/python -m app.cli songs           # every song, and the state of each step
venv/bin/python -m app.cli queue           # what's running and waiting, and measured speeds
venv/bin/python -m app.cli steps           # the steps and the model each one uses
venv/bin/python -m app.cli queue-missing   # queue every missing or outdated step for every song
venv/bin/python -m app.cli queue-missing drum_kit   # ...or just one kind
```

Run these from the musicmod folder. Queued work is done by the running app,
one job at a time (start it first); queueing the same step twice is
harmless.

## How long it takes

Separation is heavy number-crunching. Measured on the development laptop,
a 2014 quad-core Intel Core i7-4910MQ with no usable graphics card, as
minutes of work per minute of music:

| Step | Model | Time per minute of song |
|---|---|---|
| Vocals | Mel-Band Roformer (Kim) | ≈ 3.2 min |
| Drums, bass, guitar, piano, other | BS-Roformer SW | ≈ 8.8 min |
| **Basic separation, total** | | **≈ 12 min** (a 4-minute song: about 50 minutes) |
| Drum kit (on by default) | MDX23C DrumSep | ≈ 10 min |
| Lead & backing vocals (optional) | Mel-Band Roformer karaoke | ≈ 7 min (see [MODELS.md](docs/MODELS.md#lead-and-backing-vocals)) |
| Transcription to MIDI | | well under a minute |

So a 4-minute song with the default settings (basic separation plus the
drum kit) takes about an hour and a half on that laptop; a recent desktop
processor should be several times faster (not measured here). Untick **Drum kit** when uploading, or
set `AUTO_EXTRA_STEPS=` (empty), to skip the drum split: the drum MIDI then
comes from a rougher method (see [MODELS.md](docs/MODELS.md#drum-kit)).

The app measures every run and uses those timings to show an estimate next
to each step's button. With a recent NVIDIA graphics card the same work takes
seconds to a couple of minutes per song. If you have a faster or idle
computer elsewhere, musicmod can run the models there instead: see
[Running the models on another computer](#running-the-models-on-another-computer).

## How good the separation is

Most separation tools are compared by ear. musicmod's models were chosen by
measuring them: [`stem-shootout/`](stem-shootout/) runs candidate models on
songs whose artists released the **real original stems** (for remix
contests, or under Creative Commons), and scores how close each model's
output is to the real thing, using **SDR** (signal-to-distortion ratio, in
decibels — the standard score in separation research; higher is better,
every +3 dB is roughly half the leftover error, and 10 dB or more sounds
clean).

Average SDR across the test songs where each model was scored (dB):

| Stem | Model musicmod uses | SDR | Runner-up | SDR |
|---|---|---|---|---|
| Vocals | Mel-Band Roformer (Kim) | **12.0** ¹ | Mel-Band Roformer duality v2 | 11.6 |
| Drums | BS-Roformer SW | **18.3** | Demucs v4 6-stem | 13.9 |
| Bass | BS-Roformer SW | **15.5** | Demucs v4 6-stem | 12.1 |
| Guitar | BS-Roformer SW | **11.4** | Demucs v4 6-stem | 5.0 |
| Piano | BS-Roformer SW | **9.4** | Demucs v4 6-stem | 3.1 |

¹ Vocals: on A Light That Never Comes, the one test song whose audio was
on hand when the vocal model was last changed; on 11 songs of the MUSDB18
benchmark the two vocal models tie (median 12.6). Kim's runs in half the time.

(BS-Roformer SW's averages were measured when it ran through a separate
program. musicmod now runs it through audio-separator, which scored higher
on 5 of 6 stems on the one song measured both ways.)

The full tables, the songs, and what didn't work are in
[`docs/MODELS.md`](docs/MODELS.md) and
[`stem-shootout/LEADERBOARD.md`](stem-shootout/LEADERBOARD.md).

## Settings

Everything is optional. To change something, copy `.env.example` to `.env`
in the project folder and edit it; [`.env.example`](.env.example) explains
every setting. The ones people most often want:

| Setting | Default | What it does |
|---|---|---|
| `STORAGE_ROOT` | `./storage` | Where uploads, stems, MIDI and the database go. |
| `MUSICMOD_MODEL_DIR` | `./storage/models` | Where the downloaded AI models (≈3 GB) are kept. |
| `MYSQL_HOST` (+ `MYSQL_DATABASE`, `MYSQL_USER`, `MYSQL_PASSWORD`) | not set → SQLite | Use a MySQL/MariaDB database instead of the built-in SQLite file. |
| `AUTO_EXTRA_STEPS` | `drum_kit` | Extra splits every upload gets without asking: `drum_kit`, `vocal_layers`, both (comma-separated), or empty for none. |
| `VOCAL_MODEL`, `INSTRUMENTAL_MODEL`, `DRUM_KIT_MODEL`, `VOCAL_LAYERS_MODEL` | see [`docs/MODELS.md`](docs/MODELS.md) | Which model does each step. Any name from `venv/bin/audio-separator --list_models`. |
| `DRUM_KIT_OVERLAP`, `VOCAL_LAYERS_OVERLAP` | model's own (4), `2` | How many overlapping windows the drum-kit and karaoke models average; run time grows in proportion. See [`docs/MODELS.md`](docs/MODELS.md). |
| `JOB_NICENESS` | `10` | How politely separation shares the CPU (0 = normal priority, 19 = lowest). |
| `SEPARATION_HOST` (+ `SEPARATION_HOST_DIR`) | not set → this computer | Run the AI models on another computer over SSH; see below. |

The settings file can live elsewhere (handy when the project folder is a
public git checkout): put its path in the environment variable
`MUSICMOD_ENV_FILE`.

## Running it as a service

On Linux you can have musicmod run in the background instead of in a
terminal window:

```bash
deploy/install-user-services.sh              # then: systemctl --user start musicmod
deploy/install-user-services.sh --at-login   # ...or start it every time you log in
```

This sets up a systemd *user* service: it runs as you, needs no
administrator rights, and its output goes to `storage/logs/server.log`.
`--help` lists the other options.

## Running the models on another computer

The AI models are the slow part, and they don't have to run on the computer
you use musicmod on. If you have another Linux or macOS machine you can reach
with SSH (a desktop in the next room, a home server, a machine with an NVIDIA
card), musicmod can hand every model run to it:

- This computer keeps the queue, the database, the player and the MIDI step
  (a few minutes a song), so it stays quiet while songs are separated.
- For each model run it copies the input audio to the other computer, runs
  the same model there, and copies the stems back. Progress shows in the
  player as usual, and Cancel works.
- If the other computer is switched off or can't be reached, jobs wait in the
  queue and musicmod tries again every five minutes. Nothing fails, and work
  already finished is kept.

Setting it up, once:

1. **On the other computer**, install musicmod as in [Install](#install)
   (`git clone` and `./scripts/install.sh`, with `--gpu` if it has an NVIDIA
   card). It never needs starting there and needs no settings. Both
   computers need `rsync` (most Linux systems and macOS have it).
2. **On this computer**, check that `ssh <name>` logs in to the other one
   *without asking for a password*, i.e. with an SSH key; musicmod runs SSH in
   the background, with nobody there to type one. A `Host` entry in
   `~/.ssh/config` lets you give the other computer a short name.
3. **Add to this computer's settings file** (see [Settings](#settings)), then
   restart musicmod:
   ```bash
   SEPARATION_HOST=desktop        # the name you use with ssh
   SEPARATION_HOST_DIR=musicmod   # its musicmod folder, relative to its home folder
   ```

Each model is downloaded on the other computer the first time it's used,
into its `storage/models` folder. To skip those downloads, copy the files
from this computer's `storage/models` there.

## Project layout

```
app/                    the web app
  main.py                 web server: pages and the JSON API the browser uses
  jobs.py                 the job queue and the background worker that runs it
  separation.py           the separation steps and how each model is run
  transcription.py        stems → MIDI (Basic Pitch, pYIN)
  drum_transcription.py   drums → MIDI (per kit piece, or a fallback for unsplit drums)
  youtube.py              YouTube downloads and audio extraction (yt-dlp, ffmpeg)
  db.py, config.py        database (SQLite or MySQL) and settings
  cli.py                  the command-line tools above
  static/                 the browser side: player, piano roll, waveform, audio engine
stem-shootout/          the measurement harness that chose the models (its own README)
docs/                   architecture, model choices, research log, screenshots
deploy/                 the optional systemd service
scripts/install.sh      one-time setup
tests/                  quick checks that run the real code on synthetic audio
```

## Limitations

Honest expectations, so nothing comes as a surprise:

- **It's slow without a graphics card**: about an hour for a typical song on
  a laptop CPU, more with the extra splits.
- **Separation isn't perfect.** Expect some bleed — a little cymbal in the
  vocals, a little voice in the guitar — especially on dense mixes. Guitar
  and piano are the hardest; anything that isn't drums, bass, vocals, guitar
  or piano (strings, synths, horns) lands in "other".
- **Transcription is a starting point, not sheet music.** It works best on
  clean, exposed parts; chords in a busy "other" stem come out messy. Notes
  are in real time, not snapped to bars and beats.
- **Lead vs backing vocals** works when the backing vocals are clearly
  separate voices; doubled or tightly stacked harmonies are hard to pull
  apart.

## Further reading

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — how the code fits together.
- [`docs/MODELS.md`](docs/MODELS.md) — which models, why, and how to try others.
- [`stem-shootout/README.md`](stem-shootout/README.md) — how models are measured, and how to add a test song.
- [`CONTRIBUTING.md`](CONTRIBUTING.md) — working on the code.
- [`docs/RESEARCH_LOG.md`](docs/RESEARCH_LOG.md) — the project's full history and design reasoning, in order.

## License and legal notes

The code in this repository is under the [MIT License](LICENSE).

That covers the code only. No audio is included in this repository, and
nothing here grants rights to anyone's music. Separating a song you own for
your own listening, practice or study is the intended use; publishing
separated stems of someone else's recording, or using them in a release,
needs the rights holder's permission. The AI models are made by other people
and downloaded from their authors on first use; each has its own license,
and some allow only non-commercial use. The test songs referenced by the
stem shootout remain under their own licenses, noted per song in
`stem-shootout/data/songs/*/config.json`.
