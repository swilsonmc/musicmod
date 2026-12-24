"""Drum transcription: turning a drum stem into MIDI hits.

Two methods, and the app picks the better one available for each song:

1. **From kit parts** (`transcribe_drum_parts`, method ``drum_parts``) — used
   when the drum stem has been split into kick / snare / toms / hi-hat /
   ride / crash by a drum-separation model (see ``separation.STEPS``,
   step ``drum_kit``). Each part's own stem only contains that drum, so
   "which drum was hit" is already answered by the separation; all that is
   left is finding *when*, which plain onset detection does well. Scored on
   the MDB Drums dataset (23 real recordings, hand-labelled hits) — see
   ``stem-shootout/drums/README.md`` for the numbers.

2. **Spectral heuristic** (`transcribe_drums`, method ``onset_classify``) —
   the fallback when no kit split exists. Finds onsets in the whole drum
   stem, then guesses kick / snare / closed hi-hat from where each hit's
   energy sits in the spectrum. Cheap and explainable, but much less
   accurate (also scored on MDB Drums: it mislabels most snares).

Why not a trained transcription model? madmom (unmaintained: still uses
``collections.MutableSequence`` and ``np.float``, both removed years ago)
and omnizart (needs a TensorFlow with no Python 3.12 build) were both dead
ends on this machine — see docs/RESEARCH_LOG.md.
"""
import io
from pathlib import Path

import librosa
import numpy as np
import pretty_midi
import soundfile as sf

SR = 22050
CLASSIFY_WINDOW_SEC = 0.05

# General MIDI percussion key map (channel 10) — the numbers a MIDI player
# actually understands as "kick"/"snare"/"hi-hat", not a tuning choice.
KICK, SNARE, CLOSED_HAT = 36, 38, 42
LOW_TOM, MID_TOM, HIGH_TOM = 45, 47, 50
CRASH, RIDE = 49, 51

# The stem names a drum-kit split produces (see separation.STEPS) and the
# GM note each one is written as. Toms get one of three notes by pitch.
PART_PITCH = {"kick": KICK, "snare": SNARE, "hihat": CLOSED_HAT, "ride": RIDE, "crash": CRASH, "toms": MID_TOM}
DRUM_PARTS = tuple(PART_PITCH)

SAMPLE_CLIP_SECONDS = 0.25

LOW_HZ = 150     # below this: kick
HIGH_HZ = 3000   # above this, or noisy: hi-hat
LOW_ENERGY_THRESHOLD = 0.35
HIGH_ENERGY_OR_NOISE_THRESHOLD = 0.25

# Part-based transcription settings. A separated part still carries faint
# bleed from the other drums (a kick stem has a little snare in it), so a
# hit only counts if it passes two gates:
#   PART_GATE_DB  within this many dB of that part's own typical loud hit;
#   KIT_FLOOR_DB  within this many dB of the loudest part's typical hit —
#                 without it, a part that is nothing but bleed (the toms
#                 stem of a song with no toms) still yields hits, because
#                 its own "typical loud hit" is itself bleed.
# Both chosen on half of MDB Drums' labelled recordings and checked on the
# other half (stem-shootout/drums/README.md). The kit floor is the one that
# matters: 25-30 dB won on each half; above 30 dB the part gate stops
# changing anything.
PART_HOP = 256
PART_GATE_DB = 30.0
KIT_FLOOR_DB = 30.0
PART_PEAK_WINDOW_SEC = 0.04
# Two hits of the same drum closer than this are one hit (flams aside, a
# drummer can't re-strike one drum faster than ~30 ms).
PART_MIN_GAP_SEC = 0.03


def classify_onset(window: np.ndarray, sr: int) -> int:
    if len(window) < 64:
        return SNARE
    spectrum = np.abs(np.fft.rfft(window * np.hanning(len(window))))
    freqs = np.fft.rfftfreq(len(window), 1 / sr)
    total = spectrum.sum() + 1e-9
    low_fraction = spectrum[freqs < LOW_HZ].sum() / total
    high_fraction = spectrum[freqs > HIGH_HZ].sum() / total
    noisiness = float(np.mean(librosa.zero_crossings(window)))

    if low_fraction > LOW_ENERGY_THRESHOLD:
        return KICK
    if high_fraction > HIGH_ENERGY_OR_NOISE_THRESHOLD or noisiness > HIGH_ENERGY_OR_NOISE_THRESHOLD:
        return CLOSED_HAT
    return SNARE


