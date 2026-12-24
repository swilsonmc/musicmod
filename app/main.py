"""The web app: pages, the JSON API, and startup.

Slow work (separation, transcription) never runs inside a request: the
request adds a job to the queue (jobs.py) and returns at once, and the page
polls for progress. Downloads from YouTube are network-bound rather than
CPU-bound, so they run as plain background tasks beside the queue.

Run with:  uvicorn app.main:app --host 127.0.0.1 --port 8000
"""
import json
import shutil
import threading
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from fastapi import BackgroundTasks, Body, FastAPI, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from . import config, db, jobs
from .drum_transcription import CLOSED_HAT, CRASH, HIGH_TOM, KICK, LOW_TOM, MID_TOM, RIDE, SNARE, extract_sample_clip
from .separation import STEM_ORIGIN, STEPS
from .transcription import GM_PROGRAM, METHOD_BY_STEM, notes_json, save_notes
from .youtube import download_video, ensure_ytdlp_updated, extract_audio, fetch_metadata, probe_media

STATIC_DIR = Path(__file__).resolve().parent / "static"


def _backfill_legacy_rows() -> None:
    """Rows from before stems recorded their step/model: the model is the
    folder name in the stored path (<upload>/<model>/<stem>.wav)."""
    for row in db.fetch_all("SELECT id, stem_name, file_path FROM stems WHERE model IS NULL"):
        parts = Path(row["file_path"]).parts
        step, parent = STEM_ORIGIN.get(row["stem_name"], (None, None))
        db.update("stems", row["id"], model=parts[1] if len(parts) > 2 else None, step=step, parent_stem=parent)


def _backfill_durations() -> None:
    """Song length is needed for time estimates; older uploads predate it."""
    for row in db.fetch_all("SELECT id, stored_dir FROM uploads WHERE duration_seconds IS NULL"):
        try:
            original = next((config.UPLOADS_DIR / row["stored_dir"]).iterdir())
        except (FileNotFoundError, StopIteration):
            continue
        media = probe_media(original)
        if media and media["duration_seconds"]:
            db.update("uploads", row["id"], duration_seconds=media["duration_seconds"])


@asynccontextmanager
async def lifespan(_app: FastAPI):
    for d in (config.UPLOADS_DIR, config.STEMS_DIR, config.MODELS_DIR, config.MIDI_DIR,
              config.DOWNLOADS_DIR, config.LOGS_DIR):
        d.mkdir(parents=True, exist_ok=True)
    db.init_schema()
    _backfill_legacy_rows()
    jobs.recover_after_restart()
    # Stopping the server kills a running download with it.
    db.execute(
        "UPDATE downloads SET status = 'error', progress = NULL, finished_at = %s, error = %s "
        "WHERE status IN ('pending', 'downloading', 'extracting')",
        (datetime.now(), "Interrupted — the server was stopped before this finished. Download it again to retry."),
    )
    jobs.start_worker()
    threading.Thread(target=_backfill_durations, daemon=True).start()
    yield


