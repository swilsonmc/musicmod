# musicmod — notes for coding agents on the maintainer's machine

Read automatically by Claude Code for any session working in this folder, in
addition to `/var/www/CLAUDE.md` (the machine-wide file, not in this repo).
**Someone setting musicmod up on their own computer should read
[`README.md`](README.md) instead**: nothing here is needed for that.

How the code works is in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md),
model choices in [`docs/MODELS.md`](docs/MODELS.md), the history and reasoning
in [`docs/RESEARCH_LOG.md`](docs/RESEARCH_LOG.md). This file only records facts
about *this* machine that the code can't tell you.

## Layout on this machine

This repo (`/var/www/musicmod`) is **public on GitHub** and holds code only.
Settings, uploads, generated audio/MIDI, models, datasets and backups live
outside it, at `/var/www/projects/musicmod/` (not a git repo, never pushed):

```
/var/www/musicmod/              this repo — code, public
/var/www/projects/musicmod/
├── .env                        settings + MySQL password, mode 0600 (variable names: .env.example)
├── control/                    start/stop request file written by the dashboard
├── storage/                    STORAGE_ROOT
│   ├── uploads/ stems/ midi/ downloads/
│   ├── models/                 downloaded model weights (~3.7 GB)
│   └── logs/server.log         everything the server and audio-separator print
├── datasets/mdb_drums/         MDB Drums (CC BY-NC-SA 4.0), drum-transcription ground truth
├── tools/                      research-only venvs (keep them here, never in /tmp)
└── backups/                    mysqldump output — see /var/www/CLAUDE.md "Backups"
```

The app finds `.env` through `MUSICMOD_ENV_FILE`, which the installed
systemd unit sets. A one-off command outside the service must set it too, or
it silently gets the defaults (an empty SQLite database inside the repo):

```bash
MUSICMOD_ENV_FILE=/var/www/projects/musicmod/.env venv/bin/python -m app.cli songs    # or: queue, steps, queue-missing
```

Stems, test songs and model files are **excluded from the daily backup**
(see `/var/www/CLAUDE.md`); uploads, MIDI, the database and datasets are in it.

## Hardware

Lenovo ThinkPad W541: Intel Core i7-4910MQ (4 cores / 8 threads, AVX2),
27 GB RAM, 2 GB swap, **a spinning hard disk** (slow under parallel IO —
loading a 1.7 GB model can take minutes while another job runs). Its NVIDIA
Quadro K2100M is a Kepler card that current PyTorch no longer supports, so
everything runs on the CPU. Two heavy models at once roughly halve each
one's speed and fill the swap. Measured speeds are in README.md, "How long it
takes"; the app records every run in the `model_runs` table.

**Since 24 Dec 2026 the app's models run on `mintbox`, not here** (next
section). Before that the laptop sat at full CPU for hours, with the queue
and five shootout runs going at once, until everything had to be stopped.
Rule: at most one heavy model run on this laptop at a time, and long batches
(shootout measurements, re-running many songs) go to mintbox.

## Models run on mintbox

Decided 24 Dec 2026. The project `.env` has
`SEPARATION_HOST=mintbox` and `SEPARATION_HOST_DIR=projects/musicmod`. The
laptop keeps the database, queue, player and MIDI step; every model run is
copied to mintbox, run there over SSH and copied back (`app/separation.py`,
"Running the model on another computer").

- **mintbox**: Intel Core i5-6500 (4 cores, no usable GPU), 38 GB RAM, Linux
  Mint 20 with Python 3.8 only, and no admin rights there. About as fast
  as the laptop per job; the point is that the laptop stays free.
- **Its install**: `~/projects/musicmod`, a clone of GitHub `main`. Only its
  `venv/` and `storage/models/` are used, never its code or a server. The
  venv is built with a standalone Python 3.12 (python-build-standalone
  20261215, SHA-256 checked) in `~/projects/_tools/python-3.12`. To update
  it: `ssh mintbox 'cd ~/projects/musicmod && git pull -q && PYTHON=~/projects/_tools/python-3.12/bin/python3 ./scripts/install.sh'`.
