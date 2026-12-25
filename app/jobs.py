"""The job queue: every slow, CPU-heavy task runs here, one at a time.

Jobs are rows in the ``jobs`` table, so the queue survives a restart: a job
that was running when the server stopped goes back to the front of the
queue and continues where it left off (each finished model run is kept on
disk and reused — see separation.run_model). That matters because a single
song takes about an hour on a laptop CPU, and a queue of re-separations can
take a day.

Kinds of job:
  separate    a new upload: base steps (vocals, instruments), then MIDI,
              then any automatic extra steps (config.AUTO_EXTRA_STEPS)
  step        one separation step for an upload that's already separated —
              an extra split (drum_kit, vocal_layers), or re-running a base
              step with a newer model; then MIDI for the stems it made
  transcribe  (re)make the MIDI for every stem of an upload

One worker thread takes the oldest queued job. Running two separations at
once would only make both slower — each already uses every CPU core.
Anything can add jobs, including the command line (python -m app.cli):
the worker also checks the table every few seconds.
"""
from __future__ import annotations

import json
import statistics
import threading
import traceback
from datetime import datetime, timedelta
from pathlib import Path

from . import config, db
from .separation import BASE_STEPS, STEPS, Cancelled, HostUnavailable, canonical_model, cancel_running, run_step
from .transcription import METHOD_BY_STEM, transcribe_stems

ACTIVE = ("queued", "running")

_wake = threading.Event()
_cancel_requested: set[int] = set()
_current_job: dict | None = None
_worker: threading.Thread | None = None


# --- progress text ---------------------------------------------------------------

def progress_text(stage: int, total: int, pct: int | None, detail: str) -> str:
    """Packs (stage, total, pct, detail) into one string for the progress
    columns, in the format the frontend's formatProgress() reads (format.js).
    pct is blank, not "None", when not known yet."""
    return f"{stage}/{total}|{'' if pct is None else pct}|{detail}"


# --- queue operations ------------------------------------------------------------

def enqueue(upload_id: int, kind: str, step: str | None = None, params: dict | None = None) -> int:
    """Adds a job unless an identical one is already waiting or running."""
    existing = db.fetch_one(
        "SELECT id FROM jobs WHERE upload_id = %s AND kind = %s AND "
        + ("step = %s" if step else "step IS NULL") + " AND status IN ('queued', 'running')",
        (upload_id, kind, step) if step else (upload_id, kind),
    )
    if existing:
        return existing["id"]
    job_id = db.insert(
        "INSERT INTO jobs (upload_id, kind, step, params, status) VALUES (%s, %s, %s, %s, 'queued')",
        (upload_id, kind, step, json.dumps(params) if params else None),
    )
    _wake.set()
    return job_id


def cancel(job_id: int) -> str:
    job = db.fetch_one("SELECT * FROM jobs WHERE id = %s", (job_id,))
    if job is None:
        raise KeyError(job_id)
    if job["status"] == "queued":
        db.update("jobs", job_id, status="cancelled", finished_at=datetime.now(), progress=None)
        if job["kind"] == "separate":
            db.update("uploads", job["upload_id"], status="error", progress=None,
                      error="Cancelled before it started. Press Retry to queue it again.")
        return "cancelled"
    if job["status"] == "running":
        _cancel_requested.add(job_id)
        cancel_running()
        return "cancelling"
    return job["status"]


def list_jobs(statuses: tuple[str, ...] = ACTIVE, limit: int = 200) -> list[dict]:
    placeholders = ", ".join(["%s"] * len(statuses))
    return db.fetch_all(
        f"SELECT j.id, j.upload_id, j.kind, j.step, j.status, j.progress, j.error, j.created_at, "
        f"j.started_at, j.finished_at, u.original_filename, u.duration_seconds "
        f"FROM jobs j JOIN uploads u ON u.id = j.upload_id WHERE j.status IN ({placeholders}) "
        f"ORDER BY CASE j.status WHEN 'running' THEN 0 ELSE 1 END, j.id LIMIT {int(limit)}",
        statuses,
    )


