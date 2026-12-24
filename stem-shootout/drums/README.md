# How good is musicmod's drum MIDI?

musicmod writes the drum stem as MIDI: one note per hit, on the General MIDI
note for that drum (kick 36, snare 38, hi-hat 42, toms 45/47/50, crash 49,
ride 51). This folder measures how often those notes are right.

## The two methods

- **Kit split** (used whenever the song has had its drum-kit step):
  MDX23C DrumSep first splits the drum stem into kick, snare, toms,
  hi-hat, ride and crash, then each hit is found in its own drum's stem
  (`midi_from_parts` in [`app/drum_transcription.py`](../../app/drum_transcription.py)).
  Every part stem also carries faint copies of the other drums ("bleed"),
  so a hit only counts if it is loud enough twice over: within
  `PART_GATE_DB` of that part's own typical loud hit, and within
  `KIT_FLOOR_DB` of the loudest part's typical hit. The second test is what
  stops a part that is nothing but bleed (the toms stem of a song with no
  toms) from producing notes.
- **Heuristic** (the fallback, for songs without the drum-kit step): an
  onset detector on the mixed drum stem, each hit labelled kick, snare or
  hi-hat by where its energy sits in the spectrum.

## The test

[MDB Drums](https://github.com/CarlSouthall/MDBDrums) (Southall et al.,
ISMIR 2017; CC BY-NC-SA 4.0): 23 real drum recordings from MedleyDB, every
hit labelled by hand. A transcribed hit is correct if it's the right kind
of drum within 50 ms of a labelled one. Scores are precision (how many
transcribed hits are real), recall (how many real hits were found) and
**F**, which balances the two (1.0 is perfect).

The two thresholds were chosen without peeking: try every combination on
the odd-numbered recordings, score the best one on the even-numbered ones,
then the other way round.

## Results (first 7 of 23 recordings, 2,623 hits)

Splitting a drum recording takes about 10-20 times its length on the
development laptop, so the full set is still running; these are the first
seven. Regenerate with the command at the bottom; `results.json` has every
setting tried.

| method | F | precision | recall |
|---|---|---|---|
| heuristic (no kit split) | 0.45 | 0.54 | 0.39 |
| kit split, part gate 30 dB, kit floor 30 dB (**the default**) | **0.82** | 0.83 | 0.81 |
| kit split, kit floor 40 dB (the first guess) | 0.79 | 0.75 | 0.84 |
| kit split, no kit floor | 0.42 | 0.28 | 0.84 |

Held out: tuned on the odd recordings (best: 30 / 30) and scored on the
even ones, F 0.84 against the heuristic's 0.47 on the same recordings;
tuned on the even ones (20 / 25) and scored on the odd ones, 0.75 against
0.45.

By drum, at the default:

| | kick | snare | hi-hat | toms | cymbals |
|---|---|---|---|---|---|
| kit split | 0.96 | 0.72 | 0.87 | 0.65 | 0.37 |
| heuristic | 0.72 | 0.02 | 0.56 | 0 | 0 |

What this says:

- **The kit split nearly doubles accuracy**, and the heuristic is worse
  than it looks overall: it almost never finds a snare and can't produce
  toms or cymbals at all.
- **The kit floor is the setting that matters.** Without it, precision
  falls to 0.28. The per-part gate makes no difference above 30 dB.
- **Cymbals are the weak spot** (many false hits: precision 0.24). They
  ring for a long time and bleed into every other part; there are also
  few of them in these recordings (19 hits), so the number is rough.

The drum-kit model's default looks at each moment through 4 overlapping
windows. Halving that (`DRUM_KIT_OVERLAP=2` in musicmod's settings) halves
its run time; its effect on these scores is being measured.

## Re-running it

Download MDB Drums into a folder (it has `drum_only/`, `class/` and so on).
Its recordings are mono and the drum-kit model expects stereo, so make
stereo copies, split those with the drum-kit model, then score:

```bash
cd /path/to/mdb_drums
mkdir -p stereo
for f in drum_only/*_Drum.wav; do ffmpeg -loglevel error -i "$f" -ac 2 "stereo/$(basename "$f")"; done
/path/to/musicmod/venv/bin/audio-separator stereo/*_Drum.wav \
    -m MDX23C-DrumSep-aufr33-jarredou.ckpt --output_dir drumsep --output_format WAV \
    --model_file_dir /path/to/musicmod/storage/models
cd /path/to/musicmod/stem-shootout/scripts
../../venv/bin/python drum_eval.py --dataset /path/to/mdb_drums \
    --parts-dir /path/to/mdb_drums/drumsep --out ../drums/results.json
```

Without `--parts-dir` it scores the heuristic only. With it, it scores
whichever recordings have been split so far.