- **Models** there were copied from this laptop's `storage/models`; a model
  that's missing is downloaded there on first use. Each run's files sit in
  `storage/remote-runs/<hash>/` there and are deleted when the stems are
  back.
- **mintbox is someone's everyday desktop**: a person is usually logged in
  at its screen, and it is shut down most evenings (around 21:00) and
  started again late morning. So the project `.env` sets `JOB_NICENESS=19`
  (lowest CPU priority, used for the remote model runs too): whatever that
  person is doing comes first. Don't raise it, and don't start anything else
  heavy there while they're using it.
- **When mintbox is off** (overnight, or anytime; it is also the backup
  target), jobs wait in the queue with "Waiting: can't reach mintbox…" and
  the worker tries again every 5 minutes. Nothing fails, but a model run cut
  off by a shutdown starts over (up to about an hour lost).
- **Shootout measurements** go to mintbox too, one at a time, from its own
  checkout; copy the song data across first (`stem-shootout/data` is in git
  but the audio isn't).

## Python environment

Own venv at `venv/` (git-ignored; not one of the shared venvs in
`/var/www/CLAUDE.md`). Create or update it with `scripts/install.sh`, which
installs the CPU build of PyTorch first and basic-pitch with `--no-deps`
(why: comments in that script and in `requirements.txt`).

**Don't try `madmom` or `omnizart` for drum transcription**: both dead ends
on Python 3.12 (removed numpy APIs; a TensorFlow with no 3.12 build). Story in
the research log, Phase 3 addendum. Drum MIDI comes from the drum-kit split
instead (`app/drum_transcription.py`, measured in
`stem-shootout/drums/README.md`).

## Database

MySQL database `musicmod_dev`, user `musicmod_app` (credentials in `.env`).
The code also runs on SQLite, which is what a fresh clone uses.

MySQL 8.0 here rejects `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`, so
`app/db.py` adds later columns by ignoring the "duplicate column" error.
Follow that pattern for new columns, and dump the database first
(`/var/www/CLAUDE.md`, "Backups").

## Running the server

FastAPI on `http://127.0.0.1:8000`, run by the systemd **user** service
`musicmod.service` (as swilsonmc; not Apache, no PHP). Its unit is generated
from `deploy/*.in`; after changing anything in `deploy/`, regenerate it with:

```bash
deploy/install-user-services.sh --env-file /var/www/projects/musicmod/.env --control-dir /var/www/projects/musicmod/control
```

- It never starts at boot or login (Scott starts it when he wants it), from
  the `/var/www` dashboard's musicmod card or `systemctl --user start musicmod`.
- The dashboard runs as www-data, which can't manage a user service, so it
  writes `start`/`stop` into `control/request`; `musicmod-control.path` sees
  the write and runs `deploy/musicmod-control.sh`, which calls systemctl.
- **After changing app code: `systemctl --user restart musicmod`.** Never
  also launch uvicorn on port 8000 by hand; it would fight the service. For a
  test copy use another port, a scratch `STORAGE_ROOT` and
  `MUSICMOD_ENV_FILE=/dev/null` (SQLite).
- Restarting is safe for the job queue: jobs live in the database, and an
  interrupted one is re-queued at startup. But the model that was running
  starts that step over, which can be an hour of CPU. Check what's running
  first: `curl -s 127.0.0.1:8000/api/jobs`.
- Linger is on for swilsonmc, so the service keeps running after logout; it
  stops only on Stop, a restart or shutdown, and resumes queued work at the
  next start.
- Logs: `projects/musicmod/storage/logs/server.log` (append-only).

## YouTube downloads

`app/youtube.py` runs yt-dlp as `venv/bin/python -m yt_dlp`, upgrading it
first on every download (YouTube breaks old versions often). There is an
unrelated, older `/usr/bin/yt-dlp` from apt; it is never used. The system's
Node (`/usr/bin/node`) solves YouTube's JavaScript challenges via
`--js-runtimes`; without Node, some formats are missing.