def recover_after_restart() -> None:
    """Server just started: anything that was running died with the old
    process. Put it back in the queue — finished model runs are reused, so
    it continues rather than starting over."""
    now = datetime.now()
    resumed = db.fetch_all("SELECT id, upload_id, kind FROM jobs WHERE status = 'running'")
    for job in resumed:
        db.update("jobs", job["id"], status="queued", progress="Resuming after a restart")
    with_jobs = {r["upload_id"] for r in db.fetch_all(
        "SELECT DISTINCT upload_id FROM jobs WHERE kind = 'separate' AND status = 'queued'")}
    for row in db.fetch_all("SELECT id FROM uploads WHERE status IN ('pending', 'processing')"):
        if row["id"] in with_jobs:
            db.update("uploads", row["id"], status="pending", progress="Queued — resuming after a restart")
        else:  # from before the job queue existed: nothing will pick it up
            db.update("uploads", row["id"], status="error", progress=None, finished_at=now,
                      error="Interrupted — the server was stopped before this finished. Press Retry.")
    transcribing = {r["upload_id"] for r in db.fetch_all(
        "SELECT DISTINCT upload_id FROM jobs WHERE kind IN ('separate', 'transcribe') AND status = 'queued'")}
    for row in db.fetch_all("SELECT id FROM uploads WHERE transcribe_status IN ('pending', 'processing')"):
        if row["id"] in transcribing:
            db.update("uploads", row["id"], transcribe_status="pending", transcribe_progress="Queued")
        else:
            db.update("uploads", row["id"], transcribe_status="error", transcribe_progress=None,
                      transcribe_finished_at=now, transcribe_error="Interrupted — click Transcribe to retry.")


def start_worker() -> None:
    global _worker
    if _worker is None or not _worker.is_alive():
        _worker = threading.Thread(target=_work_forever, name="musicmod-worker", daemon=True)
        _worker.start()


def current_job() -> dict | None:
    return _current_job


# --- stems of an upload ------------------------------------------------------------

def upload_stems(upload_id: int) -> dict[str, dict]:
    """stem name -> its row (file_path, step, model, parent_stem)."""
    return {
        r["stem_name"]: r
        for r in db.fetch_all(
            "SELECT stem_name, file_path, step, model, parent_stem FROM stems WHERE upload_id = %s", (upload_id,))
    }


def stem_paths(upload_id: int) -> dict[str, Path]:
    return {name: config.STEMS_DIR / r["file_path"] for name, r in upload_stems(upload_id).items()}


def _save_step_stems(upload_id: int, step, stems: dict[str, Path]) -> list[str]:
    """Records a step's stems, replacing any earlier version of them.

    Returns the extra steps whose input this just replaced (re-running the
    instruments step makes new drums, so an existing drum-kit split of the
    old drums is out of date): their stems are removed from the song (the
    files stay on disk) and the caller queues them to run again."""
    existing = upload_stems(upload_id)
    replaced_sources = {name for name in stems if name in existing
                        and existing[name]["file_path"] != str(stems[name].relative_to(config.STEMS_DIR))}
    stale_steps = []
    for other in STEPS.values():
        if other.source in replaced_sources:
            children = [s for s, r in existing.items() if r["parent_stem"] == other.source]
            if children:
                stale_steps.append(other.name)
                for child in children:
                    db.execute("DELETE FROM stems WHERE upload_id = %s AND stem_name = %s", (upload_id, child))
                    db.execute("DELETE FROM midi_tracks WHERE upload_id = %s AND stem_name = %s", (upload_id, child))
    for name, path in stems.items():
        db.execute("DELETE FROM stems WHERE upload_id = %s AND stem_name = %s", (upload_id, name))
        db.insert(
            "INSERT INTO stems (upload_id, stem_name, file_path, step, model, parent_stem) VALUES (%s, %s, %s, %s, %s, %s)",
            (upload_id, name, str(path.relative_to(config.STEMS_DIR)), step.name, step.model, step.source),
        )
    return stale_steps


