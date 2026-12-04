# AWG register map (v3.17)

**English** · [Русский](../ru/regmap.md)

AXI4-Lite via PS M_AXI_GP0, base **0x4000_0000**, 64 KB window.
32-bit accesses only (the registers ignore WSTRB: a 16-bit write is executed
as a full write). Clocked at 122.88 MHz from the VCXO: without the clock an
access hangs the system.

Generator parameters are written to **shadow** registers (reads return the
shadow value) and moved to the working registers atomically by writing
`APPLY`.

| Address | Name | Access | Description |
|---|---|---|---|
| 0x00 | ID | R | `0x41574731` ("AWG1") |
| 0x04 | VERSION | R | `[31:16]` major, `[15:0]` minor |
| 0x08 | CTRL | RW | bit 0 — output enabled (0: mid-scale); bit 1 — phase reset (write 1, pulse). Takes effect immediately, no APPLY |
| 0x0C | APPLY | W | write with bit 0 = 1: shadow → working |
| 0x10 | FTW_LO | RW* | FTW[31:0] |
| 0x14 | FTW_HI | RW* | FTW[47:32]; f = FTW · fs / 2^48 |
| 0x18 | POFF | RW* | phase offset, 2^32 = 360° |
| 0x1C | WAVE | RW* | `[2:0]`: 0 sine, 1 square, 2 triangle, 3 saw, 4 noise, 5 DC, 6 multitone (two-tone), 7 Arb (samples from DDR, burst does not apply; in I/Q mode — upconverted to the FTW carrier). `[7:4]`: software tag (stored and read back, unused by the PL; driver: 1 — multitone, 0 — two-tone). `[8]`: BLEP — band-limited square/saw edges (needs a correct INV) |
| 0x20 | DUTY | RW* | square: fraction of the period at "1", 2^32 = 100 % (reset: 50 %) |
| 0x24 | AMPL | RW* | signed Q1.15, `0x7FFF` ≈ 1.0 (reset), negative inverts |
| 0x28 | OFFS | RW* | signed 16 bits, ±32767 = ±full scale |
| 0x2C | STATUS | R/W1C | bit 0 — saturation (clip) occurred after AMPL·x + OFFS; bit 1 — the same for channel 2 |
| 0x30 | CLKCNT | R | free-running 122.88 MHz clock counter |
| 0x34 | FS | R | sample rate, Hz (122880000) |
| 0x38 | DACPH | RW | DAC clock phase relative to data (MMCM fine phase shift). Write `[8:0]` — target step 0..447 (18.16 ps step, 448 = one period), applied immediately. Read: `[31]` MMCM LOCKED, `[24:16]` target, `[8:0]` current position |
| 0x3C | INV | RW* | for BLEP: `floor(2^46 / FTW[47:16])`, 0 if it does not fit (then BLEP must be off) |
| 0x40 | MOD | RW* | `[2:0]` type: 0 off, 1 AM, 2 FM, 3 PM, 4 PWM. `[10:8]` source: 0 sine, 1 square, 2 triangle, 3 ramp ↑, 4 ramp ↓, 5 noise, 6 unipolar square (0/+1), 7 PRBS-15 (0/+1) |
| 0x44 | MOD_FTW | RW* | modulation source frequency [31:0]; f = MOD_FTW · fs / 2^48 (for PRBS — symbol rate) |
| 0x48 | MOD_DEV | RW* | signed 32 bits, deviation: FM — to FTW[47:16] (2^32 = fs); PM — to phase (2^32 = 360°); PWM — to DUTY (**2^31** = 100 %); AM — K (Q1.15) |
| 0x4C | MOD_AMC | RW* | AM: carrier level, signed Q1.15 (reset `0x7FFF`) |
| 0x50 | MOD_FTW_HI | RW* | modulation source frequency [47:32] |
| 0x54 | SWP_CTRL | RW* | sweep: `[1:0]` 0 off, 1 linear, 2 logarithmic; `[4]` single (one pass per SWP_TRIG) |
| 0x58/0x5C | SWP_START | RW* | start code [31:0] / [47:32]: linear — FTW, log — log2(FTW)·2^42 |
| 0x60/0x64 | SWP_STOP | RW* | stop code (START > STOP — sweep down) |
| 0x68/0x6C | SWP_STEP | RW* | pass step magnitude, 64 bits, unit 2^-32 code per clock |
| 0x70/0x74 | SWP_RSTEP | RW* | return step magnitude; 0 — jump |
| 0x78 | SWP_HOLDE | RW* | dwell at STOP, clocks |
| 0x7C | SWP_HOLDS | RW* | dwell at START, clocks |
| 0x80 | SWP_MARK | RW* | marker threshold, FTW[47:16] |
| 0x84 | SWP_TRIG | W | bit 0: start / restart from START (immediately, no APPLY) |
| 0x88 | SWP_STAT | R | bit 0 — sweep running, bit 1 — marker |
| 0x8C | SWP_CUR | R | current sweep frequency, FTW[47:16] (f = v·fs/2^32) |
| 0x90/0x94 | TT_FTW | RW* | two-tone: tone 2 frequency [31:0] / [47:32] (tone 1 — FTW). Alias of MT1_FTW |
| 0x98 | TT_POFF | RW* | two-tone: tone 2 phase, 2^32 = 360°. Alias of MT1_POFF |
| 0x9C | TT_AMP | RW* | two-tone: `[15:0]` A1, `[31:16]` A2 — signed Q1.15 (reset 0x4000 / 0x4000). Alias of MT0_AMP / MT1_AMP |
| 0xA0 | BST_CTRL | RW* | burst: bit 0 — enabled (outside a burst x = 0, the output is OFFS), bit 1 — gated by input level |
| 0xA4 | BST_NCYC | RW* | carrier cycles per burst, 0 — infinite (until TRG_CMD stop) |
| 0xA8 | TRG_CTRL | RW* | `[1:0]` source: 0 software, 1 timer, 2 external (J6.5); `[4]` falling / active low; `[8]` the trigger also starts the sweep (SWP_TRIG) |
| 0xAC | TRG_PERIOD | RW* | timer period, clocks (reset 122880 = 1 ms) |
| 0xB0 | TRG_DELAY | RW* | delay from event to start, clocks |
| 0xB4 | TRG_CMD | W | bit 0 — software trigger (with any source), bit 1 — stop burst. Immediate, no APPLY |
| 0xB8 | SYNC_CTRL | RW* | J6.15 output: `[3:0]` 0 — 0, 1 carrier square, 2 burst gate, 3 trigger (1 µs), 4 sweep marker, 5 sweep pass start (1 µs), 6 Arb pass start (1 µs), 7 Arb pass active, 8 sequencer step with MARK active, 9 CH2 carrier square, 10 CH2 burst gate, 11 CH2 sweep marker, 12 CH2 sweep start (1 µs); `[8]` invert |
| 0xBC | TRG_STAT | R | bit 0 — J6.5 level, bit 1 — burst running, `[31:16]` trigger counter |
| 0xC0 | ATT | RW | PE4302 attenuator: `[5:0]` code, 0.5 dB/LSB (0…31.5 dB). A write starts the transfer at once (~15 µs); a write during a transfer — the last code is sent. Read: `[31]` transfer in progress. 0 is sent after reset |
| 0xC4 | LCD | RW | `[2:0]` — stored and read back; not routed to pins for now (J7/J8 went to DAC2, the display will move to SCL/SDA) |
| 0xC8 | FEATURES | R | what the bitstream contains (v3.16+): `[0]` RESAMP — polyphase Arb resampler (any ARB_STEP, coefficients ARB_CADDR/CDATA), `[1]` CIC — CIC interpolator ×2^k (z010 profile), `[2]` channel 2, `[3]` multitone, `[4]` BLEP, `[5]` inv-sinc, `[6]` sequencer, `[7]` 10 MHz reference, `[8]` INTCLK — clock from PS FCLK0 through an MMCM, no VCXO (v3.17+; no 10 MHz reference then); `[31:28]` build profile: 0 — z020, 1 — z010. Absent before v3.16 (0xDEADBEEF) — the set follows from the version |
| 0xD0 | ARB_CTRL | RW | Arb, immediate (no APPLY): `[0]` enable, `[1]` mode: 0 — loop, 1 — one pass per trigger (source — TRG_CTRL), `[2]` I/Q — word pairs (I, Q), `[3]` resampling (ARB_STEP; 0 — one sample per clock), `[4]` sequencer — play the SEQ table (mode `[1]` ignored), `[5]` split (with `[2]`): I → channel 1 without upconversion, Q → channel 2 (CH2 in ARB mode). Any write restarts reading from ARB_BASE (BASE/LEN are latched at that moment) |
| 0xD4 | ARB_BASE | RW | buffer byte address in DDR, `[6:0]` = 0 (multiple of 128). 0x2000_0000 after reset |
| 0xD8 | ARB_LEN | RW | pass length in 16-bit words (I/Q — 2 words per sample), `[5:0]` = 0 (multiple of 64), up to 2^28−64 |
| 0xDC | ARB_STAT | R/W1C | `[0]` FIFO filled (ready), `[1]` pass active, `[2]` underrun occurred (write 1 to clear), `[3]` waiting for a trigger, `[4]` sequence stopped (STOP), `[15:8]` playing step |
| 0xE0 | ARB_POS | R | current word index within the pass |
| 0xE4 | ARB_STEP | RW | waveform sample rate: Fin/fs·2^32 (with ARB_CTRL[3]). 0x8000_0000 after reset. With CIC (FEATURES[1]) only 2^(32−k), k = 1…16 (Fin = fs/2^k; the highest set bit is used, below 2^16 — k = 16) |
| 0xE8 | ARB_CADDR | RW | interpolator coefficient address: `[14:10]` tap 0…31, `[9:0]` entry 0…512 (no effect without FEATURES[0]) |
| 0xEC | ARB_CDATA | W | Q2.16 coefficient (`[17:0]`), written at ARB_CADDR, then ARB_CADDR + 1 |
| 0xF0 | INVS_CADDR | RW | inv-sinc: coefficient number 0…8 for INVS_CDATA (immediate) |
| 0xF4 | INVS_CDATA | RW* | Q2.16 coefficient (`[17:0]`, 65536 = 1.0) at INVS_CADDR, then INVS_CADDR + 1; read — at INVS_CADDR. c[k] (k < 8) — taps ±(8−k), c[8] — center. After reset δ (c[8] = 1.0) — no correction |
| 0xF8 | SEQ_ADDR | RW | sequencer: table word for SEQ_DATA, `[9:2]` step 0…255, `[1:0]` word (immediate) |
| 0xFC | SEQ_DATA | W | write the word at SEQ_ADDR, then SEQ_ADDR + 1. Step words: 0 BASE (byte, multiple of 128), 1 LEN (words, multiple of 64), 2 LOOPS (0 — until a trigger), 3 CTRL: `[7:0]` next step, `[8]` WAIT, `[9]` MARK, `[10]` STOP. Takes effect on restart (ARB_CTRL write) |
| 0x180 | REF_CTRL | RW | 10 MHz reference, immediate: `[0]` Vc pin (J5.12) enabled (0 — high-Z), `[7:2]` mode for software (0 off, 1 manual, 2 lock) |
| 0x184 | REF_DAC | RW | Vc: `[23:0]`, Vc = code/2^24 · 3.3 V (ΣΔ → RC). Reset 0x80_0000 |
| 0x188 | REF_GATE | RW | measurement window, 40 kHz ticks (0 → 1). Reset 4000 = 0.1 s |
| 0x18C | REF_STAT | R | `[0]` reference present (edges within the last ~1.6 µs), `[31:16]` window number |
| 0x190 | REF_NCLK | R | 122.88 MHz clocks in the last window (nominal 3072·GATE) |
| 0x194 | REF_PHSUM | R | signed sum of phases over the window (clock counter modulo 3072 at a reference tick − 1536) |
| 0x198 | REF_BW | RW | loop bandwidth, mHz — kept for software (unused by the PL). Reset 100 |
| 0x200 | CH2_MODE | RW* | channel 2: `[1:0]` mode: 0 DDS (own accumulator, modulation, sweep, burst), 1 TRACK (CH1 phase + CH2 POFF), 2 COPY (CH1 waveform after AM), 3 ARB (Q of Arb pairs) |
| 0x204 | ROUTE | RW | output routing, immediate: `[0]` CH1 to DAC2, CH2 to DAC1 (0 — CH1 to DAC1); `[1]` combine — the CH1 connector outputs CH1 + CH2 with saturation |
| 0x208…0x2BC | CH2 | | channel 2 bank = CH1 address + 0x200: CTRL 0x208 (`[0]` output, immediate), FTW 0x210/0x214, POFF 0x218, WAVE 0x21C (`[2:0]` 0…5), DUTY 0x220, AMPL 0x224, OFFS 0x228, STATUS 0x22C (`[0]` clip, W1C), MOD 0x240…0x250, SWP 0x254…0x28C (SWP_TRIG 0x284 — immediate), BST_CTRL 0x2A0, BST_NCYC 0x2A4, 0x2BC — `[1]` CH2 burst running. Formats as for CH1; everything except CTRL and SWP_TRIG applies on the shared APPLY. Trigger, sync and inv-sinc are shared |
| 0x100 + 0x10·k | MTk_FTW_LO | RW* | multitone, tone k = 0…7: frequency [31:0]. Tone 0 uses FTW (write ignored, reads 0) |
| 0x104 + 0x10·k | MTk_FTW_HI | RW* | tone k frequency [47:32] |
| 0x108 + 0x10·k | MTk_POFF | RW* | tone k phase, 2^32 = 360°. Tone 0 uses POFF (write ignored, reads 0) |
| 0x10C + 0x10·k | MTk_AMP | RW* | tone k level, signed Q1.15 (reset: tones 0 and 1 — 0x4000, others 0) |

