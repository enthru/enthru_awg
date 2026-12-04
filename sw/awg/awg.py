"""AWG driver: PL registers through mmap of /dev/mem (map - docs/en/regmap.md).

Python 3.8, stdlib only. For debugging without hardware: Awg(sim=True).
"""
import copy
import json
import math
import mmap
import os
import random
import struct
import threading
import time

import invsinc

BASE = 0x4000_0000
SIZE = 0x1_0000

R_ID, R_VERSION, R_CTRL, R_APPLY = 0x00, 0x04, 0x08, 0x0C
R_FTW_LO, R_FTW_HI, R_POFF, R_WAVE = 0x10, 0x14, 0x18, 0x1C
R_DUTY, R_AMPL, R_OFFS, R_STATUS = 0x20, 0x24, 0x28, 0x2C
R_CLKCNT, R_FS, R_DACPH, R_INV = 0x30, 0x34, 0x38, 0x3C
R_MOD, R_MOD_FTW, R_MOD_DEV, R_MOD_AMC = 0x40, 0x44, 0x48, 0x4C
R_MOD_FTW_HI = 0x50
R_SWP_CTRL, R_SWP_START, R_SWP_STOP = 0x54, 0x58, 0x60   # START/STOP: LO, HI (+4)
R_SWP_STEP, R_SWP_RSTEP = 0x68, 0x70                     # 64 bits: LO, HI (+4)
R_SWP_HOLDE, R_SWP_HOLDS, R_SWP_MARK = 0x78, 0x7C, 0x80
R_SWP_TRIG, R_SWP_STAT, R_SWP_CUR = 0x84, 0x88, 0x8C

WAVE_BLEP = 1 << 8   # WAVE bit: band-limited edges
BLEP_MIN_F32 = 1 << 14  # below this INV does not fit in 32 bits, BLEP is not needed

DACPH_STEPS = 448   # MMCM steps per clock period (8 * 56)

ID_AWG1 = 0x4157_4731

WAVES = ["sine", "square", "triangle", "saw", "noise", "dc", "twotone", "arb", "multitone"]
_W_TWO = 6
_W_ARB = 7
# multitone: the same WAVE = 6, but with a software tag WAVE[7:4] = 1 (unused in the PL)
WAVE_TAG_MT = 1 << 4


def _hw_wave(name):
    return _W_TWO if name == "multitone" else WAVES.index(name)

# Arb: int16 samples in a DDR buffer (awg_buf in the DT, sw/boot), the PL reads them over HP0
# and outputs one sample per clock. Length is a multiple of 64 samples.
R_ARB_CTRL, R_ARB_BASE, R_ARB_LEN, R_ARB_STAT, R_ARB_POS = 0xD0, 0xD4, 0xD8, 0xDC, 0xE0
R_ARB_STEP, R_ARB_CADDR, R_ARB_CDATA = 0xE4, 0xE8, 0xEC
ARB_CTL_IQ, ARB_CTL_RS = 4, 8   # ARB_CTRL: I/Q pairs; rate conversion (STEP)
ARB_CTL_SEQ = 16                # ARB_CTRL: from the segment table (v3.12+)
# Sequencer (bitstream v3.12+): segments lie back to back in the buffer, a table of up to 256
# steps {BASE, LEN, LOOPS, CTRL} - SEQ_ADDR (step*4 + word), SEQ_DATA with
# auto-increment. CTRL: [7:0] next step, [8] wait for a trigger before the first
# pass, [9] marker (sync arb_mark), [10] stop after the step. LOOPS = 0 -
# repeat until a trigger, then the next step.
R_SEQ_ADDR, R_SEQ_DATA = 0xF8, 0xFC
SEQ_N = 256
SEQ_WAIT, SEQ_MARK, SEQ_STOP = 0x100, 0x200, 0x400
SEQ_LOOPS_MAX = 2**32 - 1
# Arb buffer: reserved-memory node awg_buf in the DT (sw/boot); without the node - 512 MB
# at 0x2000_0000 (1 GB board, as before the z010 profile)
ARB_BUF_BASE = 0x2000_0000
ARB_BUF_SIZE = 0x2000_0000      # 512 MB = 256M samples
ARB_BUF_DT = "/proc/device-tree/reserved-memory"
ARB_ALIGN = 64

# FEATURES (0xC8, v3.16+): what the bitstream contains (build profile)
R_FEATURES = 0xC8
FEAT_RESAMP, FEAT_CIC, FEAT_CH2, FEAT_MT = 1, 2, 4, 8
FEAT_BLEP, FEAT_INVSINC, FEAT_SEQ, FEAT_REF = 16, 32, 64, 128
FEAT_INTCLK = 256       # clock from the PS (no VCXO), v3.17+
FEAT_NAMES = {FEAT_RESAMP: "resamp", FEAT_CIC: "cic", FEAT_CH2: "ch2", FEAT_MT: "multitone",
              FEAT_BLEP: "blep", FEAT_INVSINC: "invsinc", FEAT_SEQ: "seq", FEAT_REF: "ref",
              FEAT_INTCLK: "intclk"}
PROFILES = {0: "z020", 1: "z010"}
# before v3.16 there is no such register: the set follows from the version
_FEAT_SINCE = [(FEAT_BLEP, 0x0003_0006), (FEAT_RESAMP, 0x0003_0009), (FEAT_MT, 0x0003_000A),
               (FEAT_INVSINC, 0x0003_000B), (FEAT_SEQ, 0x0003_000C), (FEAT_REF, 0x0003_000D),
               (FEAT_CH2, 0x0003_000F)]


def arb_buf_region():
    """(base, size) of the Arb buffer from the DT; (0, 0) - no buffer or it is outside the board's
    RAM (a DT from a 1 GB board on a 512 MB board: an access would hang the PS)."""
    import glob

    def reg(p):
        try:
            with open(p, "rb") as f:
                d = f.read()
        except OSError:
            return None
        if len(d) == 8:
            return struct.unpack(">II", d)
        if len(d) == 16:                             # #address-cells = 2
            return struct.unpack(">QQ", d)
        return None
    mem = [reg(p) for p in glob.glob(os.path.join(os.path.dirname(ARB_BUF_DT), "memory@*", "reg"))]
    mem = [m for m in mem if m]
    for p in sorted(glob.glob(os.path.join(ARB_BUF_DT, "awg_buf@*", "reg"))):
        r = reg(p)
        if r and r[1] and (not mem or any(b <= r[0] and r[0] + r[1] <= b + n for b, n in mem)):
            return r
    return 0, 0
ARB_MODES = ["loop", "single", "seq"]  # loop / one pass per trigger / sequencer
ARB_DIR = "/var/lib/enthru_awg/arb"             # waveform files (web upload)
ARB_SRC_FILE = "/var/lib/enthru_awg/arb_src.json"  # source of the waveform in the buffer
ARB_NORM = 0.95      # normalization: peak |x| (|z| for I/Q) -> 0.95 of full scale
ARB_TILE_MAX = 1 << 20  # shorter - repeated up to a multiple of 64 (seamless), longer - truncated

R_TT_FTW, R_TT_POFF, R_TT_AMP = 0x90, 0x98, 0x9C   # TT_FTW: LO, HI (+4)

# Two-tone: tones at center -/+ spacing/2, tone 2 relative to tone 1 - balance [dB],
# phase - phase of tone 2 [deg]. A1 + A2 = 1 (xAMPL): the peak never clips.
R_BST_CTRL, R_BST_NCYC, R_TRG_CTRL, R_TRG_PERIOD = 0xA0, 0xA4, 0xA8, 0xAC
R_TRG_DELAY, R_TRG_CMD, R_SYNC_CTRL, R_TRG_STAT = 0xB0, 0xB4, 0xB8, 0xBC

# Burst: a packet of bst_cycles carrier periods per trigger (ncyc), until stopped
# (inf) or while the external input is active (gated). Outside the packet the output is offset.
BURST_TYPES = ["off", "ncyc", "inf", "gated"]
TRIG_SOURCES = ["manual", "timer", "ext"]
SYNC_SOURCES = ["off", "carrier", "burst", "trigger", "marker", "sweep", "arb_start", "arb_play",
                "arb_mark",   # arb_mark - sequencer step with a marker (v3.12+)
                "ch2_carrier", "ch2_burst", "ch2_marker", "ch2_sweep"]   # CH2 (v3.15+)
TRIG_DEFAULTS = {
    "burst": "off", "bst_cycles": 1,
    "trig_src": "manual", "trig_edge": "rise", "trig_period": 1e-3, "trig_delay": 0.0,
    "sync_src": "off", "sync_inv": False,
}
_TICKS_MAX = 2**32 - 1

R_ATT = 0xC0          # PE4302: [5:0] code, 0.5 dB/LSB; [31] transfer in progress
ATT_MAX_DB = 31.5
LEVEL_MIN_DB = -100.0
# Upper output frequency: above 0.4*fs (49.15 MHz) the image fs - f is too
# close and poorly suppressed by the DAC board low-pass - the output beats at fs - 2f.
# Modulation frequency and FM deviation are not limited (up to fs/2).
FREQ_MAX_REL = 0.4  # below this the DAC amplitude is a few LSB, the level is inaccurate

TT_DEFAULTS = {"tt_center": 10e6, "tt_spacing": 10e3, "tt_balance": 0.0, "tt_phase": 0.0}

# Multitone (bitstream v3.10+): up to 8 sines. Tone k = 0..7 - MT bank
# 0x100 + 0x10*k: FTW_LO, FTW_HI, POFF, AMP (Q1.15); tone 0 takes frequency and phase from
# FTW/POFF. TT_* are aliases of tone 1 and of the levels of tones 0/1.
# mt_tones - 8 entries {on, freq [Hz], level [dB rel.], phase [deg]}; enabled
# tones take slots in order. mt_norm: sum - sum of levels = full scale (the peak
# never clips at any phases), peak - by the peak of the sum over the common period (for
# a comb with chosen phases it is several dB louder; if the common period
# is too long - same as sum). Changing the tones resets the phases of all tones.
R_MT = 0x100
MT_N = 8

# Inv-sinc (bitstream v3.11+): 17-tap FIR after AM, before AMPL - compensates
# the DAC sinc(f/fs) droop up to invsinc_fmax (coefficients - invsinc.py). The level
# is then lower by invsinc_loss dB at all frequencies (filter gain peak = 1).
# Coefficients: INVS_CADDR - index (0..8), INVS_CDATA - Q2.16 write with
# auto-increment, take effect on APPLY. After reset - delta (no correction).
R_INVS_CADDR, R_INVS_CDATA = 0xF0, 0xF4
INVS_DEFAULTS = {"invsinc": False, "invsinc_fmax": 49.152e6}
# 10 MHz reference (bitstream v3.13+): sigma-delta DAC to the oscillator Vc (J5.12 -> RC ->
# Vc CVHD-950) and a reference meter (J4.15). REF_CTRL: [0] Vc output enabled (0 -
# Z, nothing driven), [7:2] mode for the software; REF_DAC - Vc = DAC/2^24 * 3.3 V;
# REF_GATE - measurement window in 40 kHz ticks; REF_STAT: [0] reference present, [31:16]
# window number; REF_NCLK - clocks per window (nominal 3072*GATE), REF_PHSUM - sum
# of phases (clock modulo 3072 at the reference tick - 1536); REF_BW - loop bandwidth,
# mHz (stored by the software). The loop is in software (refloop.py, in the web service).
# ref_mode: off - Vc output in Z; manual - Vc = ref_vc (0...1 of 3.3 V);
# lock - tracking the 10 MHz reference with bandwidth ref_bw [Hz].
R_REF_CTRL, R_REF_DAC, R_REF_GATE, R_REF_STAT = 0x180, 0x184, 0x188, 0x18C
R_REF_NCLK, R_REF_PHSUM, R_REF_BW = 0x190, 0x194, 0x198
REF_MODES = ["off", "manual", "lock"]
REF_DEFAULTS = {"ref_mode": "off", "ref_vc": 0.5, "ref_bw": 0.1}
REF_FREQ = 10e6
REF_TICK = 40e3            # 10 MHz / 250 = 122.88 MHz / 3072
REF_DIV = 3072
REF_VDD = 3.3
REF_BW_MIN, REF_BW_MAX = 0.01, 0.5

# Channel 2 (bitstream v3.15+): DAC2, ch2_core. CH2 bank = CH1 address + 0x200
# (FTW, POFF, WAVE, DUTY, AMPL, OFFS, MOD*, SWP*, BST*); CTRL, ROUTE, SWP_TRIG —
# immediately, the rest - with the common APPLY together with CH1.
R_CH2 = 0x200
R_CH2_MODE, R_ROUTE = 0x200, 0x204   # ROUTE: [0] CH1 to DAC2 (CH2 to DAC1), [1] combine
ARB_CTL_DUAL = 32               # ARB_CTRL: pairs -> I to CH1, Q to CH2 (no upconversion)
# dds - own DDS (own modulation, sweep, burst); track - CH1 phase (sweep/FM/PM/burst)
# + ch2_phase; copy - CH1 waveform with its own level (ch2_ampl < 0 - inverted);
# arb - Q (right channel) of Arb pairs
CH2_MODES = ["dds", "track", "copy", "arb"]
CH2_WAVES = ["sine", "square", "triangle", "saw", "noise", "dc"]   # square/saw without BLEP
CH2_DEFAULTS = {"ch2_on": False, "ch2_mode": "dds", "ch2_wave": "sine", "ch2_freq": 1e6,
                "ch2_ampl": 1.0, "ch2_offset": 0.0, "ch2_phase": 0.0, "ch2_duty": 0.5}
ROUTE_DEFAULTS = {"route_ch1": "dac1", "combine": False}    # dac1 - through the PE4302, dac2 - DC
COUPLE_DEFAULTS = {"ch2_fcouple": "off", "ch2_fratio": 1.0, "ch2_foffset": 0.0,
                   "ch2_acouple": False}                    # frequency / amplitude coupling (software)
FCOUPLE_TYPES = ["off", "ratio", "offset"]
MT_NORMS = ["sum", "peak"]
MT_PHASES = ["zero", "schroeder", "random"]
MT_LEVEL_MIN = -80.0
MT_PEAK_MARGIN = 1.01     # margin on the peak estimate (peak norm)
MT_PEAK_POINTS = 1 << 20  # more points over the common period - sum norm
MT_DEFAULTS = {
    "mt_tones": [{"on": k < 4, "freq": 9.985e6 + 10e3 * k, "level": 0.0, "phase": 0.0}
                 for k in range(MT_N)],
    "mt_norm": "sum",
}

# Modulation. In the PL: type (MOD[2:0]) and source shape (MOD[10:8]).
MOD_TYPES = ["off", "am", "fm", "pm", "fsk", "psk", "pwm"]
_MT_OFF, _MT_AM, _MT_FM, _MT_PM, _MT_PWM = 0, 1, 2, 3, 4
MOD_SHAPES = ["sine", "square", "triangle", "ramp_up", "ramp_down", "noise"]
_SH_USQ, _SH_PRBS = 6, 7          # unipolar sources for FSK/PSK
KEY_SOURCES = ["rate", "prbs"]    # FSK/PSK: alternation at mod_freq / PRBS-15
BLEP_FM_MAX_RATIO = 1.05          # BLEP with FM/FSK - only at small deviation

