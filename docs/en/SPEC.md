# enthru_awg — specification

**English** · [Русский](../ru/SPEC.md)

An arbitrary waveform generator (AWG/DDS) on an Antminer S9 control board
reworked with a **Zynq XC7Z020-CLG400** and a **DAC904E** DAC (14 bits, up to
165 MSPS), clocked by a **122.88 MHz** reference oscillator.

> The original project specification, updated as the work went on. The
> actual state is in section 12 and in the [README](../../README.md).
> **[assumption]** marks things not verified on the board. Open questions —
> section 14.

---

## 1. Goals and scope

**Goal:** a single-channel AWG / function generator of "good lab" grade,
controlled over Ethernet (SCPI + web), suitable for amateur radio work
(two-tone tests, frequency response sweeps, modulated signals, receiver
testing) and general use.

**In scope for v1:**
- 1 analog output, DC-coupled, bandwidth up to ~50 MHz; a second channel (v3.15)
  — simplified, on a second DAC904; channels go to either connector (see §4.5).
- DDS mode (sine and standard waveforms), Arb from memory, modulation, sweep, burst.
- Control: SCPI over TCP, a simple web UI, a Python client.

**Out of scope for v1** (candidates for later): external modulation through an
ADC, a standalone UI (ST7789 display on SCL/SDA; encoder). The I/Q mode (upconverting a complex
waveform to the carrier) was done as part of Arb.

---

## 2. Hardware platform

### 2.1 S9 board (known / assumed)

