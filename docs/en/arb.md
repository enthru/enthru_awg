# Arb / IQ: playing waveforms and recordings

**English** · [Русский](../arb.md)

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
- **Modes**: loop; one pass per trigger (source — Burst tab). Sync J6.15:
  pass start / pass active.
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

## Web — Arb/IQ tab

Upload files to the board (`/var/lib/enthru_awg/arb`), select one, set the
format and sample rate, a range (start / number of samples), normalization and
gain; preview the envelope and spectrum before loading the buffer; "Load and
play", mode, start/stop, trigger, "Carrier from file".

## Command line

    sudo ./awgctl.py arb info rec.cu8 rate=2.4e6
    sudo ./awgctl.py arb load rec.sigmf-meta play=1 freq=center
    sudo ./awgctl.py arb load qpsk.cs16 rate=1e6 play=1 mode=single
    sudo ./awgctl.py arb start loop | arb stop | arb

Messages are in English unless `LANG`/`AWG_LANG` starts with `ru`.

From Python: `Awg.arb_load(x, rate=…)` (array; complex — I/Q),
`Awg.arb_load_file(path, fmt, rate, normalize, gain, start, count)`,
`arb_start(mode)`, `arb_stop()`, `arb_state()`.

File reader self-test: `python3 sw/awg/test_arbfile.py`.