class RevalidatedStaticFiles(StaticFiles):
    """Static files the browser must re-check before each use. Without
    this, after an update the browser can keep running its cached copy of
    the old JavaScript against the new server. Re-checking costs a tiny
    "not modified" reply when nothing has changed."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


app = FastAPI(title="musicmod", lifespan=lifespan)
app.mount("/static", RevalidatedStaticFiles(directory=STATIC_DIR), name="static")

UPLOAD_COLUMNS = (
    "id, original_filename, status, error, file_size_bytes, duration_seconds, progress, "
    "created_at, started_at, finished_at, "
    "transcribe_status, transcribe_progress, transcribe_error, transcribe_started_at, transcribe_finished_at"
)


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    return HTMLResponse((STATIC_DIR / "index.html").read_text())


@app.get("/archive", response_class=HTMLResponse)
def archive() -> HTMLResponse:
    return HTMLResponse((STATIC_DIR / "archive.html").read_text())


@app.get("/downloads", response_class=HTMLResponse)
def downloads_page() -> HTMLResponse:
    return HTMLResponse((STATIC_DIR / "downloads.html").read_text())


# --- uploads -----------------------------------------------------------------------

def _parse_extras(extras: str | None) -> list[str]:
    """None (field not sent) means the configured default; "none" means no
    extras. (An empty form field arrives as None, hence the word.)"""
    if extras is None:
        return list(config.AUTO_EXTRA_STEPS)
    if extras.strip().lower() == "none":
        return []
    chosen = [e.strip() for e in extras.split(",") if e.strip()]
    unknown = [e for e in chosen if e not in STEPS or not STEPS[e].optional]
    if unknown:
        raise HTTPException(400, f"Unknown extra step(s): {', '.join(unknown)}")
    return chosen


def _enqueue_upload(original_filename: str, source_path: Path, duration: float | None, extras: list[str]) -> int:
    """Registers an audio file already on disk as an upload and queues its
    separation. Shared by a fresh upload and by a YouTube download's
    extracted audio — same job from here on in either case."""
    stored_dir = str(uuid.uuid4())
    dest_dir = config.UPLOADS_DIR / stored_dir
    dest_dir.mkdir(parents=True)
    dest_path = dest_dir / f"original{source_path.suffix.lower()}"
    shutil.copyfile(source_path, dest_path)
    upload_id = db.insert(
        "INSERT INTO uploads (original_filename, stored_dir, status, file_size_bytes, duration_seconds, progress) "
        "VALUES (%s, %s, 'pending', %s, %s, %s)",
        (original_filename, stored_dir, dest_path.stat().st_size, duration, "Queued"),
    )
    jobs.enqueue(upload_id, "separate", params={"extras": extras})
    return upload_id


@app.post("/api/uploads")
async def create_upload(file: UploadFile, background_tasks: BackgroundTasks, extras: str | None = Form(None)):
    """extras: comma-separated optional steps to run after separation
    (e.g. "drum_kit,vocal_layers"); omitted = config.AUTO_EXTRA_STEPS."""
    chosen = _parse_extras(extras)
    suffix = Path(file.filename).suffix.lower() or ".bin"
    tmp_dir = config.UPLOADS_DIR / f"tmp-{uuid.uuid4()}"
    tmp_dir.mkdir(parents=True)
    tmp_path = tmp_dir / f"incoming{suffix}"
    try:
        with tmp_path.open("wb") as out:
            shutil.copyfileobj(file.file, out)

        # ffprobe actually opens the file rather than trusting the extension
        # the browser reported — catches a corrupted file or a document
        # dragged in by mistake before it ever reaches a model.
        media = probe_media(tmp_path)
        if media is None:
            raise HTTPException(400, "That doesn't look like a usable audio or video file.")

        if media["kind"] == "audio":
            upload_id = _enqueue_upload(file.filename, tmp_path, media["duration_seconds"], chosen)
            return {"kind": "audio", "id": upload_id, "status": "pending"}

        # Video: extract its audio first and let the user confirm before
        # committing to a long separation — the same extracted-audio ->
        # "Separate stems" flow a YouTube download uses.
        download_id = _enqueue_video_extraction(file.filename, tmp_path, media["duration_seconds"], background_tasks)
        return {"kind": "video", "download_id": download_id, "status": "pending"}
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


@app.get("/api/uploads")
def list_uploads():
    return db.fetch_all(f"SELECT {UPLOAD_COLUMNS} FROM uploads ORDER BY id DESC")


def _upload_or_404(upload_id: int, columns: str = UPLOAD_COLUMNS) -> dict:
    row = db.fetch_one(f"SELECT {columns} FROM uploads WHERE id = %s", (upload_id,))
    if row is None:
        raise HTTPException(404, "No such upload")
    return row


def _stem_order(name: str) -> tuple:
    """Display order: base stems in a fixed order, each followed by its parts."""
    base = ["vocals", "drums", "bass", "guitar", "piano", "other"]
    step, parent = STEM_ORIGIN.get(name, (None, None))
    top = parent or name
    position = base.index(top) if top in base else len(base)
    child_rank = list(STEPS[step].outputs.values()).index(name) + 1 if parent else 0
    return position, child_rank, name


@app.get("/api/uploads/{upload_id}")
def get_upload(upload_id: int):
    upload = _upload_or_404(upload_id)
    stems = jobs.upload_stems(upload_id)
    names = sorted(stems, key=_stem_order)
    upload["stems"] = {name: f"/api/uploads/{upload_id}/stems/{name}" for name in names}
    upload["stem_info"] = [
        {
            "name": name,
            "label": STEPS[stems[name]["step"]].labels.get(name, name.replace("_", " "))
            if stems[name]["step"] in STEPS else name,
            "url": f"/api/uploads/{upload_id}/stems/{name}",
            "parent": stems[name]["parent_stem"],
            "step": stems[name]["step"],
            "model": stems[name]["model"],
        }
        for name in names
    ]
    upload["midi"] = {
        row["stem_name"]: {
            "method": row["method"],
            "note_count": row["note_count"],
            "url": f"/api/uploads/{upload_id}/midi/{row['stem_name']}",
            "notes_url": f"/api/uploads/{upload_id}/midi/{row['stem_name']}/notes",
        }
        for row in db.fetch_all("SELECT stem_name, method, note_count FROM midi_tracks WHERE upload_id = %s", (upload_id,))
    }
    # Stems no transcriber handles (drum-kit parts), so the UI can say why.
    upload["untranscribable"] = [s for s in names if s not in METHOD_BY_STEM]
    upload["steps"] = jobs.step_states(upload_id, stems)
    upload["original_url"] = f"/api/uploads/{upload_id}/original"
    # Only uploads that came from a video have one of these.
    source_download = db.fetch_one("SELECT id FROM downloads WHERE upload_id = %s", (upload_id,))
    upload["video_url"] = f"/api/downloads/{source_download['id']}/video" if source_download else None
    return upload


@app.post("/api/uploads/{upload_id}/retry")
def retry_separation(upload_id: int):
    """Re-queues a failed separation. Any model that already finished on an
    earlier attempt is reused rather than rerun (separation.run_model)."""
    row = _upload_or_404(upload_id, "status, stored_dir")
    if row["status"] != "error":
        raise HTTPException(409, "Only a failed separation can be retried")
    if not any((config.UPLOADS_DIR / row["stored_dir"]).glob("*")):
        raise HTTPException(409, "The original audio file is missing — upload the song again instead")
    # started_at cleared so "Took" counts this attempt (a resume after a
    # server restart keeps the original start instead — see jobs.py).
    db.update("uploads", upload_id, status="pending", error=None, started_at=None, finished_at=None,
              progress="Queued")
    # Keep the extra splits the upload originally asked for.
    last = db.fetch_one("SELECT params FROM jobs WHERE upload_id = %s AND kind = 'separate' "
                        "ORDER BY id DESC LIMIT 1", (upload_id,))
    params = json.loads(last["params"]) if last and last["params"] else None
    job_id = jobs.enqueue(upload_id, "separate", params=params)
    return {"id": upload_id, "status": "pending", "job_id": job_id}


@app.post("/api/uploads/{upload_id}/transcribe")
def start_transcription(upload_id: int):
    row = _upload_or_404(upload_id, "status")
    if row["status"] != "done":
        raise HTTPException(409, "Stems aren't separated yet")
    db.update("uploads", upload_id, transcribe_status="pending", transcribe_error=None, transcribe_progress="Queued")
    job_id = jobs.enqueue(upload_id, "transcribe")
    return {"id": upload_id, "transcribe_status": "pending", "job_id": job_id}


@app.post("/api/uploads/{upload_id}/steps/{step_name}")
def start_step(upload_id: int, step_name: str):
    """Queue one separation step for an already-separated song: an extra
    split (drum_kit, vocal_layers) or a base step re-run with the current
    model (e.g. "instruments" on a song separated before guitar and piano
    existed)."""
    if step_name not in STEPS:
        raise HTTPException(404, f"No step called {step_name!r}")
    row = _upload_or_404(upload_id, "status")
    if row["status"] != "done":
        raise HTTPException(409, "Separate the song first")
    state = jobs.step_states(upload_id)[step_name]
    if state["state"] == "unavailable":
        raise HTTPException(409, f"This song has no {STEPS[step_name].source} stem to split")
    if state["state"] == "done":
        raise HTTPException(409, "Already done with the current model")
    return {"job_id": jobs.enqueue(upload_id, "step", step_name)}


# --- the job queue -------------------------------------------------------------------

@app.get("/api/steps")
def list_steps():
    """Every separation step, for the upload form's "Also split" boxes and
    the queue's job names."""
    return [
        {"name": s.name, "title": s.title, "description": s.description, "optional": s.optional,
         "source": s.source, "model": s.model, "default": s.name in config.AUTO_EXTRA_STEPS}
        for s in STEPS.values()
    ]


