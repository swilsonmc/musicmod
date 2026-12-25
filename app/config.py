"""Settings, read once at startup from environment variables.

Every value has a default that works for a fresh clone, so a new user only
has to create a `.env` file (copy `.env.example`) if they want to change
something. See README.md, "Configuration".

Where the `.env` file is looked for, in order:
  1. the path in the MUSICMOD_ENV_FILE environment variable, if set
  2. `.env` in the repository root
Keeping secrets outside the repository (option 1) is recommended when the
repository is public; the systemd unit in deploy/ sets MUSICMOD_ENV_FILE.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent

ENV_FILE = Path(os.environ.get("MUSICMOD_ENV_FILE") or REPO_ROOT / ".env")
load_dotenv(ENV_FILE)


def _path(name: str, default: Path) -> Path:
    """A path setting. A relative one counts from the project folder, not
    from wherever the app happened to be started."""
    value = os.environ.get(name, "").strip()
    if not value:
        return default
    path = Path(value).expanduser()
    return path if path.is_absolute() else REPO_ROOT / path


# --- Where files go -------------------------------------------------------
# Uploads, separated stems, MIDI and downloads. The database stores paths
# relative to this, so the whole folder can be moved by changing one setting.
STORAGE_ROOT = _path("STORAGE_ROOT", REPO_ROOT / "storage")
UPLOADS_DIR = STORAGE_ROOT / "uploads"
STEMS_DIR = STORAGE_ROOT / "stems"
MIDI_DIR = STORAGE_ROOT / "midi"
DOWNLOADS_DIR = STORAGE_ROOT / "downloads"
LOGS_DIR = STORAGE_ROOT / "logs"
# Downloaded AI model weights (several GB). audio-separator's own default is
# /tmp, which a reboot wipes — a silent multi-GB re-download every time.
MODELS_DIR = _path("MUSICMOD_MODEL_DIR", STORAGE_ROOT / "models")

# --- Database ---------------------------------------------------------------
# MySQL if MYSQL_HOST is set, otherwise a single SQLite file in STORAGE_ROOT
# (nothing to install or configure — the easy option for a personal setup).
MYSQL_HOST = os.environ.get("MYSQL_HOST", "").strip()
MYSQL_DATABASE = os.environ.get("MYSQL_DATABASE", "musicmod")
MYSQL_USER = os.environ.get("MYSQL_USER", "musicmod")
MYSQL_PASSWORD = os.environ.get("MYSQL_PASSWORD", "")
SQLITE_PATH = _path("SQLITE_PATH", STORAGE_ROOT / "musicmod.db")

STEM_SHOOTOUT_SCRIPTS = REPO_ROOT / "stem-shootout" / "scripts"

# --- Which AI models do the separating --------------------------------------
# Each choice is backed by a measurement against real ground-truth stems —
# see docs/MODELS.md for the numbers and stem-shootout/ for how they were
# measured. All four run through audio-separator, on CPU or GPU.

# Vocals. A dedicated vocal model beats the vocals output of any
# all-in-one model. Kimberley Jensen's Mel-Band Roformer replaced duality v2
# in December 2026: as good or better on 12 songs, in half the time.
VOCAL_MODEL = os.environ.get("VOCAL_MODEL", "vocals_mel_band_roformer.ckpt")

# Drums, bass, guitar, piano and "other" in one pass. BS-Roformer-SW beat
# htdemucs_6s on 17 of 18 guitar/piano/other comparisons, and turned piano
# from silent into usable.
INSTRUMENTAL_MODEL = os.environ.get("INSTRUMENTAL_MODEL", "BS-Roformer-SW.ckpt")

# Optional extra splits (see separation.STEPS). Run on a stem the steps
# above already produced, so they only cost extra time when asked for.
DRUM_KIT_MODEL = os.environ.get("DRUM_KIT_MODEL", "MDX23C-DrumSep-aufr33-jarredou.ckpt")
VOCAL_LAYERS_MODEL = os.environ.get("VOCAL_LAYERS_MODEL", "mel_band_roformer_karaoke_becruily.ckpt")

# How many overlapping windows a model looks at each moment through
# (2-50; empty = the model's own setting: 4 for the drum-kit model, 8 for
# the karaoke model). Its run time grows in proportion. The karaoke model
# scored the same at 2 as at its own 8 while taking a quarter of the time
# (docs/MODELS.md), so 2 is the default here.
DRUM_KIT_OVERLAP = os.environ.get("DRUM_KIT_OVERLAP", "").strip()
VOCAL_LAYERS_OVERLAP = os.environ.get("VOCAL_LAYERS_OVERLAP", "2").strip()

# Extra splits every new upload gets automatically, comma-separated step
# names ("drum_kit", "vocal_layers"). The rest are a button per song.
AUTO_EXTRA_STEPS = [
    s.strip() for s in os.environ.get("AUTO_EXTRA_STEPS", "drum_kit").split(",") if s.strip()
]

# Older names for the same model, so songs separated before a rename aren't
# reported as needing an upgrade. bs_roformer_sw was the same checkpoint run
# through the separate bs-roformer-infer tool, before audio-separator
# shipped it (0.49).
MODEL_ALIASES = {"bs_roformer_sw": "BS-Roformer-SW.ckpt"}

# --- Running jobs -------------------------------------------------------------
# Separation runs at lower CPU priority than everything else, so the computer
# stays usable while a song takes an hour. 0 = normal priority, 19 = lowest.
JOB_NICENESS = int(os.environ.get("JOB_NICENESS", "10"))

# Run the AI models on another computer (optional; empty = on this one).
# This computer keeps the queue, the database and the player. For each model
# run it copies the input audio to SEPARATION_HOST over SSH, runs the model
# there in a musicmod folder set up with ./scripts/install.sh, and copies the
# stems back; MIDI is still made here (a few minutes a song). The value is an
# SSH host name that logs in with a key, no password prompt. See the README,
# "Running the models on another computer".
SEPARATION_HOST = os.environ.get("SEPARATION_HOST", "").strip()
# That musicmod folder on the other computer, relative to the SSH account's
# home folder (or absolute). Its models live in its storage/models.
SEPARATION_HOST_DIR = os.environ.get("SEPARATION_HOST_DIR", "musicmod").strip().removeprefix("~/") or "musicmod"
# While the other computer can't be reached (switched off, asleep), jobs wait
# in the queue and the worker tries again this often, in seconds, instead of
# failing every job in turn.
SEPARATION_HOST_RETRY_SECONDS = int(os.environ.get("SEPARATION_HOST_RETRY_SECONDS", "300"))