def _record_run(upload_id: int, step, result) -> None:
    if result.reused:
        return
    upload = db.fetch_one("SELECT duration_seconds FROM uploads WHERE id = %s", (upload_id,))
    db.insert(
        "INSERT INTO model_runs (upload_id, step, model, seconds, audio_seconds) VALUES (%s, %s, %s, %s, %s)",
        (upload_id, step.name, result.model, round(result.seconds, 1), upload and upload["duration_seconds"]),
    )


def speed_estimates() -> dict[str, float]:
    """model -> median seconds of processing per second of audio, from runs
    on this machine. Empty until each model has run once here.

    Loading a model takes a minute or more whatever the song's length, so a
    short clip makes a model look several times slower than it is on a
    song. Runs on under a minute of audio are only used for a model that
    has no longer runs yet."""
    full: dict[str, list[float]] = {}
    short: dict[str, list[float]] = {}
    for r in db.fetch_all("SELECT model, seconds, audio_seconds FROM model_runs WHERE audio_seconds > 0"):
        bucket = full if r["audio_seconds"] >= 60 else short
        bucket.setdefault(canonical_model(r["model"]), []).append(r["seconds"] / r["audio_seconds"])
    return {model: round(statistics.median(full.get(model) or short[model]), 2)
            for model in set(full) | set(short)}


def step_states(upload_id: int, stems: dict[str, dict] | None = None) -> dict[str, dict]:
    """For each separation step: has this song had it, with the current
    model, and is a job for it waiting or running? Drives the "More stems"
    panel in the player."""
    stems = stems if stems is not None else upload_stems(upload_id)
    jobs = db.fetch_all(
        "SELECT id, kind, step, status, progress, error FROM jobs WHERE upload_id = %s ORDER BY id", (upload_id,))
    upload = db.fetch_one("SELECT duration_seconds FROM uploads WHERE id = %s", (upload_id,))
    speeds = speed_estimates()
    states = {}
    for step in STEPS.values():
        produced = [s for s in step.outputs.values() if s in stems]
        produced = list(dict.fromkeys(produced))
        models = {canonical_model(stems[s]["model"]) for s in produced}
        job = next((j for j in reversed(jobs) if j["kind"] == "step" and j["step"] == step.name), None)
        if step.source is None and (job is None or job["status"] not in ACTIVE):
            sep = next((j for j in reversed(jobs) if j["kind"] == "separate"), None)
            if sep and sep["status"] in ACTIVE:
                job = sep
        if job and job["status"] in ACTIVE:
            state = job["status"]
        elif step.source and step.source not in stems:
            state = "unavailable"
        elif produced and models == {canonical_model(step.model)}:
            state = "done"
        elif produced:
            state = "outdated"
        elif job and job["status"] == "error":
            state = "error"
        else:
            state = "missing"
        current_outputs = set(step.outputs.values())
        speed = speeds.get(canonical_model(step.model))
        audio = upload and upload["duration_seconds"]
        states[step.name] = {
            "title": step.title,
            "description": step.description,
            "optional": step.optional,
            "source": step.source,
            "state": state,
            "model": step.model,
            "used_models": sorted(m for m in models if m),
            "stems": produced,
            "adds": sorted(current_outputs - set(produced)) if state == "outdated" else [],
            "job_id": job["id"] if job else None,
            "progress": job["progress"] if job and job["status"] in ACTIVE else None,
            "error": job["error"] if job and job["status"] == "error" and state == "error" else None,
            "estimate_seconds": round(speed * audio) if speed and audio else None,
        }
    return states


# --- the worker ------------------------------------------------------------------

def _claim_next() -> dict | None:
    for job in db.fetch_all("SELECT * FROM jobs WHERE status = 'queued' ORDER BY id LIMIT 5"):
        # The UPDATE only succeeds for whoever gets there first, so even a
        # second server process (not something we run) couldn't double-run a job.
        if db.execute("UPDATE jobs SET status = 'running', started_at = %s, error = NULL "
                      "WHERE id = %s AND status = 'queued'", (datetime.now(), job["id"])):
            return job
    return None


