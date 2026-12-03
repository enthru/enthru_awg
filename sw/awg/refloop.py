"""Подстройка VCXO 122.88 МГц по опоре 10 МГц — программная петля.

PL (ref_unit) раз в окно (REF_GATE тиков 40 кГц, по умолчанию 0.1 с) отдаёт
число тактов за окно и сумму фаз; петля здесь пишет Vc (REF_DAC). Работает в
веб-сервисе (web.py), пока режим ref_mode = lock (метка в REF_CTRL — её видно и
из awgctl). Этапы:

  cal  — крутизна Vc (kv: доля частоты на единицу Vc): шаг Vc на 0.1 и замер.
         Если частота почти не меняется — Vc не подключён (novc), петля ждёт
         смены режима. kv запоминается (snapshot), следующий раз этап пропускается;
  fll  — по частоте: Vc -= 0.7·ошибка/kv, до |ошибка| < 300 ppb три окна подряд;
  pll  — по фазе: ПИ, собственная частота 2π·ref_bw, ζ = 0.707; уставка фазы —
         фаза в момент входа, медленно (50 нс/с) уводится к середине окна
         детектора (±12.5 мкс), чтобы не подойти к перескоку;
  locked — |фаза − уставка| < 20 нс 20 окон подряд;
  noref / holdover — опоры нет: Vc не трогаем (holdover — если до этого была
         подстройка).

Фазовый детектор квантован тактом 8.14 нс: в захвате фаза гуляет в пределах
такта, частота — в среднем точная (дрейф фазы ноль).
"""
import math
import threading
import time

from awg import R_REF_BW, R_REF_CTRL, R_REF_DAC, REF_DIV, REF_MODES, REF_TICK


class RefLoop(threading.Thread):
    CAL_STEP = 0.1
    FLL_GAIN = 0.7
    FLL_EXIT = 300e-9
    PLL_EXIT_TICKS = 1200          # из ±1536
    LOCK_S = 20e-9
    LOCK_N = 20
    KV_MIN = 0.3e-6                # < 0.3 ppm на весь диапазон Vc — Vc не действует
    SLEW = 50e-9                   # уход уставки к 0, с/с
    FERR_MAX = 1e-3                # больше — это не 10 МГц

    def __init__(self, awg, poll=0.02):
        super().__init__(daemon=True, name="refloop")
        self.a, self.poll = awg, poll
        self.st, self.msg, self.phase_ns = "off", "", None
        self.last_seq = None
        self.last_t = time.monotonic()
        self.was_locked = False
        self._reset()
        awg.ref_loop = self

    def _reset(self):
        self.stage = "fll"
        self.skip = 1            # первое окно могло начаться до смены условий
        self.good = 0
        self.cal = None
        self.integ = None
        self.target = 0.0
        self.dead = False

    def status(self):
        return {"ref_loop": self.st, "ref_phase_ns": self.phase_ns,
                "ref_locked": self.st == "locked", "ref_msg": self.msg}

    def run(self):
        while True:
            time.sleep(self.poll)
            try:
                self.step()
            except Exception as e:      # noqa: BLE001 — петля не должна умирать
                self.msg = "%s: %s" % (type(e).__name__, e)
                time.sleep(1.0)

    # ---- один шаг: новое окно измерителя ---------------------------------------
    def _mode(self):
        c = self.a.regs.read(R_REF_CTRL)
        tag = c >> 2 & 0x3F
        return REF_MODES[tag] if c & 1 and 0 < tag < len(REF_MODES) else "off"

    def _u(self):
        return (self.a.regs.read(R_REF_DAC) & 0xFF_FFFF) / 2**24

    RAIL_MSG = "Vc у края диапазона — генератор не дотягивается до опоры"

    def _write(self, u, track=True):
        """Записать Vc; track — следить за упором в край (FLL/PLL)."""
        want = u
        u = min(max(u, 0.0), 1.0 - 2**-24)
        with self.a.lock:
            self.a.ref_dac_write(u)
        if track:
            self.msg = self.RAIL_MSG if (want <= 1e-3 or want >= 1 - 1e-3) else ""
        return u

    STALL = 0.5                    # с без нового окна — опоры нет (окна идут по её тикам)

    def step(self, now=None):
        now = time.monotonic() if now is None else now
        m = self.a.ref_measure()
        if not m or m["seq"] == self.last_seq:
            if now - self.last_t > self.STALL:
                mode = self._mode()
                if mode == "lock":
                    if self.st not in ("noref", "holdover", "novc"):
                        self._reset()
                    if not self.dead:
                        self.st = "holdover" if self.was_locked else "noref"
                else:
                    self.st, self.was_locked = mode, False
                self.msg, self.phase_ns = ("", None) if not self.dead else (self.msg, None)
            return False
        self.last_seq, self.last_t = m["seq"], now
        mode = self._mode()
        if mode != "lock":
            self._reset()
            self.st, self.msg, self.phase_ns = mode, "", None
            self.was_locked = False
            return True
        if self.dead:
            return True
        nom = REF_DIV * m["gate"]
        ferr = (m["nclk"] - nom) / nom                   # + — такт быстрее опоры
        if not m["ok"] or abs(ferr) > self.FERR_MAX:
            self.st = "holdover" if self.was_locked else "noref"
            self.msg, self.phase_ns = "", None
            self._reset()                    # Vc не трогаем; kv остаётся
            return True
        if self.skip:
            self.skip -= 1
            return True
        u = self._u()
        T = m["gate"] / REF_TICK
        fs = REF_DIV * REF_TICK
        ph = m["phsum"] / m["gate"] / fs                 # средняя фаза, с

        kv = self.a.ref_kv
        if kv is None:                                   # крутизна Vc
            self.st = "cal"
            if self.cal is None:
                self.cal = (u, ferr)
                self._write(u + self.CAL_STEP if u < 0.8 else u - self.CAL_STEP, False)
                self.skip = 1
                return True
            u0, f0 = self.cal
            self.cal = None
            kv = (ferr - f0) / (u - u0)
            if abs(kv) < self.KV_MIN:
                self._write(u0, False)
                self.st, self.dead = "novc", True
                self.msg = "Vc не влияет на частоту — фильтр к Vc не подключён?"
                return True
            self.a.ref_kv = kv
            self.msg = ""
            self.skip = 1
            return True

        if self.stage == "fll":
            self.st, self.phase_ns = "fll", None
            self.good = self.good + 1 if abs(ferr) < self.FLL_EXIT else 0
            if self.good >= 3:
                self.stage, self.good = "pll", 0
                self.integ, self.target = u, ph
                return True
            self._write(u - self.FLL_GAIN * ferr / kv)
            self.skip = 1
            return True

        # PLL
        if abs(ph) * fs > self.PLL_EXIT_TICKS:
            self.stage, self.good = "fll", 0
            return True
        bw = (self.a.regs.read(R_REF_BW) / 1000.0) or 0.1
        wn = 2 * math.pi * bw
        kp, ki = 2 * 0.707 * wn / kv, wn * wn / kv
        d = self.SLEW * T
        self.target -= max(-d, min(d, self.target))
        err = ph - self.target
        self.integ = min(max(self.integ - ki * err * T, 0.0), 1.0)
        self._write(self.integ - kp * err)
        self.good = self.good + 1 if abs(err) < self.LOCK_S else 0
        self.st = "locked" if self.good >= self.LOCK_N else "pll"
        if self.st == "locked":
            self.was_locked = True
        self.phase_ns = err * 1e9
        return True