@app.get("/api/jobs")
def list_jobs(include_finished: bool = False):
    statuses = ("queued", "running", "done", "error", "cancelled") if include_finished else jobs.ACTIVE
    return {"jobs": jobs.list_jobs(statuses), "speeds": jobs.speed_estimates()}


@app.delete("/api/jobs/{job_id}")
def cancel_job(job_id: int):
    try:
        return {"id": job_id, "status": jobs.cancel(job_id)}
    except KeyError:
        raise HTTPException(404, "No such job")


# --- MIDI ------------------------------------------------------------------------------

def _midi_path(upload_id: int, stem_name: str) -> tuple[Path, str]:
    row = db.fetch_one(
        "SELECT m.file_path, u.original_filename FROM midi_tracks m JOIN uploads u ON u.id = m.upload_id "
        "WHERE m.upload_id = %s AND m.stem_name = %s",
        (upload_id, stem_name),
    )
    if row is None:
        raise HTTPException(404, "No MIDI for that stem")
    return config.MIDI_DIR / row["file_path"], row["original_filename"]


@app.get("/api/uploads/{upload_id}/midi/{stem_name}")
def get_midi(upload_id: int, stem_name: str):
    path, original = _midi_path(upload_id, stem_name)
    return FileResponse(path, media_type="audio/midi", filename=f"{Path(original).stem} - {stem_name}.mid")


