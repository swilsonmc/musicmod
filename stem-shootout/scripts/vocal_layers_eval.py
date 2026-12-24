"""Score lead-vs-backing vocal splitting ("karaoke" models) on a song whose
release has separate lead and backing vocal tracks.

In the app, the vocal_layers step runs a karaoke model on the vocals stem:
the model keeps the lead singer and moves everything else (here: the
backing vocals) to its second output. This measures how well that works:

  input "truth"     the real vocals (lead + backing tracks summed) — the
                    model's best case, isolating the karaoke model itself
  input <file>      a vocal model's output (what the app really feeds it),
                    e.g. ../data/songs/<song>/estimates/<model>/vocals.wav

against the real lead and backing tracks, with museval SDR (median over 1 s
windows, as everywhere in the shootout). Two baselines with no model at all
put the numbers in context:

  no split          lead = the whole input, backing = silence
  mid/side          lead = what's identical in both channels (centre),
                    backing = the rest. Lead vocals are usually mixed dead
                    centre and backing vocals wider, so this is the obvious
                    no-AI trick; a model has to beat it to be worth an hour.

Usage (from stem-shootout/scripts):
  ../../venv/bin/python vocal_layers_eval.py --song a_light_that_never_comes_6stem \\
      --raw-dir ../data/songs/a_light_that_never_comes/reference_raw \\
      --lead Lead_Vocals.wav --backing BG_Vocals.wav \\
      --models mel_band_roformer_karaoke_becruily.ckpt,bs_roformer_karaoke_frazer_becruily.ckpt \\
      [--input truth|path/to/vocals.wav] [--out ../data/songs/<song>/vocal_layers_<input>.json]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import museval
import numpy as np

from common import load_audio, match_length, save_audio
from separate import run_model

DATA = Path(__file__).resolve().parent.parent / "data" / "songs"
LEAD_LABELS = ("lead_vocals", "vocals")
BACKING_LABELS = ("backing_vocals", "instrumental")


def scaled_references(vocals_ref: np.ndarray, lead_raw: np.ndarray, backing_raw: np.ndarray):
    """The shootout's reference vocals are the raw lead + backing tracks,
    scaled (peak-normalised with the rest of the mix). Recover that one
    scale factor by least squares so lead and backing match it exactly."""
    vocals_ref, lead_raw, backing_raw = match_length(vocals_ref, lead_raw, backing_raw)
    summed = lead_raw + backing_raw
    k = float(np.sum(vocals_ref * summed) / np.sum(summed * summed))
    residual = np.sqrt(np.mean((vocals_ref - k * summed) ** 2)) / (np.sqrt(np.mean(vocals_ref ** 2)) + 1e-12)
    if residual > 0.05:
        sys.exit(f"lead + backing don't add up to the reference vocals (relative error {residual:.2f}): "
                 "wrong files, or the references were time-shifted")
    return k * lead_raw, k * backing_raw


def sdr(references: list[np.ndarray], estimates: list[np.ndarray]) -> list[float]:
    refs, ests = [], []
    for r, e in zip(references, estimates):
        r, e = match_length(r, e)
        refs.append(r)
        ests.append(e)
    n = min(len(r) for r in refs)
    scores = museval.evaluate(np.stack([r[:n] for r in refs]), np.stack([e[:n] for e in ests]))[0]
    return [round(float(np.nanmedian(s)), 2) for s in scores]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--song", required=True, help="song folder under data/songs with reference_aligned/vocals.wav")
    ap.add_argument("--raw-dir", required=True, type=Path)
    ap.add_argument("--lead", required=True)
    ap.add_argument("--backing", required=True)
    ap.add_argument("--models", default="", help="comma-separated karaoke models (may be empty: baselines only)")
    ap.add_argument("--input", default="truth")
    ap.add_argument("--overlap", type=int, help="override the models' window overlap (audio-separator --mdxc_overlap)")
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()

    song = DATA / args.song
    vocals_ref = load_audio(song / "reference_aligned" / "vocals.wav")
    lead_ref, backing_ref = scaled_references(
        vocals_ref, load_audio(args.raw_dir / args.lead), load_audio(args.raw_dir / args.backing))

    work = song / "estimates" / "vocal_layers" / ("truth" if args.input == "truth" else Path(args.input).parent.name)
    work.mkdir(parents=True, exist_ok=True)
    input_path = work / "input_vocals.wav"
    if args.input == "truth":
        save_audio(input_path, lead_ref + backing_ref)
    else:
        save_audio(input_path, load_audio(Path(args.input)))
    mix = load_audio(input_path)

    results = {"song": args.song, "input": args.input, "scores": {}}

    def report(name: str, lead_est: np.ndarray, backing_est: np.ndarray, **extra):
        lead_sdr, backing_sdr = sdr([lead_ref, backing_ref], [lead_est, backing_est])
        results["scores"][name] = {"lead_SDR": lead_sdr, "backing_SDR": backing_sdr, **extra}
        print(f"{name:<45} lead {lead_sdr:6.2f} dB   backing {backing_sdr:6.2f} dB", flush=True)

    # Baselines. museval refuses an estimate that is "silent", which it tests
    # as left + right == 0 at every sample: true of real silence, and also of
    # the side signal (left-minus-centre is exactly minus right-minus-centre).
    # An inaudible noise floor (-120 dB) makes both scoreable.
    rng = np.random.default_rng(0)
    floor = lambda: rng.normal(0, 1e-6, mix.shape)
    report("no split (lead = whole input)", mix, floor())
    mid = mix.mean(axis=1, keepdims=True).repeat(2, axis=1)
    report("mid/side (lead = centre)", mid, mix - mid + floor())

    extra = ["--mdxc_overlap", str(args.overlap)] if args.overlap else []
    for model in [m for m in args.models.split(",") if m]:
        name = f"{model} @ overlap {args.overlap}" if args.overlap else model
        folder = f"{model}@ov{args.overlap}" if args.overlap else model
        manifest = run_model(input_path, model, work, extra, folder)
        lead = next((manifest[l] for l in LEAD_LABELS if l in manifest), None)
        backing = next((manifest[l] for l in BACKING_LABELS if l in manifest), None)
        if not lead or not backing:
            print(f"{model}: unexpected outputs {sorted(manifest)}", file=sys.stderr)
            continue
        timing = json.loads((work / folder / "timing.json").read_text())
        report(name, load_audio(Path(lead)), load_audio(Path(backing)),
               outputs={"lead": Path(lead).name, "backing": Path(backing).name},
               seconds=timing["seconds"], audio_seconds=round(len(mix) / 44100, 1))

    text = json.dumps(results, indent=2)
    suffix = f"_ov{args.overlap}" if args.overlap else ""
    out = args.out or song / f"vocal_layers_{'truth' if args.input == 'truth' else work.name}{suffix}.json"
    out.write_text(text + "\n")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
