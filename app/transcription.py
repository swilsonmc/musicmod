"""Audio -> MIDI for each separated stem.

Method per stem:
  * Basic Pitch (Spotify) for anything that plays chords — other, guitar,
    piano, and backing vocals (where each harmony line becomes its own run
    of notes, so the parts of a harmony can be edited and re-voiced
    separately even when the audio can't be unmixed further);
  * pYIN single-line pitch tracking (librosa) for vocals, lead vocals and
    bass, which play one note at a time;
  * drums: from the kit-part stems when the drum_kit split exists (each
    drum found in its own stem), else an onset + spectrum heuristic — see
    drum_transcription.py, where both are scored on real labelled drums.

Kit-part stems (kick, snare, ...) get no MIDI of their own: their hits are
the drums stem's MIDI.

Note times are real seconds, not snapped to a beat grid — tempo and beat
detection come later, when notation export needs them.
"""
import time
from pathlib import Path
from typing import Callable

import librosa
import numpy as np
import pretty_midi
from scipy.signal import medfilt

from .drum_transcription import DRUM_PARTS

METHOD_BY_STEM = {
    "vocals": "pyin", "lead_vocals": "pyin", "bass": "pyin",
    "other": "basic_pitch", "guitar": "basic_pitch", "piano": "basic_pitch", "backing_vocals": "basic_pitch",
    "drums": "onset_classify",  # becomes "drum_parts" when the kit has been split
}

# Search range for the single-line tracker; narrower is faster and avoids octave errors.
PYIN_RANGES = {"bass": ("E1", "G4"), "vocals": ("C2", "C6"), "lead_vocals": ("C2", "C6")}

# General MIDI programs, so a downloaded .mid sounds roughly right in other software.
# Drums ignore this — is_drum=True selects the GM percussion map by note number instead.
GM_PROGRAM = {
    "vocals": 53, "lead_vocals": 53, "backing_vocals": 52,  # Voice Oohs, Choir Aahs
    "bass": 33, "other": 0, "drums": 0,  # Electric Bass (finger), Acoustic Grand Piano
    "guitar": 25, "piano": 0,  # Acoustic Guitar (steel), Acoustic Grand Piano
}

PYIN_SR = 22050
PYIN_HOP = 256
MIN_NOTE_SECONDS = 0.08


def transcribe_basic_pitch(audio_path: Path) -> pretty_midi.PrettyMIDI:
    # Imported here: basic_pitch logs backend warnings on import, and only this path needs it.
    from basic_pitch import ICASSP_2022_MODEL_PATH
    from basic_pitch.inference import predict

    _, midi, _ = predict(str(audio_path), ICASSP_2022_MODEL_PATH)
    return midi


def transcribe_pyin(audio_path: Path, lowest: str, highest: str) -> pretty_midi.PrettyMIDI:
    y, sr = librosa.load(str(audio_path), sr=PYIN_SR, mono=True)
    f0, voiced, _ = librosa.pyin(
        y, fmin=librosa.note_to_hz(lowest), fmax=librosa.note_to_hz(highest),
        sr=sr, frame_length=2048, hop_length=PYIN_HOP,
    )
    rms = librosa.feature.rms(y=y, frame_length=2048, hop_length=PYIN_HOP)[0][: len(f0)]

    pitch = np.full(len(f0), -1)
    pitch[voiced] = np.round(librosa.hz_to_midi(f0[voiced])).astype(int)
    # Vibrato that crosses a semitone boundary would otherwise shatter one sung note into many.
    pitch = medfilt(pitch, kernel_size=5).astype(int)

    frame_seconds = PYIN_HOP / sr
    loudest = float(rms.max()) or 1.0
    instrument = pretty_midi.Instrument(program=0)

    start = 0
    for i in range(1, len(pitch) + 1):
        if i < len(pitch) and pitch[i] == pitch[start]:
            continue
        p = pitch[start]
        duration = (i - start) * frame_seconds
        if p >= 0 and duration >= MIN_NOTE_SECONDS:
            velocity = int(np.clip(30 + 90 * rms[start:i].mean() / loudest, 1, 127))
            instrument.notes.append(pretty_midi.Note(
                velocity=velocity, pitch=int(p), start=start * frame_seconds, end=i * frame_seconds,
            ))
        start = i

    midi = pretty_midi.PrettyMIDI()
    midi.instruments.append(instrument)
    return midi