def transcribe_drums(audio_path: Path) -> pretty_midi.PrettyMIDI:
    """The fallback heuristic: one drum stem in, kick/snare/closed-hat hits out."""
    y, sr = librosa.load(str(audio_path), sr=SR, mono=True)
    onset_env = librosa.onset.onset_strength(y=y, sr=sr)
    onset_frames = librosa.onset.onset_detect(onset_envelope=onset_env, sr=sr, units="frames", backtrack=False)
    onset_times = librosa.frames_to_time(onset_frames, sr=sr)

    window_len = int(CLASSIFY_WINDOW_SEC * sr)
    loudest = float(onset_env.max()) or 1.0
    instrument = pretty_midi.Instrument(program=0, is_drum=True, name="drums")

    for frame, t in zip(onset_frames, onset_times):
        start_sample = int(t * sr)
        pitch = classify_onset(y[start_sample : start_sample + window_len], sr)
        velocity = int(np.clip(40 + 87 * onset_env[frame] / loudest, 1, 127))
        instrument.notes.append(pretty_midi.Note(velocity=velocity, pitch=pitch, start=float(t), end=float(t) + 0.08))

    midi = pretty_midi.PrettyMIDI()
    midi.instruments.append(instrument)
    return midi


def part_candidates(y: np.ndarray, sr: int) -> tuple[np.ndarray, np.ndarray]:
    """Every attack in one separated kit part, before any gating: (onset
    times in seconds, peak amplitude just after each). Includes the faint
    copies of other drums that bleed into the part; gate_hits() sorts those
    out."""
    if not np.any(y):
        return np.array([]), np.array([])
    env = librosa.onset.onset_strength(y=y, sr=sr, hop_length=PART_HOP)
    frames = librosa.onset.onset_detect(onset_envelope=env, sr=sr, hop_length=PART_HOP, units="frames", backtrack=False)
    if len(frames) == 0:
        return np.array([]), np.array([])
    times = librosa.frames_to_time(frames, sr=sr, hop_length=PART_HOP)
    peak_len = int(PART_PEAK_WINDOW_SEC * sr)
    # Look slightly before the detected frame too: onset_detect reports the
    # peak of the novelty curve, which can land a frame after the attack.
    back = PART_HOP
    peaks = np.array([
        float(np.max(np.abs(y[max(0, int(t * sr) - back): int(t * sr) + peak_len]), initial=0.0))
        for t in times
    ])
    return times, peaks


def typical_peak(peaks: np.ndarray) -> float:
    """A part's typical loud hit: its 95th-percentile peak, so one freak
    transient doesn't set the bar."""
    return float(np.percentile(peaks, 95)) if len(peaks) else 0.0


def gate_hits(times: np.ndarray, peaks: np.ndarray, part_ref: float, kit_ref: float,
              gate_db: float = PART_GATE_DB, kit_floor_db: float = KIT_FLOOR_DB) -> list[tuple[float, float]]:
    """The candidates that are real hits of this part, as (time, peak)."""
    floor = max(part_ref * 10 ** (-gate_db / 20), kit_ref * 10 ** (-kit_floor_db / 20))
    hits: list[tuple[float, float]] = []
    for t, peak in zip(times, peaks):
        if peak <= 0 or peak < floor:
            continue
        if hits and t - hits[-1][0] < PART_MIN_GAP_SEC:
            if peak > hits[-1][1]:
                hits[-1] = (float(t), float(peak))
            continue
        hits.append((float(t), float(peak)))
    return hits


def _tom_pitches(y: np.ndarray, sr: int, times: list[float]) -> list[int]:
    """Low / mid / high tom for each hit, by the hit's own fundamental.

    A kit's toms are tuned apart by a few semitones, so hits cluster by
    pitch. Gaps of more than ~2 semitones between neighbouring (sorted)
    pitches split the clusters; the lowest cluster becomes the low tom.
    One cluster -> all mid tom. Not separately scored (MDB Drums labels all
    toms as one class), so this only decides which tom note is written."""
    if not times:
        return []
    win = int(0.08 * sr)
    f0s = []
    for t in times:
        seg = y[int(t * sr): int(t * sr) + win]
        if len(seg) < 256:
            f0s.append(np.nan)
            continue
        spec = np.abs(np.fft.rfft(seg * np.hanning(len(seg)), n=8192))
        freqs = np.fft.rfftfreq(8192, 1 / sr)
        band = (freqs > 50) & (freqs < 500)
        f0s.append(float(freqs[band][np.argmax(spec[band])]))
    f0 = np.array(f0s)
    valid = np.sort(f0[~np.isnan(f0)])
    if len(valid) < 2:
        return [MID_TOM] * len(times)
    ratios = valid[1:] / valid[:-1]
    # Up to two split points: the two largest gaps that exceed ~2 semitones.
    candidates = [i for i in np.argsort(ratios)[::-1][:2] if ratios[i] > 2 ** (2 / 12)]
    edges = sorted(float(valid[i + 1]) for i in candidates)
    names = {0: [MID_TOM], 1: [LOW_TOM, HIGH_TOM], 2: [LOW_TOM, MID_TOM, HIGH_TOM]}[len(edges)]
    out = []
    for f in f0:
        if np.isnan(f):
            out.append(MID_TOM)
            continue
        out.append(names[sum(f >= e for e in edges)])
    return out


