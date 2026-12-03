"""Драйвер AWG: регистры PL через mmap /dev/mem (карта — docs/regmap.md).

Python 3.8, только stdlib. Для отладки без железа: Awg(sim=True).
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
R_SWP_STEP, R_SWP_RSTEP = 0x68, 0x70                     # 64 бит: LO, HI (+4)
R_SWP_HOLDE, R_SWP_HOLDS, R_SWP_MARK = 0x78, 0x7C, 0x80
R_SWP_TRIG, R_SWP_STAT, R_SWP_CUR = 0x84, 0x88, 0x8C

WAVE_BLEP = 1 << 8   # бит WAVE: фронты с ограниченной полосой
BLEP_MIN_F32 = 1 << 14  # ниже — INV не помещается в 32 бита, BLEP не нужен

DACPH_STEPS = 448   # шагов MMCM на период такта (8 * 56)

ID_AWG1 = 0x4157_4731

WAVES = ["sine", "square", "triangle", "saw", "noise", "dc", "twotone", "arb", "multitone"]
_W_TWO = 6
_W_ARB = 7
# мультитон — тот же WAVE = 6, но с меткой ПО WAVE[7:4] = 1 (в PL не используется)
WAVE_TAG_MT = 1 << 4


def _hw_wave(name):
    return _W_TWO if name == "multitone" else WAVES.index(name)

# Arb: отсчёты int16 в буфере DDR (awg_buf в DT, sw/boot), PL читает через HP0
# и выдаёт по отсчёту на такт. Длина кратна 64 отсчётам.
R_ARB_CTRL, R_ARB_BASE, R_ARB_LEN, R_ARB_STAT, R_ARB_POS = 0xD0, 0xD4, 0xD8, 0xDC, 0xE0
R_ARB_STEP, R_ARB_CADDR, R_ARB_CDATA = 0xE4, 0xE8, 0xEC
ARB_CTL_IQ, ARB_CTL_RS = 4, 8   # ARB_CTRL: пары I/Q; пересчёт частоты (STEP)
ARB_CTL_SEQ = 16                # ARB_CTRL: по таблице сегментов (v3.12+)
# Секвенсор (битстрим v3.12+): сегменты лежат в буфере подряд, таблица до 256
# шагов {BASE, LEN, LOOPS, CTRL} — SEQ_ADDR (шаг·4 + слово), SEQ_DATA с
# автоинкрементом. CTRL: [7:0] следующий шаг, [8] ждать запуска перед первым
# проходом, [9] маркер (sync arb_mark), [10] стоп после шага. LOOPS = 0 —
# повторять до запуска, затем следующий шаг.
R_SEQ_ADDR, R_SEQ_DATA = 0xF8, 0xFC
SEQ_N = 256
SEQ_WAIT, SEQ_MARK, SEQ_STOP = 0x100, 0x200, 0x400
SEQ_LOOPS_MAX = 2**32 - 1
# буфер Arb: узел reserved-memory awg_buf в DT (sw/boot); если узла нет — 512 МБ
# с 0x2000_0000 (плата 1 ГБ, как было до профиля z010)
ARB_BUF_BASE = 0x2000_0000
ARB_BUF_SIZE = 0x2000_0000      # 512 МБ = 256M отсчётов
ARB_BUF_DT = "/proc/device-tree/reserved-memory"
ARB_ALIGN = 64

# FEATURES (0xC8, v3.16+): что есть в битстриме (профиль сборки)
R_FEATURES = 0xC8
FEAT_RESAMP, FEAT_CIC, FEAT_CH2, FEAT_MT = 1, 2, 4, 8
FEAT_BLEP, FEAT_INVSINC, FEAT_SEQ, FEAT_REF = 16, 32, 64, 128
FEAT_INTCLK = 256       # такт от PS (без VCXO), v3.17+
FEAT_NAMES = {FEAT_RESAMP: "resamp", FEAT_CIC: "cic", FEAT_CH2: "ch2", FEAT_MT: "multitone",
              FEAT_BLEP: "blep", FEAT_INVSINC: "invsinc", FEAT_SEQ: "seq", FEAT_REF: "ref",
              FEAT_INTCLK: "intclk"}
PROFILES = {0: "z020", 1: "z010"}
# до v3.16 регистра нет: набор — по версии
_FEAT_SINCE = [(FEAT_BLEP, 0x0003_0006), (FEAT_RESAMP, 0x0003_0009), (FEAT_MT, 0x0003_000A),
               (FEAT_INVSINC, 0x0003_000B), (FEAT_SEQ, 0x0003_000C), (FEAT_REF, 0x0003_000D),
               (FEAT_CH2, 0x0003_000F)]


def arb_buf_region():
    """(база, размер) буфера Arb из DT; (0, 0) — буфера нет или он вне ОЗУ
    платы (DT от платы с 1 ГБ на плате с 512 МБ: обращение повесило бы PS)."""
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
ARB_MODES = ["loop", "single", "seq"]  # по кругу / проход на триггер / секвенсор
ARB_DIR = "/var/lib/enthru_awg/arb"             # файлы форм (веб-загрузка)
ARB_SRC_FILE = "/var/lib/enthru_awg/arb_src.json"  # источник формы в буфере
ARB_NORM = 0.95      # нормировка: пик |x| (|z| для I/Q) -> 0.95 полной шкалы
ARB_TILE_MAX = 1 << 20  # короче — повторяется до кратной 64 (без шва), длиннее — обрезка

R_TT_FTW, R_TT_POFF, R_TT_AMP = 0x90, 0x98, 0x9C   # TT_FTW: LO, HI (+4)

# Двухтон: тоны на center ∓ spacing/2, тон 2 относительно тона 1 — balance [дБ],
# phase — фаза тона 2 [°]. Сумма A1 + A2 = 1 (×AMPL): пик без клипа.
R_BST_CTRL, R_BST_NCYC, R_TRG_CTRL, R_TRG_PERIOD = 0xA0, 0xA4, 0xA8, 0xAC
R_TRG_DELAY, R_TRG_CMD, R_SYNC_CTRL, R_TRG_STAT = 0xB0, 0xB4, 0xB8, 0xBC

# Бурст: пачка из bst_cycles периодов несущей по триггеру (ncyc), до стопа
# (inf) или пока внешний вход активен (gated). Вне пачки на выходе — offset.
BURST_TYPES = ["off", "ncyc", "inf", "gated"]
TRIG_SOURCES = ["manual", "timer", "ext"]
SYNC_SOURCES = ["off", "carrier", "burst", "trigger", "marker", "sweep", "arb_start", "arb_play",
                "arb_mark",   # arb_mark — шаг секвенсора с маркером (v3.12+)
                "ch2_carrier", "ch2_burst", "ch2_marker", "ch2_sweep"]   # CH2 (v3.15+)
TRIG_DEFAULTS = {
    "burst": "off", "bst_cycles": 1,
    "trig_src": "manual", "trig_edge": "rise", "trig_period": 1e-3, "trig_delay": 0.0,
    "sync_src": "off", "sync_inv": False,
}
_TICKS_MAX = 2**32 - 1

R_ATT = 0xC0          # PE4302: [5:0] код, 0.5 дБ/LSB; [31] идёт передача
ATT_MAX_DB = 31.5
LEVEL_MIN_DB = -100.0
# Верх частоты выходного сигнала: выше 0.4·fs (49.15 МГц) зеркало fs − f слишком
# близко и плохо давится ФНЧ платы ЦАП — на выходе биения с частотой fs − 2f.
# Частота модуляции и девиация FM не ограничиваются (до fs/2).
FREQ_MAX_REL = 0.4  # ниже амплитуда ЦАП — единицы LSB, уровень неточен

TT_DEFAULTS = {"tt_center": 10e6, "tt_spacing": 10e3, "tt_balance": 0.0, "tt_phase": 0.0}

# Мультитон (битстрим v3.10+): до 8 синусов. Тон k = 0..7 — банк MT
# 0x100 + 0x10·k: FTW_LO, FTW_HI, POFF, AMP (Q1.15); у тона 0 частота и фаза —
# FTW/POFF. TT_* — псевдонимы тона 1 и уровней тонов 0/1.
# mt_tones — 8 записей {on, freq [Гц], level [дБ отн.], phase [°]}; включённые
# тоны занимают слоты по порядку. mt_norm: sum — Σ уровней = полная шкала (пик
# без клипа при любых фазах), peak — по пику суммы на общем периоде (для
# гребёнки с подобранными фазами — на несколько дБ громче; если общий период
# слишком длинный — как sum). После смены тонов фазы всех тонов сбрасываются.
R_MT = 0x100
MT_N = 8

# Inv-sinc (битстрим v3.11+): КИХ 17 отводов после AM, до AMPL — компенсация
# спада ЦАП sinc(f/fs) до invsinc_fmax (коэффициенты — invsinc.py). Уровень
# при этом ниже на invsinc_loss дБ на всех частотах (пик усиления фильтра = 1).
# Коэффициенты: INVS_CADDR — номер (0..8), INVS_CDATA — запись Q2.16 с
# автоинкрементом, действуют по APPLY. После сброса — δ (без коррекции).
R_INVS_CADDR, R_INVS_CDATA = 0xF0, 0xF4
INVS_DEFAULTS = {"invsinc": False, "invsinc_fmax": 49.152e6}
# Опора 10 МГц (битстрим v3.13+): ΣΔ-ЦАП на Vc генератора (J5.12 -> RC ->
# Vc CVHD-950) и измеритель опоры (J4.15). REF_CTRL: [0] вывод Vc включён (0 —
# Z, ничего не подаём), [7:2] режим для ПО; REF_DAC — Vc = DAC/2^24 · 3.3 В;
# REF_GATE — окно измерения в тиках 40 кГц; REF_STAT: [0] опора есть, [31:16]
# номер окна; REF_NCLK — тактов за окно (номинал 3072·GATE), REF_PHSUM — сумма
# фаз (такт по модулю 3072 в момент тика опоры − 1536); REF_BW — полоса петли,
# мГц (хранит ПО). Петля — программная (refloop.py, в веб-сервисе).
# ref_mode: off — вывод Vc в Z; manual — Vc = ref_vc (0…1 от 3.3 В);
# lock — подстройка по опоре 10 МГц с полосой ref_bw [Гц].
R_REF_CTRL, R_REF_DAC, R_REF_GATE, R_REF_STAT = 0x180, 0x184, 0x188, 0x18C
R_REF_NCLK, R_REF_PHSUM, R_REF_BW = 0x190, 0x194, 0x198
REF_MODES = ["off", "manual", "lock"]
REF_DEFAULTS = {"ref_mode": "off", "ref_vc": 0.5, "ref_bw": 0.1}
REF_FREQ = 10e6
REF_TICK = 40e3            # 10 МГц / 250 = 122.88 МГц / 3072
REF_DIV = 3072
REF_VDD = 3.3
REF_BW_MIN, REF_BW_MAX = 0.01, 0.5

# Второй канал (битстрим v3.15+): DAC2, ch2_core. Банк CH2 = адрес CH1 + 0x200
# (FTW, POFF, WAVE, DUTY, AMPL, OFFS, MOD*, SWP*, BST*); CTRL, ROUTE, SWP_TRIG —
# сразу, остальное — общим APPLY вместе с CH1.
R_CH2 = 0x200
R_CH2_MODE, R_ROUTE = 0x200, 0x204   # ROUTE: [0] CH1 на DAC2 (CH2 на DAC1), [1] сложение
ARB_CTL_DUAL = 32               # ARB_CTRL: пары -> I на CH1, Q на CH2 (без переноса)
# dds — свой DDS (свои модуляции, свип, бурст); track — фаза CH1 (свип/FM/PM/бурст)
# + ch2_phase; copy — форма CH1 со своим уровнем (ch2_ampl < 0 — инверсия);
# arb — Q (правый канал) пар Arb
CH2_MODES = ["dds", "track", "copy", "arb"]
CH2_WAVES = ["sine", "square", "triangle", "saw", "noise", "dc"]   # меандр/пила без BLEP
CH2_DEFAULTS = {"ch2_on": False, "ch2_mode": "dds", "ch2_wave": "sine", "ch2_freq": 1e6,
                "ch2_ampl": 1.0, "ch2_offset": 0.0, "ch2_phase": 0.0, "ch2_duty": 0.5}
ROUTE_DEFAULTS = {"route_ch1": "dac1", "combine": False}    # dac1 — через PE4302, dac2 — DC
COUPLE_DEFAULTS = {"ch2_fcouple": "off", "ch2_fratio": 1.0, "ch2_foffset": 0.0,
                   "ch2_acouple": False}                    # связь частоты / амплитуды (ПО)
FCOUPLE_TYPES = ["off", "ratio", "offset"]
MT_NORMS = ["sum", "peak"]
MT_PHASES = ["zero", "schroeder", "random"]
MT_LEVEL_MIN = -80.0
MT_PEAK_MARGIN = 1.01     # запас к оценке пика (норма peak)
MT_PEAK_POINTS = 1 << 20  # больше точек на общем периоде — норма sum
MT_DEFAULTS = {
    "mt_tones": [{"on": k < 4, "freq": 9.985e6 + 10e3 * k, "level": 0.0, "phase": 0.0}
                 for k in range(MT_N)],
    "mt_norm": "sum",
}

# Модуляция. В PL: тип (MOD[2:0]) и форма источника (MOD[10:8]).
MOD_TYPES = ["off", "am", "fm", "pm", "fsk", "psk", "pwm"]
_MT_OFF, _MT_AM, _MT_FM, _MT_PM, _MT_PWM = 0, 1, 2, 3, 4
MOD_SHAPES = ["sine", "square", "triangle", "ramp_up", "ramp_down", "noise"]
_SH_USQ, _SH_PRBS = 6, 7          # униполярные источники для FSK/PSK
KEY_SOURCES = ["rate", "prbs"]    # FSK/PSK: чередование с частотой mod_freq / PRBS-15
BLEP_FM_MAX_RATIO = 1.05          # BLEP при FM/FSK — только при малой девиации

# Свип. В PL аккумулятор идёт от START к STOP: лин. — коды FTW,
# лог. — log2(FTW)·2^42; шаг — 2^-32 кода за такт, не больше 2^63-1.
SWEEP_TYPES = ["off", "lin", "log"]
SWEEP_DEFAULTS = {
    "sweep": "off", "swp_start": 1e3, "swp_stop": 1e6, "swp_time": 1.0,
    "swp_return": 0.0, "swp_hold_stop": 0.0, "swp_hold_start": 0.0,
    "swp_single": False, "swp_marker": 0.0,
}
SWP_LOG_FMIN = 0.01        # Гц, нижняя граница лог. свипа
SWP_TIME_MAX = 10000.0     # с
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
    """Модель регистров для отладки без платы (поведение как у awg_regs)."""

    def __init__(self):
        prof = os.environ.get("AWG_SIM_PROFILE", "")       # отладка гейтинга без платы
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
        # банк CH2 (0x200 + адрес CH1)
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
    """Форма -> int16 (I/Q — чередуются), кусками, без больших временных
    массивов: float/complex — шкала ±1, целые — коды."""
    import numpy as np
    if a.dtype == np.dtype("<i2") and not iq:
        return a
    out = np.empty(a.size * (2 if iq else 1), "<i2")
    for i in range(0, a.size, chunk):
        c = a[i:i + chunk]
        if iq and c.dtype == np.complex64:
            f = c.view(np.float32) * np.float32(32767)    # I, Q уже чередуются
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
    """Массив как arbfile.Wave (для arb_seq_load): chunks/peak/n/iq."""

    def __init__(self, a):
        self.a, self.n, self.iq = a, a.size, a.dtype.kind == "c"
        self.scale = 1.0 / 32767 if a.dtype.kind in "iu" else 1.0   # коды -> ±1

    def chunks(self, start=0, count=None, size=1 << 21):
        end = self.n if count is None else min(self.n, start + count)
        for i in range(start, end, size):
            c = self.a[i:min(end, i + size)]
            yield c * self.scale if self.scale != 1.0 else c

    def peak(self, start=0, count=None):
        import numpy as np
        return max((float(np.abs(c).max()) for c in self.chunks(start, count) if c.size), default=0.0)


class _ArbBuf:
    """Буфер Arb в DDR через /dev/mem (O_SYNC — некэшируемо: PL видит запись
    сразу). Отображается при первом обращении. sim — массив в памяти."""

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
        """n отсчётов int16 с байтового смещения off (копия)."""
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
        # доступ строго 32-битными словами: struct.pack_into/unpack_from
        # делают две 16-битные транзакции, а регистры не смотрят WSTRB —
        # запись срабатывала дважды (ARB_CDATA, импульсные команды)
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
    """Высокоуровневый доступ. Все величины — в физических единицах:
    freq [Гц], ampl и offset — доли полной шкалы ЦАП (-1..1),
    duty — доля периода (0..1), phase — градусы."""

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
        self.bandlimit = True   # желание пользователя; в железе — только если f достаточна
        self.level_auto = False # UI: уровень одним числом (ЦАП + аттенюатор)
        if self.version < 0x0003_0006:
            raise AwgError("битстрим v%d.%d устарел — нужен v3.6+"
                           % (self.version >> 16, self.version & 0xFFFF))
        self.mod = dict(MOD_DEFAULTS)
        self._duty_saved = 0x8000_0000   # скважность меандра на время PWM
        self._load_mod()
        self.swp = dict(SWEEP_DEFAULTS)
        self._swp_last = (None, None)   # (регистры, параметры) последней записи
        self._load_sweep()
        self.tt = dict(TT_DEFAULTS)
        self._load_tt()
        self.invs = dict(INVS_DEFAULTS)
        self._invs_q = None      # коэффициенты, записанные для self.invs
        self._load_invs()
        self.mt = copy.deepcopy(MT_DEFAULTS)
        self._mt_last = (None, None)   # (регистры, параметры) последней записи
        self._load_mt()
        self.trg = dict(TRIG_DEFAULTS)
        self._load_trig()
        self.arb_base, self.arb_size = (ARB_BUF_BASE, ARB_BUF_SIZE) if sim else arb_buf_region()
        self.arbbuf = _ArbBuf(sim, dev, self.arb_base, self.arb_size)
        self.arb_src_len = 0     # длина загруженной формы до выравнивания (отсчётов)
        self._arb_coef = False   # коэффициенты интерполятора загружены в PL
        self.arb_cic = None      # z010: план программного пересчёта (cicresamp.plan + src_rate)
        self._arb_restoring = None   # снимок Arb, пока restore() грузит буфер в фоне
        self.arb_lock = threading.Lock()   # одна загрузка буфера за раз
        self.arb_src_file = None if sim else ARB_SRC_FILE
        self._arb_src_sim = None
        self.ref = dict(REF_DEFAULTS)
        self.ref_kv = None       # крутизна Vc: доля частоты на единицу ref_vc (refloop)
        self.ref_loop = None     # refloop.RefLoop, если петля запущена (веб-сервис)
        self._load_ref()
        self.seq = None          # секвенсор: {"segs", "iq", "rate", "steps"} после arb_seq_load
        # второй канал (v3.15+): параметры, модуляция, свип, бурст, маршрут, связки (ПО)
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
        """Восстановить параметры модуляции из регистров (после перезапуска).
        b — база банка (0 — CH1, R_CH2 — CH2), m — словарь для результата."""
        rd = lambda off: self.regs.read(off + b)  # noqa: E731
        m = self.mod if m is None else m
        v = rd(R_MOD)
        t, sh = v & 7, v >> 8 & 7
        dev = _s32(rd(R_MOD_DEV))
        amc = _s16(rd(R_MOD_AMC))
        if t == _MT_OFF:     # остальные регистры могут быть нулевыми — оставить прежние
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
        """Бурст / триггер / sync из регистров."""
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
            # TRG_CTRL[8]: триггер запускает и одиночный свип
            R_TRG_CTRL: TRIG_SOURCES.index(t["trig_src"]) | (0x10 if t["trig_edge"] == "fall" else 0)
                        | (0x100 if sweep_single else 0),
            R_TRG_PERIOD: int(round(t["trig_period"] * self.fs)),
            R_TRG_DELAY: int(round(t["trig_delay"] * self.fs)),
            R_SYNC_CTRL: SYNC_SOURCES.index(t["sync_src"]) | (0x100 if t["sync_inv"] else 0),
        }

    # ---- опора 10 МГц (v3.13+) -------------------------------------------------
    def _ref_avail(self):
        return bool(self.features & FEAT_REF)

    def _load_ref(self):
        if not self._ref_avail():
            return
        rd = self.regs.read
        c = rd(R_REF_CTRL)
        tag = c >> 2 & 0x3F
        self.ref["ref_mode"] = REF_MODES[tag] if c & 1 and 0 < tag < len(REF_MODES) else "off"
        if self.ref["ref_mode"] != "lock":         # в lock Vc ведёт петля, не пользователь
            self.ref["ref_vc"] = (rd(R_REF_DAC) & 0xFF_FFFF) / 2**24
        self.ref["ref_bw"] = rd(R_REF_BW) / 1000.0 or REF_DEFAULTS["ref_bw"]

    def _check_ref(self, r):
        if r["ref_mode"] not in REF_MODES:
            raise AwgError("%s: неизвестное значение %r" % ("ref_mode", r["ref_mode"]))
        r["ref_vc"] = _clamp(float(r["ref_vc"]), 0.0, 1.0 - 2**-24)
        r["ref_bw"] = _clamp(float(r["ref_bw"]), REF_BW_MIN, REF_BW_MAX)
        return r

    def _ref_write(self, r, prev):
        """Режим/Vc/полоса — в регистры. Вызывать под self.lock."""
        wr = self.regs.write
        wr(R_REF_BW, int(round(r["ref_bw"] * 1000)))
        if r["ref_mode"] == "manual" or (r["ref_mode"] == "lock" and prev != "lock"):
            wr(R_REF_DAC, int(r["ref_vc"] * 2**24))      # lock стартует с ref_vc
        wr(R_REF_CTRL, 0 if r["ref_mode"] == "off" else 1 | REF_MODES.index(r["ref_mode"]) << 2)

    def ref_dac_write(self, u):
        """Vc (0…1) — для петли refloop."""
        self.regs.write(R_REF_DAC, int(_clamp(u, 0.0, 1.0 - 2**-24) * 2**24))

    def ref_measure(self):
        """Последнее окно измерителя: dict(seq, ok, gate, nclk, phsum) или None,
        если окно сменилось во время чтения."""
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
        m = self._ref_measure() or {"ok": False}     # вызывается из state() под self.lock
        st["ref_present"] = m["ok"]
        if m["ok"] and m.get("nclk"):
            nom = REF_DIV * m["gate"]
            st["ref_ferr_ppb"] = (m["nclk"] - nom) / nom * 1e9   # + — такт быстрее опоры
        else:
            st["ref_ferr_ppb"] = None
        lp = self.ref_loop
        st.update(lp.status() if lp else {"ref_loop": "nolp" if st["ref_mode"] == "lock" else st["ref_mode"],
                                          "ref_phase_ns": None, "ref_locked": False})
        return st

    # ---- сохранение / восстановление настроек ----------------------------
    _SNAP_KEYS = (("wave", "ampl", "offset", "duty", "phase", "bandlimit")
                  + tuple(MOD_DEFAULTS) + tuple(SWEEP_DEFAULTS) + tuple(TT_DEFAULTS)
                  + tuple(MT_DEFAULTS) + tuple(INVS_DEFAULTS) + tuple(TRIG_DEFAULTS))
    _SNAP_REF = tuple(REF_DEFAULTS)

    def snapshot(self):
        """Все настройки, которые задаёт пользователь (для restore())."""
        st = self.state()
        d = {k: st[k] for k in self._SNAP_KEYS}
        if st["wave"] not in ("twotone", "multitone"):   # там частоты — свои
            d["freq"] = st["freq"]
        d.update(enabled=st["enabled"], atten=st["atten"], dac_phase=st["dac_phase"],
                 level_auto=st["level_auto"])
        if st.get("ref_avail"):
            d["ref"] = {k: st[k] for k in self._SNAP_REF}
            if st["ref_mode"] == "lock":           # перезапуск — с последнего Vc
                d["ref"]["ref_vc"] = st["ref_vc_now"]
            d["ref"]["ref_kv"] = self.ref_kv
        if st.get("ch2_avail"):
            d["ch2"] = {k: st[k] for k in self.CH2_KEYS}
        if self._arb_restoring:                # буфер ещё грузится — сохранять как было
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
        """Применить снимок snapshot(); неизвестные ключи игнорируются."""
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
            # буфер DDR после перезагрузки пуст — загрузить снова, в фоне: на z010
            # пересчёт большой записи — десятки секунд, веб не должен ждать
            self._arb_restoring = arb
            threading.Thread(target=self._arb_restore, args=(arb,), daemon=True).start()
        self.level_auto = bool(d.pop("level_auto", False))
        params = {k: v for k, v in d.items() if k in self._SNAP_KEYS or k == "freq"}
        if params.get("wave") in ("twotone", "multitone"):   # сначала выйти из модуляции/свипа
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
        """Включён ли выход хоть одного канала (индикация D3)."""
        on = bool(self.regs.read(R_CTRL) & 1)
        if not on and self._ch2_avail():
            on = bool(self.regs.read(R_CH2 + R_CTRL) & 1)
        return on

    def arb_fits(self, n, iq, rate=None):
        """Поместится ли запись n отсчётов с частотой rate в буфер (z010 —
        после пересчёта к fs/2^k)."""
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
        """(rs, STEP) для частоты в PL; CIC (z010) — только fs/2^k."""
        rs, step = self._arb_step(rate)
        if rs and not self.features & FEAT_RESAMP and step & (step - 1):
            raise AwgError("Arb: частота %g Гц — в этом битстриме только fs/2^k" % rate)
        return rs, step

    def _arb_src(self, w, start, n, g, rate, iq, periodic):
        """Форма для буфера: (chunks(), отсчётов, частота в PL, план CIC или None).

        С полифазным ресемплером (z020) — как есть, PL пересчитывает любую
        частоту. Профиль z010 (CIC ×2^k): программа пересчитывает запись к
        Fc = fs/2^k (cicresamp, с компенсацией спада CIC), PL — Fc -> fs."""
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
        """Коэффициенты интерполятора (resamp.py) — в BRAM отводов PL."""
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
        """(rs, STEP) для частоты отсчётов rate (None — fs)."""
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
        """Длина n отсчётов -> (повторов, взять, дополнить нулями): в буфере
        rep·keep + pad, кратно 64 словам."""
        if n <= 0:
            raise AwgError("Arb: пустая форма")
        g = ARB_ALIGN // 2 if iq else ARB_ALIGN     # кратность в отсчётах
        rep, keep, pad = 1, n, 0
        if n % g:
            if periodic and n <= ARB_TILE_MAX:
                rep = g // math.gcd(n, g)           # целое число повторов — без шва
            elif periodic:
                keep = n - n % g                    # длинная запись: хвост < 64 слов
            else:
                pad = g - n % g
        return rep, keep, pad

    def _arb_write(self, off, chunks, iq, layout):
        """Записать форму в буфер с байтового смещения off потоком."""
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
        """Записать форму в буфер DDR потоком. w — источник (arbfile.Wave /
        _ArrWave: chunks(start, count), iq), n — отсчётов с start, g —
        множитель. Возвращает длину в буфере (отсчётов)."""
        self._need_arb()
        iq = w.iq
        chunks, n_hw, rate_hw, cic = self._arb_src(w, start, n, g, rate, iq, periodic)
        rs, step = self._arb_step_hw(rate_hw)
        if iq or rs:
            self._need_arb_rs()
        layout = self._arb_layout(n_hw, iq, periodic)
        rep, keep, pad = layout
        wps = 2 if iq else 1                        # слов на отсчёт
        total = keep * rep + pad
        if total * wps * 2 > self.arb_size:
            raise AwgError("Arb: %d отсчётов не помещается в буфер (%d)"
                           % (total, self.arb_size // 2 // wps))
        with self.arb_lock:
            with self.lock:
                self.regs.write(R_ARB_CTRL, 0)
                if rs:
                    self._arb_load_coef()
            self.seq = None                         # сегменты секвенсора затёрты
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

    # ---- секвенсор (v3.12+) ----------------------------------------------------
    def _need_seq(self):
        if not self.features & FEAT_SEQ:
            raise AwgError("Arb: секвенсор — нужен битстрим v3.12+")

    def arb_seq_load(self, segs, rate=None, normalize=True, gain=1.0, periodic=False):
        """Загрузить сегменты секвенсора в буфер подряд.

        segs — список: путь к файлу, dict {path, fmt, rate, start, count, name}
        (как arb_load_file) или массив (как arb_load; частота — rate).
        Частота отсчётов у всех сегментов должна совпадать (один пересчёт на
        всё); если хоть один сегмент I/Q — все играются как I/Q (вещественные
        — I, Q = 0). normalize — общий пик всех сегментов к 0.95 полной шкалы
        (соотношение уровней сохраняется), затем × gain. Длина сегмента
        дополняется нулями до кратной 64 словам (periodic — повторяется целое
        число раз, как в arb_load). Шаги — по одному на сегмент по порядку,
        по кругу; задать свои — arb_seq_set(). Воспроизведение
        останавливается; запуск — arb_start("seq"). Источник сохраняется,
        если все сегменты — файлы."""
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
        # z010: каждый сегмент пересчитывается программой к fs/2^k (план общий)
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
        """Таблица шагов секвенсора: список dict
          seg   — номер сегмента (или имя),
          loops — повторов (0 — повторять до запуска, затем следующий шаг;
                  переход на границе прохода, после уже прочитанных в FIFO
                  ~4096 отсчётов),
          wait  — перед первым проходом шага ждать запуска (как у бурста),
          mark  — маркер на выходе sync (sync_src = arb_mark) во время шага,
          stop  — после шага остановиться (выход 0, до arb_start),
          next  — номер следующего шага (по умолчанию следующий, после
                  последнего — 0).
        Если секвенсор играет — перезапускается с шага 0."""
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
                self.regs.write(R_ARB_CTRL, c)         # перезапуск с шага 0
        self.seq["steps"] = steps
        if _save:
            src = self.arb_source()
            if src and "seq" in src:
                src["steps"] = steps
                self._arb_src_set(src)
        return steps

    def arb_load(self, x, rate=None, periodic=True):
        """Загрузить форму из массива в буфер DDR.

        x — вещественная (int16 коды ±32767 или float −1…1) или комплексная
        (I/Q: complex, |z| <= 1; на выходе y = I·cos − Q·sin фазы несущей —
        частота несущей = FREQ, при 0 Гц выход = I).
        rate — частота отсчётов формы, Гц (None — fs); при rate < fs PL
        пересчитывает её полифазным фильтром (полоса 0.4·rate, подавление
        образов ~95 дБ); в профиле z010 запись пересчитывается программой
        к fs/2^k, дальше — CIC в PL (cicresamp, те же полоса и подавление).
        Длина приводится к кратной 64 словам: periodic — форма повторяется
        целое число раз (по кругу без шва; запись длиннее 1M отсчётов —
        обрезается хвост), иначе дополняется нулями.
        Воспроизведение останавливается; запуск — arb_start(). Возвращает
        длину в буфере (отсчётов). Источник не сохраняется (после
        перезапуска буфер пуст) — для этого arb_load_file()."""
        import numpy as np
        a = np.asarray(x).ravel()
        n = self._arb_put(_ArrWave(a), 0, a.size, 1.0, rate, periodic)
        self._arb_src_set(None)
        return n

    def arb_load_file(self, path, fmt=None, rate=None, normalize=True, gain=1.0,
                      start=0, count=None, periodic=True):
        """Загрузить форму из файла (arbfile: SigMF, WAV, raw cu8/cs8/cs16/
        cf32, CSV, NPY). fmt — тип данных для raw (SigMF-обозначение:
        ci16_le, cu8, rf32_le…), rate — частота отсчётов (для raw и CSV
        обязательна, иначе — из файла). normalize — пик к 0.95 полной шкалы,
        затем × gain. start/count — участок (отсчёты). Источник сохраняется:
        после перезапуска веб-сервера форма загружается снова.
        Возвращает сведения о форме (arbfile.Wave.info + длина, усиление)."""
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
        """Источник формы в буфере (запись arb_load_file) или None."""
        if self.arb_src_file is None:
            return self._arb_src_sim
        try:
            with open(self.arb_src_file) as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def arb_start(self, mode="loop"):
        """Запустить воспроизведение буфера: loop — по кругу, single — один
        проход на каждый триггер (источник — как у бурста, trigger()),
        seq — по шагам секвенсора (arb_seq_load / arb_seq_set). Повторный
        запуск — с начала."""
        self._need_arb()
        if mode not in ARB_MODES:
            raise AwgError("Arb: неизвестный режим %r" % (mode,))
        if mode == "seq":
            self._need_seq()
            if not self.seq or not self.seq.get("steps"):
                raise AwgError("Arb: сегменты секвенсора не загружены")
        elif self.seq:                                 # первый сегмент как одна форма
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
                # z010: rate — частота записи (пересчитана программой), hw_rate — в PL (fs/2^k)
                "arb_rate": self.arb_cic["rate"] if rs and self.arb_cic else rate,
                "arb_hw_rate": rate, "arb_cic": self.arb_cic,
                "arb_len": ns, "arb_src_len": self.arb_src_len,
                "arb_duration": ns / rate, "arb_ready": bool(st & 1),
                "arb_playing": bool(st & 2), "arb_underrun": bool(st & 4),
                "arb_pos": rd(R_ARB_POS) // (2 if iq else 1)})

    def set_atten(self, db):
        """Аттенюатор PE4302, 0..31.5 дБ, округление до 0.5 дБ. Сразу."""
        code = int(math.floor(_clamp(float(db), 0.0, ATT_MAX_DB) * 2 + 0.5))
        with self.lock:
            self.regs.write(R_ATT, code)
        return code * 0.5

    def trigger(self):
        """Программный запуск (бурст, одиночный свип) — при любом источнике."""
        with self.lock:
            self.regs.write(R_TRG_CMD, 1)

    def burst_stop(self):
        """Остановить пачку (в конце текущего периода)."""
        with self.lock:
            self.regs.write(R_TRG_CMD, 2)

    def _load_tt(self):
        """Параметры двухтона из регистров (если форма — двухтон)."""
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
        """Доли полной шкалы тонов 1 и 2 (до AMPL), A1 + A2 = 1."""
        r = 10 ** (t["tt_balance"] / 20)
        return 1 / (1 + r), r / (1 + r)

    # ---- мультитон ------------------------------------------------------------
    def _mt_regs_now(self):
        rd = self.regs.read
        return tuple(rd(o) for o in (R_FTW_LO, R_FTW_HI, R_POFF)
                     + tuple(R_MT + 16 * k + 4 * j for k in range(MT_N) for j in range(4)))

    def _load_mt(self):
        """Параметры мультитона из регистров (если форма — мультитон)."""
        rd = self.regs.read
        if not self.features & FEAT_MT:
            return
        w = rd(R_WAVE)
        if w & 7 != _W_TWO or not w & WAVE_TAG_MT:
            return
        regs = self._mt_regs_now()
        if regs == self._mt_last[0]:     # не менялись — точные исходные значения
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
        """Проверить параметры мультитона. comb — гребёнка {start, step, n,
        level, phases}: заменяет первые n тонов (остальные выключаются)."""
        half = self.fmax
        if m["mt_norm"] not in MT_NORMS:
            raise AwgError("mt_norm: неизвестное значение %r" % (m["mt_norm"],))
        cur = self.mt["mt_tones"]
        src = m["mt_tones"]
        if not isinstance(src, (list, tuple)) or len(src) > MT_N:
            raise AwgError("mt_tones: нужен список до %d тонов" % MT_N)
        tones = [dict(t) for t in cur]
        if comb is not None:      # гребёнка — сначала, явные тоны поверх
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
        """Пик Σ lin_k·sin(2πf_k t + φ_k) на общем периоде тонов (или None,
        если период слишком длинный или нет numpy)."""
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
        if num == 0:                 # все на нуле частоты: DC
            return sum(lin[k] * abs(math.sin(math.radians(t["phase"]))) for k, t in enumerate(on))
        period = den / num           # с
        npts = int(math.ceil(period * max(t["freq"] for t in on) * 32)) + 64
        if npts > MT_PEAK_POINTS:
            return None
        tt = np.arange(npts) * (period / npts)
        y = np.zeros(npts)
        for k, t in enumerate(on):
            y += lin[k] * np.sin(2 * np.pi * t["freq"] * tt + math.radians(t["phase"]))
        return float(np.abs(y).max())

    def _mt_amps(self, m):
        """Включённые тоны и их доли полной шкалы (до AMPL): (тоны, доли,
        использованная норма)."""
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
        """Состояние inv-sinc из коэффициентов (δ — выключен)."""
        if not self.features & FEAT_INVSINC:
            self.invs["invsinc"] = False
            return
        q = self._invs_read()
        if q == invsinc.DELTA:
            self.invs["invsinc"] = False
        else:
            self.invs["invsinc"] = True
            if q != self._invs_q:     # чужие коэффициенты: частоту не знаем
                self._invs_q = q

    def _invs_loss(self, v=None):
        """Потеря уровня от inv-sinc, дБ (≤ 0)."""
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
        """Восстановить параметры свипа из регистров (b = R_CH2 — свип CH2)."""
        attr, last = ("swp2", "_swp2_last") if b else ("swp", "_swp_last")
        rd, w = (lambda off: self.regs.read(off + b)), getattr(self, attr)
        regs = {off: rd(off) for off in self._SWP_OFFS}
        if regs == getattr(self, last)[0]:    # не менялись — точные исходные значения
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
        """Параметры свипа -> регистры SWP_*. Время прохода не меньше
        минимального (шаг ≤ 2^63−1): span_кодов / 2^31 тактов."""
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
        """Минимальное время прохода свипа (шаг упирается в 2^63−1), с."""
        w = w or self.swp
        if w["sweep"] == "off":
            return 0.0
        r = self._sweep_regs(dict(w, swp_time=0.0))
        s = r[R_SWP_START] | r[R_SWP_START + 4] << 32
        e = r[R_SWP_STOP] | r[R_SWP_STOP + 4] << 32
        return abs(e - s) * 2**32 / _STEP_MAX / self.fs

    def sweep_trigger(self):
        """Запуск (одиночный режим) или перезапуск свипа с START."""
        with self.lock:
            self.regs.write(R_SWP_TRIG, 1)

    # ---- чтение -----------------------------------------------------------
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
            self._load_mod()   # регистры могли поменять из другого процесса (awgctl)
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
                # mt_gain — насколько тоны громче, чем при норме sum (дБ)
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
        att1 = st["atten"] if st.get("route_ch1", "dac1") == "dac1" else 0.0   # PE4302 — на разъёме DAC1
        st["level"] = (20 * math.log10(a) if a > 0 else LEVEL_MIN_DB) + st["invsinc_loss"] - att1
        st.update(dac_phase_steps=DACPH_STEPS,
                  dac_phase_step_ps=1e12 / (self.fs * DACPH_STEPS))
        st.update(fs=self.fs, version="%d.%d" % (self.version >> 16, self.version & 0xFFFF),
                  sim=self.sim, freq_max=self.fmax, profile=self.profile,
                  features=[nm for b, nm in sorted(FEAT_NAMES.items()) if self.features & b],
                  arb_buf_size=self.arb_size)
        return st

    # ---- второй канал ------------------------------------------------------
    CH2_MOD_KEYS = tuple("ch2_" + k for k in MOD_DEFAULTS)
    CH2_SWP_KEYS = tuple("ch2_" + k for k in SWEEP_DEFAULTS)
    CH2_BST_KEYS = ("ch2_burst", "ch2_bst_cycles")
    # всё, что сохраняется (snapshot) и читается в state()
    CH2_KEYS = (tuple(CH2_DEFAULTS) + CH2_MOD_KEYS + CH2_SWP_KEYS + CH2_BST_KEYS
                + tuple(ROUTE_DEFAULTS) + tuple(COUPLE_DEFAULTS))
    # плюс команды: ch2_level (dBFS), ch2_copy (настройки CH1 -> CH2)
    CH2_SET_KEYS = CH2_KEYS + ("ch2_level", "ch2_copy")

    def _ch2_avail(self):
        return bool(self.features & FEAT_CH2)

    def _att_owner(self):
        """Канал, чей выход идёт через PE4302 (разъём DAC1): 1 или 2."""
        if self._ch2_avail() and self.regs.read(R_ROUTE) & 1:
            return 2
        return 1

    def _ch2_load(self):
        """Параметры CH2 из регистров (теневые = применённые после APPLY)."""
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
        if self.mod2["mod"] != "pwm":        # в PWM регистр DUTY занят серединой диапазона
            c["ch2_duty"] = rd(R_DUTY) / 2**32
        bc, n = rd(R_BST_CTRL), rd(R_BST_NCYC)
        self.bst2["burst"] = "off" if not bc & 1 else "gated" if bc & 2 else ("ncyc" if n else "inf")
        if n:
            self.bst2["bst_cycles"] = n
        r = self.regs.read(R_ROUTE)
        self.route = {"route_ch1": "dac2" if r & 1 else "dac1", "combine": bool(r & 2)}

    def _ch1_view(self):
        """Текущие частота/амплитуда/смещение/фаза/скважность CH1 из регистров."""
        rd = self.regs.read
        ftw = rd(R_FTW_LO) | (rd(R_FTW_HI) & 0xFFFF) << 32
        duty = self._duty_saved if self.mod["mod"] == "pwm" else rd(R_DUTY)
        return {"freq": ftw * self.fs / 2**48, "ampl": _s16(rd(R_AMPL)) / 32767,
                "offset": _s16(rd(R_OFFS)) / 32767, "phase": rd(R_POFF) * 360.0 / 2**32,
                "duty": duty / 2**32}

    def _ch2_write(self, c2, ch1_new):
        """CH2 -> теневые регистры (APPLY — общий, в set()). ch1_new — какие из
        freq/ampl/offset CH1 менялись (для связок). Возвращает (ch2_on или None,
        новый код аттенюатора или None). Вызывать под self.lock."""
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
        if copy1:                            # настройки CH1 -> CH2 (свой DDS)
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
        # связки: частота / амплитуда CH2 следуют за CH1, если их не задали явно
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
        if lv is not None:        # уровень dBFS; через PE4302 — если CH2 на разъёме DAC1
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
        # триггер запускает одиночный свип любого канала
        single = (self.swp["sweep"] != "off" and self.swp["swp_single"]) or (
            self.swp2["sweep"] != "off" and self.swp2["swp_single"])
        wr(R_TRG_CTRL, self._trig_regs(self.trg, single)[R_TRG_CTRL])
        # arb: пары Arb выводятся раздельно (I -> CH1, Q -> CH2); запись ARB_CTRL
        # перезапускает воспроизведение — только при смене
        c = rd(R_ARB_CTRL)
        dual = ARB_CTL_DUAL if base["ch2_mode"] == "arb" else 0
        if c & ARB_CTL_DUAL != dual:
            wr(R_ARB_CTRL, c & ~ARB_CTL_DUAL | dual)
        wr(R_ROUTE, (1 if rt["route_ch1"] == "dac2" else 0) | (2 if rt["combine"] else 0))
        self.route, self.couple = rt, cp
        self.ch2.update(base, ch2_ampl=ampl)
        return (bool(base["ch2_on"]) if "ch2_on" in c2 or copy1 else None), att_new

    def _split_level(self, level, sign, with_att):
        """Уровень dBFS -> (амплитуда ЦАП, код аттенюатора в дБ или None).
        С аттенюатором: целые шаги 0.5 дБ (≤ 31.5) — PE4302, остаток — ЦАП."""
        loss = self._invs_loss()   # inv-sinc: потеря L дБ, уровень не выше L
        lv = _clamp(float(level), LEVEL_MIN_DB, loss) - loss
        att = min(ATT_MAX_DB, math.floor(-lv * 2 + 1e-9) / 2) if with_att else None
        a = sign * 10 ** ((lv + (att or 0.0)) / 20)
        return _clamp(a, -1.0, 1.0), att

    def _arb_dual(self):
        """Бит ARB_CTRL dual: CH2 в режиме arb."""
        if self._ch2_avail() and self.regs.read(R_CH2_MODE) & 3 == CH2_MODES.index("arb"):
            return ARB_CTL_DUAL
        return 0

    def ch2_state(self):
        """Состояние CH2, маршрута и связок (под self.lock)."""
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
        """Запуск / перезапуск свипа CH2."""
        with self.lock:
            self.regs.write(R_CH2 + R_SWP_TRIG, 1)

    # ---- запись -----------------------------------------------------------
    def set(self, freq=None, wave=None, ampl=None, offset=None, duty=None, phase=None,
            bandlimit=None, level=None, level_auto=None, **mod):
        """Пишет указанные параметры в теневые регистры и применяет их
        атомарно (одним APPLY). bandlimit — фронты меандра/пилы с
        ограниченной полосой (BLEP).

        Модуляция (ключи MOD_DEFAULTS): mod — off/am/fm/pm/fsk/psk/pwm;
        mod_shape, mod_freq [Гц] — форма и частота модулирующего сигнала
        (для FSK/PSK mod_freq — скорость символов, key_src — rate/prbs);
        am_depth (0..1.2), am_dsbsc; fm_dev [Гц]; pm_dev [°]; fsk_freq [Гц] —
        вторая частота; psk_phase [°]; pwm_min, pwm_max — границы скважности
        (0..1), скважность ходит между ними с частотой mod_freq по форме
        mod_shape (треугольник — туда и обратно). В режиме PWM регистр DUTY
        занят серединой диапазона; duty запоминается и восстанавливается
        при выходе из PWM. При включении PWM форма переключается на меандр.

        Свип (ключи SWEEP_DEFAULTS): sweep — off/lin/log; swp_start, swp_stop
        [Гц] (вниз — если start > stop); swp_time [с] — проход; swp_return [с]
        — возврат (0 — скачком); swp_hold_stop, swp_hold_start [с, до 35] —
        стоянка на концах; swp_single — один проход по sweep_trigger();
        swp_marker [Гц] — порог маркера. Пока свип включён, freq не действует.
        Смена параметров свипа перезапускает его с начала.

        Двухтон (wave="twotone", ключи TT_DEFAULTS): tt_center, tt_spacing
        [Гц] — тоны на center ∓ spacing/2; tt_balance [дБ] — тон 2
        относительно тона 1; tt_phase [°] — фаза тона 2. Уровни делятся так,
        что пик суммы = ampl (каждый тон при балансе 0 — ampl/2, −6 дБ).
        freq в этом режиме задаёт центр. Модуляция и свип выключаются.

        Бурст и триггер (ключи TRIG_DEFAULTS): burst — off / ncyc (пачка из
        bst_cycles периодов на каждый триггер) / inf (до burst_stop()) /
        gated (пока внешний вход активен; trig_edge=fall — активный 0);
        пачка начинается с фазы phase. trig_src — manual (только trigger()) /
        timer (период trig_period, с) / ext (вход J6.5, фронт trig_edge);
        trig_delay [с]. Триггер запускает и одиночный свип. sync_src — что
        выдаётся на J6.15: off / carrier (меандр несущей) / burst (пачка) /
        trigger (импульс 1 мкс) / marker (маркер свипа) / sweep (начало
        прохода, 1 мкс); sync_inv — инверсия.

        level [dBFS, 0…−100] — итоговый уровень одним числом: аттенюатор
        PE4302 берёт целые шаги 0.5 дБ (до 31.5), остаток — амплитуда ЦАП
        (0…−0.5 дБ, ниже −31.5 — дальше ЦАП); знак амплитуды сохраняется.
        level_auto — только флаг интерфейса (какие органы показывать)."""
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
            # PE4302 стоит на разъёме DAC1: уровень CH1 делится с ним, только если CH1 там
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
            if two or mt:   # двухтон / мультитон: модуляция и свип недоступны
                if kw.get("mod", "off") != "off" or kw.get("sweep", "off") != "off":
                    raise AwgError("модуляция и свип недоступны в режиме двухтона" if two else
                                   "модуляция и свип недоступны в режиме мультитона")
                kw["mod"] = "off"
                if self.swp["sweep"] != "off":
                    kw["sweep"] = "off"
                if freq is not None and two:   # freq в двухтоне — центр
                    kw["tt_center"], freq = freq, None
                elif freq is not None:         # в мультитоне — сдвиг всех тонов на центр
                    d = float(freq) - self._mt_center(mtp)
                    mtp = self._check_mt(dict(mtp, mt_tones=[
                        dict(t, freq=t["freq"] + d) for t in mtp["mt_tones"]]))
                    mt_new, freq = True, None
            elif (cur_two or cur_mt) and freq is None:   # выход — на центр
                freq = self.tt["tt_center"] if cur_two else self._mt_center(self.mt)
            if not mt:       # вне мультитона — запомнить до включения
                self.mt = mtp
            tt = self._check_tt(dict(self.tt, **{k: v for k, v in kw.items()
                                                 if k in TT_DEFAULTS}))
            if not two:      # вне двухтона — запомнить до включения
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
                a1 = min(a1, 32767 - a2)     # сумма не больше 32767
                wr(R_FTW_LO, ftw & 0xFFFF_FFFF)
                wr(R_FTW_HI, ftw >> 32)
                wr(R_TT_FTW, ftw2 & 0xFFFF_FFFF)
                wr(R_TT_FTW + 4, ftw2 >> 32)
                wr(R_TT_POFF, int(round(tt["tt_phase"] / 360.0 * 2**32)) & 0xFFFF_FFFF)
                wr(R_TT_AMP, (a2 & 0xFFFF) << 16 | (a1 & 0xFFFF))
                if self.features & FEAT_MT:   # тоны 2..7 банка MT — выключить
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
            # SWP_* — только если их меняли: смена любого перезапускает свип
            if any(k in SWEEP_DEFAULTS for k in kw):
                tmin = self.swp_time_min(swp)    # быстрее шаг не позволяет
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
            # BLEP: INV = 2^46 / f32 (расстояние до фронта в отсчётах без деления в PL)
            f32 = ftw >> 16
            if swp["sweep"] != "off":    # BLEP считает фронт по одной частоте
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
            # итоговый уровень: аттенюатор — целые шаги 0.5 дБ (≤ 31.5), остаток — ЦАП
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
                if att_new > att_old:    # сначала ослабить, потом поднять ЦАП — без выброса
                    wr(R_ATT, int(att_new * 2))
                    att_new = None
            wr(R_APPLY, 1)
            if ch2_on is not None:
                wr(R_CH2 + R_CTRL, 1 if ch2_on else 0)
            if mt_reset:      # фазы тонов заданы от общего нуля
                wr(R_CTRL, (rd(R_CTRL) & 1) | 2)
            if mt:
                self._mt_last = (self._mt_regs_now(), copy.deepcopy(mtp))
            if att_new is not None:
                wr(R_ATT, int(att_new * 2))

    def _mt_write(self, m, phase):
        """Тоны мультитона -> FTW/POFF (тон 0) и банк MT; возвращает FTW тона 0.
        Фазы тонов 1..7 — относительно тона 0: POFF + (φ_k − φ_0)."""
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
                a = int(32767 * amps[k])     # вниз: сумма не больше 32767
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
        """Параметры модуляции -> значения регистров MOD*."""
        kind = m["mod"]
        sh = MOD_SHAPES.index(m["mod_shape"])
        key = _SH_PRBS if m["key_src"] == "prbs" else _SH_USQ
        u32 = lambda x: int(round(x * 2**32))  # noqa: E731  доля полного оборота/шкалы
        dev, amc = 0, 0x7FFF
        if kind == "am":
            if m["am_dsbsc"]:
                amc, dev = 0, 0x7FFF
            else:   # пик огибающей = 1: несущая 1/(1+d), боковые d/(1+d)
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
            # DEV: 2^31 = 100 %; запас 32768/32767 — чтобы при m = ±32767
            # края (0 / 100 %) достигались точно (лишнее срежет насыщение)
            # (округление вверх + 1 LSB: при округлении вниз край недотягивает)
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
        """BLEP считает положение фронта по частоте несущей: при FM/FSK с
        заметной девиацией он бы ошибался."""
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
        """Фаза такта ЦАП относительно данных, 0..DACPH_STEPS-1 шагов
        (шаг ≈ 18.2 пс). Применяется сразу."""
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
            self.regs.write(R_STATUS, 3)    # CH1 и CH2

    def measure_clock(self, seconds=1.0):
        """Частота такта PL по системным часам Linux (точность — как у них,
        с NTP — единицы ppm за несколько секунд)."""
        rd = self.regs.read
        with self.lock:
            c0, t0 = rd(R_CLKCNT), time.monotonic()
        time.sleep(seconds)
        with self.lock:
            c1, t1 = rd(R_CLKCNT), time.monotonic()
        f = ((c1 - c0) & 0xFFFF_FFFF) / (t1 - t0)
        return {"freq": f, "ppm": (f / self.fs - 1) * 1e6, "seconds": t1 - t0}