# Sweep. In the PL the accumulator runs from START to STOP: lin. - FTW codes,
# log. - log2(FTW)*2^42; step - 2^-32 code per clock, at most 2^63-1.
SWEEP_TYPES = ["off", "lin", "log"]
SWEEP_DEFAULTS = {
    "sweep": "off", "swp_start": 1e3, "swp_stop": 1e6, "swp_time": 1.0,
    "swp_return": 0.0, "swp_hold_stop": 0.0, "swp_hold_start": 0.0,
    "swp_single": False, "swp_marker": 0.0,
}
SWP_LOG_FMIN = 0.01        # Hz, lower limit of a log sweep
SWP_TIME_MAX = 10000.0     # s
_STEP_MAX = 2**63 - 1

MOD_DEFAULTS = {
    "mod": "off", "mod_shape": "sine", "mod_freq": 1e3,
    "am_depth": 0.5, "am_dsbsc": False,
    "fm_dev": 10e3, "pm_dev": 90.0,
    "fsk_freq": 2e6, "psk_phase": 180.0, "key_src": "rate",
    "pwm_min": 0.0, "pwm_max": 1.0,
}


class AwgError(Exception):
    pass


class _SimRegs:
    """Register model for debugging without a board (behaves like awg_regs)."""

    def __init__(self):
        prof = os.environ.get("AWG_SIM_PROFILE", "")       # gating debug without a board
        self.r = {R_ID: ID_AWG1, R_VERSION: 0x0003_0011, R_SEQ_ADDR: 0,
                  R_FEATURES: {"z010": 0x1000_00FE, "z010i": 0x1000_017E}.get(prof, 0x0000_00FD),
                  R_ARB_STEP: 0x8000_0000, R_ARB_CADDR: 0, R_ARB_CTRL: 0, R_ARB_BASE: ARB_BUF_BASE, R_ARB_LEN: 64, R_ARB_STAT: 0, R_ARB_POS: 0, R_ATT: 0, R_BST_NCYC: 1, R_TRG_PERIOD: 122880,
                  R_BST_CTRL: 0, R_TRG_CTRL: 0, R_TRG_DELAY: 0, R_SYNC_CTRL: 0, R_TRG_STAT: 0,
                  R_TT_FTW: 0, R_TT_FTW + 4: 0, R_TT_POFF: 0, R_TT_AMP: 0x4000_4000, R_MOD_FTW_HI: 0, R_CTRL: 0,
                  R_MOD: 0, R_MOD_FTW: 0, R_MOD_DEV: 0, R_MOD_AMC: 0x7FFF,
                  R_FTW_LO: 0, R_FTW_HI: 0, R_POFF: 0, R_WAVE: 0,
                  R_DUTY: 0x8000_0000, R_AMPL: 0x7FFF, R_OFFS: 0,
                  R_STATUS: 0, R_FS: 122_880_000, R_DACPH: 0, R_INV: 0}
        for k in range(MT_N):
            for j in range(4):
                self.r[R_MT + 16 * k + 4 * j] = 0x4000 if j == 3 and k < 2 else 0
        self.invs = [0] * 8 + [0x10000]
        self.seq_tab = [0] * (4 * SEQ_N)
        self.r.update({R_REF_CTRL: 0, R_REF_DAC: 0x80_0000, R_REF_GATE: 4000, R_REF_STAT: 0,
                       R_REF_NCLK: 0, R_REF_PHSUM: 0, R_REF_BW: 100})
        self.r[R_INVS_CADDR] = 0
        # CH2 bank (0x200 + CH1 address)
        self.r2 = {0x00: 0, 0x04: 0, R_CTRL: 0, R_FTW_LO: 0, R_FTW_HI: 0, R_POFF: 0, R_WAVE: 0,
                   R_DUTY: 0x8000_0000, R_AMPL: 0x7FFF, R_OFFS: 0, R_MOD: 0, R_MOD_FTW: 0,
                   R_MOD_FTW_HI: 0, R_MOD_DEV: 0, R_MOD_AMC: 0x7FFF, R_BST_CTRL: 0, R_BST_NCYC: 1}
        for o in self._SWP_REGS:
            self.r2[o] = 0
        self.t0 = time.monotonic()

    _TT_ALIAS = {R_TT_FTW: R_MT + 0x10, R_TT_FTW + 4: R_MT + 0x14, R_TT_POFF: R_MT + 0x18}
    _SWP_REGS = tuple(range(R_SWP_CTRL, R_SWP_MARK + 4, 4))
    _MASK2 = {0x00: 3, 0x04: 3, R_CTRL: 1, R_FTW_HI: 0xFFFF, R_WAVE: 7, R_AMPL: 0xFFFF,
              R_OFFS: 0xFFFF, R_MOD: 0x707, R_MOD_FTW_HI: 0xFFFF, R_MOD_AMC: 0xFFFF,
              R_SWP_CTRL: 0x13, R_SWP_START + 4: 0xFFFF, R_SWP_STOP + 4: 0xFFFF, R_BST_CTRL: 3}

    def _read2(self, o):
        if o == R_STATUS:
            return self.r[R_STATUS] >> 1 & 1
        if o == R_SWP_STAT:
            return 1 if self.r2[R_SWP_CTRL] & 3 else 0
        if o == R_SWP_CUR:
            return self.r2[R_SWP_START + 4] << 16 | self.r2[R_SWP_START] >> 16
        if o == R_TRG_STAT:
            return 0
        v = self.r2.get(o, 0xDEAD_BEEF)
        if o in (R_AMPL, R_OFFS, R_MOD_AMC) and v & 0x8000:
            v |= 0xFFFF_0000
        return v

    def _write2(self, o, val):
        if o == R_STATUS:
            if val & 1:
                self.r[R_STATUS] &= ~2
        elif o in self.r2:
            self.r2[o] = val & self._MASK2.get(o, 0xFFFF_FFFF)

    def read(self, off):
        off = self._TT_ALIAS.get(off, off)
        if off == R_INVS_CDATA:
            a = self.r[R_INVS_CADDR]
            v = self.invs[a] if a < 9 else 0
            return v | 0xFFFC_0000 if v & 0x20000 else v
        if off == R_TT_AMP:
            return (self.r[R_MT + 0x1C] & 0xFFFF) << 16 | self.r[R_MT + 0x0C] & 0xFFFF
        if R_MT <= off < R_MT + 16 * MT_N and off & 12 == 12:
            v = self.r[off]
            return v | 0xFFFF_0000 if v & 0x8000 else v
        if off == R_DACPH:
            t = self.r[R_DACPH]
            return 1 << 31 | t << 16 | t
        if off == R_SWP_STAT:
            return 1 if self.r.get(R_SWP_CTRL, 0) & 3 else 0
        if off == R_SWP_CUR:
            return self.r.get(R_SWP_START + 4, 0) << 16 | self.r.get(R_SWP_START, 0) >> 16
        if off == R_CLKCNT:
            return int((time.monotonic() - self.t0) * 122_880_000) & 0xFFFF_FFFF
        if R_CH2 <= off < R_CH2 + 0x100:
            return self._read2(off - R_CH2)
        v = self.r.get(off, 0xDEAD_BEEF)
        if off in (R_AMPL, R_OFFS, R_MOD_AMC) and v & 0x8000:
            v |= 0xFFFF_0000
        return v

    def write(self, off, val):
        off = self._TT_ALIAS.get(off, off)
        if off == R_INVS_CADDR:
            self.r[off] = val & 15
        elif off == R_INVS_CDATA:
            a = self.r[R_INVS_CADDR]
            if a < 9:
                self.invs[a] = val & 0x3FFFF
            self.r[R_INVS_CADDR] = (a + 1) & 15
        elif off == R_TT_AMP:
            self.r[R_MT + 0x0C], self.r[R_MT + 0x1C] = val & 0xFFFF, val >> 16 & 0xFFFF
        elif R_MT <= off < R_MT + 16 * MT_N:
            if off & 12 == 12:
                self.r[off] = val & 0xFFFF
            elif off >= R_MT + 16:
                self.r[off] = val & (0xFFFF if off & 12 == 4 else 0xFFFF_FFFF)
        elif off == R_CTRL:
            self.r[R_CTRL] = val & 1
        elif off == R_STATUS:
            self.r[R_STATUS] &= ~val & 3
        elif R_CH2 <= off < R_CH2 + 0x100:
            self._write2(off - R_CH2, val)
        elif off in (R_APPLY, R_SWP_TRIG, R_TRG_CMD):
            pass
        elif off in (R_SWP_START + 4, R_SWP_STOP + 4):
            self.r[off] = val & 0xFFFF
        elif off == R_SWP_CTRL:
            self.r[off] = val & 0x13
        elif off == R_ATT:
            self.r[off] = val & 0x3F
        elif off == R_MOD:
            self.r[off] = val & 0x707
        elif off in (R_FTW_HI, R_AMPL, R_OFFS, R_MOD_AMC, R_MOD_FTW_HI):
            self.r[off] = val & 0xFFFF
        elif off == R_WAVE:
            self.r[off] = val & 0x1F7
        elif off == R_DACPH:
            self.r[off] = val & 0x1FF
        elif off == R_REF_CTRL:
            self.r[off] = val & 0xFD
        elif off == R_REF_DAC:
            self.r[off] = val & 0xFF_FFFF
        elif off == R_REF_GATE:
            self.r[off] = (val & 0xFFFF) or 1
        elif off in (R_REF_STAT, R_REF_NCLK, R_REF_PHSUM):
            pass
        elif off == R_SEQ_ADDR:
            self.r[off] = val & 0x3FF
        elif off == R_SEQ_DATA:
            self.seq_tab[self.r[R_SEQ_ADDR]] = val & 0xFFFF_FFFF
            self.r[R_SEQ_ADDR] = (self.r[R_SEQ_ADDR] + 1) & 0x3FF
        elif off == R_ARB_CTRL:
            self.r[off] = val & 63
            self.r[R_ARB_STAT] = (self.r[R_ARB_STAT] & 4) | (1 if val & 1 else 0)
        elif off == R_ARB_STAT:
            if val & 4:
                self.r[off] &= ~4
        elif off == R_ARB_BASE:
            self.r[off] = val & 0xFFFF_FF80
        elif off == R_ARB_LEN:
            self.r[off] = val & 0x0FFF_FFC0
        elif off == R_ARB_CADDR:
            self.r[off] = val & 0x7FFF
        elif off == R_ARB_CDATA:
            self.r[R_ARB_CADDR] = (self.r[R_ARB_CADDR] + 1) & 0x7FFF
        else:
            self.r[off] = val & 0xFFFF_FFFF


def _to_i16(a, iq, chunk=1 << 22):
    """Waveform -> int16 (I/Q interleaved), in chunks, without large temporary
    arrays: float/complex - scale +/-1, integers - codes."""
    import numpy as np
    if a.dtype == np.dtype("<i2") and not iq:
        return a
    out = np.empty(a.size * (2 if iq else 1), "<i2")
    for i in range(0, a.size, chunk):
        c = a[i:i + chunk]
        if iq and c.dtype == np.complex64:
            f = c.view(np.float32) * np.float32(32767)    # I, Q already interleaved
            np.rint(f, out=f)
            np.clip(f, -32768, 32767, out=f)
            out[2 * i: 2 * (i + c.size)] = f
        elif iq:
            for j, part in enumerate((c.real, c.imag)):
                out[2 * i + j: 2 * (i + c.size): 2] = np.clip(np.round(part * 32767), -32768, 32767)
        elif c.dtype.kind == "f":
            out[i:i + c.size] = np.round(np.clip(c, -1.0, 1.0) * 32767)
        else:
            out[i:i + c.size] = np.clip(c, -32768, 32767)
    return out


class _ArrWave:
    """Array as an arbfile.Wave (for arb_seq_load): chunks/peak/n/iq."""

    def __init__(self, a):
        self.a, self.n, self.iq = a, a.size, a.dtype.kind == "c"
        self.scale = 1.0 / 32767 if a.dtype.kind in "iu" else 1.0   # codes -> +/-1

    def chunks(self, start=0, count=None, size=1 << 21):
        end = self.n if count is None else min(self.n, start + count)
        for i in range(start, end, size):
            c = self.a[i:min(end, i + size)]
            yield c * self.scale if self.scale != 1.0 else c

    def peak(self, start=0, count=None):
        import numpy as np
        return max((float(np.abs(c).max()) for c in self.chunks(start, count) if c.size), default=0.0)


class _ArbBuf:
    """Arb buffer in DDR through /dev/mem (O_SYNC - uncached: the PL sees a write
    immediately). Mapped on first access. sim - an in-memory array."""

    def __init__(self, sim=False, dev="/dev/mem", base=ARB_BUF_BASE, size=ARB_BUF_SIZE):
        self.sim, self.dev, self.m = sim, dev, None
        self.base, self.size = base, size

    def _map(self):
        import numpy as np
        if self.m is None:
            if self.sim:
                self.m = bytearray(0)
            else:
                fd = os.open(self.dev, os.O_RDWR | os.O_SYNC)
                try:
                    self.m = mmap.mmap(fd, self.size, mmap.MAP_SHARED,
                                       mmap.PROT_READ | mmap.PROT_WRITE, offset=self.base)
                finally:
                    os.close(fd)
        return np

    def write(self, off, a):
        np = self._map()
        b = a.view(np.uint8)
        if self.sim:
            if len(self.m) < off + b.size:
                self.m.extend(bytes(off + b.size - len(self.m)))
            self.m[off:off + b.size] = b.tobytes()
        else:
            np.frombuffer(self.m, dtype=np.uint8)[off:off + b.size] = b

    def read(self, off, n):
        """n int16 samples from byte offset off (a copy)."""
        np = self._map()
        return np.frombuffer(self.m, dtype="<i2", count=n, offset=off).copy()


class _MemRegs:
    def __init__(self, dev="/dev/mem"):
        try:
            fd = os.open(dev, os.O_RDWR | os.O_SYNC)
        except PermissionError:
            raise AwgError("нет доступа к %s — запускать от root" % dev)
        try:
            self.m = mmap.mmap(fd, SIZE, mmap.MAP_SHARED,
                               mmap.PROT_READ | mmap.PROT_WRITE, offset=BASE)
        finally:
            os.close(fd)
        # access strictly in 32-bit words: struct.pack_into/unpack_from
        # make two 16-bit transactions, and the registers ignore WSTRB -
        # the write fired twice (ARB_CDATA, pulse commands)
        self.w = memoryview(self.m).cast("I")

    def read(self, off):
        return self.w[off >> 2]

    def write(self, off, val):
        self.w[off >> 2] = val & 0xFFFF_FFFF


def _s16(v):
    v &= 0xFFFF
    return v - 0x1_0000 if v & 0x8000 else v


def _s32(v):
    v &= 0xFFFF_FFFF
    return v - 0x1_0000_0000 if v & 0x8000_0000 else v


def _clamp(x, lo, hi):
    return lo if x < lo else hi if x > hi else x