\* — shadow register, takes effect on APPLY.

Chain: `x` (waveform, ±32767) → AM → inv-sinc (17-tap FIR, saturation to ±32767)
→ `x·AMPL >> 15` → `+ OFFS` → saturation to 16 bits → upper 14 bits → DAC
(straight binary). Saturation in the inv-sinc also sets STATUS.clip.

Inv-sinc (invsinc_fir): y = Σ c[k]·(x[n−k] + x[n−16+k]) + c[8]·x[n−8], >> 16
with rounding; linear phase, group delay 8 clocks (+ 6 pipeline), the delay is the
same for any coefficients. The driver (`sw/awg/invsinc.py`) computes coefficients
so that H(f)·sinc(f/fs) = g over 0…fmax, g = sinc(fmax/fs): the in-band peak
gain is 1 and the level drops by 20·log10(g) (−2.42 dB at fmax = 0.4·fs =
49.15 MHz; ripple ±0.014 dB). Checked by tb_invsinc (bit-exact against a model).

BLEP: square and saw are built with amplitude 28000 (0.855 FS) instead of
32767 — headroom for the overshoot of a band-limited step (kernel — sinc
0.35·fs, Blackman window ±4 samples). Aliasing in the 0..0.35·fs band:
−62 dBc at 5 MHz, −52 dBc at 17.8 MHz (vs −24 dBc without BLEP).