def _work_forever() -> None:
    global _current_job
    while True:
        try:
            job = _claim_next()
        except Exception:  # database briefly unavailable — try again shortly
            traceback.print_exc()
            job = None
        if job is None:
            _wake.wait(timeout=5)
            _wake.clear()
            continue
        _current_job = job
        try:
            {"separate": _do_separate, "step": _do_step, "transcribe": _do_transcribe}[job["kind"]](job)
            db.update("jobs", job["id"], status="done", finished_at=datetime.now(), progress="Done")
        except HostUnavailable as exc:
            # The computer that runs the models (SEPARATION_HOST) is off or
            # unreachable: not this job's fault, so it goes back to the front
            # of the queue and the worker waits, instead of failing it and
            # every job after it. Finished model runs are kept and reused.
            retry_at = datetime.now() + timedelta(seconds=config.SEPARATION_HOST_RETRY_SECONDS)
            note = f"Waiting: {exc}. Trying again at {retry_at:%H:%M}."
            print(note, flush=True)
            db.update("jobs", job["id"], status="queued", started_at=None, progress=note)
            if job["kind"] == "separate":
                db.update("uploads", job["upload_id"], progress=note)
            _wake.wait(timeout=config.SEPARATION_HOST_RETRY_SECONDS)
            _wake.clear()
        except Cancelled:
            db.update("jobs", job["id"], status="cancelled", finished_at=datetime.now(), progress=None)
            if job["kind"] == "separate":
                db.update("uploads", job["upload_id"], status="error", progress=None, finished_at=datetime.now(),
                          error="Cancelled. Press Retry to queue it again (finished parts are kept).")
        except Exception as exc:  # a job failing (bad file, network, out of memory) must not stop the worker
            traceback.print_exc()
            db.update("jobs", job["id"], status="error", finished_at=datetime.now(), error=str(exc)[:1000], progress=None)
            if job["kind"] == "separate":
                db.update("uploads", job["upload_id"], status="error", finished_at=datetime.now(),
                          error=str(exc)[:1000], progress=None)
            elif job["kind"] == "transcribe":
                db.update("uploads", job["upload_id"], transcribe_status="error", transcribe_progress=None,
                          transcribe_finished_at=datetime.now(), transcribe_error=str(exc)[:1000])
        finally:
            _cancel_requested.discard(job["id"])
            _current_job = None


def _check_cancel(job: dict) -> None:
    if job["id"] in _cancel_requested:
        raise Cancelled()


def _original_file(stored_dir: str) -> Path:
    files = [p for p in (config.UPLOADS_DIR / stored_dir).iterdir() if p.is_file()]
    if not files:
        raise RuntimeError("The original audio file is missing — upload the song again.")
    return files[0]


def _transcribe(upload_id: int, stored_dir: str, only: list[str] | None, on_progress) -> None:
    stems = stem_paths(upload_id)
    results = transcribe_stems(stems, config.MIDI_DIR / stored_dir, on_progress, only=only)
    for stem_name, (path, method, note_count) in results.items():
        db.execute("DELETE FROM midi_tracks WHERE upload_id = %s AND stem_name = %s", (upload_id, stem_name))
        db.insert(
            "INSERT INTO midi_tracks (upload_id, stem_name, file_path, method, note_count) VALUES (%s, %s, %s, %s, %s)",
            (upload_id, stem_name, str(path.relative_to(config.MIDI_DIR)), method, note_count),
        )