| Block | State |
|---|---|
| SoC | XC7Z020-CLG400 (pin-compatible with the 7Z010-CLG400 the board was designed for). Speed grade — **to be confirmed** (-1 / -2). A stock XC7Z010 — the z010 build profile (§9) |
| PS | 2× Cortex-A9, 1 GB DDR3 (configured by the image's FSBL); stock boards have 512 MB or 1 GB |
| Ethernet | PS GEM0 via an RGMII PHY on MIO |
| Boot | SD card (BOOT.bin, uImage, devicetree.dtb on FAT), NAND is not touched |
| PL pins | hash board connectors J1..J9, bank 34, VCCO 3.3 V, wired straight to the balls. DAC bus — J1..J4. Details: `docs/en/pinout.md`, `fpga/constr/s9_dac.xdc` |
| PL clock | the PL has no oscillator of its own (100 MHz pads Y2/Y3 are not populated) |
| Bank 13 | exists on the 7Z020 but is not routed on a 7Z010 board — treated as unavailable |

7Z020 resources: ~53k LUT, ~106k FF, 140 BRAM36 (~4.9 Mbit), 220 DSP48E1.

### 2.2 DAC904E

- 14 bits, parallel CMOS bus + CLK, latched on the CLK edge.
- Input format is straight binary (offset binary): the PL works in two's
  complement and inverts the MSB at the output.
- Differential current output IOUT/IOUT̅, full scale 2–20 mA (set by the
  R_SET resistor and the reference; internal 1.24 V reference, external
  reference input available).
- 3.3 V digital supply → inputs are compatible with LVCMOS33 PL banks.
- PD (power-down) pin — routed to the PL.
- Setup/hold timing and latency — **from the datasheet** when wiring.

### 2.3 122.88 MHz reference oscillator

- **Crystek CVHD-950-122.880** — a low phase noise VCXO, 3.3 V HCMOS output,
  Vc control input → the frequency can be trimmed (see 3.3).
- fs = 122.88 MSPS, Nyquist 61.44 MHz. The signal frequency is limited to 0.4·fs = 49.152 MHz:
  above it the fs − f image is too close and poorly suppressed by the DAC board filter (fs − 2f beats).
- The frequency is a multiple of standard SDR rates (48 kHz × 2560), handy for
  amateur radio work and compatibility with the HPSDR ecosystem.

---

## 3. Clocking and DAC interface

### 3.1 Clock scheme (critical for quality)

**Current scheme (v1):**

```
 CVHD-950 (on Y2) ─► R49 ─► K17 (MRCC_35) ─► BUFG ─► clk (122.88)
                                                  ├─► DSP, IOB data registers
                                                  └─► MMCM (phase shift) ─► ODDR (inverted) ─► Y16 ─► DAC CLK
    ▲ Vc
    └── RC filter ◄── PWM/ΣΔ from PL ◄── PD ◄── 10 MHz ref in (optional, not done)
```

The DAC clock goes **through the FPGA**: IBUF → BUFG → MMCM with dynamic
phase shift (`dac_clk_phase.sv`, 18.16 ps step, 448 steps per period, DACPH
register) → ODDR. Data changes on the clk edge, the DAC latches on the
falling edge (inverted clock), margin about 4 ns with tS = 1.0 / tH = 1.5 ns;
the clock phase can be moved from the web UI (Settings → Service). Timing is
described in `fpga/constr/timing.xdc`. After the clock was routed through the
MMCM the sine spectrum became cleaner (harmonics below the tinySA floor at
low frequencies).

**Cost:** FPGA buffer jitter (units to tens of ps) adds to the VCXO jitter and
limits SNR at high f_out. Acceptable for v1. For v2 — a fanout buffer so the
DAC is clocked straight from the oscillator.
Jitter limits SNR: SNR ≈ −20·log10(2π·f_out·t_j).

| f_out | t_j = 1 ps (good XO) | t_j = 100 ps (clock via FPGA MMCM/IO) |
|---|---|---|
| 10 MHz | 84 dB | 44 dB |
| 40 MHz | 72 dB | 32 dB |

### 3.2 Data output

- All 14 data bits come from IOB registers (`IOB = TRUE`), the clock from an
  ODDR in the same bank, so data and clock delays are nearly equal.
- If the data window turns out shifted (different wire lengths), the clock
  phase is trimmed with MMCM dynamic phase shift (7-series HR banks have no
  ODELAY).
- Low drive strength / SLOW slew + 22–33 Ω series resistors at the FPGA to
  reduce ringing and digital noise coupling into the DAC.
- The cable/connector to the DAC board is as short as possible, ground via a
  wire (G-S-G where possible). If the S9 connectors do not allow that — a
  separate mezzanine board right on the connector.

### 3.3 10 MHz reference (option)

- **Option A (cheap):** the PL measures an external 10 MHz against
  122.88 MHz, the PS corrects FTW → the output frequency is accurate although
  fs drifts.
- **Option B (proper, the hardware is already there):** the CVHD-950 is a
  VCXO, so a PLL is built in the PL: frequency/phase detector 10 MHz vs
  122.88/N, digital PI controller, ΣΔ/PWM output → RC filter → Vc. A slow loop
  (~1–10 Hz bandwidth) so the VCXO phase noise is not spoiled. Without a
  reference Vc is held at a calibrated value (replaces the ppm calibration).
- **Done (v3.13), option B:** ΣΔ DAC and reference frequency/phase meter in
  the PL (`ref_unit`, registers 0x180…), the loop is in software
  (`refloop.py`: Vc slope → FLL → phase PI, bandwidth 0.01…0.5 Hz, holdover
  without a reference). Modes: off (pin high-Z), manual (Vc), lock. The
  hardware (RC to Vc, J4.15 input; J6.11 before v3.14) is not built on the board yet.

---

## 4. DSP chain in the PL

Everything runs at 122.88 MHz, 1 sample per clock.

```
             ┌──────────── sources ─────────────┐
 FTW/PO ──► │ DDS (48-bit phase) ─► sine LUT    │
             │ standard waveforms (from phase)  │
             │ Arb DDR + interpolator, I/Q      ├─► MUX ─► AM ─► inv-sinc FIR ─► ×A ─► +offset ─► clip ─► MSB^ ─► DAC
             │ multitone (8 DDS)                │     ▲                                    (δ — no correction)
             │ noise                            │     │         │
             │                                  │  modulators (AM/FM/PM/FSK/PSK/PWM), sweep, burst gate
             └──────────────────────────────────┘
```

### 4.1 DDS

- **48-bit** phase accumulator: frequency step 122.88e6 / 2^48 ≈ **0.44 µHz**.
- Sine: quarter-wave LUT + first-order (or second-order) Taylor correction on
  DSP48 → digital SFDR ≥ 100 dBc, so only the DAC limits it.
- Phase offset (PO), synchronous phase reset, phase-continuous frequency
  switching.
- All parameters are double-buffered: the PS writes shadow registers, which
  are applied atomically by a strobe (or by trigger / period boundary).

### 4.2 Standard waveforms

| Waveform | Parameters | Implementation |
|---|---|---|
| Sine | f, A, offset, phase | LUT + interpolation |
| Square | f, duty | from phase (edge jitter ±1 sample = 8.1 ns) or band-limited edges with sub-sample placement (BLEP) — **done** |
| Pulse | period, width, rise/fall | like square + linear edges ≥ ~8 ns |
| Triangle / saw | f | from phase; the saw has a BLEP edge (done) |
| Noise | bandwidth, RMS | Gaussian (sum of LFSRs / Box–Muller), optional FIR |
| DC | level | — |

### 4.3 Arb — done (details: `docs/en/arb.md`, `docs/en/regmap.md`)

- **DDR buffer:** 512 MB (`awg_buf` at 0x2000_0000, reserved in the boot
  device tree). The PL reads it by itself over S_AXI_HP0 (AXI3, 64 bits,
  128-byte bursts, up to 4 outstanding) — no DMA controller; 4096-sample FIFO.
  Verified: a 400 MB loop at 122.88 Msps and I/Q at 122.88 Msps (491 MB/s) —
  no underrun.
- **Any sample rate:** polyphase interpolator (32 taps × 512 phases, linear
  interpolation of coefficients, Q2.16 from `sw/awg/resamp.py`), passband
  0.4·Fin, images −95 dB.
- **I/Q:** y = I·cos − Q·sin on the DDS carrier phase (sweep, FM, PM apply).
- **Modes:** loop, one pass per trigger; sync — pass start / pass active.
- **Files:** SigMF, WAV, raw, CSV, NPY — parsed on the board (numpy).
- BRAM Arb and the table DDS mode were not built: the DDR buffer with the
  interpolator covers them.
- **Sequencer — done (v3.12):** up to 256 steps {segment, loops (0 — until a
  trigger), wait for trigger, marker, stop, jump}, gapless transitions (pass
  descriptors in a FIFO next to the data). Details — `docs/en/arb.md`.

### 4.4 Output processing

- Digital amplitude scaling (18×18 DSP) and offset, saturation without
  wrap-around.
- **Inverse-sinc FIR** — done (v3.11): 17 taps, linear phase, programmable
  coefficients. Compensates the DAC sinc roll-off (−0.9 dB at fs/4, −2.4 dB at
  49 MHz) up to a set frequency (default 0.4·fs = 49 MHz, ripple ±0.014 dB);
  the level then drops by 20·log10 sinc(fmax/fs) (−2.4 dB). Off means δ
  coefficients with the same delay. The same coefficients can later include
  the board's analog filter roll-off (M5).
- Clip detector → flag in the status register.

### 4.5 Second channel and outputs — done in code (v3.15), no module yet

Two channels: **channel 1** — the full path (all functions), **channel 2** —
`ch2_core`, simplified (a full copy does not fit: the Arb resampler takes 126 DSP,
the DDS 53). Each channel goes to either of the two connectors (ROUTE): **DAC1**
goes through the PE4302 — full DAC swing, low levels without losing bits, but no
DC; **DAC2** — no attenuator, DC. There will be no second attenuator.

What both channels have (as on ordinary two-channel generators): sine, square,
triangle, saw, noise, DC; frequency, phase, level, offset, duty;
AM/FM/PM/FSK/PSK/PWM; lin/log sweep; burst N / infinite / gated (shared trigger);
separate output on/off. Channel 1 only: multitone and two-tone, resampled and I/Q
Arb, BLEP.

Channel links: shared phase reset (coherence); **TRACK** — CH1 phase + offset
(quadrature, CH2 follows the CH1 sweep/FM/PM/burst); **COPY** — the CH1 waveform
with its own level, AMPL < 0 — inverted (differential output); **ARB** — Arb pairs
split, I → CH1, Q → CH2 (I/Q baseband, stereo); **combine** — CH1 + CH2 on the CH1
connector; frequency (f2 = f1·k or f1 + Δ) and amplitude coupling (software);
copy CH1 settings → CH2; sync from the CH2 carrier, burst, marker and sweep.

Inv-sinc is shared; the CH2 modulation, burst and output stage repeat dds_core —
with equal settings the outputs match bit for bit (tb_ch2). The DAC2 clock is the
shared J4.5 pin, data — J6.11/J6.12, J7, J8, J9 (the ILI9341 display is removed
from J7/J8).

---

## 5. Modulation, sweep, burst, trigger

| Function | Details |
|---|---|
| AM | depth 0–120 %, DSB-SC |
| FM | deviation up to f_max, via FTW |
| PM | deviation ±360° via phase offset |
| FSK / BPSK / QPSK | 2/4 frequencies/phases, symbol rate, source — internal PRBS or trigger |
| PWM | for the pulse/square |
| Modulation source | a second (internal) DDS: sine/square/triangle/ramp/noise; arb (v2) |
| Sweep | linear and logarithmic, time, return, hold, marker output at a frequency |
| Burst | N cycles / infinite, triggered or gated, start phase |
| Multitone | up to 8 sines with separate frequency, level and phase; comb with Schroeder phases, sum or peak normalization — done (v3.10); two-tone (IMD test) is a special case |
| Trigger input | external (GPIO), software, internal timer; rising/falling, delay |
| Sync/marker outputs | sync at period start, sweep marker, Arb pass markers |

---

## 6. Analog front end

**v1: the existing DAC board** — the output stage is already on it. The board
is connected to the S9 with the shortest possible wires.

**Attenuator: PE4302** (connected, working) — 6 bits, 0–31.5 dB in 0.5 dB
steps, 50 Ω, serial CLK/LE/SI interface (lines on J5, see `docs/en/pinout.md`).
The coarse step is the PE4302, the fine step is the digital multiplier, so the
DAC resolution is barely lost at small amplitudes. To check in the datasheet:
- **the low-frequency limit and whether DC is allowed on the RF pins** —
  critical for an AWG with offset and LF. If DC is not allowed, the attenuator
  goes before the offset node with coupling capacitors, or a DC bypass path is
  added;
- maximum input level: enough for v1 (a few Vpp into 50 Ω), not for v2 with
  ±10 V — that needs a relay attenuator after the amplifier. The v1 task is to
  characterize the board (frequency response, SFDR, swing, attenuator/offset
  control) and describe it in `docs/dac_board.md`. Below is the target v2
  scheme with a larger swing.

```
 DAC904 IOUT/IOUT̅ ─► load R ─► reconstruction LPF ─► diff→single-ended op-amp ─► attenuator ─► 50 Ω ─► BNC
                                (7th-order elliptic,   (DC-coupled,              (relays: 0/−20/−40 dB)
                                 ~50 MHz cutoff)        + offset from aux DAC)
```

- **DC coupling is a must** (an AWG has to do DC and low frequencies) → an
  output transformer will not do, a fast op-amp is needed (current feedback,
  ≥ 200 MHz bandwidth).
- A relay step attenuator so small amplitudes keep their resolution.
- Analog offset from a separate slow DAC (SPI), not a digital one.
- Optional: DAC full-scale control via the external reference (slow DAC) —
  smooth amplitude without losing resolution.
- Output relay (on/off), output protection.
- **Swing:** v1 — whatever the current board gives. v2 — more (target ±10 V
  into Hi-Z / 10 Vpp into 50 Ω): needs ±12…15 V supplies and a strong fast
  output stage.

---

## 7. Control

### 7.1 PS software stack

- The user's **ready-made Ubuntu image**, booting from SD. We do not build our
  own Linux until we have to.
- **Device tree — step by step:**
  - The bitstream is loaded the usual way: `fpgautil -b x.bit.bin` (or sysfs
    `fpga_manager`). A diagnostic load with a log on SD —
    `sw/scripts/fpga_load_probe.sh`.
  - **Every bitstream must contain a PS7 instance** (`fpga/scripts/ps7_bd.tcl`).
    A PL-only bitstream without PS7 hangs the PS right after the PL starts
    (verified on the board 2026-12-02), apparently because of undefined PL→PS
    signals.
  - M0–M2: **no** DT changes needed. The bitstream is loaded via
    `/sys/class/fpga_manager` or `/dev/xdevcfg`, the registers are mmap'ed from
    `/dev/mem` at the AXI GP0 address (0x4000_0000). AXI-Lite runs from the same
    122.88 MHz so it does not depend on the FCLKs set by the image's FSBL. The
    PS↔PL level shifters must be enabled (SLCR `LVL_SHFTR_EN`).
  - Done: `reserved-memory` for the Arb buffer in the boot DT (`sw/boot`,
    512 MB at 0x2000_0000, the original is kept); PS SPI0 for the display — a DT
    overlay via configfs (`sw/awg/spi0-lcd.dts`, applied by `start.sh`);
    since v3.14 SPI0 has no pins (J7/J8 — DAC2), the display moves to SCL/SDA.
    Interrupts are not used (register polling).
- **Done (Python):** driver `sw/awg/awg.py` (mmap of `/dev/mem`, SI units, all
  functions), web `web.py`, CLI `awgctl.py`; settings in
  `/var/lib/enthru_awg/state.json`, autostart — systemd `enthru-awg`.
  Registers are written as 32-bit words only (memoryview): the registers
  ignore WSTRB, and `struct.pack_into` issued two 16-bit writes.
- **Done:** SCPI server `sw/awg/scpi.py`: raw TCP **5025**, IEEE 488.2
  (`*IDN?`, `*RST`, `*OPC?`, `*CLS`, `*ESR?`, `*STB?`, `SYST:ERR?`), a command
  tree in the style of common function generators (`SOUR:FREQ`, `SOUR:FUNC`,
  `SOUR:VOLT`, `SOUR:AM:...`, `SWE`, `BURS`, `TRIG`, `ARB`, `MMEM`) — on top of
  `awg.py`, inside the `web.py` process. Commands: `docs/en/scpi.md`.
- **The web UI is control priority #1** (before SCPI), see 7.3.
- Python client + examples (two-tone test, frequency response sweep).
- Optional: VXI-11 / mDNS for discovery; an LXI-like page.

### 7.2 PS ↔ PL interface

- AXI4-Lite register map (described in one YAML → generate HDL, C header,
  Python and docs).
- AXI HP0: the PL reads the Arb buffer by itself (its own AXI3 master, no AXI DMA).
- Interrupts are not used: status (clip, underrun, sweep, burst) is polled.
- Registers: ID/version, status, control (enable, apply strobe, phase reset),
  DDS channel parameters, modulation, Arb, trigger, MMCM phase, calibration.

### 7.3 Web UI

Implementation: `sw/awg/` — Python 3.8, stdlib (numpy for Arb), the page is a
single file with no external CDNs (the board may have no internet). Language —
Russian/English (switch in the header, default — the browser language).

```
 browser ──HTTP/JSON──► web.py ──► awg.py ──mmap /dev/mem──► PL registers
                        (:8080)     (driver,      (docs/en/regmap.md)
                                     SI units)
```

- **Tabs:** Channel 1 (waveform, frequency, level, preview, outputs — connector
  and channel combining), Channel 2, Modulation, Sweep,
  Burst (trigger, sync), Arb/IQ (files, envelope and spectrum preview,
  playback), Settings (level as one number, BLEP, DAC clock phase, clock
  measurement).
- Changes apply immediately (~120 ms debounce), all parameters atomically with
  one APPLY.
- **Preview** of the waveform with amplitude, offset and clipping.
- **Status:** clip indicator (click to clear), PL clock frequency measured
  against the Linux clock (VCXO ppm), state polling every 1.5 s.
- API: `GET/POST /api/state`, `POST /api/phase_reset`, `/api/trigger`,
  `/api/sweep_trigger`, `/api/burst_stop`, `/api/clear_clip`, `GET /api/clock`,
  `/api/arb/*` (listed at the top of `web.py`). Errors are returned in the
  language from the `X-Lang` header.
- Development without hardware: `web.py --sim`.

Next: calibration in volts (Vpp / dBm into 50 Ω), profiles, authentication
(none for now — lab network only).

### 7.4 Calibration

- Gain and offset correction tables for each attenuator step.
- Frequency response correction (amplitude vs frequency) — for the sine.
- Frequency calibration (XO ppm) — until an external reference exists.

---

## 8. Target specifications (v1, verified by measurement)

| Parameter | Target |
|---|---|
| Sample rate | 122.88 MSPS, 14 bits |
| Sine | 1 µHz – 49.152 MHz (0.4·fs) |
| Square / pulse | up to ~15 MHz (band-limited edges) |
| Frequency step | 1 µHz (0.44 µHz internally) |
| Arb | up to 256M samples (I/Q — 128M) in DDR, any sample rate up to 122.88 MSa/s |
| Sine SFDR | ≥ 60 dBc up to 25 MHz (datasheet at 125 MSPS: 60 dBc at 25.3 MHz, 55 dBc at 41.5 MHz, at +5 V) |
| Amplitude | v1 — whatever the current DAC board gives; v2 — up to ±10 V into Hi-Z |
| Retune time | phase-continuous, < 1 µs from the register write |

---

## 9. PL resource estimate

Measured v3.16: z020 (everything, two channels; polyphase Arb interpolator — 126 DSP) — 11.3k LUT (21 %), 47 BRAM36 (34 %), 200 DSP (91 %). z010 on an XC7Z010 (CIC ×2^k instead of the interpolator, 0 DSP) — 11.3k LUT (64 %), 31 BRAM36 (52 %), 74 DSP (93 %), WNS +0.105 ns. v3.17 WNS: z020 +0.321, z010 +0.073, z010i (PS clock → MMCM) +0.207 ns. The z010 profile (`build_awg.tcl -tclargs z010`) is for stock boards: everything except the polyphase Arb interpolator. Any new PL feature must be checked against z010 (6 DSP, ~6k LUT left) and put behind a parameter + FEATURES bit if it does not fit.

| Block | LUT | BRAM36 | DSP |
|---|---|---|---|
| DDS ×2 (main + modulator) | ~1k | 2–4 | 4–6 |
| Multitone 8× | ~3k | 8 | 16 |
| Arb BRAM 128K×16 | ~0.5k | ~60 | 1–2 |
| Inv-sinc FIR (17 taps, symmetric) | ~0.5k | 0 | 9 |
| DMA + interconnect | ~5k | ~10 | 0 |
| **Total** | **~10k (≈20 %)** | **~85 (≈60 %)** | **~30 (≈15 %)** |
| **Actual v3.9** (no multitone or inv-sinc; Arb is DDR + interpolator) | **5.7k (11 %)** | **27 (19 %)** | **156 (71 %)** |
| **Actual v3.10** (+ 8× multitone, no inv-sinc) | **7.5k (14 %)** | **39 (28 %)** | **170 (77 %)** |

Timing at 122.88 MHz on the 7 series is not a problem.

---

## 10. Repository layout

```
docs/            docs/en/ — English, docs/ru/ — Russian (spec, register map, pinout, Arb/IQ, SCPI, wiring); docs/img/ — screenshots
fpga/
  rtl/           SystemVerilog + .mem tables
  sim/           xsim testbenches + Python analysis (run_sim.sh)
  constr/        XDC (S9 + DAC board pinout, timing)
  scripts/       Vivado tcl build, table generators
sw/
  awg/           driver, web, CLI, file formats, display (installed to /opt/enthru_awg)
  boot/          boot device tree (Arb memory reservation)
  scripts/       spidev.ko build, bitstream load diagnostics
```

---

## 11. Verification

- Every DSP block is tested in the simulator against a Python (numpy)
  reference, bit-exact.
- Spectral tests in simulation: DDS SFDR, FTW accuracy, phase continuity.
- On hardware: spectrum analyzer (SFDR/noise), oscilloscope (waveforms, edges,
  jitter), frequency counter (accuracy), a test pattern to trim the `clk_io`
  phase (ramp / alternating bits).

---

## 12. Milestones

| # | Milestone | Result |
|---|---|---|
| M0 | Platform bring-up | Vivado project for 7Z020-CLG400 with the S9 PS config (DDR), Linux from SD, Ethernet, an LED blinking from the PL |
| M1 | DAC | DAC board, ramp / fixed-frequency sine output, phase trim, first spectrum |
| M2 | Core | 48-bit DDS, standard waveforms, register map, **web UI** — done |
| M2.1 | Edges | BLEP for square and saw — done |
| M3 | Functions | AM/FM/PM/FSK/PSK/PWM modulation — done (M3a); lin/log sweep — done (M3b); two-tone (IMD3), burst, trigger, sync — done (M3c); PE4302 attenuator — done; SCPI — done; display — moving to ST7789 (SCL/SDA) |
| M3d | Arb / IQ | DDR buffer + HP0 reader, interpolator, I/Q, file formats, web, CLI — done |
| M3e | Languages | web, CLI and docs in Russian and English — done |
| M4 | Bells and whistles | multitone (8 tones), inv-sinc, sequencer, 10 MHz reference (PL + software) — done; reference to be checked on hardware |
| M4b | Second channel | ch2_core (DDS with modulation, sweep, burst / TRACK / COPY / ARB), output routing and combine, coupling, DAC2 on J6.11/J6.12, J7–J9, web (Channel 1/2 tabs), SCPI `SOUR2`/`OUTP2`/`ROUT`, CLI — done in code (v3.15); to be checked when the module arrives |
| M5 | Analog v2 | attenuator, offset, **calibration in volts (Vpp / dBm)**, DAC clock phase tuning — postponed: functionality first, accuracy later |

---

## 13. Decisions

| Question | Decision |
|---|---|
| HDL | SystemVerilog (Vivado synthesis), xsim simulation + Python analysis |
| Linux | the user's ready-made Ubuntu image |
| Oscillator | Crystek CVHD-950 122.88 (VCXO) |
| Analog front end v1 | the existing DAC board as is |
| DAC connection | short wires straight to the S9 pins |
| Swing | v1 — current board, v2 — more |
| "Bells and whistles" priorities | none, go milestone by milestone |
| Speed grade | unknown, but 122.88 MHz works. Synthesized for -1 (with margin) |

## 14. Open questions

1. **CVHD-950 Vc:** pin 1 of the Y2 pad goes through R47 (NC) in the
   schematic — it is floating (the frequency is about −50 ppm off). The ΣΔ from
   the PL (J5.12) is ready — the RC filter to the Y2 side of R47 is needed.
2. **DAC board:** is +VD 3.3 V? (at 5 V the DAC inputs will not accept 3.3 V
   logic). What is in the output stage, where is PD wired?
3. ~~Bitstream loading~~ — from Linux, `fpgautil -b` (fpga_manager), kernel 6.6 xilinx.
4. ~~DDR~~ — 1 GB, configured by the image's FSBL.
5. Standalone UI: ST7789 display on SCL/SDA (the ILI9341 on J7/J8 was removed
   for DAC2), encoder/buttons — open.
6. ~~Second channel~~ — the second DAC904 on J6.11/J6.12, J7–J9, shared clock
   (v3.14). No fast PL lines are left free on the connectors.