Modulation: source m (±32767 for bipolar shapes, 0/32768 for unipolar),
mt = m·MOD_DEV >> 15.
- FM: FTW_eff = FTW + mt·2^16; FSK — FM with a unipolar source, MOD_DEV = f1 − f0.
- PM: phase + mt; PSK (BPSK) — PM with a unipolar source, MOD_DEV = phase of "1".
- PWM: DUTY + 2·mt saturated to 0..2^32−1. The driver sets the "from/to"
  limits: DUTY = middle, DEV = half the span × 32768/32767 (margin so that
  m = ±32767 reaches exactly 0 % and 100 %).
- AM: waveform × (MOD_AMC + mt) >> 15. The driver sets AMC = 1/(1+m),
  K = m/(1+m) (envelope peak = AMPL); DSB-SC: AMC = 0, K = 1.
- CTRL phase reset also resets the source phase and the PRBS.

Sweep (sweep_gen): an 80-bit accumulator x = code·2^32 moves from START to
STOP with step STEP, dwells HOLDE clocks, returns (with RSTEP or a jump),
dwells HOLDS and repeats; in single mode it stops at START until SWP_TRIG.
Log: FTW = 2^(x[79:32]/2^42) — 1024-point table + linear interpolation
(error ≤ 6·10⁻⁸). Pass time T = |STOP−START|·2^32/(STEP·fs); STEP ≤ 2^63−1 →
minimum T = |STOP−START|/2^31 clocks (linear 0…61 MHz ≈ 0.5 ms, log
26 octaves ≈ 0.43 ms). The sweep replaces the carrier FTW (modulation applies
on top). Any change of sweep parameters after APPLY restarts it. Marker: 1
from the pass start until the frequency crosses MARK.

