# enthru AWG

**English** · [Русский](README.ru.md)

An arbitrary waveform / DDS signal generator built on an Antminer S9 control
board reworked with a **Zynq XC7Z020** and a **DAC904** (14-bit) DAC, clocked
at **122.88 MHz** by a Crystek CVHD-950 VCXO. It is controlled from a web UI
(English/Russian), SCPI over TCP (port 5025), the command line and Python.

| | |
|---|---|
| ![Channel 1](docs/img/en_signal.png) | ![Arb/IQ](docs/img/en_arb.png) |
| ![Modulation](docs/img/en_mod.png) | ![Sweep](docs/img/en_sweep.png) |

Web UI: channel 1, Arb/IQ with file preview, modulation, sweep (screenshots taken in simulation mode, `web.py --sim`).

## Features

| | |
|---|---|
| Core | 122.88 Msps, 14 bits; DDS with a 48-bit phase (0.44 µHz step); sine from LUT + Taylor correction, digital SFDR > 100 dBc |
| Waveforms | sine, square (duty), triangle, saw, noise, DC; band-limited square and saw edges (BLEP) |
| Two-tone | two sines with separate frequency, phase and level for IMD3/IMD5 tests (digital IMD3 −99.6 dBc) |
| Inv-sinc | optional 17-tap FIR flattening the DAC sin(x)/x droop up to a set frequency (±0.014 dB to 49 MHz, level −2.4 dB) |
| Multitone | up to 8 sines with separate frequency, level and phase; comb fill with Schroeder/zero/random phases; normalization by sum (never clips) or by the peak of the sum |
| Modulation | AM (incl. DSB-SC), FM, PM, FSK, PSK (BPSK), PWM; source: sine, square, triangle, ramp ↑/↓, noise, PRBS-15 |
| Sweep | linear and logarithmic, sweep time, return, dwell, single on trigger, marker |
| Burst and trigger | N cycles / infinite / gated by input; trigger: manual, timer, external (J6.5); sync output (J6.15) |
| Arb / IQ | 512 MB buffer in DDR read by the PL over HP0; real waveform or I/Q upconverted to the DDS carrier (y = I·cos − Q·sin); any sample rate up to 122.88 Msps via a polyphase interpolator in the PL (32 taps × 512 phases, images −95 dB); loop or one pass per trigger |
| Files | SigMF, WAV (I/Q, auxi chunk), raw cu8/cs8/cs16/cf32/cfile, CSV, NPY; upload from the web UI with envelope and spectrum preview |
| Sequencer | up to 256 steps over segments in the Arb buffer: repeats, wait for trigger, marker on sync, stop, jumps; seamless transitions |
| 10 MHz reference | external 10 MHz input (J4.15): the VCXO is locked by a software PLL through a sigma-delta DAC on its Vc input |
| Boards | XC7Z020 (all features); stock XC7Z010 boards: CIC resampling instead of the polyphase interpolator, optionally without the 122.88 MHz oscillator (clock from the PS) - see the build section |
| Level | digital amplitude and offset + PE4302 step attenuator (0…31.5 dB); "level as one number" mode |
| SCPI | raw TCP 5025, IEEE 488.2, function-generator style command tree, file upload as a block, error queue — [commands](docs/en/scpi.md) |
| Service | DAC clock phase trim (MMCM, 18 ps step), PL clock measurement, persistent settings and autostart |
| Channel 2 | second DAC904 (code ready, module not connected yet): own waveform (sine, square, triangle, saw, noise, DC), modulation, sweep and burst; channel 1 phase with an offset (quadrature), copy/inverse of channel 1, Q of Arb pairs (I/Q baseband, stereo); frequency and amplitude coupling, settings copy |
| Outputs | each channel to either connector: DAC1 through the PE4302 or DAC2 (DC); combining both channels on one connector — [wiring page](docs/en/wiring.html) |
| Display | moving to ST7789 (SCL/SDA); J7/J8 went to the second DAC |

Details: [specification](docs/en/SPEC.md), [register map](docs/en/regmap.md),
[pinout](docs/en/pinout.md), [Arb/IQ](docs/en/arb.md), [SCPI](docs/en/scpi.md), [boot device tree](sw/boot/README.en.md).

## Architecture

```
browser ─HTTP/JSON─► web.py ─► awg.py ─mmap /dev/mem─► PL registers (AXI-Lite, GP0)
SCPI :5025 ─► scpi.py ─────────┤
awgctl.py ─────────────────────┘   │                       │
                                   └─ Arb buffer (DDR) ◄─HP0─┘
PL: registers → sweep → DDS/waveforms/modulation → Arb (DDR → interpolator → I/Q) →
    AM → amplitude/offset → DAC904
```

- `fpga/rtl` — SystemVerilog, `fpga/sim` — xsim testbenches + Python analysis,
  `fpga/constr` — XDC, `fpga/scripts` — Vivado build.