@app.get("/api/uploads/{upload_id}/midi/{stem_name}/notes")
def get_midi_notes(upload_id: int, stem_name: str):
    path, _ = _midi_path(upload_id, stem_name)
    return {"notes": notes_json(path)}


@app.put("/api/uploads/{upload_id}/midi/{stem_name}/notes")
def put_midi_notes(upload_id: int, stem_name: str, notes: list[list[float]] = Body(..., embed=True)):
    path, _ = _midi_path(upload_id, stem_name)
    count = save_notes(path, notes, stem_name == "drums", GM_PROGRAM.get(stem_name, 0))
    db.execute(
        "UPDATE midi_tracks SET note_count = %s WHERE upload_id = %s AND stem_name = %s",
        (count, upload_id, stem_name),
    )
    return {"note_count": count}


# --- audio files -------------------------------------------------------------------------

@app.get("/api/uploads/{upload_id}/stems/{stem_name}")
def get_stem(upload_id: int, stem_name: str, download: bool = False):
    """?download=1 names the file "<song> - <stem>.wav" for saving."""
    row = db.fetch_one(
        "SELECT s.file_path, u.original_filename FROM stems s JOIN uploads u ON u.id = s.upload_id "
        "WHERE s.upload_id = %s AND s.stem_name = %s", (upload_id, stem_name))
    if row is None:
        raise HTTPException(404, "No such stem")
    name = f"{Path(row['original_filename']).stem} - {stem_name}.wav" if download else None
    return FileResponse(config.STEMS_DIR / row["file_path"], media_type="audio/wav", filename=name)


# GM drum note -> the kit-part stem that holds the cleanest example of it.
DRUM_SAMPLE_SOURCE = {
    KICK: "kick", SNARE: "snare", CLOSED_HAT: "hihat", LOW_TOM: "toms", MID_TOM: "toms", HIGH_TOM: "toms",
    CRASH: "crash", RIDE: "ride",
}


