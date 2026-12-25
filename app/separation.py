"""Splitting a song into stems: a few named steps, each one AI model.

A song goes through the two base steps automatically:

    vocals       the original song -> vocals            (VOCAL_MODEL)
    instruments  the original song -> drums, bass,      (INSTRUMENTAL_MODEL)
                                      guitar, piano, other

and optionally through extra steps that split one of those stems further:

    drum_kit     drums  -> kick, snare, toms, hihat, ride, crash   (DRUM_KIT_MODEL)
    vocal_layers vocals -> lead_vocals, backing_vocals              (VOCAL_LAYERS_MODEL)

Why two base models instead of one: no single model is best at everything
— see docs/MODELS.md for the measurements. Every model runs through the
`audio-separator` command-line tool, which downloads its weights on first
use and works on CPU (slow) or an NVIDIA/Apple GPU (fast). With
SEPARATION_HOST set, that tool runs on another computer over SSH instead
(see run_model); everything else stays here.

Output filenames are mapped to stem names by stem-shootout's own
canonicalize_outputs(), imported rather than reimplemented: a naive version
of that logic once let a model's instrumental output silently overwrite the
real vocals file (see docs/RESEARCH_LOG.md). One implementation, shared by
the app and the measurement harness.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import config

_spec = importlib.util.spec_from_file_location(
    "stem_shootout_separate", config.STEM_SHOOTOUT_SCRIPTS / "separate.py"
)
_separate = importlib.util.module_from_spec(_spec)
sys.modules["stem_shootout_separate"] = _separate
_spec.loader.exec_module(_separate)


@dataclass(frozen=True)
class Step:
    name: str
    title: str
    description: str
    model_setting: str           # name of the config.py setting holding the model
    source: str | None           # None = the original song; else the stem this step splits
    outputs: dict[str, str]      # canonical label from the model -> stem name we store
    optional: bool = False
    # For the UI: the order stems appear in, and their display names.
    labels: dict[str, str] = field(default_factory=dict)
    # Name of a config.py setting holding this step's window overlap (empty
    # = the model's own default). More overlap: slightly better, slower.
    overlap_setting: str | None = None

    @property
    def model(self) -> str:
        return getattr(config, self.model_setting)

    @property
    def extra_args(self) -> list[str]:
        overlap = getattr(config, self.overlap_setting, "") if self.overlap_setting else ""
        return ["--mdxc_overlap", str(overlap)] if overlap else []


STEPS: dict[str, Step] = {
    "vocals": Step(
        "vocals", "Vocals",
        "Pulls the singing out of the song with a dedicated vocal model.",
        "VOCAL_MODEL", None, {"vocals": "vocals"},
    ),
    "instruments": Step(
        "instruments", "Instruments",
        "Splits the song into drums, bass, guitar, piano and everything else.",
        "INSTRUMENTAL_MODEL", None,
        {"drums": "drums", "bass": "bass", "guitar": "guitar", "piano": "piano", "other": "other"},
    ),
    "drum_kit": Step(
        "drum_kit", "Drum kit",
        "Splits the drums into kick, snare, toms, hi-hat, ride and crash. Also makes the "
        "drum MIDI far more accurate: each drum is found in its own stem.",
        "DRUM_KIT_MODEL", "drums",
        {"kick": "kick", "snare": "snare", "toms": "toms", "hh": "hihat", "ride": "ride", "crash": "crash"},
        optional=True,
        labels={"hihat": "hi-hat"},
        overlap_setting="DRUM_KIT_OVERLAP",
    ),
    "vocal_layers": Step(
        "vocal_layers", "Lead & backing vocals",
        "Splits the vocals into the lead singer and the backing vocals / harmonies.",
        "VOCAL_LAYERS_MODEL", "vocals",
        # A karaoke model keeps the lead as "vocals" and puts everything else
        # (here: the backing vocals, since its input is already vocals only)
        # in "instrumental".
        {"vocals": "lead_vocals", "instrumental": "backing_vocals",
         "lead_vocals": "lead_vocals", "backing_vocals": "backing_vocals"},
        optional=True,
        labels={"lead_vocals": "lead vocals", "backing_vocals": "backing vocals"},
        overlap_setting="VOCAL_LAYERS_OVERLAP",
    ),
}
BASE_STEPS = ("vocals", "instruments")

# Stem name -> the step that produces it, and its parent stem (if a split).
STEM_ORIGIN = {
    stem: (step.name, step.source) for step in STEPS.values() for stem in step.outputs.values()
}


def canonical_model(model: str | None) -> str | None:
    return config.MODEL_ALIASES.get(model, model) if model else model


# Matches tqdm's default bar format, e.g. " 68%|██████▊   | 17/25 [22:21<10:34, 79.34s/it]"
_PROGRESS_RE = re.compile(r"(\d+)%\|.*?\|\s*(\d+)/(\d+)\s*\[([^\]]+)\]")

# Substrings that mean "couldn't reach the internet", as printed by requests/
# urllib3 (audio-separator downloads weights through them) — matched against
# the tool's last output lines so a dropped Wi-Fi connection gets a plain
# explanation instead of a Python traceback in the UI.
_NETWORK_ERROR_MARKERS = (
    "NameResolutionError", "Temporary failure in name resolution", "Max retries exceeded",
    "ConnectionError", "Connection refused", "Connection reset", "Network is unreachable",
    "Read timed out", "Failed to download",
)


class Cancelled(Exception):
    """The job was cancelled from the UI while its model was running."""


class HostUnavailable(Exception):
    """SEPARATION_HOST can't be reached right now (switched off, asleep, network
    down) or isn't set up. Not the job's fault: the worker puts the job back in
    the queue and waits, instead of failing it and every job after it."""


class _Running:
    """The one model subprocess running right now (jobs run one at a time),
    so a Cancel button can stop it."""
    lock = threading.Lock()
    process: subprocess.Popen | None = None
    cancelled = False


def cancel_running() -> bool:
    with _Running.lock:
        if _Running.process is None or _Running.process.poll() is not None:
            return False
        _Running.cancelled = True
        _Running.process.terminate()
        return True


def _lower_priority() -> None:
    # Runs in the child just before audio-separator starts: separation then
    # yields the CPU to everything else on the machine (config.JOB_NICENESS).
    if config.JOB_NICENESS:
        os.nice(config.JOB_NICENESS)


def _failure(model: str, returncode: int, recent_lines) -> RuntimeError:
    """One user-facing error for a model subprocess that exited non-zero.
    The raw output already went to the server log line by line, so the UI
    message can stay short and say what to do next."""
    if returncode < 0:
        return RuntimeError(
            f"Stopped partway through the {model} model — usually because musicmod was "
            "stopped during the separation. It picks up where it left off on the next start."
        )
    tail = " | ".join(recent_lines)
    if any(marker in tail for marker in _NETWORK_ERROR_MARKERS):
        return RuntimeError(
            f"Couldn't download the {model} AI model — the internet connection seems to have "
            "dropped. Your song is saved; press Retry once you're back online."
        )
    return RuntimeError(f"{model} failed (exit code {returncode}). Last output: {tail}")


def _signature(input_path: Path, model: str, extra_args: list[str]) -> dict:
    stat = input_path.stat()
    signature = {"input": str(input_path), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "model": model}
    if extra_args:  # absent rather than empty, so runs from before this field still match
        signature["args"] = list(extra_args)
    return signature


def _reuse_finished(model_dir: Path, signature: dict) -> dict[str, str] | None:
    """If this exact model already finished on this exact input (manifest.json
    written, every stem it lists still on disk, and source.json matching the
    input file), return that manifest so a retry or a restart skips the work
    — a model is 20-60 minutes of CPU. Otherwise clear out leftovers, so
    canonicalize_outputs() only ever sees files from the run about to happen.

    Folders from before source.json existed are trusted as-is: back then a
    model folder only ever held one run on the original song."""
    manifest_path = model_dir / "manifest.json"
    source_path = model_dir / "source.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text())
        same_input = not source_path.exists() or json.loads(source_path.read_text()) == signature
        if manifest and same_input and all(Path(f).exists() for f in manifest.values()):
            return manifest
    for leftover in model_dir.glob("*"):
        if leftover.is_file():
            leftover.unlink()
    return None


def ensure_model_downloaded(model: str, on_detail: Callable[[str], None]) -> None:
    """Fetch a model's weights BEFORE separating, so a network problem fails
    the job in seconds rather than after 20+ minutes of CPU on the previous
    model (how a fresh laptop with an empty model cache once lost a whole
    run to a Wi-Fi drop). Returns immediately when already downloaded."""
    where = f" on {config.SEPARATION_HOST}" if config.SEPARATION_HOST else ""
    on_detail(f"Checking the {model} model is downloaded{where} (first use downloads it)…")
    if config.SEPARATION_HOST:
        result = _run_remote(
            f"venv/bin/audio-separator -m {shlex.quote(model)} --download_model_only "
            f"--model_file_dir {REMOTE_MODELS_DIR}", timeout=3 * 3600)
    else:
        result = subprocess.run(
            [_separate.audio_separator_exe(), "-m", model, "--download_model_only",
             "--model_file_dir", str(config.MODELS_DIR)],
            capture_output=True, text=True,
        )
    print(result.stdout + result.stderr, flush=True)
    if result.returncode != 0:
        raise _failure(model, result.returncode, (result.stdout + result.stderr).splitlines()[-8:])


# --- Running the model on another computer (SEPARATION_HOST) ------------------
# Paths on that computer are relative to its musicmod folder
# (SEPARATION_HOST_DIR), which every remote command cd's into first.

REMOTE_MODELS_DIR = "storage/models"
REMOTE_RUNS_DIR = "storage/remote-runs"
_NO_FOLDER, _NO_INSTALL = 97, 98   # exit codes our own remote scripts use
_RSYNC_CONNECTION_ERRORS = {5, 10, 12, 30, 35, 255}


def _ssh_command() -> list[str]:
    # BatchMode: never stop to ask for a password, there's nobody to type it.
    # ServerAlive: notice a computer that vanished within ~2 minutes, not hours.
    return ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
            "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=4"]


def _in_remote_folder(script: str) -> str:
    return f"cd {shlex.quote(config.SEPARATION_HOST_DIR)} || exit {_NO_FOLDER}\n{script}"


def _raise_if_unreachable(returncode: int, output: str) -> None:
    host, folder = config.SEPARATION_HOST, config.SEPARATION_HOST_DIR
    if returncode == 255:  # ssh's own code for "couldn't connect / connection lost"
        last = (output.strip().splitlines() or ["no answer"])[-1]
        raise HostUnavailable(f"can't reach {host} ({last})")
    if returncode == _NO_FOLDER:
        raise HostUnavailable(f"{host} has no folder {folder}: install musicmod there, or set SEPARATION_HOST_DIR")


def _run_remote(script: str, timeout: float = 300) -> subprocess.CompletedProcess:
    """One short shell script on SEPARATION_HOST, run inside its musicmod folder."""
    try:
        result = subprocess.run([*_ssh_command(), config.SEPARATION_HOST, _in_remote_folder(script)],
                                capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise HostUnavailable(f"{config.SEPARATION_HOST} stopped answering") from None
    _raise_if_unreachable(result.returncode, result.stderr)
    return result


def _rsync(source: str, destination: str) -> None:
    result = subprocess.run(
        ["rsync", "-a", "--partial", "--protect-args", "--timeout=120",
         "-e", " ".join(_ssh_command()), source, destination],
        capture_output=True, text=True,
    )
    if result.returncode == 0:
        return
    last = (result.stderr.strip().splitlines() or ["no message"])[-1]
    if result.returncode in _RSYNC_CONNECTION_ERRORS:
        raise HostUnavailable(f"copying to or from {config.SEPARATION_HOST} failed ({last})")
    raise RuntimeError(f"Copying files to or from {config.SEPARATION_HOST} failed: {last}")


def check_host() -> None:
    """Raises HostUnavailable unless SEPARATION_HOST answers and has musicmod
    installed. Also clears out runs abandoned there more than two days ago
    (a cancelled job's copy of the song, say)."""
    result = _run_remote(
        f"test -x venv/bin/audio-separator || exit {_NO_INSTALL}\n"
        f"[ -d {REMOTE_RUNS_DIR} ] && find {REMOTE_RUNS_DIR} -mindepth 1 -maxdepth 1 -mtime +2 "
        f"-exec rm -rf {{}} + ; exit 0", timeout=60)
    if result.returncode == _NO_INSTALL:
        raise HostUnavailable(f"{config.SEPARATION_HOST} has no musicmod install in "
                              f"{config.SEPARATION_HOST_DIR}: run ./scripts/install.sh there")


def _remote_run_dir(model_dir: Path) -> str:
    # One folder per local model folder, so a retry reuses (and first clears) the same one.
    return f"{REMOTE_RUNS_DIR}/{hashlib.sha1(str(model_dir).encode()).hexdigest()[:16]}"


def _remote_model_script(run: str, input_name: str, model: str, extra_args: list[str]) -> str:
    model_cmd = " ".join(shlex.quote(a) for a in [
        "venv/bin/audio-separator", f"{run}/in/{input_name}", "-m", model,
        "--output_dir", f"{run}/out", "--output_format", "WAV",
        "--model_file_dir", REMOTE_MODELS_DIR, *extra_args,
    ])
    nice = f"nice -n {int(config.JOB_NICENESS)} " if config.JOB_NICENESS else ""
    # The model runs in the background so the script can watch its own input,
    # which closes when the connection does (Cancel pressed, musicmod stopped,
    # this computer gone). Then the model is stopped too, rather than running
    # on unseen for an hour.
    return _in_remote_folder(f"""exec 3<&0
{nice}{model_cmd} </dev/null &
pid=$!
( cat <&3 >/dev/null; kill $pid 2>/dev/null ) >/dev/null 2>&1 &
watcher=$!
wait $pid
status=$?
kill $watcher 2>/dev/null
exit $status""")


def run_model(
    input_path: Path, model: str, model_dir: Path, on_progress: Callable[[int | None, str], None],
    extra_args: list[str] = (),
) -> tuple[dict[str, str], bool]:
    """Runs one audio-separator model on one file. Returns (manifest, reused):
    manifest maps canonical labels to output files; reused is True when an
    earlier identical run was picked up instead of running again.

    on_progress(pct, detail) — pct is tqdm's own 0-100 reading, None while
    the model is still loading.

    With SEPARATION_HOST set, the model runs on that computer: the input is
    copied there, the same audio-separator command runs there over SSH (its
    progress comes back through the connection), and the stems are copied
    back into model_dir, so from here on nothing differs from a local run."""
    model_dir.mkdir(parents=True, exist_ok=True)
    signature = _signature(input_path, model, list(extra_args))
    finished = _reuse_finished(model_dir, signature)
    if finished is not None:
        return finished, True

    host = config.SEPARATION_HOST
    if host:
        on_progress(None, f"Connecting to {host}…")
        check_host()
    ensure_model_downloaded(model, lambda detail: on_progress(None, detail))

    if host:
        run = _remote_run_dir(model_dir)
        on_progress(None, f"Sending the audio to {host}…")
        _run_remote(f"rm -rf {run} && mkdir -p {run}/in {run}/out")
        _rsync(str(input_path), f"{host}:{config.SEPARATION_HOST_DIR}/{run}/in/")
        on_progress(None, f"Loading {model} on {host}…")
        cmd = [*_ssh_command(), host, _remote_model_script(run, input_path.name, model, list(extra_args))]
        popen_options = {"stdin": subprocess.PIPE}  # kept open: closing it stops the remote model
    else:
        on_progress(None, f"Loading {model}…")
        cmd = [
            _separate.audio_separator_exe(), str(input_path),
            "-m", model,
            "--output_dir", str(model_dir),
            "--output_format", "WAV",
            "--model_file_dir", str(config.MODELS_DIR),
            *extra_args,
        ]
        popen_options = {"preexec_fn": _lower_priority}
    with _Running.lock:
        _Running.cancelled = False
        process = _Running.process = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1, **popen_options,
        )

    recent_lines: deque[str] = deque(maxlen=8)
    last_sent = 0.0
    try:
        for line in process.stdout:
            line = line.strip()
            if not line:
                continue
            match = _PROGRESS_RE.search(line)
            if not match:
                # Everything else (model loading, warnings, tracebacks) belongs in the server log.
                print(line, flush=True)
                recent_lines.append(line)
                continue
            now = time.monotonic()
            if now - last_sent > 1.0:
                pct, done, total, timing = match.groups()
                on_progress(int(pct), f"{done}/{total} chunks, {timing}")
                last_sent = now
        process.wait()
    finally:
        if process.stdin:
            process.stdin.close()
        with _Running.lock:
            _Running.process = None

    if _Running.cancelled:
        raise Cancelled(f"Cancelled while running {model}")
    if host:
        _raise_if_unreachable(process.returncode, "\n".join(recent_lines))
    if process.returncode != 0:
        raise _failure(model, process.returncode, recent_lines)

    if host:
        on_progress(100, f"Copying the stems back from {host}…")
        _rsync(f"{host}:{config.SEPARATION_HOST_DIR}/{run}/out/", f"{model_dir}/")
        _run_remote(f"rm -rf {run}")
    manifest = _separate.canonicalize_outputs(model_dir)
    (model_dir / "source.json").write_text(json.dumps(signature))
    return manifest, False


