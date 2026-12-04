# Arb / IQ: playing waveforms and recordings

**English** · [Русский](../ru/arb.md)

The buffer is 512 MB in DDR (`awg_buf`, see `sw/boot`); the PL reads it over
HP0 and feeds the DAC. Registers and the signal chain — `docs/en/regmap.md`.

## What it does

- **Real waveform**: samples go to the output like any other waveform (level,
  offset, attenuator, AM apply).
- **I/Q**: a complex waveform is upconverted to the DDS carrier,
  y = I·cos − Q·sin. The carrier is the frequency on the Signal tab (sweep, FM
  and PM apply too). At 0 Hz the output is I.
- **Any sample rate** up to 122.88 Msps: a polyphase interpolator in the PL
  (32 taps × 512 phases), passband 0.4·Fin, images −95 dB (−90…−93 dBc at the
  output in simulation). Exactly 122.88 Msps plays without resampling.
- **z010 profile** (stock board with an XC7Z010 — the polyphase interpolator
  does not fit): the PL has a multiplier-free CIC ×2^k, and the recording is
  resampled in software (scipy) at load time to fs/2^k with a ×4 rate margin
  and CIC droop compensation. Same passband 0.4·Fin, images and other spurs
  at −90 dBc and below (`sw/awg/test_cicresamp.py`). In the buffer the
  recording takes 4–8 times more than in the file (for Fin > 15.36 Msps it is
  resampled straight to 122.88 Msps). The rate is an exact fraction of fs if
  the numerator is ≤ 4096, otherwise the nearest one (error < 10⁻⁶). A short
  periodic recording with a fractional number of output samples per period is
  repeated up to an integer one (no seam). The Arb tab shows the PL rate and k.
  Resampling on the board takes ~1.3 µs per output sample (a 55 s I/Q recording
  at 125 kHz → 960 kHz, ~67 s); restoring the source after a restart runs in
  the background.
- **Modes**: loop; one pass per trigger (source — Burst tab); sequencer (see
  below). Sync J6.15: pass start / pass active / step with marker.
- The waveform source is remembered (`/var/lib/enthru_awg/arb_src.json`): after
  a service or board restart the file is loaded into the buffer again.

## Formats (`sw/awg/arbfile.py`)

| Format | Sample rate | Notes |
|---|---|---|
| SigMF `.sigmf-meta` + `.sigmf-data`, `.sigmf` archive | from the file | `core:datatype` (cf32_le, ci16_le, cu8, rf32_le…), center frequency — `core:frequency` |
| WAV (PCM 8/16/24/32, float 32/64) | from the file | 1 channel — real, 2 — I/Q (left — I); `auxi` chunk (SDR#, HDSDR) — center frequency |
| raw `.cu8` (rtl_sdr), `.cs8` (HackRF), `.cs16`/`.sc16`, `.cf32`/`.cfile` (GNU Radio), `.cf64` | set it | I/Q interleaved |
| raw `.u8 .s8 .s16 .s32 .f32 .f64` | set it | real |
| any file + `fmt=` | set it | type in SigMF notation, e.g. `ci16_be` |
| CSV / TXT | `# rate=…` or set it | 1 column — real, 2 — I/Q |
| NPY | set it | complex — I/Q; integers — full-scale codes |

Scale: integers map to ±1 by their bit width, floats are taken as is. By
default the peak is normalized to 95 % of full scale (|z| for I/Q), then
multiplied by the gain.

Length: I/Q — up to 128M samples, real — up to 256M. Lengths are padded to a
multiple of 64 words: a short waveform is repeated a whole number of times (no
seam), a long recording is trimmed by < 64 words.

## Sequencer (bitstream v3.12+)

Several waveforms (segments) sit in the buffer back to back; a table of up to
256 steps says what to play and how many times. A step:

| Field | |
|---|---|
| segment | which file to play |
| loops | how many times in a row (no gaps, up to 2³²−1); **0 — until a trigger**: the segment repeats until a trigger arrives, then the next step |
| wait | wait for a trigger before the first pass of the step (output — the offset) |
| marker | while the step plays, sync J6.15 is 1 (source "sequencer step with marker", `arb_mark`) |
| stop | stop after the step: output — the offset, until the next start |
| next | number of the next step; default — the following one, after the last — the first |

Steps and loops follow each other without dropping samples: the DDR reader
walks the table ahead of the player and puts a descriptor of every pass
(length, wait, marker) into a FIFO next to the data. Because of that "until a
trigger" does not switch instantly: the passes already fetched play out first
(up to 4096 samples in the FIFO — 33 µs at 122.88 Msps, longer at low sample
rates), then the next step. "Wait" works like "on trigger": the start latency
is constant.

Typical uses:
- a burst per trigger — one step with "wait", "next" pointing to itself;
- preamble + data + idle until an event — `pre ×1 → data ×N → idle ×0 (until trigger) → pre…`;
- play once and stop — the last step has "stop".

Limits: the sample rate and the type (I/Q or real) are common to all segments
(one interpolator). If any file is I/Q, real ones play as I (Q = 0).
Normalization is common: the peak over all segments → 95 % of full scale, the
level ratios are kept. A segment is zero-padded to a multiple of 64 words (64
samples, I/Q — 32) — for seamless loops make the file length a multiple.
Steps and segments are stored in `arb_src.json` and restored after a restart.

## Web — Arb/IQ tab

Upload files to the board (`/var/lib/enthru_awg/arb`), select one, set the
format and sample rate, a range (start / number of samples), normalization and
gain; preview the envelope and spectrum before loading the buffer; "Load and
play", mode, start/stop, trigger, "Carrier from file". The Sequencer card:
steps (file from the list, loops, wait, marker, stop, next), a common sample
rate and normalization; "Load and play" reloads the buffer only when the set of
files has changed, otherwise it rewrites just the table. The playing step is
highlighted.

## Command line

    sudo ./awgctl.py arb info rec.cu8 rate=2.4e6
    sudo ./awgctl.py arb load rec.sigmf-meta play=1 freq=center
    sudo ./awgctl.py arb load qpsk.cs16 rate=1e6 play=1 mode=single
    sudo ./awgctl.py arb start loop | arb stop | arb
    sudo ./awgctl.py arb seq pre.cs16,1,w data.cs16,10 idle.cs16,0,m rate=1e6 play=1

A sequencer step is `FILE,loops[,flags[,next]]`: flags are the letters `w` (wait),
`m` (marker), `s` (stop), next is a step number from 1.

Messages are in English unless `LANG`/`AWG_LANG` starts with `ru`.

From Python: `Awg.arb_load(x, rate=…)` (array; complex — I/Q),
`Awg.arb_load_file(path, fmt, rate, normalize, gain, start, count)`,
`arb_start(mode)`, `arb_stop()`, `arb_state()`; sequencer —
`arb_seq_load(segs, rate, normalize, gain)` (files, dicts or arrays),
`arb_seq_set([{"seg", "loops", "wait", "mark", "stop", "next"}, …])`,
`arb_start("seq")`.

File reader self-test: `python3 sw/awg/test_arbfile.py`.