def _do_separate(job: dict) -> None:
    upload_id = job["upload_id"]
    upload = db.fetch_one("SELECT stored_dir, started_at FROM uploads WHERE id = %s", (upload_id,))
    original = _original_file(upload["stored_dir"])
    stems_dir = config.STEMS_DIR / upload["stored_dir"]
    total = len(BASE_STEPS) + 1  # + transcription

    def say(stage, pct, detail):
        text = progress_text(stage, total, pct, detail)
        db.update("uploads", upload_id, progress=text)
        db.update("jobs", job["id"], progress=text)

    db.update("uploads", upload_id, status="processing", error=None, finished_at=None,
              started_at=upload["started_at"] or datetime.now())
    for stage, name in enumerate(BASE_STEPS, 1):
        _check_cancel(job)
        step = STEPS[name]
        result = run_step(step, original, stems_dir,
                          lambda pct, detail, stage=stage, step=step: say(stage, pct, f"{step.title}: {detail}"))
        _save_step_stems(upload_id, step, result.stems)
        _record_run(upload_id, step, result)
    db.update("uploads", upload_id, status="done", finished_at=datetime.now(), progress="Done")

    db.update("uploads", upload_id, transcribe_status="processing", transcribe_started_at=datetime.now(),
              transcribe_finished_at=None, transcribe_error=None)

    def say_midi(pct, detail):
        text = progress_text(total, total, pct, detail)
        db.update("uploads", upload_id, transcribe_progress=text)
        db.update("jobs", job["id"], progress=text)

    _transcribe(upload_id, upload["stored_dir"], None, say_midi)
    db.update("uploads", upload_id, transcribe_status="done", transcribe_finished_at=datetime.now(),
              transcribe_progress="Done")

    params = json.loads(job["params"]) if job.get("params") else {}
    for extra in params.get("extras", config.AUTO_EXTRA_STEPS):
        if extra in STEPS and STEPS[extra].optional:
            enqueue(upload_id, "step", extra)


def _do_step(job: dict) -> None:
    upload_id = job["upload_id"]
    step = STEPS.get(job["step"])
    if step is None:
        raise RuntimeError(f"Unknown separation step {job['step']!r}")
    upload = db.fetch_one("SELECT stored_dir, status FROM uploads WHERE id = %s", (upload_id,))
    if upload["status"] != "done":
        raise RuntimeError("The song has to be separated first.")
    if step.source:
        sources = stem_paths(upload_id)
        if step.source not in sources:
            raise RuntimeError(f"This song has no {step.source} stem to split.")
        input_path = sources[step.source]
    else:
        input_path = _original_file(upload["stored_dir"])

    say = lambda stage, pct, detail: db.update("jobs", job["id"], progress=progress_text(stage, 2, pct, detail))
    result = run_step(step, input_path, config.STEMS_DIR / upload["stored_dir"],
                      lambda pct, detail: say(1, pct, f"{step.title}: {detail}"))
    _check_cancel(job)
    stale = _save_step_stems(upload_id, step, result.stems)
    _record_run(upload_id, step, result)

    # New MIDI for what changed: the new stems themselves, and drums when
    # its kit was (re)split, since drum MIDI is built from the kit parts.
    redo = [s for s in result.stems if s in METHOD_BY_STEM]
    if step.source == "drums":
        redo.append("drums")
    if redo:
        _transcribe(upload_id, upload["stored_dir"], redo, lambda pct, detail: say(2, pct, detail))
    for name in stale:
        enqueue(upload_id, "step", name)


def _do_transcribe(job: dict) -> None:
    upload_id = job["upload_id"]
    upload = db.fetch_one("SELECT stored_dir, status FROM uploads WHERE id = %s", (upload_id,))
    if upload["status"] != "done":
        raise RuntimeError("Stems aren't separated yet.")
    db.update("uploads", upload_id, transcribe_status="processing", transcribe_started_at=datetime.now(),
              transcribe_finished_at=None, transcribe_error=None)

    def say(pct, detail):
        text = progress_text(1, 1, pct, detail)
        db.update("uploads", upload_id, transcribe_progress=text)
        db.update("jobs", job["id"], progress=text)

    _transcribe(upload_id, upload["stored_dir"], None, say)
    db.update("uploads", upload_id, transcribe_status="done", transcribe_finished_at=datetime.now(),
              transcribe_progress="Done")