Multitone (WAVE = 6): x = (Σ A_k·sin(φ_k)) >> 15, k = 0…7, saturated to
±32767, then the common AMPL/OFFS chain. φ0 — the main accumulator (FTW, POFF,
modulation), φ1…φ7 — their own accumulators (MTk_FTW, MTk_POFF); CTRL phase
reset clears all of them, and outside a burst they all hold at 0. The sum is
pipelined: products, 4 pairs, 2 quads, total (common waveform latency is 11
clocks). Two-tone is a special case (tones 0 and 1, TT_*); the driver then
zeroes MT2…7_AMP. The driver keeps Σ|A_k| ≤ 32767 (sum norm) or the peak of the
sum over the common period of the tones ≤ 32767 (peak norm), turns modulation
and sweep off, and resets the phase after a tone change. Two-tone digital IMD3
(tb_mod): −99.6 dBc — quantization noise; 8 tones match the exact model within
1.3 LSB (14 bits).

Burst: on a trigger the carrier accumulator is cleared (the burst starts at
phase POFF), each phase wrap through 0 is one cycle; on the N-th wrap the
accumulator stops at 0 (the burst is exactly N cycles). Gated: starts on the
active input level, ends on the first phase wrap while inactive. Stop — on the
nearest wrap. A trigger during a burst is lost. Trigger → DAC output latency
≈ 37 clocks (300 ns). Enabling BST_CTRL goes straight to idle. The two-tone
tone 2 accumulator is held at 0 together with the main one.