- `sw/awg` — driver (`awg.py`), web (`web.py`, `static/index.html`), CLI
  (`awgctl.py`), SCPI (`scpi.py`), file readers (`arbfile.py`), interpolator coefficients
  (`resamp.py`), display (`lcd.py`), message translations (`i18n.py`).
- `sw/boot` — device tree with a memory reservation for Arb; `sw/scripts` —
  spidev build, bitstream load diagnostics.

Source comments are in Russian.

## Quick start (on the board)

The board runs Ubuntu 20.04 (armhf) from an SD card, kernel 6.6 xilinx, `fpgautil`.

1. Bitstream: build it (see below) or use a prebuilt `awg.bit.bin`.
2. Copy `sw/awg/*` and `awg.bit.bin` (for a 7Z010 — `awg_z010.bit.bin`) to `/opt/enthru_awg/`.
3. For Arb — numpy and the memory reservation:
   `sudo apt install python3-numpy` and the boot device tree from `sw/boot`
   (install and rollback steps are in `sw/boot/README.md`; for a 512 MB board —
   `sw/boot/mk_awg_dtb.sh`). On a 7Z010 also `python3-scipy` (Arb resampling).
4. Run it by hand: `sudo /opt/enthru_awg/start.sh` — or install autostart:
   `sudo cp sw/awg/enthru-awg.service /etc/systemd/system/ &&
   sudo systemctl enable --now enthru-awg`.
5. Open `http://<board>:8080`. The language is switched with the EN/RU button
   in the header (default — the browser language).

Command line:

    sudo ./awgctl.py set freq=10e6 wave=sine ampl=0.5
    sudo ./awgctl.py on
    sudo ./awgctl.py arb load rec.sigmf-meta play=1 freq=center
    AWG_LANG=en sudo -E ./awgctl.py          # English messages (default — from LANG)

Python:

```python
import awg, numpy as np
a = awg.Awg()
a.arb_load(np.exp(2j*np.pi*100e3*np.arange(10000)/1e6), rate=1e6)   # I/Q, 1 Msps
a.arb_start("loop"); a.set(wave="arb", freq=10e6, ampl=0.5); a.enable(True)
```

Without a board: `python3 sw/awg/web.py --sim` runs the UI on a register model.

## Build and test

- Bitstream (Vivado 2025.2):
  `mkdir -p build && cd build && vivado -mode batch -source ../fpga/scripts/build_awg.tcl`
  → `build/awg/awg.bit.bin`. Every bitstream must contain a PS7 instance,
  otherwise the PS hangs when the PL is loaded.
- Profile for stock boards with an **XC7Z010** (80 DSP): `… build_awg.tcl -tclargs z010`
  → `build/awg_z010/awg_z010.bit.bin`. Everything is the same except the
  polyphase Arb interpolator (126 DSP): it is replaced by a CIC ×2^k in the PL
  plus software resampling of the recording (`docs/en/arb.md`). The FEATURES
  register tells the software what the bitstream contains.
  `-tclargs z010 xc7z020clg400-1` builds the same set for testing on a 7Z020.
  `start.sh` picks `awg.bit.bin` / `awg_z010.bit.bin` by the chip.
- A stock 7Z010 board **without the 122.88 MHz oscillator**: `-tclargs z010i` →
  `build/awg_z010i/awg_z010_intclk.bit.bin` — clock from the PS: `start.sh` sets
  FCLK0 = DDR PLL / 10 = 106.667 MHz and an MMCM in the PL makes 122.88 MHz from it
  (exact relative to the PS crystal — frequency accuracy is the crystal's, about −100 ppm
  on the tested board; more phase noise than the VCXO; no 10 MHz reference).
  On a 7Z010 `start.sh` takes `awg_z010.bit.bin`, or `awg_z010_intclk.bit.bin` if the former is absent.
  Releases: z020 (with oscillator), z010 (with oscillator), z010 with the internal clock.
- Testbenches: `fpga/sim/run_sim.sh` (from the repo root, in a Vivado shell) —
  9 tests, including spectral checks of modulation, BLEP and the interpolator.
- File readers: `python3 sw/awg/test_arbfile.py`; SCPI: `python3 sw/awg/test_scpi.py`.

## Status

Done: DDS core and waveforms, BLEP, modulation, sweep, two-tone, multitone, inv-sinc,
burst/trigger/sync, attenuator, Arb/IQ with resampling, file formats and a sequencer,
two channels with output routing, 10 MHz reference, 7Z010 profiles, bilingual web UI,
SCPI. Next: display status screen (ST7789), calibration in volts.

Measured on the board: a 10.1 MHz sine at 0.45 of full scale has its second
harmonic at about −47 dBc (DAC and analog front end). The internal-clock 7Z010
build was checked on a stock board: fs 122.880351 MHz (+2.9 ppm vs NTP).

## License

MIT - see [LICENSE](LICENSE).