@dataclass
class StepResult:
    stems: dict[str, Path]       # stem name -> file
    model: str
    seconds: float               # wall-clock time of the model run (0 if reused)
    reused: bool


def step_output_dir(upload_stems_dir: Path, step: Step) -> Path:
    # Base steps keep the original layout (stems/<upload>/<model>/) so songs
    # separated before steps existed are found and reused; a split of a stem
    # gets its own folder per step, since one model could in principle be
    # used on two different stems.
    model_dir = upload_stems_dir / step.model
    return model_dir if step.source is None else upload_stems_dir / step.name / step.model


def run_step(
    step: Step, input_path: Path, upload_stems_dir: Path,
    on_progress: Callable[[int | None, str], None] = lambda pct, detail: None,
) -> StepResult:
    started = time.monotonic()
    manifest, reused = run_model(
        input_path, step.model, step_output_dir(upload_stems_dir, step),
        lambda pct, detail: on_progress(pct, f"{step.model}: {detail}"),
        step.extra_args,
    )
    stems = {
        stem_name: Path(manifest[label])
        for label, stem_name in step.outputs.items() if label in manifest
    }
    if not stems:
        raise RuntimeError(
            f"{step.model} finished but produced none of the expected stems "
            f"({', '.join(sorted(set(step.outputs.values())))}); it produced: {', '.join(sorted(manifest)) or 'nothing'}"
        )
    return StepResult(stems, step.model, 0.0 if reused else time.monotonic() - started, reused)
