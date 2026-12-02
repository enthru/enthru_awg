"""Драйвер AWG: регистры PL через mmap /dev/mem (карта — docs/regmap.md).

Python 3.8, только stdlib. Для отладки без железа: Awg(sim=True).
"""
import mmap
import os
import struct
import threading
import time

BASE = 0x4000_0000
SIZE = 0x1_0000

R_ID, R_VERSION, R_CTRL, R_APPLY = 0x00, 0x04, 0x08, 0x0C
R_FTW_LO, R_FTW_HI, R_POFF, R_WAVE = 0x10, 0x14, 0x18, 0x1C
R_DUTY, R_AMPL, R_OFFS, R_STATUS = 0x20, 0x24, 0x28, 0x2C
R_CLKCNT, R_FS, R_DACPH, R_INV = 0x30, 0x34, 0x38, 0x3C

WAVE_BLEP = 1 << 8   # бит WAVE: фронты с ограниченной полосой
BLEP_MIN_F32 = 1 << 14  # ниже — INV не помещается в 32 бита, BLEP не нужен

DACPH_STEPS = 448   # шагов MMCM на период такта (8 * 56)

ID_AWG1 = 0x4157_4731

WAVES = ["sine", "square", "triangle", "saw", "noise", "dc"]


class AwgError(Exception):
    pass


class _SimRegs:
    """Модель регистров для отладки без платы (поведение как у awg_regs)."""

    def __init__(self):
        self.r = {R_ID: ID_AWG1, R_VERSION: 0x0002_0000, R_CTRL: 0,
                  R_FTW_LO: 0, R_FTW_HI: 0, R_POFF: 0, R_WAVE: 0,
                  R_DUTY: 0x8000_0000, R_AMPL: 0x7FFF, R_OFFS: 0,
                  R_STATUS: 0, R_FS: 122_880_000, R_DACPH: 0, R_INV: 0}
        self.t0 = time.monotonic()

    def read(self, off):
        if off == R_DACPH:
            t = self.r[R_DACPH]
            return 1 << 31 | t << 16 | t
        if off == R_CLKCNT:
            return int((time.monotonic() - self.t0) * 122_880_000) & 0xFFFF_FFFF
        v = self.r.get(off, 0xDEAD_BEEF)
        if off in (R_AMPL, R_OFFS) and v & 0x8000:
            v |= 0xFFFF_0000
        return v

    def write(self, off, val):
        if off == R_CTRL:
            self.r[R_CTRL] = val & 1
        elif off == R_STATUS:
            if val & 1:
                self.r[R_STATUS] = 0
        elif off == R_APPLY:
            pass
        elif off in (R_FTW_HI, R_AMPL, R_OFFS):
            self.r[off] = val & 0xFFFF
        elif off == R_WAVE:
            self.r[off] = val & 0x107
        elif off == R_DACPH:
            self.r[off] = val & 0x1FF
        else:
            self.r[off] = val & 0xFFFF_FFFF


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

    def read(self, off):
        return struct.unpack_from("<I", self.m, off)[0]

    def write(self, off, val):
        struct.pack_into("<I", self.m, off, val & 0xFFFF_FFFF)


def _s16(v):
    v &= 0xFFFF
    return v - 0x1_0000 if v & 0x8000 else v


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
        self.fs = self.regs.read(R_FS)
        self.bandlimit = True   # желание пользователя; в железе — только если f достаточна

    # ---- чтение -----------------------------------------------------------
    def state(self):
        rd = self.regs.read
        with self.lock:
            ftw = rd(R_FTW_LO) | (rd(R_FTW_HI) & 0xFFFF) << 32
            wave = rd(R_WAVE) & 7
            st = {
                "enabled": bool(rd(R_CTRL) & 1),
                "freq": ftw * self.fs / 2**48,
                "wave": WAVES[wave] if wave < len(WAVES) else str(wave),
                "ampl": _s16(rd(R_AMPL)) / 32767,
                "offset": _s16(rd(R_OFFS)) / 32767,
                "duty": rd(R_DUTY) / 2**32,
                "phase": rd(R_POFF) * 360.0 / 2**32,
                "clip": bool(rd(R_STATUS) & 1),
                "bandlimit": self.bandlimit,
                "bandlimit_active": bool(rd(R_WAVE) & WAVE_BLEP),
            }
            ph = rd(R_DACPH)
            st.update(dac_phase=ph >> 16 & 0x1FF, dac_phase_pos=ph & 0x1FF,
                      dac_locked=bool(ph >> 31))
        st.update(dac_phase_steps=DACPH_STEPS,
                  dac_phase_step_ps=1e12 / (self.fs * DACPH_STEPS))
        st.update(fs=self.fs, version="%d.%d" % (self.version >> 16, self.version & 0xFFFF),
                  sim=self.sim, freq_max=self.fs / 2)
        return st

    # ---- запись -----------------------------------------------------------
    def set(self, freq=None, wave=None, ampl=None, offset=None, duty=None, phase=None,
            bandlimit=None):
        """Пишет указанные параметры в теневые регистры и применяет их
        атомарно (одним APPLY). bandlimit — фронты меандра/пилы с
        ограниченной полосой (BLEP)."""
        wr, rd = self.regs.write, self.regs.read
        with self.lock:
            if freq is not None:
                ftw = int(round(_clamp(float(freq), 0.0, self.fs / 2) * 2**48 / self.fs))
                wr(R_FTW_LO, ftw & 0xFFFF_FFFF)
                wr(R_FTW_HI, ftw >> 32)
            else:
                ftw = rd(R_FTW_LO) | (rd(R_FTW_HI) & 0xFFFF) << 32
            if wave is not None:
                if wave not in WAVES:
                    raise AwgError("неизвестная форма: %r" % (wave,))
                w = WAVES.index(wave)
            else:
                w = rd(R_WAVE) & 7
            if bandlimit is not None:
                self.bandlimit = bool(bandlimit)
            # BLEP: INV = 2^46 / f32 (расстояние до фронта в отсчётах без деления в PL)
            f32 = ftw >> 16
            bl = self.bandlimit and f32 >= BLEP_MIN_F32
            wr(R_INV, min((1 << 46) // f32, 0xFFFF_FFFF) if bl else 0)
            wr(R_WAVE, w | (WAVE_BLEP if bl else 0))
            if ampl is not None:
                wr(R_AMPL, int(round(_clamp(float(ampl), -1.0, 1.0) * 32767)) & 0xFFFF)
            if offset is not None:
                wr(R_OFFS, int(round(_clamp(float(offset), -1.0, 1.0) * 32767)) & 0xFFFF)
            if duty is not None:
                wr(R_DUTY, min(int(round(_clamp(float(duty), 0.0, 1.0) * 2**32)), 2**32 - 1))
            if phase is not None:
                wr(R_POFF, int(round((float(phase) % 360.0) / 360.0 * 2**32)) & 0xFFFF_FFFF)
            wr(R_APPLY, 1)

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
            self.regs.write(R_STATUS, 1)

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