def load_parts(parts: dict[str, Path]) -> dict[str, tuple]:
    """Reads each kit-part stem and finds its candidate hits:
    {part: (audio, sample_rate, times, peaks)}. The slow half of
    transcribe_drum_parts, split out so the evaluation can try many gate
    settings without redoing it."""
    loaded = {}
    for part, path in parts.items():
        if part not in PART_PITCH:
            continue
        y, sr = librosa.load(str(path), sr=SR, mono=True)
        loaded[part] = (y, sr, *part_candidates(y, sr))
    return loaded


def midi_from_parts(loaded: dict[str, tuple], gate_db: float = PART_GATE_DB,
                    kit_floor_db: float = KIT_FLOOR_DB) -> pretty_midi.PrettyMIDI:
    """One drum MIDI track from load_parts() output."""
    instrument = pretty_midi.Instrument(program=0, is_drum=True, name="drums")
    refs = {part: typical_peak(peaks) for part, (_, _, _, peaks) in loaded.items()}
    kit_ref = max(refs.values(), default=0.0)
    for part, (y, sr, times, peaks) in loaded.items():
        hits = gate_hits(times, peaks, refs[part], kit_ref, gate_db, kit_floor_db)
        if not hits:
            continue
        loudest = max(p for _, p in hits) or 1.0
        pitches = _tom_pitches(y, sr, [t for t, _ in hits]) if part == "toms" else [PART_PITCH[part]] * len(hits)
        for (t, peak), pitch in zip(hits, pitches):
            velocity = int(np.clip(127 * (peak / loudest) ** 0.5, 1, 127))
            instrument.notes.append(pretty_midi.Note(velocity=velocity, pitch=pitch, start=t, end=t + 0.08))
    instrument.notes.sort(key=lambda n: (n.start, n.pitch))
    midi = pretty_midi.PrettyMIDI()
    midi.instruments.append(instrument)
    return midi


def transcribe_drum_parts(parts: dict[str, Path], gate_db: float = PART_GATE_DB,
                          kit_floor_db: float = KIT_FLOOR_DB) -> pretty_midi.PrettyMIDI:
    """Kit-part stems in ({"kick": path, "snare": path, ...}), one drum MIDI track out."""
    return midi_from_parts(load_parts(parts), gate_db, kit_floor_db)


def extract_sample_clip(midi_path: Path, audio_path: Path, pitch: int) -> bytes | None:
    """Crops a short real clip of this stem's own loudest hit of the given
    GM pitch, straight out of the real separated audio at one of its own
    already-detected onset times. Lets a drawn note play back in this
    song's own recorded timbre instead of a synthesized approximation.

    ``audio_path`` should be the cleanest audio for that drum: the kit
    part's own stem when the drums were split (main.py picks it), else the
    whole drum stem. Picks the loudest (highest-velocity) hit as the
    cleanest example. Returns WAV bytes, or None if there's no such hit."""
    midi = pretty_midi.PrettyMIDI(str(midi_path))
    candidates = [n for inst in midi.instruments for n in inst.notes if n.pitch == pitch]
    if not candidates:
        return None
    best = max(candidates, key=lambda n: n.velocity)
    info = sf.info(str(audio_path))
    start = int(best.start * info.samplerate)
    frames = int(SAMPLE_CLIP_SECONDS * info.samplerate)
    # Cymbals ring; give them room so the clip isn't chopped mid-wash.
    if pitch in (CRASH, RIDE):
        frames *= 4
    clip, sr = sf.read(str(audio_path), start=start, frames=frames, always_2d=True, dtype="float32")
    if len(clip) == 0:
        return None
    buf = io.BytesIO()
    # FLOAT, not the default PCM_16: a separated stem's peaks aren't
    # guaranteed to sit inside [-1, 1] (see common.py's save_audio() for the
    # same reasoning) — PCM_16 would silently hard-clip a hot transient.
    sf.write(buf, clip, sr, format="WAV", subtype="FLOAT")
    return buf.getvalue()
