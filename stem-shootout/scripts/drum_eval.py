"""Score drum transcription against MDB Drums' hand-labelled hits.

MDB Drums (Southall et al., ISMIR 2017; CC BY-NC-SA 4.0;
https://github.com/CarlSouthall/MDBDrums) is 23 real drum recordings from
MedleyDB with every hit labelled by class: KD (kick), SD (snare), HH
(hi-hat), TT (toms), CY (cymbals), OT (other, ignored here).

Compares the app's two drum transcribers (app/drum_transcription.py):

  heuristic  whole drum stem -> onsets -> kick/snare/hat by spectrum
  parts      drum stem split into kit parts by a drum-separation model
             (run beforehand, see --parts-dir) -> onsets per part

A hit counts as found if a transcribed hit of the same class lies within
50 ms of it (the usual drum-transcription tolerance, as in MIREX).
Precision / recall / F are pooled over all hits of all tracks.

The parts method has two tunable settings (dt.PART_GATE_DB, how far below
a part's own typical hit still counts, and dt.KIT_FLOOR_DB, how far below
the loudest part's typical hit still counts). To keep that honest they are
chosen on the odd-numbered tracks and reported on the even-numbered ones,
and the other way round; the results show both folds.

Usage:
  python drum_eval.py --dataset /path/to/mdb_drums \
      [--parts-dir /path/to/drumsep_output --parts-model MDX23C-DrumSep-aufr33-jarredou.ckpt] \
      [--out ../drums/results.json]

--dataset needs drum_only/<Track>_Drum.wav and class/<Track>_class.txt
(the layout of the MDB Drums repo). --parts-dir holds audio-separator's
output for each drum_only file: <Track>_Drum_(kick)_<model>.wav etc.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

import mir_eval
import numpy as np

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from app import drum_transcription as dt  # noqa: E402

CLASSES = ["KD", "SD", "HH", "TT", "CY"]
WINDOW = 0.05

PITCH_CLASS = {
    dt.KICK: "KD", dt.SNARE: "SD", dt.CLOSED_HAT: "HH", 46: "HH",
    dt.LOW_TOM: "TT", dt.MID_TOM: "TT", dt.HIGH_TOM: "TT", 43: "TT", 48: "TT",
    dt.CRASH: "CY", dt.RIDE: "CY", 57: "CY", 59: "CY",
}
# audio-separator's output label for each kit part -> the app's stem name
DRUMSEP_LABELS = {"kick": "kick", "snare": "snare", "toms": "toms", "hh": "hihat", "ride": "ride", "crash": "crash"}


def load_reference(path: Path) -> dict[str, np.ndarray]:
    by_class = defaultdict(list)
    for line in path.read_text().splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] in CLASSES:
            by_class[parts[1]].append(float(parts[0]))
    return {c: np.array(sorted(by_class[c])) for c in CLASSES}


def by_class(midi) -> dict[str, np.ndarray]:
    out = defaultdict(list)
    for inst in midi.instruments:
        for n in inst.notes:
            c = PITCH_CLASS.get(n.pitch)
            if c:
                out[c].append(n.start)
    return {c: np.array(sorted(out[c])) for c in CLASSES}


def count(ref: np.ndarray, est: np.ndarray) -> tuple[int, int, int]:
    """(true positives, false positives, false negatives) for one class of one track."""
    if len(ref) == 0 or len(est) == 0:
        return 0, len(est), len(ref)
    tp = len(mir_eval.util.match_events(ref, est, WINDOW))
    return tp, len(est) - tp, len(ref) - tp


def summarise(counts: dict[str, list[int]]) -> dict:
    out = {}
    total = [0, 0, 0]
    for c in CLASSES:
        tp, fp, fn = counts[c]
        total = [a + b for a, b in zip(total, (tp, fp, fn))]
        out[c] = prf(tp, fp, fn)
    out["all"] = prf(*total)
    return out


def prf(tp: int, fp: int, fn: int) -> dict:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return {"precision": round(p, 3), "recall": round(r, 3), "f": round(f, 3), "hits": tp + fn}


def part_files(parts_dir: Path, track_stem: str) -> dict[str, Path]:
    found = {}
    for f in parts_dir.glob(f"{track_stem}_(*)*.wav"):
        label = f.name[len(track_stem) + 2:].split(")")[0].lower()
        if label in DRUMSEP_LABELS:
            found[DRUMSEP_LABELS[label]] = f
    return found


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dataset", required=True, type=Path)
    ap.add_argument("--parts-dir", type=Path)
    ap.add_argument("--parts-model", default="MDX23C-DrumSep-aufr33-jarredou.ckpt")
    ap.add_argument("--gates", default="15,20,25,30,35,40,50", help="per-part gates (dB) to try")
    ap.add_argument("--floors", default="20,25,30,35,40,50,200", help="kit-wide floors (dB) to try; 200 = effectively off")
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()

    tracks = sorted(p.name[: -len("_Drum.wav")] for p in (args.dataset / "drum_only").glob("*_Drum.wav"))
    if not tracks:
        sys.exit(f"No drum_only/*_Drum.wav under {args.dataset}")
    if args.parts_dir:
        # Splitting all 23 takes hours on a CPU: score whichever tracks have
        # been split so far, and the heuristic on the same ones.
        split = [t for t in tracks if len(part_files(args.parts_dir, f"{t}_Drum")) >= 6]
        if not split:
            sys.exit(f"No track in {args.parts_dir} has all 6 kit parts yet")
        if len(split) < len(tracks):
            print(f"scoring the {len(split)} of {len(tracks)} tracks split so far", file=sys.stderr)
        tracks = split
    refs = {t: load_reference(args.dataset / "class" / f"{t}_class.txt") for t in tracks}

    # Heuristic: one pass, no settings to choose.
    heur = {c: [0, 0, 0] for c in CLASSES}
    heur_counts = {}
    for t in tracks:
        est = by_class(dt.transcribe_drums(args.dataset / "drum_only" / f"{t}_Drum.wav"))
        heur_counts[t] = {c: count(refs[t][c], est[c]) for c in CLASSES}
        for c in CLASSES:
            heur[c] = [a + b for a, b in zip(heur[c], heur_counts[t][c])]
    results = {"dataset": f"MDB Drums ({len(tracks)} tracks)", "tracks": tracks,
               "window_seconds": WINDOW, "heuristic": summarise(heur)}
    print("heuristic:", json.dumps(results["heuristic"]["all"]))

    if args.parts_dir:
        gates = [float(g) for g in args.gates.split(",")]
        floors = [float(f) for f in args.floors.split(",")]
        combos = [(g, f) for g in gates for f in floors]
        # counts[(gate, floor)][track] = {class: (tp, fp, fn)}. The slow part
        # (reading audio, finding onsets) runs once per track; each setting
        # only re-applies the gates.
        counts: dict[tuple, dict[str, dict[str, tuple]]] = {c: {} for c in combos}
        for t in tracks:
            files = part_files(args.parts_dir, f"{t}_Drum")
            if len(files) < 6:
                sys.exit(f"{t}: expected 6 kit parts in {args.parts_dir}, found {sorted(files)}")
            loaded = dt.load_parts(files)
            for combo in combos:
                est = by_class(dt.midi_from_parts(loaded, *combo))
                counts[combo][t] = {c: count(refs[t][c], est[c]) for c in CLASSES}
            print(f"  scored {t}", file=sys.stderr)

        def pooled(combo: tuple, subset: list[str]) -> dict:
            tot = {c: [0, 0, 0] for c in CLASSES}
            for t in subset:
                for c in CLASSES:
                    tot[c] = [a + b for a, b in zip(tot[c], counts[combo][t][c])]
            return summarise(tot)

        def heur_on(subset):
            tot = {c: [0, 0, 0] for c in CLASSES}
            for t in subset:
                for c in CLASSES:
                    tot[c] = [a + b for a, b in zip(tot[c], heur_counts[t][c])]
            return summarise(tot)

        odd, even = tracks[0::2], tracks[1::2]
        folds = []
        for tune, test, name in ((odd, even, "tuned on odd, scored on even"), (even, odd, "tuned on even, scored on odd")):
            best = max(combos, key=lambda c: pooled(c, tune)["all"]["f"])
            folds.append({"fold": name, "gate_db": best[0], "kit_floor_db": best[1],
                          "scores": pooled(best, test), "heuristic_same_tracks": heur_on(test)})
        app_default = (dt.PART_GATE_DB, dt.KIT_FLOOR_DB)
        results["parts"] = {
            "model": args.parts_model,
            "per_setting_all_tracks": {f"gate {g:g} / floor {f:g}": pooled((g, f), tracks)["all"] for g, f in combos},
            "folds": folds,
            "app_default": {"gate_db": app_default[0], "kit_floor_db": app_default[1],
                            "all_tracks": pooled(app_default, tracks) if app_default in counts else None},
        }
        for f in folds:
            print(f["fold"], "gate", f["gate_db"], "floor", f["kit_floor_db"], json.dumps(f["scores"]["all"]),
                  "| heuristic", json.dumps(f["heuristic_same_tracks"]["all"]))

    text = json.dumps(results, indent=2)
    print(text)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n")


if __name__ == "__main__":
    main()