Pins: J6.5 (U14) — trigger input, pulled down, 0…3.3 V only; J6.15 (U15) — sync.

PE4302: serial mode (P/S = 1 on the module), J5.5 CLK, J5.15 LE, J5.11 DATA;
6 bits MSB first on the CLK rising edge (~1 MHz), then an LE pulse.

Display: PS SPI0 (EMIO) and the LCD register are still in the bitstream, but
since v3.14 they have no pins — J7/J8 went to the second DAC. The new display
(ST7789) goes to SCL/SDA, later.

Channel 2 (ch2_core, v3.15): its own simplified path. Phase: DDS — own 48-bit
accumulator (FTW with its own sweep, FM, PM, PWM, burst — copies of the dds_core
logic, shared trigger), reset together with CH1 (CTRL[1]), so at equal
frequencies the channels are coherent; TRACK — the CH1 phase (FTW, sweep, FM/PM,
burst: 0 outside a burst) + CH2_POFF. Waveforms — sine (sine_taylor), square,
triangle, saw (no BLEP), noise (own xorshift), DC. COPY — the CH1 waveform after
AM (before inv-sinc). ARB — Q (second word of a pair) from arb_resamp; with
ARB_CTRL[5] CH1 outputs I without upconversion. Own AM (except COPY). Then inv-sinc with the CH1
coefficients, `x·CH2_AMPL >> 15 + CH2_OFFS`, saturation, 14 bits. Latency equals
CH1: in TRACK with POFF = 0, COPY, and DDS at the same frequency after a reset the
output, modulation and burst included, matches CH1 bit for bit (tb_ch2). Routing
(ROUTE): CH1 and CH2 swap places before the DACs, combine saturates to 14 bits,
+1 clock for both. The DAC1 connector goes through the PE4302, DAC2 is DC.
DAC2 data — J6.11/J6.12, J7, J8, J9; the DAC2 clock is the shared J4.5 pin.

