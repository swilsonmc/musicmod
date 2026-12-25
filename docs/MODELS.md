# Which AI models musicmod uses, and why

Every model here was chosen by measuring it against real recordings, not by
reputation. This page gives the choices, the numbers behind them, what was
tried and rejected, and how to try a different model yourself.

## How "better" is measured

**Separation** is scored with **SDR** (signal-to-distortion ratio), the
standard measure in source-separation research, computed with
[museval](https://github.com/sigsep/sigsep-mus-eval). It compares a model's
output stem with the *real* stem from the recording session, in decibels:
higher is better; +3 dB means the leftover error (other instruments, gaps,
artefacts) has half the energy; around 10 dB and above usually sounds clean.
Per-stem SDR doesn't depend on what else the model outputs, so a 2-stem
vocal model and a 6-stem model can be compared on their vocals directly.

Real stems are rare. [`stem-shootout/`](../stem-shootout/) uses songs whose
artists released them (remix contests, Creative Commons) plus mixes built
from Creative Commons recordings of single instruments: see its
[README](../stem-shootout/README.md) for the songs and their licenses, and
[LEADERBOARD.md](../stem-shootout/LEADERBOARD.md) for every score.

**Drum transcription** is scored against
[MDB Drums](https://github.com/CarlSouthall/MDBDrums), 23 real drum
recordings with every hit labelled by hand: a transcribed hit counts if it
is the right kind of drum and within 50 ms of a real one. Results are
**F-measure** (0 to 1), which balances hits missed against hits invented.

Speeds are minutes of computer time per minute of music on the development
laptop (2014 quad-core i7, no usable GPU).

## The models in use

| Step | Model (setting) | Author | Size | Speed |
|---|---|---|---|---|
| Vocals | `vocals_mel_band_roformer.ckpt` (`VOCAL_MODEL`) | Kimberley Jensen | 0.9 GB | ≈ 3.2× |
| Drums, bass, guitar, piano, other | `BS-Roformer-SW.ckpt` (`INSTRUMENTAL_MODEL`) | jarredou | 0.7 GB | ≈ 8.8× |
| Drum kit (optional) | `MDX23C-DrumSep-aufr33-jarredou.ckpt` (`DRUM_KIT_MODEL`) | aufr33, jarredou | 0.4 GB | ≈ 10× |
| Lead & backing vocals (optional) | `mel_band_roformer_karaoke_becruily.ckpt` (`VOCAL_LAYERS_MODEL`) | becruily | 1.7 GB | ≈ 7× (estimate) |

All four run through
[python-audio-separator](https://github.com/nomadkaraoke/python-audio-separator),
which downloads them from their authors' releases on first use. They are
the work of the music-separation community (largely the people around
[UVR](https://github.com/Anjok07/ultimatevocalremovergui) and its Discord);
each has its own license.

## Vocals

The vocals come from a dedicated vocal model rather than from the 6-stem
model's vocal output, because specialists win clearly. The first round
(October 2026; SDR, dB):

| Model | A Light That Never Comes | Discipline | Nude | Average |
|---|---|---|---|---|
| **Mel-Band Roformer duality v2** (in use until December 2026) | **11.60** | **-2.83** | **7.07** | **5.28** |
| Demucs v4 fine-tuned (`htdemucs_ft`) | 6.35 | -3.01 | 6.44 | 3.26 |
| Demucs v4 (`htdemucs`) | 6.29 | -3.55 | 6.30 | 3.01 |
| MDX-Net Kim Vocal 2 | 7.66 | -4.48 | 5.70 | 2.96 |
| BS-Roformer SW's own vocal output | 11.22 | | | |

("Discipline" is a hard case for every model: heavily processed vocals
inside a dense industrial mix.)

**December 2026: Kimberley Jensen's Mel-Band Roformer replaced duality
v2.** On A Light That Never Comes it scored 12.04 dB against duality's
11.64, and took 46 minutes against 96 on the same laptop under the same
load. audio-separator publishes per-song scores on 11 songs of the MUSDB18
benchmark for both: the median is a tie (12.60 vs 12.61), Kim's is ahead
on 8 of the 11, and never behind by more than 0.09 dB. As good or better,
in half the time. (Nude and Discipline, the other songs with real vocal
stems, had no audio on the laptop where this was measured.)

Songs separated before the switch keep their duality vocals; the player
marks them "older model" and offers a re-run, which would gain at most a
few tenths of a dB.

A third candidate, becruily's vocal model
(`mel_band_roformer_vocals_becruily.ckpt`), is still being measured.

## Drums, bass, guitar, piano, other

One 6-stem model does all five. BS-Roformer SW replaced Demucs v4
(`htdemucs`, 4 stems, then `htdemucs_6s`, 6 stems) after winning almost every
comparison:

| Stem | BS-Roformer SW | Demucs v4 6-stem | Songs scored |
|---|---|---|---|
| Drums | **18.25** | 13.94 | 4 |
| Bass | **15.45** | 12.05 | 3 |
| Guitar | **11.44** | 4.98 | 6 |
| Piano | **9.36** | 3.08 | 7 |
| Other | **7.14** | 1.82 | 5 |

Songs separated before the switch have four stems (guitar and piano still
inside "other"); the player marks them "made with an older model" and
re-running the step adds the two new stems.

The same SW weights were first run through a separate program,
`bs-roformer-infer`. audio-separator, which has shipped them since version
0.49, does markedly better on A Light That Never Comes (SDR dB):

| | vocals | drums | bass | guitar | piano | other |
|---|---|---|---|---|---|---|
| audio-separator (in use) | **11.22** | **16.10** | **9.58** | **4.02** | 2.46 | **2.06** |
| bs-roformer-infer | 9.23 | 14.41 | 3.32 | 0.00 | **4.18** | 0.00 |

The table above (several songs) was measured with bs-roformer-infer;
those songs are being re-scored with audio-separator's version, which will
replace these numbers.

## Drum kit

The drum stem can be split further into kick, snare, toms, hi-hat, ride and
crash by DrumSep, an MDX23C model trained on drum kits. It reads only the
drum stem, which is far easier than finding a snare inside a whole song.

Its main job in musicmod is the **drum MIDI**. Without it, the drums are
transcribed from the mixed drum stem by an onset detector plus a guess at
kick / snare / hi-hat from where each hit's energy sits — a heuristic that
was never good. With it, each hit is simply found in its own drum's stem.
On MDB Drums:

| method | F (1.0 = perfect) |
|---|---|
| heuristic on the mixed drum stem | 0.45 |
| **kit split** (default settings) | **0.82** |

That is on the first 7 of MDB Drums' 23 recordings (2,623 labelled hits);
the rest are still being split. By drum, the kit split scores kick 0.96,
hi-hat 0.87, snare 0.72, toms 0.65 and cymbals 0.37; the heuristic finds
almost no snares and no toms or cymbals at all. Method, the two bleed
thresholds and how they were chosen: [stem-shootout/drums/README.md](../stem-shootout/drums/README.md).

The drum-kit model's default looks at each moment through 4 overlapping
windows; `DRUM_KIT_OVERLAP=2` halves its time. Whether that costs drum MIDI
accuracy is being measured.

## Lead and backing vocals

The vocal stem can be split into the lead singer and everything else (the
backing vocals and harmonies) by a "karaoke" model: one trained to keep the
lead vocal and remove the rest. In musicmod it reads the vocal stem, so the
"rest" it removes is exactly the backing vocals.

Measured on A Light That Never Comes, whose stems include separate lead
and backing vocal tracks (`stem-shootout/scripts/vocal_layers_eval.py`),
with the real vocals as input. Two no-model baselines set the bar: calling
the whole input "lead" scores lead 3.48 dB, backing 0.0 dB; taking the
centre of the stereo image as lead and the sides as backing does no better
(3.33 / 0.0), because this song's backing vocals are mixed in the centre
too.

The karaoke model was scored on a 60-second stretch of the song (1:35 to
2:35, where lead and backing vocals overlap most), on which the baselines
score lead 3.23 dB and backing 0.0 dB:

| karaoke model (becruily) | lead | backing | time on mintbox |
|---|---|---|---|
| overlap 8 (the model's own setting) | 11.97 dB | 5.62 dB | 48 min |
| **overlap 2 (musicmod's default)** | **12.08 dB** | **5.62 dB** | **13 min** |

So it lifts the lead by almost 9 dB over doing nothing and pulls out
backing vocals that the baselines cannot separate at all. The overlap
setting is how many overlapping windows the model looks at each moment
through before averaging them; run time grows in proportion. Here 2
windows scored the same as 8 in about a quarter of the time, so musicmod
sets `VOCAL_LAYERS_OVERLAP=2` (the vocal model uses 2 as well). One
excerpt of one song is a small test; set it back to 8 if you hear a
difference. (Both runs shared a busy computer with other work, so the
times are long; their ratio is what counts.)

## Tried and not used

- **Demucs v4** (`htdemucs`, `htdemucs_ft`, `htdemucs_6s`): the previous
  instrument models; beaten on every stem above. `htdemucs_6s`'s guitar and
  piano were often worse than silence (negative SDR).
- **MDX-Net Kim Vocal 2**, the earlier vocal choice: 2.3 dB behind duality on
  average.
- **UVR MDX-Net Karaoke 2** for lead/backing (2026-10): lead 3.7 dB, backing
  -12.0 dB on A Light That Never Comes — not usable.
- **MuScriptor** (multi-instrument transcription straight from the mix):
  mixed results, documented in the research log.
- **madmom and omnizart** for drum transcription: don't install on current
  Python (removed numpy APIs; a TensorFlow that has no build for Python 3.12).

## Worth measuring next

- **More instruments: Meta's [DeFormer](https://github.com/facebookresearch/DeFormer)**
  (December 2026) separates a song into 12 stems: drums, bass, vocals,
  piano, acoustic guitar, electric guitar, wind, pitched percussion, keys
  (synths, organ), sitar, sound effects and strings. Strings, wind and keys
  are the parts that today all land in musicmod's "other". Weights are
  public on [Hugging Face](https://huggingface.co/facebook/DeFormer) under
  CC BY-NC 4.0 (no commercial use); there is a lighter-weight packaging,
  [deformer-infer](https://github.com/openmirlab/deformer-infer), and
  [ZFTurbo's training repo](https://github.com/ZFTurbo/Music-Source-Separation-Training)
  supports it. Reasons for caution, from its authors' own figures: on
  MoisesDB its larger model scores strings 2.4 dB, keys 1.9, wind 5.0,
  piano 3.1 (usable, not clean), and on a CPU the small model needs about
  140 seconds per 4 seconds of audio, roughly 35 times the song's length.
  The likely shape in musicmod is an optional step that splits the
  existing "other" stem, the way the drum-kit step splits the drums;
  measure it on a song with real string or wind stems first.
- **Other voices:** audio-separator also offers male/female voice splitting
  (`bs_roformer_male_female_by_aufr33_sdr_7.2889.ckpt`, and
  `model_chorus_bs_roformer_ep_267_sdr_24.1275.ckpt` for choirs), which
  would separate duets; reverb removal (for example
  `dereverb_mel_band_roformer_anvuew_sdr_19.1729.ckpt`), which could make
  vocal pitch tracking cleaner; and crowd-noise removal for live recordings
  (`mel_band_roformer_crowd_aufr33_viperx_sdr_8.7144.ckpt`). The numbers in
  those names are their authors' own scores on their own test sets, not
  comparable with each other or with the tables above.
- **Ensembles:** audio-separator can run two or three models and combine
  their outputs (`--ensemble_preset`, for example `vocal_balanced`,
  `karaoke`). Its authors report around +0.4 dB for the karaoke ensemble.
  On a CPU that doubles or triples the time for a small gain, so it suits a
  machine with a graphics card.

## Trying a different model

1. Find its name: `venv/bin/audio-separator --list_models` (add
   `--list_filter vocals` and so on to narrow it down).
2. Measure it: add it to a song's `config.json` in
   `stem-shootout/data/songs/` and run the shootout (see
   [stem-shootout/README.md](../stem-shootout/README.md)). It's one command,
   and it will tell you more than any forum post.
3. Use it: set the step's setting in `.env` (for example
   `VOCAL_MODEL=vocals_mel_band_roformer.ckpt`) and restart musicmod. Songs
   made with the old model are marked "older model" in the player, each
   with a button to re-run that step; `venv/bin/python -m app.cli
   queue-missing vocals` queues them all.

A model whose output labels musicmod doesn't recognise will fail with a
message naming the labels it produced; `CANONICAL_PATTERNS` in
`stem-shootout/scripts/separate.py` maps labels to stem names.