def method_for(stem_name: str, kit_parts: dict[str, Path] | None = None) -> str:
    if stem_name == "drums" and kit_parts:
        return "drum_parts"
    return METHOD_BY_STEM[stem_name]


def transcribe_stem(
    stem_name: str, audio_path: Path, kit_parts: dict[str, Path] | None = None,
) -> pretty_midi.PrettyMIDI:
    method = method_for(stem_name, kit_parts)
    if method == "basic_pitch":
        midi = transcribe_basic_pitch(audio_path)
    elif method == "drum_parts":
        from .drum_transcription import transcribe_drum_parts
        midi = transcribe_drum_parts(kit_parts)
    elif method == "onset_classify":
        from .drum_transcription import transcribe_drums
        midi = transcribe_drums(audio_path)
    else:
        midi = transcribe_pyin(audio_path, *PYIN_RANGES[stem_name])
    for instrument in midi.instruments:
        if not instrument.is_drum:
            instrument.program = GM_PROGRAM[stem_name]
        instrument.name = stem_name
    return midi


def save_notes(midi_path: Path, notes: list[list[float]], is_drum: bool, program: int) -> int:
    """Overwrites a stem's MIDI file with edited notes. Returns the new note count."""
    midi = pretty_midi.PrettyMIDI()
    instrument = pretty_midi.Instrument(program=program, is_drum=is_drum)
    for pitch, start, end, velocity in notes:
        if end > start:
            instrument.notes.append(pretty_midi.Note(
                velocity=max(1, min(127, int(velocity))), pitch=int(pitch), start=float(start), end=float(end),
            ))
    midi.instruments.append(instrument)
    midi.write(str(midi_path))
    return len(instrument.notes)


def _keep_previous(path: Path) -> None:
    """Moves an existing MIDI file aside (into previous/) instead of letting a
    new transcription overwrite it: it may hold hand edits from the piano
    roll, which a re-run would otherwise destroy without a trace."""
    if path.exists():
        keep = path.parent / "previous"
        keep.mkdir(exist_ok=True)
        path.rename(keep / f"{path.stem}.{time.strftime('%Y%m%d-%H%M%S')}{path.suffix}")


def transcribe_stems(
    stems: dict[str, Path], out_dir: Path,
    on_progress: Callable[[int | None, str], None] = lambda pct, detail: None,
    only: list[str] | None = None,
) -> dict[str, tuple[Path, str, int]]:
    """Returns {stem_name: (midi_path, method, note_count)} for every stem
    that has a method (or just those in ``only``). ``stems`` is every stem
    of the upload, so drums can find its kit parts.

    on_progress(pct, detail) — no per-stem percentage is available from any
    of the methods, so pct is "stems finished so far / stems to do"."""
    out_dir.mkdir(parents=True, exist_ok=True)
    kit_parts = {name: path for name, path in stems.items() if name in DRUM_PARTS}
    todo = [s for s in stems if s in METHOD_BY_STEM and (only is None or s in only)]
    results = {}
    for n, stem_name in enumerate(todo, 1):
        method = method_for(stem_name, kit_parts)
        on_progress(round(100 * (n - 1) / len(todo)),
                    f"Transcribing {stem_name.replace('_', ' ')} ({n} of {len(todo)}, {method.replace('_', ' ')})…")
        midi = transcribe_stem(stem_name, stems[stem_name], kit_parts)
        path = out_dir / f"{stem_name}.mid"
        _keep_previous(path)
        midi.write(str(path))
        results[stem_name] = (path, method, sum(len(i.notes) for i in midi.instruments))
    return results


def notes_json(midi_path: Path) -> list[list[float]]:
    """[[pitch, start_seconds, end_seconds, velocity], ...] for the piano-roll view."""
    midi = pretty_midi.PrettyMIDI(str(midi_path))
    return [
        [n.pitch, round(n.start, 4), round(n.end, 4), n.velocity]
        for inst in midi.instruments for n in inst.notes
    ]