Arb (arb_engine): the buffer is N signed 16-bit samples (little-endian) in
DDR, by default the `awg_buf` region 0x2000_0000…0x3FFF_FFFF (512 MB, see
sw/boot). The PL reads it via PS S_AXI_HP0 (AXI3, 64 bits, 128-byte bursts,
up to 4 outstanding) into a 4096-sample FIFO and outputs one sample per clock
(122.88 Msps, 245.76 MB/s; verified on the board with a 400 MB buffer — no
underrun). The sample enters the common chain instead of the waveform: AM,
AMPL, OFFS apply. Mode 1: between passes the output is 0 (OFFS), the start of
the next pass is already in the FIFO — constant trigger latency.

Resampling (arb_resamp, ARB_CTRL[3]): a 32-tap polyphase interpolator, 512
phases per input sample with linear interpolation of the coefficient between
adjacent phases. A 32-bit phase accumulator adds ARB_STEP every clock; a carry
fetches the next sample from the buffer. The coefficients (prototype — Kaiser
× sinc, `sw/awg/resamp.py`) are loaded by software: passband 0.4·Fin, images
suppressed by ~95 dB. Fin — from fractions of a Hz to fs. In mode 1, while
waiting for a trigger, the accumulator is held and the first sample is taken
on the trigger clock.

z010 profile (FEATURES[1], arb_cic): instead of the polyphase interpolator — a
5th-order CIC ×R, R = 2^k (combs at the input rate, zero stuffing, 5
integrators at fs modulo 2^80; the R^4 gain is removed by a shift, no
multipliers). Input — samples at fs/2^k, ARB_STEP = 2^(32−k); the state is
cleared when k changes and while waiting for a trigger. Resampling the file to
fs/2^k and compensating the CIC droop is done in software
(`sw/awg/cicresamp.py`).

I/Q (ARB_CTRL[2]): y = I·cos(φ) − Q·sin(φ) >> 15 with saturation, φ — the
DDS carrier phase (FTW, POFF, FM/PM, sweep), cos — the second sine (the
two-tone one). With FTW = 0 the output is I. Then the common chain (AM, AMPL,
OFFS).

Sequencer (ARB_CTRL[4]): starts at step 0; a step is LOOPS passes of the segment
{BASE, LEN}, then step NEXT (STOP — stop, output 0, ARB_STAT[4]). WAIT — wait
for a trigger before the first pass. LOOPS = 0 — repeat until a trigger arrives
during the step; the switch happens at the nearest pass boundary not yet fetched
from DDR (after the passes in the FIFO, up to 4096 samples). The DDR reader walks
the table ahead and puts a descriptor of every pass (length, WAIT, MARK, step
number) into a 64-entry FIFO — no gaps between passes. Without the sequencer —
one virtual entry from ARB_BASE/LEN: mode 0 — LOOPS = 0, mode 1 — LOOPS = 1 + WAIT.
Test — tb_arb (tests 5–7).

10 MHz reference (ref_unit): first-order 24-bit ΣΔ at 122.88 MHz → J5.12 →
RC filter 2 × (1 kΩ, 10 µF) → CVHD-950 Vc; Vc = REF_DAC/2^24 · 3.3 V; with
REF_CTRL[0] = 0 the pin is high-Z. The reference on J4.15 (3.3 V, pull-down; J6.11 before v3.14) —
two synchronizer flops, divide by 250 (40 kHz); a local counter modulo 3072
(also 40 kHz). On each reference tick the phase e = counter − 1536 (±1536
clocks = ±12.5 µs, 8.14 ns per clock). Every REF_GATE ticks (default 4000 =
0.1 s) NCLK (clocks per window, nominal 3072·GATE: frequency error =
NCLK/(3072·GATE) − 1), PHSUM = Σe and the window number are latched. Without a
reference no windows complete. The loop is in software (`sw/awg/refloop.py`,
in the web service): Vc slope measurement, frequency acquisition, then a phase
PI loop (bandwidth REF_BW). Tests — tb_ref, `sw/awg/test_refloop.py`
(oscillator model).

An unknown address reads as `0xDEADBEEF` (including 0x19C…0x1FF, 0x2C0…0xFFFF).