@app.get("/api/uploads/{upload_id}/drum-sample/{pitch}")
def get_drum_sample(upload_id: int, pitch: int):
    """A short real clip of this song's own loudest hit of the given GM drum
    note, for the piano roll to play instead of a synthesized sound. Cut
    from that drum's own kit-part stem when the drums have been split (a
    clean kick, not kick-plus-cymbal-wash), else from the whole drum stem."""
    if pitch not in DRUM_SAMPLE_SOURCE:
        raise HTTPException(404, "No sample for that pitch")
    midi_row = db.fetch_one("SELECT file_path FROM midi_tracks WHERE upload_id = %s AND stem_name = 'drums'", (upload_id,))
    stems = jobs.upload_stems(upload_id)
    audio = stems.get(DRUM_SAMPLE_SOURCE[pitch]) or stems.get("drums")
    if midi_row is None or audio is None:
        raise HTTPException(404, "No drum stem/transcription for this upload")
    clip = extract_sample_clip(config.MIDI_DIR / midi_row["file_path"], config.STEMS_DIR / audio["file_path"], pitch)
    if clip is None:
        raise HTTPException(404, "No hits of that drum type were found in this stem")
    return Response(content=clip, media_type="audio/wav")


@app.get("/api/uploads/{upload_id}/original")
def get_original(upload_id: int):
    row = _upload_or_404(upload_id, "stored_dir, original_filename")
    try:
        path = next((config.UPLOADS_DIR / row["stored_dir"]).iterdir())
    except (FileNotFoundError, StopIteration):
        raise HTTPException(404, "Original file is missing")
    return FileResponse(path, filename=row["original_filename"])


# --- downloads (YouTube and dropped video files) ------------------------------------------

DOWNLOAD_COLUMNS = (
    "id, url, title, status, progress, error, file_size_bytes, duration_seconds, "
    "upload_id, created_at, started_at, finished_at"
)


def _run_download(download_id: int, url: str, stored_dir: str) -> None:
    """Network- and ffmpeg-bound, not CPU-heavy model work, so downloads
    run beside the job queue rather than in it, several at once if asked."""
    dest_dir = config.DOWNLOADS_DIR / stored_dir
    dest_dir.mkdir(parents=True)
    say = lambda text: db.update("downloads", download_id, progress=text)
    db.update("downloads", download_id, status="downloading", started_at=datetime.now())
    try:
        ensure_ytdlp_updated(say)
        meta = fetch_metadata(url)
        db.update("downloads", download_id, title=meta["title"][:500], duration_seconds=meta["duration_seconds"])
        video_path = download_video(url, dest_dir, say)
        db.update("downloads", download_id, status="extracting", progress="Extracting audio…")
        audio_path = dest_dir / "audio.wav"
        extract_audio(video_path, audio_path, meta["duration_seconds"], say)
        db.update("downloads", download_id, status="done", finished_at=datetime.now(), progress="Done",
                  file_size_bytes=audio_path.stat().st_size)
    except Exception as exc:  # bad URL, region/age-restricted video, yt-dlp/ffmpeg failure — record, don't crash
        db.update("downloads", download_id, status="error", finished_at=datetime.now(), error=str(exc)[:1000], progress=None)


def _run_extract_only(download_id: int, video_path: Path, duration_seconds: float | None) -> None:
    """Same as _run_download() for a video file dropped onto the page: no
    yt-dlp step, straight to ffmpeg."""
    db.update("downloads", download_id, status="extracting", started_at=datetime.now(), progress="Extracting audio…")
    try:
        audio_path = video_path.parent / "audio.wav"
        extract_audio(video_path, audio_path, duration_seconds, lambda text: db.update("downloads", download_id, progress=text))
        db.update("downloads", download_id, status="done", finished_at=datetime.now(), progress="Done",
                  file_size_bytes=audio_path.stat().st_size)
    except Exception as exc:  # corrupt/unsupported video stream, ffmpeg failure — record, don't crash
        db.update("downloads", download_id, status="error", finished_at=datetime.now(), error=str(exc)[:1000], progress=None)