class Awg:
    """High-level access. All quantities are in physical units:
    freq [Hz], ampl and offset - fractions of the DAC full scale (-1..1),
    duty - fraction of the period (0..1), phase - degrees."""

    def __init__(self, sim=False, dev="/dev/mem"):
        self.sim = sim
        self.regs = _SimRegs() if sim else _MemRegs(dev)
        self.lock = threading.Lock()
        ident = self.regs.read(R_ID)
        if ident != ID_AWG1:
            raise AwgError("ID = 0x%08x, ожидался 0x%08x: битстрим AWG не загружен?"
                           % (ident, ID_AWG1))
        self.version = self.regs.read(R_VERSION)
        if self.version >= 0x0003_0010:
            self.features = self.regs.read(R_FEATURES)
        else:
            self.features = sum(b for b, v in _FEAT_SINCE if self.version >= v)
        self.profile = PROFILES.get(self.features >> 28, "?")
        self.fs = self.regs.read(R_FS)
        self.fmax = FREQ_MAX_REL * self.fs
        self.bandlimit = True   # what the user wants; in hardware - only if f is high enough
        self.level_auto = False # UI: level as one number (DAC + attenuator)
        if self.version < 0x0003_0006:
            raise AwgError("битстрим v%d.%d устарел — нужен v3.6+"
                           % (self.version >> 16, self.version & 0xFFFF))
        self.mod = dict(MOD_DEFAULTS)
        self._duty_saved = 0x8000_0000   # square duty cycle during PWM
        self._load_mod()
        self.swp = dict(SWEEP_DEFAULTS)
        self._swp_last = (None, None)   # (registers, parameters) of the last write
        self._load_sweep()
        self.tt = dict(TT_DEFAULTS)
        self._load_tt()
        self.invs = dict(INVS_DEFAULTS)
        self._invs_q = None      # coefficients written for self.invs
        self._load_invs()
        self.mt = copy.deepcopy(MT_DEFAULTS)
        self._mt_last = (None, None)   # (registers, parameters) of the last write
        self._load_mt()
        self.trg = dict(TRIG_DEFAULTS)
        self._load_trig()
        self.arb_base, self.arb_size = (ARB_BUF_BASE, ARB_BUF_SIZE) if sim else arb_buf_region()
        self.arbbuf = _ArbBuf(sim, dev, self.arb_base, self.arb_size)
        self.arb_src_len = 0     # length of the loaded waveform before alignment (samples)
        self._arb_coef = False   # interpolator coefficients loaded into the PL
        self.arb_cic = None      # z010: software resampling plan (cicresamp.plan + src_rate)
        self._arb_restoring = None   # Arb snapshot while restore() loads the buffer in the background
        self.arb_lock = threading.Lock()   # one buffer load at a time
        self.arb_src_file = None if sim else ARB_SRC_FILE
        self._arb_src_sim = None
        self.ref = dict(REF_DEFAULTS)
        self.ref_kv = None       # Vc slope: fraction of frequency per unit of ref_vc (refloop)
        self.ref_loop = None     # refloop.RefLoop if the loop is running (web service)
        self._load_ref()
        self.seq = None          # sequencer: {"segs", "iq", "rate", "steps"} after arb_seq_load
        # channel 2 (v3.15+): parameters, modulation, sweep, burst, route, couplings (software)
        self.ch2 = dict(CH2_DEFAULTS)
        self.mod2 = dict(MOD_DEFAULTS)
        self.swp2 = dict(SWEEP_DEFAULTS)
        self._swp2_last = (None, None)
        self.bst2 = {"burst": "off", "bst_cycles": 1}
        self.route = dict(ROUTE_DEFAULTS)
        self.couple = dict(COUPLE_DEFAULTS)
        if self._ch2_avail():
            self._ch2_load()

    def _load_mod(self, b=0, m=None):
        """Restore modulation parameters from the registers (after a restart).
        b - bank base (0 - CH1, R_CH2 - CH2), m - dict for the result."""
        rd = lambda off: self.regs.read(off + b)  # noqa: E731
        m = self.mod if m is None else m
        v = rd(R_MOD)
        t, sh = v & 7, v >> 8 & 7
        dev = _s32(rd(R_MOD_DEV))
        amc = _s16(rd(R_MOD_AMC))
        if t == _MT_OFF:     # other registers may be zero - keep the previous ones
            m["mod"] = "off"
            return
        m["mod_freq"] = (rd(R_MOD_FTW) | (rd(R_MOD_FTW_HI) & 0xFFFF) << 32) * self.fs / 2**48
        keyed = sh in (_SH_USQ, _SH_PRBS)
        if keyed:
            m["key_src"] = "prbs" if sh == _SH_PRBS else "rate"
        elif sh < len(MOD_SHAPES):
            m["mod_shape"] = MOD_SHAPES[sh]
        if t == _MT_AM:
            m["mod"] = "am"
            m["am_dsbsc"] = amc == 0
            if amc > 0:
                m["am_depth"] = dev / amc
        elif t == _MT_FM:
            ftw = rd(R_FTW_LO) | (rd(R_FTW_HI) & 0xFFFF) << 32
            if keyed:
                m["mod"] = "fsk"
                m["fsk_freq"] = ftw * self.fs / 2**48 + dev * self.fs / 2**32
            else:
                m["mod"], m["fm_dev"] = "fm", abs(dev) * self.fs / 2**32
        elif t == _MT_PM:
            if keyed:
                m["mod"], m["psk_phase"] = "psk", (dev * 360.0 / 2**32) % 360.0
            else:
                m["mod"], m["pm_dev"] = "pm", abs(dev) * 360.0 / 2**32
        elif t == _MT_PWM:
            c, h = rd(R_DUTY) / 2**32, abs(dev) / 2**31 * 32767 / 32768
            m["mod"] = "pwm"
            m["pwm_min"], m["pwm_max"] = _clamp(c - h, 0.0, 1.0), _clamp(c + h, 0.0, 1.0)
        else:
            m["mod"] = "off"

    def _rd64(self, off, hi_mask=0xFFFF_FFFF):
        return self.regs.read(off) | (self.regs.read(off + 4) & hi_mask) << 32

    def _load_trig(self):
        """Burst / trigger / sync from the registers."""
        rd, t = self.regs.read, self.trg
        b = rd(R_BST_CTRL)
        t["burst"] = "off" if not b & 1 else "gated" if b & 2 else (
            "ncyc" if rd(R_BST_NCYC) else "inf")
        if rd(R_BST_NCYC):
            t["bst_cycles"] = rd(R_BST_NCYC)
        c = rd(R_TRG_CTRL)
        t["trig_src"] = TRIG_SOURCES[c & 3] if c & 3 < 3 else "manual"
        t["trig_edge"] = "fall" if c & 0x10 else "rise"
        t["trig_period"] = rd(R_TRG_PERIOD) / self.fs
        t["trig_delay"] = rd(R_TRG_DELAY) / self.fs
        y = rd(R_SYNC_CTRL)
        t["sync_src"] = SYNC_SOURCES[y & 15] if y & 15 < len(SYNC_SOURCES) else "off"
        t["sync_inv"] = bool(y & 0x100)

    def _check_trig(self, t):
        for k, lst in (("burst", BURST_TYPES), ("trig_src", TRIG_SOURCES),
                       ("trig_edge", ["rise", "fall"]), ("sync_src", SYNC_SOURCES)):
            if t[k] not in lst:
                raise AwgError("%s: неизвестное значение %r" % (k, t[k]))
        if t["sync_src"].startswith("ch2_") and not self._ch2_avail():
            raise AwgError("второй канал: нужен битстрим v3.15+")
        if t["sync_src"] == "arb_mark" and not self.features & FEAT_SEQ:
            raise AwgError("Arb: секвенсор — нужен битстрим v3.12+")
        t["bst_cycles"] = int(_clamp(int(t["bst_cycles"]), 1, _TICKS_MAX))
        t["trig_period"] = _clamp(float(t["trig_period"]), 2 / self.fs, _TICKS_MAX / self.fs)
        t["trig_delay"] = _clamp(float(t["trig_delay"]), 0.0, _TICKS_MAX / self.fs)
        t["sync_inv"] = bool(t["sync_inv"])
        return t

    def _trig_regs(self, t, sweep_single):
        b = t["burst"]
        return {
            R_BST_CTRL: (0 if b == "off" else 1) | (2 if b == "gated" else 0),
            R_BST_NCYC: 0 if b == "inf" else t["bst_cycles"],
            # TRG_CTRL[8]: the trigger also starts a single sweep
            R_TRG_CTRL: TRIG_SOURCES.index(t["trig_src"]) | (0x10 if t["trig_edge"] == "fall" else 0)
                        | (0x100 if sweep_single else 0),
            R_TRG_PERIOD: int(round(t["trig_period"] * self.fs)),
            R_TRG_DELAY: int(round(t["trig_delay"] * self.fs)),
            R_SYNC_CTRL: SYNC_SOURCES.index(t["sync_src"]) | (0x100 if t["sync_inv"] else 0),
        }

    # ---- 10 MHz reference (v3.13+) ---------------------------------------------
    def _ref_avail(self):
        return bool(self.features & FEAT_REF)

    def _load_ref(self):
        if not self._ref_avail():
            return
        rd = self.regs.read
        c = rd(R_REF_CTRL)
        tag = c >> 2 & 0x3F
        self.ref["ref_mode"] = REF_MODES[tag] if c & 1 and 0 < tag < len(REF_MODES) else "off"
        if self.ref["ref_mode"] != "lock":         # in lock Vc is driven by the loop, not by the user
            self.ref["ref_vc"] = (rd(R_REF_DAC) & 0xFF_FFFF) / 2**24
        self.ref["ref_bw"] = rd(R_REF_BW) / 1000.0 or REF_DEFAULTS["ref_bw"]

    def _check_ref(self, r):
        if r["ref_mode"] not in REF_MODES:
            raise AwgError("%s: неизвестное значение %r" % ("ref_mode", r["ref_mode"]))
        r["ref_vc"] = _clamp(float(r["ref_vc"]), 0.0, 1.0 - 2**-24)
        r["ref_bw"] = _clamp(float(r["ref_bw"]), REF_BW_MIN, REF_BW_MAX)
        return r

    def _ref_write(self, r, prev):
        """Mode/Vc/bandwidth -> registers. Call under self.lock."""
        wr = self.regs.write
        wr(R_REF_BW, int(round(r["ref_bw"] * 1000)))
        if r["ref_mode"] == "manual" or (r["ref_mode"] == "lock" and prev != "lock"):
            wr(R_REF_DAC, int(r["ref_vc"] * 2**24))      # lock starts from ref_vc
        wr(R_REF_CTRL, 0 if r["ref_mode"] == "off" else 1 | REF_MODES.index(r["ref_mode"]) << 2)

    def ref_dac_write(self, u):
        """Vc (0...1) - for the refloop loop."""
        self.regs.write(R_REF_DAC, int(_clamp(u, 0.0, 1.0 - 2**-24) * 2**24))

    def ref_measure(self):
        """Last meter window: dict(seq, ok, gate, nclk, phsum) or None
        if the window changed during the read."""
        with self.lock:
            return self._ref_measure()

    def _ref_measure(self):
        rd = self.regs.read
        s0 = rd(R_REF_STAT)
        gate, n, p = rd(R_REF_GATE) & 0xFFFF, rd(R_REF_NCLK), _s32(rd(R_REF_PHSUM))
        s1 = rd(R_REF_STAT)
        if s0 >> 16 != s1 >> 16:
            return None
        return {"seq": s1 >> 16, "ok": bool(s1 & 1), "gate": gate or 1, "nclk": n, "phsum": p}

    def ref_state(self):
        st = dict(self.ref, ref_avail=True, ref_kv=self.ref_kv)
        st["ref_vc_now"] = (self.regs.read(R_REF_DAC) & 0xFF_FFFF) / 2**24
        st["ref_vc_volt"] = st["ref_vc_now"] * REF_VDD
        m = self._ref_measure() or {"ok": False}     # called from state() under self.lock
        st["ref_present"] = m["ok"]
        if m["ok"] and m.get("nclk"):
            nom = REF_DIV * m["gate"]
            st["ref_ferr_ppb"] = (m["nclk"] - nom) / nom * 1e9   # + means the clock is faster than the reference
        else:
            st["ref_ferr_ppb"] = None
        lp = self.ref_loop
        st.update(lp.status() if lp else {"ref_loop": "nolp" if st["ref_mode"] == "lock" else st["ref_mode"],
                                          "ref_phase_ns": None, "ref_locked": False})
        return st

    # ---- saving / restoring settings ---------------------------------------
    _SNAP_KEYS = (("wave", "ampl", "offset", "duty", "phase", "bandlimit")
                  + tuple(MOD_DEFAULTS) + tuple(SWEEP_DEFAULTS) + tuple(TT_DEFAULTS)
                  + tuple(MT_DEFAULTS) + tuple(INVS_DEFAULTS) + tuple(TRIG_DEFAULTS))
    _SNAP_REF = tuple(REF_DEFAULTS)

    def snapshot(self):
        """All settings set by the user (for restore())."""
        st = self.state()
        d = {k: st[k] for k in self._SNAP_KEYS}
        if st["wave"] not in ("twotone", "multitone"):   # it has its own frequencies
            d["freq"] = st["freq"]
        d.update(enabled=st["enabled"], atten=st["atten"], dac_phase=st["dac_phase"],
                 level_auto=st["level_auto"])
        if st.get("ref_avail"):
            d["ref"] = {k: st[k] for k in self._SNAP_REF}
            if st["ref_mode"] == "lock":           # restart from the last Vc
                d["ref"]["ref_vc"] = st["ref_vc_now"]
            d["ref"]["ref_kv"] = self.ref_kv
        if st.get("ch2_avail"):
            d["ch2"] = {k: st[k] for k in self.CH2_KEYS}
        if self._arb_restoring:                # the buffer is still loading - save it as it was
            d["arb"] = self._arb_restoring
        elif "arb_on" in st:
            src = st.get("arb_src")
            d["arb"] = {"on": st["arb_on"], "mode": st["arb_mode"],
                        "src": {k: v for k, v in src.items() if k != "info"} if src else None}
        return d

    def _arb_restore(self, arb):
        src = arb["src"]
        try:
            if "seq" in src:
                q = src["seq"]
                self.arb_seq_load(q["segs"], q.get("rate"), q.get("normalize", True),
                                  q.get("gain", 1.0), q.get("periodic", False))
                if src.get("steps"):
                    self.arb_seq_set(src["steps"])
            else:
                self.arb_load_file(**{k: src.get(k) for k in
                                      ("path", "fmt", "rate", "normalize", "gain",
                                       "start", "count", "periodic") if k in src})
            if arb.get("on"):
                self.arb_start(arb.get("mode", "loop"))
            print("Arb: восстановлен %s" % (src.get("path") or "seq"), flush=True)
        except (AwgError, OSError, TypeError, KeyError) as e:
            print("Arb: не удалось восстановить %s: %s" % (src.get("path") or "seq", e), flush=True)
        finally:
            self._arb_restoring = None

    def restore(self, d):
        """Apply a snapshot() snapshot; unknown keys are ignored."""
        d = dict(d)
        en, att, ph = d.pop("enabled", False), d.pop("atten", None), d.pop("dac_phase", None)
        arb = d.pop("arb", None)
        ref = d.pop("ref", None)
        ch2 = d.pop("ch2", None)
        if ref and self._ref_avail():
            ref = dict(ref)
            self.ref_kv = ref.pop("ref_kv", None)
            try:
                self.set(**{k: v for k, v in ref.items() if k in REF_DEFAULTS})
            except (AwgError, TypeError, ValueError) as e:
                print("опора: не удалось восстановить: %s" % e, flush=True)
        if arb and arb.get("src") and self.version >= 0x0003_0008:
            # the DDR buffer is empty after a reboot - load it again, in the background: on z010
            # resampling a large recording takes tens of seconds, the web must not wait
            self._arb_restoring = arb
            threading.Thread(target=self._arb_restore, args=(arb,), daemon=True).start()
        self.level_auto = bool(d.pop("level_auto", False))
        params = {k: v for k, v in d.items() if k in self._SNAP_KEYS or k == "freq"}
        if params.get("wave") in ("twotone", "multitone"):   # leave modulation/sweep first
            params["mod"], params["sweep"] = "off", "off"
        self.set(**params)
        if ch2 and self._ch2_avail():
            try:
                self.set(**{k: v for k, v in ch2.items() if k in self.CH2_KEYS})
            except (AwgError, TypeError, ValueError) as e:
                print("CH2: не удалось восстановить: %s" % e, flush=True)
        if att is not None:
            self.set_atten(att)
        if ph is not None:
            self.set_dac_phase(ph)
        self.enable(bool(en))

    # ---- Arb -----------------------------------------------------------------
    def _need_arb(self):
        if self.version < 0x0003_0008:
            raise AwgError("Arb: нужен битстрим v3.8+")
        if not self.arb_size:
            raise AwgError("Arb: нет буфера awg_buf в device tree (или он вне ОЗУ) — sw/boot/mk_awg_dtb.sh")

    def output_on(self):
        """Whether the output of at least one channel is on (D3 indication)."""
        on = bool(self.regs.read(R_CTRL) & 1)
        if not on and self._ch2_avail():
            on = bool(self.regs.read(R_CH2 + R_CTRL) & 1)
        return on

    def arb_fits(self, n, iq, rate=None):
        """Whether a recording of n samples at rate fits into the buffer (z010 -
        after resampling to fs/2^k)."""
        if rate and not self.features & FEAT_RESAMP and self.features & FEAT_CIC:
            import cicresamp
            try:
                p = cicresamp.plan(rate, self.fs)
            except ValueError:
                return False
            n = n * p["fc"] / p["rate"]
        return n * (2 if iq else 1) * 2 <= self.arb_size

    def _need_arb_rs(self):
        if self.version < 0x0003_0009:
            raise AwgError("Arb: пересчёт частоты и I/Q — нужен битстрим v3.9+")

    def _arb_step_hw(self, rate):
        """(rs, STEP) for the rate in the PL; CIC (z010) - fs/2^k only."""
        rs, step = self._arb_step(rate)
        if rs and not self.features & FEAT_RESAMP and step & (step - 1):
            raise AwgError("Arb: частота %g Гц — в этом битстриме только fs/2^k" % rate)
        return rs, step

    def _arb_src(self, w, start, n, g, rate, iq, periodic):
        """Waveform for the buffer: (chunks(), samples, rate in the PL, CIC plan or None).

        With the polyphase resampler (z020) - as is, the PL converts any
        rate. Profile z010 (CIC x2^k): software resamples the recording to
        Fc = fs/2^k (cicresamp, with CIC droop compensation), the PL does Fc -> fs."""
        rate = float(self.fs if rate is None else rate)
        chunks = lambda: (c * g if g != 1.0 else c for c in w.chunks(start, n))  # noqa: E731
        if self.features & FEAT_RESAMP or abs(rate - self.fs) <= 1e-6 * self.fs \
                or not self.features & FEAT_CIC:
            return chunks, n, rate, None
        import numpy as np
        import cicresamp

        def read(s, c):
            a = np.concatenate([np.asarray(x) for x in w.chunks(start + s, c)]) if c else np.zeros(0)
            return a * g if g != 1.0 else a
        try:
            st = cicresamp.Stream(read, n, rate, self.fs, iq, periodic)
        except ValueError as e:
            raise AwgError("Arb: %s" % e)
        p = dict(st.p, src_rate=rate, n_out=st.n_out)
        return st.chunks, st.n_out, p["fc"], p

    def _arb_load_coef(self):
        """Interpolator coefficients (resamp.py) -> the PL tap BRAM."""
        if self._arb_coef or not self.features & FEAT_RESAMP:
            return
        import resamp
        q = resamp.tables()
        w = self.regs.write
        for k in range(resamp.TAPS):
            w(R_ARB_CADDR, k * resamp.ROW)
            for v in q[k, :resamp.P + 1].tolist():
                w(R_ARB_CDATA, v & 0x3FFFF)
        self._arb_coef = True

    def _arb_step(self, rate):
        """(rs, STEP) for sample rate rate (None - fs)."""
        rate = float(self.fs if rate is None else rate)
        rs = abs(rate - self.fs) > 1e-6 * self.fs
        if not 0 < rate <= self.fs * (1 + 1e-6):
            raise AwgError("Arb: частота отсчётов %g Гц вне 0…%g" % (rate, self.fs))
        step = int(round(rate / self.fs * 2 ** 32))
        if rs and not 1 <= step < 2 ** 32:
            raise AwgError("Arb: частота отсчётов %g Гц слишком мала" % rate)
        return rs, step

    @staticmethod
    def _arb_layout(n, iq, periodic):
        """Length of n samples -> (repeats, keep, zero padding): in the buffer
        rep*keep + pad, a multiple of 64 words."""
        if n <= 0:
            raise AwgError("Arb: пустая форма")
        g = ARB_ALIGN // 2 if iq else ARB_ALIGN     # multiple in samples
        rep, keep, pad = 1, n, 0
        if n % g:
            if periodic and n <= ARB_TILE_MAX:
                rep = g // math.gcd(n, g)           # whole number of repeats - seamless
            elif periodic:
                keep = n - n % g                    # long recording: tail < 64 words
            else:
                pad = g - n % g
        return rep, keep, pad

    def _arb_write(self, off, chunks, iq, layout):
        """Stream a waveform into the buffer from byte offset off."""
        import numpy as np
        rep, keep, pad = layout
        wps = 2 if iq else 1
        conv = (lambda c: _to_i16(c if c.dtype.kind == "c" else c.astype(np.complex64), True)) \
            if iq else (lambda c: _to_i16(c, False))
        if rep > 1:
            a = np.concatenate([conv(np.asarray(c)) for c in chunks()])[:keep * wps]
            self.arbbuf.write(off, np.tile(a, rep))
            return
        left = keep * wps
        for c in chunks():
            a = conv(np.asarray(c))[:left]
            self.arbbuf.write(off, a)
            off += a.nbytes
            left -= a.size
            if left <= 0:
                break
        if pad:
            self.arbbuf.write(off, np.zeros(pad * wps, "<i2"))

    def _arb_put(self, w, start, n, g, rate, periodic):
        """Stream a waveform into the DDR buffer. w - source (arbfile.Wave /
        _ArrWave: chunks(start, count), iq), n - samples from start, g -
        gain. Returns the length in the buffer (samples)."""
        self._need_arb()
        iq = w.iq
        chunks, n_hw, rate_hw, cic = self._arb_src(w, start, n, g, rate, iq, periodic)
        rs, step = self._arb_step_hw(rate_hw)
        if iq or rs:
            self._need_arb_rs()
        layout = self._arb_layout(n_hw, iq, periodic)
        rep, keep, pad = layout
        wps = 2 if iq else 1                        # words per sample
        total = keep * rep + pad
        if total * wps * 2 > self.arb_size:
            raise AwgError("Arb: %d отсчётов не помещается в буфер (%d)"
                           % (total, self.arb_size // 2 // wps))
        with self.arb_lock:
            with self.lock:
                self.regs.write(R_ARB_CTRL, 0)
                if rs:
                    self._arb_load_coef()
            self.seq = None                         # sequencer segments overwritten
            self.arb_cic = None
            self._arb_write(0, chunks, iq, layout)
            with self.lock:
                self.regs.write(R_ARB_BASE, self.arb_base)
                self.regs.write(R_ARB_LEN, total * wps)
                if self.version >= 0x0003_0009:
                    self.regs.write(R_ARB_STEP, step & 0xFFFF_FFFF if rs else 0x8000_0000)
                    self.regs.write(R_ARB_CTRL, (ARB_CTL_IQ if iq else 0) | (ARB_CTL_RS if rs else 0)
                                    | self._arb_dual())
                self.arb_src_len = n_hw
                self.arb_cic = cic
        return total

    # ---- sequencer (v3.12+) ----------------------------------------------------
    def _need_seq(self):
        if not self.features & FEAT_SEQ:
            raise AwgError("Arb: секвенсор — нужен битстрим v3.12+")

    def arb_seq_load(self, segs, rate=None, normalize=True, gain=1.0, periodic=False):
        """Load sequencer segments into the buffer back to back.

        segs - list: file path, dict {path, fmt, rate, start, count, name}
        (like arb_load_file) or an array (like arb_load; rate - rate).
        All segments must have the same sample rate (one resampling for
        all); if at least one segment is I/Q, all are played as I/Q (real ones
        - I, Q = 0). normalize - common peak of all segments to 0.95 of full scale
        (level ratios are kept), then x gain. Segment length
        is zero-padded to a multiple of 64 words (periodic - repeated a whole
        number of times, as in arb_load). Steps - one per segment in order,
        in a loop; set your own with arb_seq_set(). Playback
        stops; start with arb_start("seq"). The source is saved
        if all segments are files."""
        import arbfile
        import numpy as np
        self._need_seq()
        if not segs:
            raise AwgError("Arb: нет сегментов")
        if len(segs) > SEQ_N:
            raise AwgError("Arb: сегментов больше %d" % SEQ_N)
        waves, srcs = [], []
        for i, sg in enumerate(segs):
            if isinstance(sg, str):
                sg = {"path": sg}
            if isinstance(sg, dict):
                try:
                    w = arbfile.open_wave(sg["path"], sg.get("fmt"), sg.get("rate"))
                except arbfile.ArbFileError as e:
                    raise AwgError("Arb: %s" % e)
                start = max(0, int(sg.get("start") or 0))
                cnt = sg.get("count")
                n = w.n - start if cnt is None else min(int(cnt), w.n - start)
                if n <= 0:
                    raise AwgError("Arb: участок вне файла (%d отсчётов)" % w.n)
                srcs.append({"path": os.path.abspath(sg["path"]), "fmt": sg.get("fmt") or None,
                             "rate": float(sg["rate"]) if sg.get("rate") else None,
                             "start": start, "count": int(cnt) if cnt is not None else None,
                             "name": sg.get("name") or os.path.basename(sg["path"])})
                waves.append((w, start, n, w.rate))
            else:
                a = np.asarray(sg).ravel()
                srcs.append(None)
                waves.append((_ArrWave(a), 0, a.size, rate))
        rate_arg = float(rate) if rate else None
        rates = [r for _, _, _, r in waves if r]
        if rate is None and not rates:
            rate = float(self.fs)
        rate = float(rate) if rate is not None else float(rates[0])
        for r in rates:
            if abs(r - rate) > 1e-9 * rate:
                raise AwgError("Arb: у сегментов разная частота отсчётов (%g и %g Гц)" % (rate, r))
        iq = any(w.iq for w, _, _, _ in waves)
        g = float(gain)
        if normalize:
            pk = max(w.peak(st, n) for w, st, n, _ in waves)
            if pk > 0:
                g *= ARB_NORM / pk
        # z010: each segment is resampled in software to fs/2^k (shared plan)
        hw = [self._arb_src(w, st, n, g, rate, w.iq, periodic) for w, st, n, _ in waves]
        rate_hw, cic = hw[0][2], hw[0][3]
        rs, step = self._arb_step_hw(rate_hw)
        if iq or rs:
            self._need_arb_rs()
        wps = 2 if iq else 1
        lays = [self._arb_layout(h[1], iq, periodic) for h in hw]
        lens = [k * r + p for r, k, p in lays]
        if sum(lens) * wps * 2 > self.arb_size:
            raise AwgError("Arb: %d отсчётов не помещается в буфер (%d)"
                           % (sum(lens), self.arb_size // 2 // wps))
        with self.arb_lock:
            with self.lock:
                self.regs.write(R_ARB_CTRL, 0)
                if rs:
                    self._arb_load_coef()
            off, info = 0, []
            self.arb_cic = None
            for i, ((w, st, n, _), h, lay, ln) in enumerate(zip(waves, hw, lays, lens)):
                self._arb_write(off, h[0], iq, lay)
                info.append({"name": srcs[i]["name"] if srcs[i] else "seg%d" % i,
                             "off": off, "len": ln, "src_len": n, "duration": ln / rate_hw})
                off += ln * wps * 2
            self.seq = {"segs": info, "iq": iq, "rate": rate, "steps": None}
            with self.lock:
                self.regs.write(R_ARB_BASE, self.arb_base)
                self.regs.write(R_ARB_LEN, lens[0] * wps)
                self.regs.write(R_ARB_STEP, step & 0xFFFF_FFFF if rs else 0x8000_0000)
                self.regs.write(R_ARB_CTRL, (ARB_CTL_IQ if iq else 0) | (ARB_CTL_RS if rs else 0)
                                    | self._arb_dual())
                self.arb_src_len = lens[0]
                self.arb_cic = cic
        self.arb_seq_set([{"seg": i} for i in range(len(info))], _save=False)
        if all(srcs):
            self._arb_src_set({"seq": {"segs": srcs, "rate": rate_arg, "normalize": bool(normalize),
                "gain": float(gain), "periodic": bool(periodic)},
                "steps": self.seq["steps"], "info": {"iq": iq, "rate": rate, "gain_eff": g}})
        else:
            self._arb_src_set(None)
        return self.seq

    def _seq_check(self, steps):
        segs = self.seq["segs"]
        names = {sg["name"]: i for i, sg in enumerate(segs)}
        if not steps:
            raise AwgError("Arb: нет шагов")
        if len(steps) > SEQ_N:
            raise AwgError("Arb: шагов больше %d" % SEQ_N)
        out = []
        for i, st in enumerate(steps):
            st = dict(st)
            sg = st.get("seg", 0)
            if isinstance(sg, str) and sg in names:
                sg = names[sg]
            try:
                sg = int(sg)
            except (TypeError, ValueError):
                raise AwgError("Arb: шаг %d — нет сегмента %r" % (i + 1, st.get("seg")))
            if not 0 <= sg < len(segs):
                raise AwgError("Arb: шаг %d — нет сегмента %r" % (i + 1, st.get("seg")))
            nx = st.get("next")
            nx = (i + 1) % len(steps) if nx is None else int(nx)
            if not 0 <= nx < len(steps):
                raise AwgError("Arb: шаг %d — переход на несуществующий шаг %d" % (i + 1, nx + 1))
            loops = int(st.get("loops", 1))
            if not 0 <= loops <= SEQ_LOOPS_MAX:
                raise AwgError("Arb: шаг %d — повторов %d вне 0…%d" % (i + 1, loops, SEQ_LOOPS_MAX))
            out.append({"seg": sg, "loops": loops, "wait": bool(st.get("wait", False)),
                        "mark": bool(st.get("mark", False)), "stop": bool(st.get("stop", False)),
                        "next": nx})
        return out

    def arb_seq_set(self, steps, _save=True):
        """Sequencer step table: list of dicts
          seg   - segment number (or name),
          loops - repeats (0 - repeat until a trigger, then the next step;
                  the switch happens at a pass boundary, after the ~4096 samples
                  already read into the FIFO),
          wait  - wait for a trigger before the step's first pass (like burst),
          mark  - marker on the sync output (sync_src = arb_mark) during the step,
          stop  - stop after the step (output 0, until arb_start),
          next  - number of the next step (default: the following one, after
                  the last - 0).
        If the sequencer is playing, it restarts from step 0."""
        self._need_seq()
        if not self.seq:
            raise AwgError("Arb: сегменты секвенсора не загружены")
        steps = self._seq_check(steps)
        segs, wps = self.seq["segs"], 2 if self.seq["iq"] else 1
        with self.lock:
            self.regs.write(R_SEQ_ADDR, 0)
            for st in steps:
                sg = segs[st["seg"]]
                for v in (self.arb_base + sg["off"], sg["len"] * wps, st["loops"],
                          st["next"] | (SEQ_WAIT if st["wait"] else 0)
                          | (SEQ_MARK if st["mark"] else 0) | (SEQ_STOP if st["stop"] else 0)):
                    self.regs.write(R_SEQ_DATA, v)
            c = self.regs.read(R_ARB_CTRL)
            if c & ARB_CTL_SEQ and c & 1:
                self.regs.write(R_ARB_CTRL, c)         # restart from step 0
        self.seq["steps"] = steps
        if _save:
            src = self.arb_source()
            if src and "seq" in src:
                src["steps"] = steps
                self._arb_src_set(src)
        return steps

    def arb_load(self, x, rate=None, periodic=True):
        """Load a waveform from an array into the DDR buffer.

        x - real (int16 codes +/-32767 or float -1...1) or complex
        (I/Q: complex, |z| <= 1; output y = I*cos - Q*sin of the carrier phase -
        carrier frequency = FREQ, at 0 Hz the output = I).
        rate - waveform sample rate, Hz (None - fs); at rate < fs the PL
        resamples it with a polyphase filter (passband 0.4*rate, image
        rejection ~95 dB); in the z010 profile the recording is resampled in software
        to fs/2^k, then by the CIC in the PL (cicresamp, same passband and rejection).
        Length is brought to a multiple of 64 words: periodic - the waveform is repeated
        a whole number of times (seamless loop; for recordings longer than 1M samples
        the tail is cut), otherwise zero-padded.
        Playback stops; start with arb_start(). Returns the
        length in the buffer (samples). The source is not saved (after
        a restart the buffer is empty) - use arb_load_file() for that."""
        import numpy as np
        a = np.asarray(x).ravel()
        n = self._arb_put(_ArrWave(a), 0, a.size, 1.0, rate, periodic)
        self._arb_src_set(None)
        return n

    def arb_load_file(self, path, fmt=None, rate=None, normalize=True, gain=1.0,
                      start=0, count=None, periodic=True):
        """Load a waveform from a file (arbfile: SigMF, WAV, raw cu8/cs8/cs16/
        cf32, CSV, NPY). fmt - data type for raw (SigMF notation:
        ci16_le, cu8, rf32_le...), rate - sample rate (required for raw and CSV,
        otherwise taken from the file). normalize - peak to 0.95 of full scale,
        then x gain. start/count - section (samples). The source is saved:
        after a web server restart the waveform is loaded again.
        Returns information about the waveform (arbfile.Wave.info + length, gain)."""
        import arbfile
        try:
            w = arbfile.open_wave(path, fmt, rate)
        except arbfile.ArbFileError as e:
            raise AwgError("Arb: %s" % e)
        if not w.rate:
            raise AwgError("Arb: частота отсчётов не задана в файле — укажите rate")
        start = max(0, int(start or 0))
        n = w.n - start if count is None else min(int(count), w.n - start)
        if n <= 0:
            raise AwgError("Arb: участок вне файла (%d отсчётов)" % w.n)
        g = float(gain)
        if normalize:
            pk = w.peak(start, n)
            if pk > 0:
                g *= ARB_NORM / pk
        self._arb_put(w, start, n, g, w.rate, periodic)
        info = w.info()
        src = {"path": os.path.abspath(path), "fmt": fmt or None, "rate": float(rate) if rate else None,
               "normalize": bool(normalize), "gain": float(gain), "start": start,
               "count": int(count) if count is not None else None, "periodic": bool(periodic)}
        info.update(src=src, gain_eff=g, loaded=n)
        self._arb_src_set(dict(src, info={k: info[k] for k in
                                          ("fmt", "iq", "samples", "rate", "center", "gain_eff", "loaded")}))
        return info

    def _arb_src_set(self, src):
        if self.arb_src_file is None:
            self._arb_src_sim = src
            return
        try:
            if src is None:
                if os.path.exists(self.arb_src_file):
                    os.remove(self.arb_src_file)
                return
            os.makedirs(os.path.dirname(self.arb_src_file), exist_ok=True)
            tmp = self.arb_src_file + ".tmp"
            with open(tmp, "w") as f:
                json.dump(src, f, indent=1)
            os.replace(tmp, self.arb_src_file)
        except OSError:
            pass

    def arb_source(self):
        """Source of the waveform in the buffer (arb_load_file record) or None."""
        if self.arb_src_file is None:
            return self._arb_src_sim
        try:
            with open(self.arb_src_file) as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def arb_start(self, mode="loop"):
        """Start buffer playback: loop - in a loop, single - one
        pass per trigger (source as for burst, trigger()),
        seq - by sequencer steps (arb_seq_load / arb_seq_set). Starting
        again restarts from the beginning."""
        self._need_arb()
        if mode not in ARB_MODES:
            raise AwgError("Arb: неизвестный режим %r" % (mode,))
        if mode == "seq":
            self._need_seq()
            if not self.seq or not self.seq.get("steps"):
                raise AwgError("Arb: сегменты секвенсора не загружены")
        elif self.seq:                                 # first segment as a single waveform
            wps = 2 if self.seq["iq"] else 1
            with self.lock:
                self.regs.write(R_ARB_BASE, self.arb_base)
                self.regs.write(R_ARB_LEN, self.seq["segs"][0]["len"] * wps)
        with self.lock:
            fmt = self.regs.read(R_ARB_CTRL) & (ARB_CTL_IQ | ARB_CTL_RS | ARB_CTL_DUAL)
            self.regs.write(R_ARB_CTRL, fmt | 1 | (2 if mode == "single" else 0)
                            | (ARB_CTL_SEQ if mode == "seq" else 0))

    def arb_stop(self):
        with self.lock:
            fmt = self.regs.read(R_ARB_CTRL) & (ARB_CTL_IQ | ARB_CTL_RS | ARB_CTL_DUAL)
            self.regs.write(R_ARB_CTRL, fmt)

    def arb_state(self):
        rd = self.regs.read
        c, st, n = rd(R_ARB_CTRL), rd(R_ARB_STAT), rd(R_ARB_LEN)
        iq, rs = bool(c & ARB_CTL_IQ), bool(c & ARB_CTL_RS)
        rate = rd(R_ARB_STEP) / 2 ** 32 * self.fs if rs else float(self.fs)
        ns = n // (2 if iq else 1)
        st_ = {}
        if self.features & FEAT_SEQ:
            st_ = {"arb_armed": bool(st & 8), "arb_done": bool(st & 16),
                   "arb_step": st >> 8 & 0xFF, "arb_seq": self.seq}
        return dict(st_, **{"arb_on": bool(c & 1),
                "arb_mode": "seq" if c & ARB_CTL_SEQ else ARB_MODES[c >> 1 & 1],
                "arb_iq": iq, "arb_dual": bool(c & ARB_CTL_DUAL), "arb_src": self.arb_source(),
                # z010: rate - recording rate (resampled in software), hw_rate - in the PL (fs/2^k)
                "arb_rate": self.arb_cic["rate"] if rs and self.arb_cic else rate,
                "arb_hw_rate": rate, "arb_cic": self.arb_cic,
                "arb_len": ns, "arb_src_len": self.arb_src_len,
                "arb_duration": ns / rate, "arb_ready": bool(st & 1),
                "arb_playing": bool(st & 2), "arb_underrun": bool(st & 4),
                "arb_pos": rd(R_ARB_POS) // (2 if iq else 1)})

    def set_atten(self, db):
        """PE4302 attenuator, 0..31.5 dB, rounded to 0.5 dB. Immediate."""
        code = int(math.floor(_clamp(float(db), 0.0, ATT_MAX_DB) * 2 + 0.5))
        with self.lock:
            self.regs.write(R_ATT, code)
        return code * 0.5

    def trigger(self):
        """Software trigger (burst, single sweep) - with any source."""
        with self.lock:
            self.regs.write(R_TRG_CMD, 1)

    def burst_stop(self):
        """Stop the packet (at the end of the current period)."""
        with self.lock:
            self.regs.write(R_TRG_CMD, 2)

    def _load_tt(self):
        """Two-tone parameters from the registers (if the waveform is two-tone)."""
        rd = self.regs.read
        w = rd(R_WAVE)
        if w & 7 != _W_TWO or w & WAVE_TAG_MT:
            return
        f1 = (rd(R_FTW_LO) | (rd(R_FTW_HI) & 0xFFFF) << 32) * self.fs / 2**48
        f2 = (rd(R_TT_FTW) | (rd(R_TT_FTW + 4) & 0xFFFF) << 32) * self.fs / 2**48
        a = rd(R_TT_AMP)
        a1, a2 = _s16(a), _s16(a >> 16)
        self.tt.update(tt_center=(f1 + f2) / 2, tt_spacing=f2 - f1,
                       tt_phase=rd(R_TT_POFF) * 360.0 / 2**32)
        if a1 > 0 and a2 > 0:
            self.tt["tt_balance"] = 20 * math.log10(a2 / a1)

    def _check_tt(self, t):
        half = self.fmax
        t["tt_spacing"] = _clamp(float(t["tt_spacing"]), 0.0, half)
        t["tt_center"] = _clamp(float(t["tt_center"]), t["tt_spacing"] / 2,
                                half - t["tt_spacing"] / 2)
        t["tt_balance"] = _clamp(float(t["tt_balance"]), -60.0, 60.0)
        t["tt_phase"] = float(t["tt_phase"]) % 360.0
        return t

    def _tt_levels(self, t):
        """Full-scale fractions of tones 1 and 2 (before AMPL), A1 + A2 = 1."""
        r = 10 ** (t["tt_balance"] / 20)
        return 1 / (1 + r), r / (1 + r)

    # ---- multitone ------------------------------------------------------------
    def _mt_regs_now(self):
        rd = self.regs.read
        return tuple(rd(o) for o in (R_FTW_LO, R_FTW_HI, R_POFF)
                     + tuple(R_MT + 16 * k + 4 * j for k in range(MT_N) for j in range(4)))

    def _load_mt(self):
        """Multitone parameters from the registers (if the waveform is multitone)."""
        rd = self.regs.read
        if not self.features & FEAT_MT:
            return
        w = rd(R_WAVE)
        if w & 7 != _W_TWO or not w & WAVE_TAG_MT:
            return
        regs = self._mt_regs_now()
        if regs == self._mt_last[0]:     # unchanged - exact original values
            self.mt = copy.deepcopy(self._mt_last[1])
            return
        f2 = lambda lo, hi: (lo | (hi & 0xFFFF) << 32) * self.fs / 2**48  # noqa: E731
        poff = regs[2]
        found = []
        for k in range(MT_N):
            b = 3 + 4 * k
            a = _s16(regs[b + 3])
            if a == 0:
                continue
            f = f2(regs[0], regs[1]) if k == 0 else f2(regs[b], regs[b + 1])
            ph = 0 if k == 0 else (regs[b + 2] - poff) & 0xFFFF_FFFF
            if a < 0:
                a, ph = -a, ph + 2**31
            found.append((f, a, (ph % 2**32) * 360.0 / 2**32))
        if not found:
            return
        amax = max(a for _, a, _ in found)
        tones = [{"on": True, "freq": f, "level": 20 * math.log10(a / amax), "phase": ph}
                 for f, a, ph in found]
        old = [t for t in self.mt["mt_tones"] if not t["on"]]
        for t in old:
            if len(tones) < MT_N:
                tones.append(dict(t))
        while len(tones) < MT_N:
            tones.append({"on": False, "freq": 1e6, "level": 0.0, "phase": 0.0})
        self.mt["mt_tones"] = tones

    def _check_mt(self, m, comb=None):
        """Check multitone parameters. comb - comb {start, step, n,
        level, phases}: replaces the first n tones (the rest are turned off)."""
        half = self.fmax
        if m["mt_norm"] not in MT_NORMS:
            raise AwgError("mt_norm: неизвестное значение %r" % (m["mt_norm"],))
        cur = self.mt["mt_tones"]
        src = m["mt_tones"]
        if not isinstance(src, (list, tuple)) or len(src) > MT_N:
            raise AwgError("mt_tones: нужен список до %d тонов" % MT_N)
        tones = [dict(t) for t in cur]
        if comb is not None:      # comb first, explicit tones on top
            c = dict({"start": 1e6, "step": 1e6, "n": 4, "level": 0.0, "phases": "zero"}, **comb)
            n = int(_clamp(int(c["n"]), 1, MT_N))
            if c["phases"] not in MT_PHASES:
                raise AwgError("mt_comb: неизвестные фазы %r" % (c["phases"],))
            rnd = random.Random()
            for k in range(MT_N):
                tones[k]["on"] = k < n
                if k < n:
                    tones[k]["freq"] = float(c["start"]) + k * float(c["step"])
                    tones[k]["level"] = float(c["level"])
                    tones[k]["phase"] = (0.0 if c["phases"] == "zero" else
                                         -180.0 * k * k / n if c["phases"] == "schroeder" else
                                         rnd.uniform(0, 360))
        for k in range(min(len(src), MT_N)):
            if not isinstance(src[k], dict):
                raise AwgError("mt_tones: нужен список до %d тонов" % MT_N)
            tones[k].update({kk: v for kk, v in src[k].items() if kk in ("on", "freq", "level", "phase")})
        for t in tones:
            t["on"] = bool(t["on"])
            t["freq"] = _clamp(float(t["freq"]), 0.0, half)
            t["level"] = _clamp(float(t["level"]), MT_LEVEL_MIN, 0.0)
            t["phase"] = float(t["phase"]) % 360.0
        if not any(t["on"] for t in tones):
            raise AwgError("мультитон: нет включённых тонов")
        return {"mt_tones": tones, "mt_norm": m["mt_norm"]}

    @staticmethod
    def _mt_center(m):
        f = [t["freq"] for t in m["mt_tones"] if t["on"]]
        return (min(f) + max(f)) / 2 if f else 0.0

    def _mt_peak(self, on, lin):
        """Peak of sum lin_k*sin(2*pi*f_k*t + phi_k) over the common period of the tones (or None
        if the period is too long or numpy is missing)."""
        from fractions import Fraction
        try:
            import numpy as np
        except ImportError:
            return None
        fr = [Fraction(t["freq"]).limit_denominator(1000) for t in on]
        num = 0
        den = 1
        for f in fr:
            den = den * f.denominator // math.gcd(den, f.denominator)
        for f in fr:
            num = math.gcd(num, int(f * den))
        if num == 0:                 # all at zero frequency: DC
            return sum(lin[k] * abs(math.sin(math.radians(t["phase"]))) for k, t in enumerate(on))
        period = den / num           # s
        npts = int(math.ceil(period * max(t["freq"] for t in on) * 32)) + 64
        if npts > MT_PEAK_POINTS:
            return None
        tt = np.arange(npts) * (period / npts)
        y = np.zeros(npts)
        for k, t in enumerate(on):
            y += lin[k] * np.sin(2 * np.pi * t["freq"] * tt + math.radians(t["phase"]))
        return float(np.abs(y).max())

    def _mt_amps(self, m):
        """Enabled tones and their full-scale fractions (before AMPL): (tones, fractions,
        norm used)."""
        key = json.dumps(m, sort_keys=True)
        if getattr(self, "_mt_amps_cache", (None,))[0] == key:
            return self._mt_amps_cache[1]
        r = self._mt_amps_calc(m)
        self._mt_amps_cache = (key, r)
        return r

    def _mt_amps_calc(self, m):
        on = [t for t in m["mt_tones"] if t["on"]]
        lin = [10 ** (t["level"] / 20) for t in on]
        norm, peak = "sum", sum(lin)
        if m["mt_norm"] == "peak":
            p = self._mt_peak(on, lin)
            if p is not None and p > 0:
                norm, peak = "peak", min(p * MT_PEAK_MARGIN, sum(lin))
        return on, [a / peak for a in lin], norm

    # ---- inv-sinc ----------------------------------------------------------------
    def _invs_read(self):
        rd, wr = self.regs.read, self.regs.write
        q = []
        for k in range(9):
            wr(R_INVS_CADDR, k)
            v = rd(R_INVS_CDATA) & 0x3FFFF
            q.append(v - (1 << 18) if v & 0x20000 else v)
        return q

    def _load_invs(self):
        """Inv-sinc state from the coefficients (delta - off)."""
        if not self.features & FEAT_INVSINC:
            self.invs["invsinc"] = False
            return
        q = self._invs_read()
        if q == invsinc.DELTA:
            self.invs["invsinc"] = False
        else:
            self.invs["invsinc"] = True
            if q != self._invs_q:     # foreign coefficients: frequency unknown
                self._invs_q = q

    def _invs_loss(self, v=None):
        """Level loss due to inv-sinc, dB (<= 0)."""
        v = v or self.invs
        if not v["invsinc"]:
            return 0.0
        return 20 * math.log10(invsinc.sinc(v["invsinc_fmax"] / self.fs))

    def _check_invs(self, v):
        v["invsinc"] = bool(v["invsinc"])
        v["invsinc_fmax"] = _clamp(float(v["invsinc_fmax"]), invsinc.FMAX_MIN * self.fs,
                                   invsinc.FMAX_MAX * self.fs)
        if v["invsinc"] and not self.features & FEAT_INVSINC:
            raise AwgError("inv-sinc: нужен битстрим v3.11+")
        return v

    def _invs_write(self, v):
        q = invsinc.taps(v["invsinc_fmax"] / self.fs)[0] if v["invsinc"] else list(invsinc.DELTA)
        self.regs.write(R_INVS_CADDR, 0)
        for c in q:
            self.regs.write(R_INVS_CDATA, c & 0x3FFFF)
        self._invs_q = q

    def _load_sweep(self, b=0):
        """Restore sweep parameters from the registers (b = R_CH2 - CH2 sweep)."""
        attr, last = ("swp2", "_swp2_last") if b else ("swp", "_swp_last")
        rd, w = (lambda off: self.regs.read(off + b)), getattr(self, attr)
        regs = {off: rd(off) for off in self._SWP_OFFS}
        if regs == getattr(self, last)[0]:    # unchanged - exact original values
            setattr(self, attr, dict(getattr(self, last)[1]))
            return
        c = rd(R_SWP_CTRL)
        t = c & 3
        if t not in (1, 2):
            w["sweep"] = "off"
            return
        w["sweep"], w["swp_single"] = SWEEP_TYPES[t], bool(c & 0x10)
        s, e = self._rd64(R_SWP_START + b, 0xFFFF), self._rd64(R_SWP_STOP + b, 0xFFFF)
        dec = (lambda v: 2.0 ** (v / 2**42)) if t == 2 else float  # noqa: E731
        w["swp_start"], w["swp_stop"] = (dec(v) * self.fs / 2**48 for v in (s, e))
        span = abs(e - s) * 2**32
        for key, off in (("swp_time", R_SWP_STEP), ("swp_return", R_SWP_RSTEP)):
            st = self._rd64(off + b)
            w[key] = span / st / self.fs if st else 0.0
        w["swp_hold_stop"] = rd(R_SWP_HOLDE) / self.fs
        w["swp_hold_start"] = rd(R_SWP_HOLDS) / self.fs
        w["swp_marker"] = rd(R_SWP_MARK) * self.fs / 2**32

    _SWP_OFFS = (R_SWP_CTRL, R_SWP_START, R_SWP_START + 4, R_SWP_STOP, R_SWP_STOP + 4,
                 R_SWP_STEP, R_SWP_STEP + 4, R_SWP_RSTEP, R_SWP_RSTEP + 4,
                 R_SWP_HOLDE, R_SWP_HOLDS, R_SWP_MARK)

    def _check_sweep(self, w):
        if w["sweep"] not in SWEEP_TYPES:
            raise AwgError("неизвестный свип: %r" % (w["sweep"],))
        lo = SWP_LOG_FMIN if w["sweep"] == "log" else 0.0
        for k in ("swp_start", "swp_stop", "swp_marker"):
            w[k] = _clamp(float(w[k]), 0.0 if k == "swp_marker" else lo, self.fmax)
        for k in ("swp_time", "swp_return"):
            w[k] = _clamp(float(w[k]), 0.0, SWP_TIME_MAX)
        for k in ("swp_hold_stop", "swp_hold_start"):
            w[k] = _clamp(float(w[k]), 0.0, (2**32 - 1) / self.fs)
        w["swp_single"] = bool(w["swp_single"])
        return w

    def _sweep_regs(self, w):
        """Sweep parameters -> SWP_* registers. Sweep time is not less than
        the minimum (step <= 2^63-1): span_codes / 2^31 clocks."""
        t = SWEEP_TYPES.index(w["sweep"])
        ftw = lambda f: max(1, int(round(f * 2**48 / self.fs)))  # noqa: E731
        if t == 2:
            code = lambda f: int(round(math.log2(ftw(f)) * 2**42))  # noqa: E731
        else:
            code = ftw
        s, e = code(w["swp_start"]), code(w["swp_stop"])
        span = abs(e - s) * 2**32

        def step(sec, zero_ok):
            if sec <= 0:
                return 0 if zero_ok else _STEP_MAX
            return _clamp(int(math.ceil(span / (sec * self.fs))), 1, _STEP_MAX)

        st, rs = step(w["swp_time"], False), step(w["swp_return"], True)
        r = {R_SWP_CTRL: t | (0x10 if w["swp_single"] else 0),
             R_SWP_START: s & 0xFFFF_FFFF, R_SWP_START + 4: s >> 32,
             R_SWP_STOP: e & 0xFFFF_FFFF, R_SWP_STOP + 4: e >> 32,
             R_SWP_STEP: st & 0xFFFF_FFFF, R_SWP_STEP + 4: st >> 32,
             R_SWP_RSTEP: rs & 0xFFFF_FFFF, R_SWP_RSTEP + 4: rs >> 32,
             R_SWP_HOLDE: int(round(w["swp_hold_stop"] * self.fs)),
             R_SWP_HOLDS: int(round(w["swp_hold_start"] * self.fs)),
             R_SWP_MARK: min(int(w["swp_marker"] * 2**32 / self.fs), 2**32 - 1)}
        return r

    def swp_time_min(self, w=None):
        """Minimum sweep time (the step hits 2^63-1), s."""
        w = w or self.swp
        if w["sweep"] == "off":
            return 0.0
        r = self._sweep_regs(dict(w, swp_time=0.0))
        s = r[R_SWP_START] | r[R_SWP_START + 4] << 32
        e = r[R_SWP_STOP] | r[R_SWP_STOP + 4] << 32
        return abs(e - s) * 2**32 / _STEP_MAX / self.fs

    def sweep_trigger(self):
        """Start (single mode) or restart the sweep from START."""
        with self.lock:
            self.regs.write(R_SWP_TRIG, 1)

    # ---- reading -----------------------------------------------------------
    def state(self):
        rd = self.regs.read
        with self.lock:
            ftw = rd(R_FTW_LO) | (rd(R_FTW_HI) & 0xFFFF) << 32
            wave = rd(R_WAVE) & 7
            st = {
                "enabled": bool(rd(R_CTRL) & 1),
                "freq": ftw * self.fs / 2**48,
                "wave": ("multitone" if wave == _W_TWO and rd(R_WAVE) & WAVE_TAG_MT
                         else WAVES[wave] if wave < len(WAVES) else str(wave)),
                "ampl": _s16(rd(R_AMPL)) / 32767,
                "offset": _s16(rd(R_OFFS)) / 32767,
                "duty": rd(R_DUTY) / 2**32,
                "phase": rd(R_POFF) * 360.0 / 2**32,
                "clip": bool(rd(R_STATUS) & 1),
                "atten": (rd(R_ATT) & 0x3F) * 0.5,
                "level_auto": self.level_auto,
                "bandlimit": self.bandlimit,
                "bandlimit_active": bool(rd(R_WAVE) & WAVE_BLEP),
            }
            ph = rd(R_DACPH)
            st.update(dac_phase=ph >> 16 & 0x1FF, dac_phase_pos=ph & 0x1FF,
                      dac_locked=bool(ph >> 31))
            self._load_mod()   # registers may have been changed by another process (awgctl)
            st.update(self.mod)
            self._load_sweep()
            st.update(self.swp)
            ss = rd(R_SWP_STAT)
            self._load_tt()
            st.update(self.tt)
            self._load_mt()
            st.update(copy.deepcopy(self.mt))
            self._load_invs()
            st.update(self.invs, invsinc_loss=self._invs_loss(),
                      invsinc_avail=bool(self.features & FEAT_INVSINC))
            self._load_trig()
            st.update(self.trg)
            ts = rd(R_TRG_STAT)
            st.update(trig_ext_level=bool(ts & 1), bst_running=bool(ts & 2),
                      trig_count=ts >> 16)
            if wave == _W_TWO:
                f1, f2 = st["tt_center"] - st["tt_spacing"] / 2, st["tt_center"] + st["tt_spacing"] / 2
                l1, l2 = self._tt_levels(st)
                a = abs(st["ampl"])
                db = lambda x: 20 * math.log10(x) if x > 0 else -999.0  # noqa: E731
                st.update(tt_f1=f1, tt_f2=f2, tt_imd3=[2 * f1 - f2, 2 * f2 - f1],
                          tt_imd5=[3 * f1 - 2 * f2, 3 * f2 - 2 * f1],
                          tt_level1=db(a * l1), tt_level2=db(a * l2), tt_pep=db(a))
            if st["wave"] == "multitone":
                on, amps, norm = self._mt_amps(self.mt)
                a = abs(st["ampl"])
                lv, levels = iter(amps), []
                for t in self.mt["mt_tones"]:
                    x = a * next(lv) if t["on"] else 0.0
                    levels.append(20 * math.log10(x) if x > 0 else None)
                # mt_gain - how much louder the tones are than with the sum norm (dB)
                st.update(freq=self._mt_center(self.mt), mt_norm_used=norm, mt_count=len(on),
                          mt_levels=levels, mt_gain=20 * math.log10(sum(amps)))
            if self.version >= 0x0003_0008:
                st.update(self.arb_state())
            st.update(self.ch2_state())
            if self._ref_avail():
                self._load_ref()
                st.update(self.ref_state())
            else:
                st["ref_avail"] = False
            st.update(swp_running=bool(ss & 1), swp_marker_on=bool(ss & 2),
                      swp_freq=rd(R_SWP_CUR) * self.fs / 2**32,
                      swp_time_min=self.swp_time_min())
        a = abs(st["ampl"])
        att1 = st["atten"] if st.get("route_ch1", "dac1") == "dac1" else 0.0   # PE4302 is on the DAC1 connector
        st["level"] = (20 * math.log10(a) if a > 0 else LEVEL_MIN_DB) + st["invsinc_loss"] - att1
        st.update(dac_phase_steps=DACPH_STEPS,
                  dac_phase_step_ps=1e12 / (self.fs * DACPH_STEPS))
        st.update(fs=self.fs, version="%d.%d" % (self.version >> 16, self.version & 0xFFFF),
                  sim=self.sim, freq_max=self.fmax, profile=self.profile,
                  features=[nm for b, nm in sorted(FEAT_NAMES.items()) if self.features & b],
                  arb_buf_size=self.arb_size)
        return st

    # ---- channel 2 ---------------------------------------------------------
    CH2_MOD_KEYS = tuple("ch2_" + k for k in MOD_DEFAULTS)
    CH2_SWP_KEYS = tuple("ch2_" + k for k in SWEEP_DEFAULTS)
    CH2_BST_KEYS = ("ch2_burst", "ch2_bst_cycles")
    # everything that is saved (snapshot) and read in state()
    CH2_KEYS = (tuple(CH2_DEFAULTS) + CH2_MOD_KEYS + CH2_SWP_KEYS + CH2_BST_KEYS
                + tuple(ROUTE_DEFAULTS) + tuple(COUPLE_DEFAULTS))
    # plus commands: ch2_level (dBFS), ch2_copy (CH1 settings -> CH2)
    CH2_SET_KEYS = CH2_KEYS + ("ch2_level", "ch2_copy")

    def _ch2_avail(self):
        return bool(self.features & FEAT_CH2)

    def _att_owner(self):
        """Channel whose output goes through the PE4302 (DAC1 connector): 1 or 2."""
        if self._ch2_avail() and self.regs.read(R_ROUTE) & 1:
            return 2
        return 1

    def _ch2_load(self):
        """CH2 parameters from the registers (shadow = applied after APPLY)."""
        rd = lambda off: self.regs.read(off + R_CH2)  # noqa: E731
        ftw = rd(R_FTW_LO) | (rd(R_FTW_HI) & 0xFFFF) << 32
        w, m = rd(R_WAVE) & 7, self.regs.read(R_CH2_MODE) & 3
        self._load_mod(R_CH2, self.mod2)
        self._load_sweep(R_CH2)
        c = self.ch2
        c.update({"ch2_on": bool(rd(R_CTRL) & 1), "ch2_mode": CH2_MODES[m],
                  "ch2_wave": CH2_WAVES[w] if w < len(CH2_WAVES) else "sine",
                  "ch2_freq": ftw * self.fs / 2**48,
                  "ch2_ampl": _s16(rd(R_AMPL)) / 32767,
                  "ch2_offset": _s16(rd(R_OFFS)) / 32767,
                  "ch2_phase": rd(R_POFF) * 360.0 / 2**32})
        if self.mod2["mod"] != "pwm":        # in PWM the DUTY register holds the middle of the range
            c["ch2_duty"] = rd(R_DUTY) / 2**32
        bc, n = rd(R_BST_CTRL), rd(R_BST_NCYC)
        self.bst2["burst"] = "off" if not bc & 1 else "gated" if bc & 2 else ("ncyc" if n else "inf")
        if n:
            self.bst2["bst_cycles"] = n
        r = self.regs.read(R_ROUTE)
        self.route = {"route_ch1": "dac2" if r & 1 else "dac1", "combine": bool(r & 2)}

    def _ch1_view(self):
        """Current CH1 frequency/amplitude/offset/phase/duty from the registers."""
        rd = self.regs.read
        ftw = rd(R_FTW_LO) | (rd(R_FTW_HI) & 0xFFFF) << 32
        duty = self._duty_saved if self.mod["mod"] == "pwm" else rd(R_DUTY)
        return {"freq": ftw * self.fs / 2**48, "ampl": _s16(rd(R_AMPL)) / 32767,
                "offset": _s16(rd(R_OFFS)) / 32767, "phase": rd(R_POFF) * 360.0 / 2**32,
                "duty": duty / 2**32}

    def _ch2_write(self, c2, ch1_new):
        """CH2 -> shadow registers (APPLY is common, in set()). ch1_new - which of
        CH1 freq/ampl/offset changed (for couplings). Returns (ch2_on or None,
        new attenuator code or None). Call under self.lock."""
        wr, rd = self.regs.write, self.regs.read
        w2 = lambda off, v: wr(off + R_CH2, v)  # noqa: E731
        c2 = dict(c2)
        lv = c2.pop("ch2_level", None)
        copy1 = bool(c2.pop("ch2_copy", False))
        self._ch2_load()
        rt = dict(self.route, **{k: c2.pop(k) for k in list(c2) if k in ROUTE_DEFAULTS})
        cp = dict(self.couple, **{k: c2.pop(k) for k in list(c2) if k in COUPLE_DEFAULTS})
        if rt["route_ch1"] not in ("dac1", "dac2"):
            raise AwgError("%s: неизвестное значение %r" % ("route_ch1", rt["route_ch1"]))
        if cp["ch2_fcouple"] not in FCOUPLE_TYPES:
            raise AwgError("%s: неизвестное значение %r" % ("ch2_fcouple", cp["ch2_fcouple"]))
        cp["ch2_fratio"] = _clamp(float(cp["ch2_fratio"]), 1e-6, 1e6)
        cp["ch2_foffset"] = float(cp["ch2_foffset"])
        cp["ch2_acouple"] = bool(cp["ch2_acouple"])
        base = dict(self.ch2)
        mod2, swp2, bst2 = dict(self.mod2), dict(self.swp2), dict(self.bst2)
        v1 = self._ch1_view()
        if copy1:                            # CH1 settings -> CH2 (own DDS)
            w1 = rd(R_WAVE) & 7
            base.update(ch2_mode="dds", ch2_freq=v1["freq"], ch2_ampl=v1["ampl"],
                        ch2_offset=v1["offset"], ch2_phase=v1["phase"], ch2_duty=v1["duty"])
            if w1 < len(CH2_WAVES):
                base["ch2_wave"] = CH2_WAVES[w1]
            mod2, swp2 = dict(self.mod), dict(self.swp)
            bst2 = {"burst": self.trg["burst"], "bst_cycles": self.trg["bst_cycles"]}
        base.update({k: v for k, v in c2.items() if k in CH2_DEFAULTS})
        mod2.update({k[4:]: v for k, v in c2.items() if k in self.CH2_MOD_KEYS})
        swp2.update({k[4:]: v for k, v in c2.items() if k in self.CH2_SWP_KEYS})
        bst2.update({k[4:]: v for k, v in c2.items() if k in self.CH2_BST_KEYS})
        # couplings: CH2 frequency / amplitude follow CH1 unless set explicitly
        if cp["ch2_fcouple"] != "off" and "ch2_freq" not in c2 and (
                ch1_new.get("freq") or cp != self.couple):
            f = v1["freq"]
            base["ch2_freq"] = f * cp["ch2_fratio"] if cp["ch2_fcouple"] == "ratio" else f + cp["ch2_foffset"]
        if cp["ch2_acouple"] and (ch1_new.get("ampl") or cp != self.couple):
            if "ch2_ampl" not in c2 and lv is None:
                base["ch2_ampl"] = v1["ampl"]
            if "ch2_offset" not in c2:
                base["ch2_offset"] = v1["offset"]
        for k, lst in (("ch2_mode", CH2_MODES), ("ch2_wave", CH2_WAVES)):
            if base[k] not in lst:
                raise AwgError("%s: неизвестное значение %r" % (k, base[k]))
        if bst2["burst"] not in BURST_TYPES:
            raise AwgError("%s: неизвестное значение %r" % ("ch2_burst", bst2["burst"]))
        bst2["bst_cycles"] = int(_clamp(int(bst2["bst_cycles"]), 1, _TICKS_MAX))
        prev_mod = self.mod2["mod"]
        mod2 = self._check_mod(mod2)
        if mod2["mod"] == "pwm" and prev_mod != "pwm" and "ch2_wave" not in c2:
            base["ch2_wave"] = "square"
        ampl = _clamp(float(base["ch2_ampl"]), -1.0, 1.0)
        att_new = None
        if lv is not None:        # level in dBFS; through the PE4302 if CH2 is on the DAC1 connector
            ampl, att_new = self._split_level(lv, -1.0 if ampl < 0 else 1.0, rt["route_ch1"] == "dac2")
        ftw = int(round(_clamp(float(base["ch2_freq"]), 0.0, self.fmax) * 2**48 / self.fs))
        d32 = lambda x: min(int(round(_clamp(float(x), 0.0, 1.0) * 2**32)), 2**32 - 1)  # noqa: E731
        wr(R_CH2_MODE, CH2_MODES.index(base["ch2_mode"]))
        w2(R_WAVE, CH2_WAVES.index(base["ch2_wave"]))
        w2(R_FTW_LO, ftw & 0xFFFF_FFFF)
        w2(R_FTW_HI, ftw >> 32)
        w2(R_POFF, int(round((float(base["ch2_phase"]) % 360.0) / 360.0 * 2**32)) & 0xFFFF_FFFF)
        w2(R_DUTY, d32((mod2["pwm_min"] + mod2["pwm_max"]) / 2) if mod2["mod"] == "pwm"
           else d32(base["ch2_duty"]))
        w2(R_AMPL, int(round(ampl * 32767)) & 0xFFFF)
        w2(R_OFFS, int(round(_clamp(float(base["ch2_offset"]), -1.0, 1.0) * 32767)) & 0xFFFF)
        for off, val in self._mod_regs(mod2, ftw).items():
            w2(off, val)
        self.mod2 = mod2
        if any(k in self.CH2_SWP_KEYS for k in c2) or copy1:
            swp2 = self._check_sweep(swp2)
            tmin = self.swp_time_min(swp2)
            swp2["swp_time"] = max(swp2["swp_time"], tmin)
            if swp2["swp_return"] > 0:
                swp2["swp_return"] = max(swp2["swp_return"], tmin)
            for off, val in self._sweep_regs(swp2).items():
                w2(off, val)
            self.swp2 = swp2
            self._swp2_last = ({o: rd(o + R_CH2) for o in self._SWP_OFFS}, dict(swp2))
        b = bst2["burst"]
        w2(R_BST_CTRL, (0 if b == "off" else 1) | (2 if b == "gated" else 0))
        w2(R_BST_NCYC, 0 if b == "inf" else bst2["bst_cycles"])
        self.bst2 = bst2
        # the trigger starts a single sweep of either channel
        single = (self.swp["sweep"] != "off" and self.swp["swp_single"]) or (
            self.swp2["sweep"] != "off" and self.swp2["swp_single"])
        wr(R_TRG_CTRL, self._trig_regs(self.trg, single)[R_TRG_CTRL])
        # arb: Arb pairs are output separately (I -> CH1, Q -> CH2); writing ARB_CTRL
        # restarts playback - only on change
        c = rd(R_ARB_CTRL)
        dual = ARB_CTL_DUAL if base["ch2_mode"] == "arb" else 0
        if c & ARB_CTL_DUAL != dual:
            wr(R_ARB_CTRL, c & ~ARB_CTL_DUAL | dual)
        wr(R_ROUTE, (1 if rt["route_ch1"] == "dac2" else 0) | (2 if rt["combine"] else 0))
        self.route, self.couple = rt, cp
        self.ch2.update(base, ch2_ampl=ampl)
        return (bool(base["ch2_on"]) if "ch2_on" in c2 or copy1 else None), att_new

    def _split_level(self, level, sign, with_att):
        """Level dBFS -> (DAC amplitude, attenuator code in dB or None).
        With the attenuator: whole 0.5 dB steps (<= 31.5) - PE4302, the rest - DAC."""
        loss = self._invs_loss()   # inv-sinc: loss of L dB, level not above L
        lv = _clamp(float(level), LEVEL_MIN_DB, loss) - loss
        att = min(ATT_MAX_DB, math.floor(-lv * 2 + 1e-9) / 2) if with_att else None
        a = sign * 10 ** ((lv + (att or 0.0)) / 20)
        return _clamp(a, -1.0, 1.0), att

    def _arb_dual(self):
        """ARB_CTRL dual bit: CH2 in arb mode."""
        if self._ch2_avail() and self.regs.read(R_CH2_MODE) & 3 == CH2_MODES.index("arb"):
            return ARB_CTL_DUAL
        return 0

    def ch2_state(self):
        """State of CH2, routing and couplings (under self.lock)."""
        if not self._ch2_avail():
            return {"ch2_avail": False}
        self._ch2_load()
        st = dict(self.ch2)
        st.update({"ch2_" + k: v for k, v in self.mod2.items()})
        st.update({"ch2_" + k: v for k, v in self.swp2.items()})
        st.update({"ch2_" + k: v for k, v in self.bst2.items()})
        st.update(self.route, **self.couple)
        rd = self.regs.read
        a = abs(st["ch2_ampl"])
        att = (rd(R_ATT) & 0x3F) * 0.5 if self.route["route_ch1"] == "dac2" else 0.0
        ss = rd(R_CH2 + R_SWP_STAT)
        st.update(ch2_avail=True, ch2_clip=bool(rd(R_STATUS) & 2), ch2_atten=att,
                  ch2_level=(20 * math.log10(a) if a > 0 else LEVEL_MIN_DB) + self._invs_loss() - att,
                  ch2_swp_running=bool(ss & 1), ch2_swp_freq=rd(R_CH2 + R_SWP_CUR) * self.fs / 2**32,
                  ch2_bst_running=bool(rd(R_CH2 + R_TRG_STAT) & 2),
                  ch2_swp_time_min=self.swp_time_min(self.swp2))
        return st

    def ch2_sweep_trigger(self):
        """Start / restart the CH2 sweep."""
        with self.lock:
            self.regs.write(R_CH2 + R_SWP_TRIG, 1)

    # ---- writing -----------------------------------------------------------
    def set(self, freq=None, wave=None, ampl=None, offset=None, duty=None, phase=None,
            bandlimit=None, level=None, level_auto=None, **mod):
        """Writes the given parameters to the shadow registers and applies them
        atomically (with one APPLY). bandlimit - band-limited square/saw
        edges (BLEP).

        Modulation (MOD_DEFAULTS keys): mod - off/am/fm/pm/fsk/psk/pwm;
        mod_shape, mod_freq [Hz] - shape and frequency of the modulating signal
        (for FSK/PSK mod_freq is the symbol rate, key_src - rate/prbs);
        am_depth (0..1.2), am_dsbsc; fm_dev [Hz]; pm_dev [deg]; fsk_freq [Hz] -
        the second frequency; psk_phase [deg]; pwm_min, pwm_max - duty limits
        (0..1), the duty moves between them at mod_freq following
        mod_shape (triangle - back and forth). In PWM mode the DUTY register
        holds the middle of the range; duty is remembered and restored
        on leaving PWM. Enabling PWM switches the waveform to square.

        Sweep (SWEEP_DEFAULTS keys): sweep - off/lin/log; swp_start, swp_stop
        [Hz] (downward if start > stop); swp_time [s] - sweep; swp_return [s]
        - return (0 - jump); swp_hold_stop, swp_hold_start [s, up to 35] -
        dwell at the ends; swp_single - one sweep per sweep_trigger();
        swp_marker [Hz] - marker threshold. While the sweep is on, freq has no effect.
        Changing sweep parameters restarts it from the beginning.

        Two-tone (wave="twotone", TT_DEFAULTS keys): tt_center, tt_spacing
        [Hz] - tones at center -/+ spacing/2; tt_balance [dB] - tone 2
        relative to tone 1; tt_phase [deg] - phase of tone 2. Levels are split so
        that the peak of the sum = ampl (each tone at balance 0 - ampl/2, -6 dB).
        freq sets the center in this mode. Modulation and sweep are turned off.

        Burst and trigger (TRIG_DEFAULTS keys): burst - off / ncyc (a packet of
        bst_cycles periods per trigger) / inf (until burst_stop()) /
        gated (while the external input is active; trig_edge=fall - active low);
        the packet starts at phase phase. trig_src - manual (trigger() only) /
        timer (period trig_period, s) / ext (input J6.5, edge trig_edge);
        trig_delay [s]. The trigger also starts a single sweep. sync_src - what
        goes out on J6.15: off / carrier (carrier square) / burst (packet) /
        trigger (1 us pulse) / marker (sweep marker) / sweep (start
        of a sweep, 1 us); sync_inv - inversion.

        level [dBFS, 0...-100] - final level as one number: the PE4302
        attenuator takes whole 0.5 dB steps (up to 31.5), the rest is the DAC amplitude
        (0...-0.5 dB, below -31.5 - further by the DAC); the amplitude sign is kept.
        level_auto - only a UI flag (which controls to show)."""
        bad = (set(mod) - set(MOD_DEFAULTS) - set(SWEEP_DEFAULTS) - set(TT_DEFAULTS)
               - set(MT_DEFAULTS) - set(INVS_DEFAULTS) - set(TRIG_DEFAULTS) - set(REF_DEFAULTS)
               - set(self.CH2_SET_KEYS) - {"mt_comb"})
        if bad:
            raise AwgError("неизвестные параметры: %s" % ", ".join(sorted(bad)))
        wr, rd = self.regs.write, self.regs.read
        with self.lock:
            prev = self.mod["mod"]
            kw = dict(mod)
            comb = kw.pop("mt_comb", None)
            rf = {k: kw.pop(k) for k in list(kw) if k in REF_DEFAULTS}
            c2 = {k: kw.pop(k) for k in list(kw) if k in self.CH2_SET_KEYS}
            if c2 and not self._ch2_avail():
                raise AwgError("второй канал: нужен битстрим v3.15+")
            # the PE4302 sits on the DAC1 connector: the CH1 level is shared with it only if CH1 is there
            att1 = c2.get("route_ch1", self.route["route_ch1"]) == "dac1" if self._ch2_avail() else True
            if rf:
                if not self._ref_avail():
                    raise AwgError("опора 10 МГц: нужен битстрим v3.13+")
                self._load_ref()
                prev_ref = self.ref["ref_mode"]
                self.ref = self._check_ref(dict(self.ref, **rf))
                self._ref_write(self.ref, prev_ref)
            iv = {k: kw.pop(k) for k in list(kw) if k in INVS_DEFAULTS}
            if iv:
                iv = self._check_invs(dict(self.invs, **iv))
                if iv != self.invs or self._invs_q is None:
                    self._invs_write(iv)
                self.invs = iv
            if wave is not None and wave not in WAVES:
                raise AwgError("неизвестная форма: %r" % (wave,))
            cw = rd(R_WAVE)
            cur_mt = cw & 7 == _W_TWO and bool(cw & WAVE_TAG_MT)
            cur_two = cw & 7 == _W_TWO and not cur_mt
            if wave is not None:
                two, mt = wave == "twotone", wave == "multitone"
            else:
                two, mt = cur_two, cur_mt
            if mt and not self.features & FEAT_MT:
                raise AwgError("мультитон: нужен битстрим v3.10+")
            mtp = self.mt
            mt_new = any(k in MT_DEFAULTS for k in kw) or comb is not None
            if mt_new:
                mtp = self._check_mt({"mt_tones": kw.get("mt_tones", []),
                                      "mt_norm": kw.get("mt_norm", self.mt["mt_norm"])}, comb)
            if two or mt:   # two-tone / multitone: modulation and sweep unavailable
                if kw.get("mod", "off") != "off" or kw.get("sweep", "off") != "off":
                    raise AwgError("модуляция и свип недоступны в режиме двухтона" if two else
                                   "модуляция и свип недоступны в режиме мультитона")
                kw["mod"] = "off"
                if self.swp["sweep"] != "off":
                    kw["sweep"] = "off"
                if freq is not None and two:   # freq in two-tone is the center
                    kw["tt_center"], freq = freq, None
                elif freq is not None:         # in multitone - shift of all tones to the center
                    d = float(freq) - self._mt_center(mtp)
                    mtp = self._check_mt(dict(mtp, mt_tones=[
                        dict(t, freq=t["freq"] + d) for t in mtp["mt_tones"]]))
                    mt_new, freq = True, None
            elif (cur_two or cur_mt) and freq is None:   # output at the center
                freq = self.tt["tt_center"] if cur_two else self._mt_center(self.mt)
            if not mt:       # outside multitone - remember until enabled
                self.mt = mtp
            tt = self._check_tt(dict(self.tt, **{k: v for k, v in kw.items()
                                                 if k in TT_DEFAULTS}))
            if not two:      # outside two-tone - remember until enabled
                self.tt = tt
            swp =self._check_sweep(dict(self.swp, **{k: v for k, v in kw.items()
                                                       if k in SWEEP_DEFAULTS}))
            mod = {k: v for k, v in kw.items() if k in MOD_DEFAULTS}
            m = self._check_mod(dict(self.mod, **mod))
            if freq is not None:
                ftw = int(round(_clamp(float(freq), 0.0, self.fmax) * 2**48 / self.fs))
                wr(R_FTW_LO, ftw & 0xFFFF_FFFF)
                wr(R_FTW_HI, ftw >> 32)
            elif two:
                f2w = lambda f: int(round(f * 2**48 / self.fs))  # noqa: E731
                ftw = f2w(tt["tt_center"] - tt["tt_spacing"] / 2)
                ftw2 = f2w(tt["tt_center"] + tt["tt_spacing"] / 2)
                l1, l2 = self._tt_levels(tt)
                a1, a2 = int(round(32767 * l1)), int(round(32767 * l2))
                a1 = min(a1, 32767 - a2)     # sum at most 32767
                wr(R_FTW_LO, ftw & 0xFFFF_FFFF)
                wr(R_FTW_HI, ftw >> 32)
                wr(R_TT_FTW, ftw2 & 0xFFFF_FFFF)
                wr(R_TT_FTW + 4, ftw2 >> 32)
                wr(R_TT_POFF, int(round(tt["tt_phase"] / 360.0 * 2**32)) & 0xFFFF_FFFF)
                wr(R_TT_AMP, (a2 & 0xFFFF) << 16 | (a1 & 0xFFFF))
                if self.features & FEAT_MT:   # tones 2..7 of the MT bank - off
                    for k in range(2, MT_N):
                        wr(R_MT + 16 * k + 12, 0)
                self.tt = tt
            elif mt:
                ftw = self._mt_write(mtp, phase)
            else:
                ftw = rd(R_FTW_LO) | (rd(R_FTW_HI) & 0xFFFF) << 32
            if wave is not None:
                w = _hw_wave(wave)
            elif m["mod"] == "pwm" and prev != "pwm":
                w = WAVES.index("square")
            else:
                w = rd(R_WAVE) & 7
            if mt:
                w |= WAVE_TAG_MT
            if bandlimit is not None:
                self.bandlimit = bool(bandlimit)
            mreg = self._mod_regs(m, ftw)
            for off, val in mreg.items():
                wr(off, val)
            self.mod = m
            # SWP_* only if changed: changing any of them restarts the sweep
            if any(k in SWEEP_DEFAULTS for k in kw):
                tmin = self.swp_time_min(swp)    # the step does not allow faster
                swp["swp_time"] = max(swp["swp_time"], tmin)
                if swp["swp_return"] > 0:
                    swp["swp_return"] = max(swp["swp_return"], tmin)
                sregs = self._sweep_regs(swp)
                for off, val in sregs.items():
                    wr(off, val)
                self.swp = swp
                self._swp_last = ({o: rd(o) for o in self._SWP_OFFS}, dict(swp))
            else:
                swp = self.swp
            trg = self._check_trig(dict(self.trg, **{k: v for k, v in kw.items()
                                                     if k in TRIG_DEFAULTS}))
            for off, val in self._trig_regs(trg, swp["sweep"] != "off" and swp["swp_single"]).items():
                wr(off, val)
            self.trg = trg
            # BLEP: INV = 2^46 / f32 (distance to the edge in samples without a division in the PL)
            f32 = ftw >> 16
            if swp["sweep"] != "off":    # BLEP computes the edge for a single frequency
                f32 = int(min(swp["swp_start"], swp["swp_stop"]) * 2**32 / self.fs)
            bl = (self.bandlimit and f32 >= BLEP_MIN_F32 and self._blep_ok(m, ftw)
                  and self._blep_ok_sweep(swp))
            wr(R_INV, min((1 << 46) // f32, 0xFFFF_FFFF) if bl else 0)
            wr(R_WAVE, w | (WAVE_BLEP if bl else 0))
            if ampl is not None:
                wr(R_AMPL, int(round(_clamp(float(ampl), -1.0, 1.0) * 32767)) & 0xFFFF)
            if offset is not None:
                wr(R_OFFS, int(round(_clamp(float(offset), -1.0, 1.0) * 32767)) & 0xFFFF)
            d32 = lambda x: min(int(round(_clamp(float(x), 0.0, 1.0) * 2**32)), 2**32 - 1)  # noqa: E731
            if m["mod"] == "pwm":
                if prev != "pwm":
                    self._duty_saved = rd(R_DUTY)
                if duty is not None:
                    self._duty_saved = d32(duty)
                wr(R_DUTY, d32((m["pwm_min"] + m["pwm_max"]) / 2))
            elif duty is not None:
                wr(R_DUTY, d32(duty))
            elif prev == "pwm":
                wr(R_DUTY, self._duty_saved)
            if phase is not None:
                wr(R_POFF, int(round((float(phase) % 360.0) / 360.0 * 2**32)) & 0xFFFF_FFFF)
            # final level: attenuator - whole 0.5 dB steps (<= 31.5), the rest - DAC
            att_new = None
            if level_auto is not None:
                self.level_auto = bool(level_auto)
            if level is not None:
                sign = -1.0 if _s16(rd(R_AMPL)) < 0 else 1.0
                a, att_new = self._split_level(level, sign, att1)
                wr(R_AMPL, int(round(a * 32767)) & 0xFFFF)
            mt_reset = mt and (mt_new or not cur_mt or phase is not None)
            ch2_on = None
            if self._ch2_avail():
                ch1_new = {"freq": freq is not None or two or mt,
                           "ampl": ampl is not None or offset is not None or level is not None}
                cpl = self.couple["ch2_fcouple"] != "off" or self.couple["ch2_acouple"]
                if c2 or (cpl and any(ch1_new.values())):
                    ch2_on, att2 = self._ch2_write(c2, ch1_new)
                    if att2 is not None:
                        att_new = att2
            if att_new is not None:
                att_old = (rd(R_ATT) & 0x3F) * 0.5
                if att_new > att_old:    # attenuate first, then raise the DAC - no overshoot
                    wr(R_ATT, int(att_new * 2))
                    att_new = None
            wr(R_APPLY, 1)
            if ch2_on is not None:
                wr(R_CH2 + R_CTRL, 1 if ch2_on else 0)
            if mt_reset:      # tone phases are set from a common zero
                wr(R_CTRL, (rd(R_CTRL) & 1) | 2)
            if mt:
                self._mt_last = (self._mt_regs_now(), copy.deepcopy(mtp))
            if att_new is not None:
                wr(R_ATT, int(att_new * 2))

    def _mt_write(self, m, phase):
        """Multitone tones -> FTW/POFF (tone 0) and the MT bank; returns the FTW of tone 0.
        Phases of tones 1..7 are relative to tone 0: POFF + (phi_k - phi_0)."""
        wr, rd = self.regs.write, self.regs.read
        on, amps, _ = self._mt_amps(m)
        f2w = lambda f: int(round(f * 2**48 / self.fs))  # noqa: E731
        poff = (int(round((float(phase) % 360.0) / 360.0 * 2**32)) & 0xFFFF_FFFF
                if phase is not None else rd(R_POFF))
        ph0 = on[0]["phase"]
        ftw0 = f2w(on[0]["freq"])
        wr(R_FTW_LO, ftw0 & 0xFFFF_FFFF)
        wr(R_FTW_HI, ftw0 >> 32)
        for k in range(MT_N):
            b = R_MT + 16 * k
            if k < len(on):
                a = int(32767 * amps[k])     # round down: sum at most 32767
                if k:
                    f = f2w(on[k]["freq"])
                    wr(b, f & 0xFFFF_FFFF)
                    wr(b + 4, f >> 32)
                    wr(b + 8, (poff + int(round((on[k]["phase"] - ph0) / 360.0 * 2**32))) & 0xFFFF_FFFF)
                wr(b + 12, a & 0xFFFF)
            else:
                if k:
                    wr(b, 0)
                    wr(b + 4, 0)
                    wr(b + 8, 0)
                wr(b + 12, 0)
        self.mt = m
        return ftw0

    def _check_mod(self, m):
        if m["mod"] not in MOD_TYPES:
            raise AwgError("неизвестная модуляция: %r" % (m["mod"],))
        if m["mod_shape"] not in MOD_SHAPES:
            raise AwgError("неизвестная форма модуляции: %r" % (m["mod_shape"],))
        if m["key_src"] not in KEY_SOURCES:
            raise AwgError("неизвестный источник FSK/PSK: %r" % (m["key_src"],))
        half = self.fs / 2
        m["mod_freq"] = _clamp(float(m["mod_freq"]), 0.0, half)
        m["am_depth"] = _clamp(float(m["am_depth"]), 0.0, 1.2)
        m["am_dsbsc"] = bool(m["am_dsbsc"])
        m["fm_dev"] = _clamp(float(m["fm_dev"]), 0.0, half)
        m["pm_dev"] = _clamp(float(m["pm_dev"]), 0.0, 180.0)
        m["fsk_freq"] = _clamp(float(m["fsk_freq"]), 0.0, self.fmax)
        m["psk_phase"] = float(m["psk_phase"]) % 360.0
        lo = _clamp(float(m["pwm_min"]), 0.0, 1.0)
        hi = _clamp(float(m["pwm_max"]), 0.0, 1.0)
        m["pwm_min"], m["pwm_max"] = min(lo, hi), max(lo, hi)
        return m

    def _mod_regs(self, m, ftw):
        """Modulation parameters -> MOD* register values."""
        kind = m["mod"]
        sh = MOD_SHAPES.index(m["mod_shape"])
        key = _SH_PRBS if m["key_src"] == "prbs" else _SH_USQ
        u32 = lambda x: int(round(x * 2**32))  # noqa: E731  fraction of a full turn/scale
        dev, amc = 0, 0x7FFF
        if kind == "am":
            if m["am_dsbsc"]:
                amc, dev = 0, 0x7FFF
            else:   # envelope peak = 1: carrier 1/(1+d), sidebands d/(1+d)
                d = m["am_depth"]
                amc, dev = int(round(32767 / (1 + d))), int(round(32767 * d / (1 + d)))
            t = _MT_AM
        elif kind == "fm":
            t, dev = _MT_FM, u32(m["fm_dev"] / self.fs)
        elif kind == "pm":
            t, dev = _MT_PM, u32(m["pm_dev"] / 360.0)
        elif kind == "fsk":
            t, sh = _MT_FM, key
            dev = int(round(m["fsk_freq"] * 2**32 / self.fs)) - (ftw >> 16)
        elif kind == "psk":
            t, sh = _MT_PM, key
            dev = u32(m["psk_phase"] / 360.0)
        elif kind == "pwm":
            # DEV: 2^31 = 100 %; margin 32768/32767 so that at m = +/-32767
            # the extremes (0 / 100 %) are reached exactly (the excess is cut by saturation)
            # (rounding up + 1 LSB: rounding down falls short of the extreme)
            half = (m["pwm_max"] - m["pwm_min"]) / 2
            t, dev = _MT_PWM, (math.ceil(half * 2**31 * 32768 / 32767) + 1 if half > 0 else 0)
        else:
            t = _MT_OFF
        dev = _clamp(_s32(dev) if kind == "psk" else dev, -2**31, 2**31 - 1)
        mftw = min(int(round(m["mod_freq"] * 2**48 / self.fs)), 2**48 - 1)
        return {R_MOD: t | sh << 8,
                R_MOD_FTW: mftw & 0xFFFF_FFFF, R_MOD_FTW_HI: mftw >> 32,
                R_MOD_DEV: dev & 0xFFFF_FFFF,
                R_MOD_AMC: amc & 0xFFFF}

    def _blep_ok(self, m, ftw):
        """BLEP computes the edge position from the carrier frequency: with FM/FSK and
        noticeable deviation it would be wrong."""
        f = ftw * self.fs / 2**48
        if m["mod"] == "fm":
            lo, hi = f - m["fm_dev"], f + m["fm_dev"]
        elif m["mod"] == "fsk":
            lo, hi = min(f, m["fsk_freq"]), max(f, m["fsk_freq"])
        else:
            return True
        return lo > 0 and hi / lo <= BLEP_FM_MAX_RATIO

    @staticmethod
    def _blep_ok_sweep(w):
        if w["sweep"] == "off":
            return True
        lo, hi = sorted((w["swp_start"], w["swp_stop"]))
        return lo > 0 and hi / lo <= BLEP_FM_MAX_RATIO

    def set_dac_phase(self, steps):
        """DAC clock phase relative to the data, 0..DACPH_STEPS-1 steps
        (step ~18.2 ps). Applied immediately."""
        with self.lock:
            self.regs.write(R_DACPH, int(steps) % DACPH_STEPS)

    def enable(self, on):
        with self.lock:
            self.regs.write(R_CTRL, 1 if on else 0)

    def phase_reset(self):
        with self.lock:
            en = self.regs.read(R_CTRL) & 1
            self.regs.write(R_CTRL, en | 2)

    def clear_clip(self):
        with self.lock:
            self.regs.write(R_STATUS, 3)    # CH1 and CH2

    def measure_clock(self, seconds=1.0):
        """PL clock frequency by the Linux system clock (accuracy is that of the clock,
        with NTP - a few ppm over several seconds)."""
        rd = self.regs.read
        with self.lock:
            c0, t0 = rd(R_CLKCNT), time.monotonic()
        time.sleep(seconds)
        with self.lock:
            c1, t1 = rd(R_CLKCNT), time.monotonic()
        f = ((c1 - c0) & 0xFFFF_FFFF) / (t1 - t0)
        return {"freq": f, "ppm": (f / self.fs - 1) * 1e6, "seconds": t1 - t0}
