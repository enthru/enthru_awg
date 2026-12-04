"""Tuning the 122.88 MHz VCXO to a 10 MHz reference - a software loop.

The PL (ref_unit) reports once per window (REF_GATE ticks of 40 kHz, 0.1 s by default) the
number of clocks per window and the sum of phases; the loop here writes Vc (REF_DAC). It runs in
the web service (web.py) while ref_mode = lock (a tag in REF_CTRL - visible
from awgctl too). Stages:

  cal  - Vc slope (kv: fraction of frequency per unit of Vc): a 0.1 Vc step and a measurement.
         If the frequency barely changes, Vc is not connected (novc), the loop waits for
         a mode change. kv is remembered (snapshot), next time the stage is skipped;
  fll  - by frequency: Vc -= 0.7*error/kv, until |error| < 300 ppb for three windows in a row;
  pll  - by phase: PI, natural frequency 2*pi*ref_bw, zeta = 0.707; the phase setpoint is
         the phase at entry, slowly (50 ns/s) moved to the middle of the detector
         window (+/-12.5 us), so as not to approach a wrap;
  locked - |phase - setpoint| < 20 ns for 20 windows in a row;
  noref / holdover - no reference: Vc is left alone (holdover - if there was
         tracking before).

The phase detector is quantized by the 8.14 ns clock: when locked the phase wanders within
a clock, the frequency is exact on average (zero phase drift).
"""
import math
import threading
import time

from awg import R_REF_BW, R_REF_CTRL, R_REF_DAC, REF_DIV, REF_MODES, REF_TICK


class RefLoop(threading.Thread):
    CAL_STEP = 0.1
    FLL_GAIN = 0.7
    FLL_EXIT = 300e-9
    PLL_EXIT_TICKS = 1200          # from +/-1536
    LOCK_S = 20e-9
    LOCK_N = 20
    KV_MIN = 0.3e-6                # < 0.3 ppm over the whole Vc range - Vc has no effect
    SLEW = 50e-9                   # drift of the setpoint to 0, s/s
    FERR_MAX = 1e-3                # more than that is not 10 MHz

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
        self.skip = 1            # the first window may have started before the conditions changed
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
            except Exception as e:      # noqa: BLE001 - the loop must not die
                self.msg = "%s: %s" % (type(e).__name__, e)
                time.sleep(1.0)

    # ---- one step: a new meter window -------------------------------------------
    def _mode(self):
        c = self.a.regs.read(R_REF_CTRL)
        tag = c >> 2 & 0x3F
        return REF_MODES[tag] if c & 1 and 0 < tag < len(REF_MODES) else "off"

    def _u(self):
        return (self.a.regs.read(R_REF_DAC) & 0xFF_FFFF) / 2**24

    RAIL_MSG = "Vc у края диапазона — генератор не дотягивается до опоры"

    def _write(self, u, track=True):
        """Write Vc; track - watch for hitting the end of the range (FLL/PLL)."""
        want = u
        u = min(max(u, 0.0), 1.0 - 2**-24)
        with self.a.lock:
            self.a.ref_dac_write(u)
        if track:
            self.msg = self.RAIL_MSG if (want <= 1e-3 or want >= 1 - 1e-3) else ""
        return u

    STALL = 0.5                    # s without a new window - no reference (windows follow its ticks)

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
        ferr = (m["nclk"] - nom) / nom                   # + means the clock is faster than the reference
        if not m["ok"] or abs(ferr) > self.FERR_MAX:
            self.st = "holdover" if self.was_locked else "noref"
            self.msg, self.phase_ns = "", None
            self._reset()                    # leave Vc alone; kv stays
            return True
        if self.skip:
            self.skip -= 1
            return True
        u = self._u()
        T = m["gate"] / REF_TICK
        fs = REF_DIV * REF_TICK
        ph = m["phsum"] / m["gate"] / fs                 # average phase, s

        kv = self.a.ref_kv
        if kv is None:                                   # Vc slope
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