def _enqueue_video_extraction(
    original_filename: str, source_path: Path, duration_seconds: float | None, background_tasks: BackgroundTasks
) -> int:
    """Registers a dropped video file as a `downloads` row (the same table a
    YouTube download uses) and extracts its audio. Separation then stays a
    deliberate second click: extraction is quick, separation is not."""
    stored_dir = str(uuid.uuid4())
    dest_dir = config.DOWNLOADS_DIR / stored_dir
    dest_dir.mkdir(parents=True)
    dest_path = dest_dir / f"video{source_path.suffix.lower()}"
    shutil.copyfile(source_path, dest_path)
    download_id = db.insert(
        "INSERT INTO downloads (url, title, stored_dir, status, duration_seconds) VALUES (%s, %s, %s, 'pending', %s)",
        (f"(dropped file) {original_filename}", original_filename, stored_dir, duration_seconds),
    )
    background_tasks.add_task(_run_extract_only, download_id, dest_path, duration_seconds)
    return download_id


@app.post("/api/downloads")
def create_download(background_tasks: BackgroundTasks, url: str = Body(..., embed=True)):
    url = url.strip()
    if not url:
        raise HTTPException(400, "No URL given")
    stored_dir = str(uuid.uuid4())
    download_id = db.insert(
        "INSERT INTO downloads (url, stored_dir, status) VALUES (%s, %s, 'pending')", (url, stored_dir))
    background_tasks.add_task(_run_download, download_id, url, stored_dir)
    return {"id": download_id, "status": "pending"}


@app.get("/api/downloads")
def list_downloads():
    return db.fetch_all(f"SELECT {DOWNLOAD_COLUMNS} FROM downloads ORDER BY id DESC")


def _download_or_404(download_id: int, columns: str = DOWNLOAD_COLUMNS) -> dict:
    row = db.fetch_one(f"SELECT {columns} FROM downloads WHERE id = %s", (download_id,))
    if row is None:
        raise HTTPException(404, "No such download")
    return row


@app.get("/api/downloads/{download_id}")
def get_download(download_id: int):
    return _download_or_404(download_id)


@app.get("/api/downloads/{download_id}/video")
def get_download_video(download_id: int):
    row = _download_or_404(download_id, "stored_dir")
    # yt-dlp and _enqueue_video_extraction() both write exactly one "video.<ext>".
    matches = sorted((config.DOWNLOADS_DIR / row["stored_dir"]).glob("video.*"))
    if not matches:
        raise HTTPException(404, "Video file is missing")
    return FileResponse(matches[0], filename=matches[0].name)


@app.get("/api/downloads/{download_id}/audio")
def get_download_audio(download_id: int):
    row = _download_or_404(download_id, "stored_dir")
    audio_path = config.DOWNLOADS_DIR / row["stored_dir"] / "audio.wav"
    if not audio_path.exists():
        raise HTTPException(404, "Audio file is missing")
    return FileResponse(audio_path, filename="audio.wav", media_type="audio/wav")


@app.delete("/api/downloads/{download_id}")
def delete_download(download_id: int):
    row = _download_or_404(download_id, "stored_dir, status")
    if row["status"] in ("pending", "downloading", "extracting"):
        raise HTTPException(409, "Still downloading — wait for it to finish or error out first")
    shutil.rmtree(config.DOWNLOADS_DIR / row["stored_dir"], ignore_errors=True)
    db.execute("DELETE FROM downloads WHERE id = %s", (download_id,))
    return {"deleted": download_id}


@app.post("/api/downloads/{download_id}/separate")
def start_download_separation(download_id: int):
    row = _download_or_404(download_id, "stored_dir, status, title, url, duration_seconds")
    if row["status"] != "done":
        raise HTTPException(409, "Audio isn't extracted yet")
    audio_path = config.DOWNLOADS_DIR / row["stored_dir"] / "audio.wav"
    if not audio_path.exists():
        raise HTTPException(409, "Extracted audio file is missing")
    upload_id = _enqueue_upload(row["title"] or row["url"], audio_path, row["duration_seconds"], list(config.AUTO_EXTRA_STEPS))
    db.update("downloads", download_id, upload_id=upload_id)
    return {"upload_id": upload_id, "status": "pending"}
