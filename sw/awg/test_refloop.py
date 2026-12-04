#!/usr/bin/env python3
"""Checking refloop.RefLoop on a model: a VCXO with slope kv, an initial offset
and drift, an RC filter on Vc, the PL phase detector with clock quantization.
  python3 sw/awg/test_refloop.py
"""
import math
import os
import random
import sys
import threading

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from awg import R_REF_BW, R_REF_CTRL, R_REF_DAC, REF_DIV, REF_TICK  # noqa: E402
import refloop  # noqa: E402

FS = REF_DIV * REF_TICK
fails = 0


def check(name, ok, info=""):
    global fails
    fails += not ok
    print("%s %-42s %s" % ("ok " if ok else "BAD", name, info))


class Plant:
    """Registers + model. window() - one meter window."""

    def __init__(self, kv=80e-6, off=-25e-6, gate=4000, drift=2e-11, seed=1):
        self.kv, self.off, self.gate, self.drift = kv, off, gate, drift
        self.r = {R_REF_CTRL: 1 | 2 << 2, R_REF_DAC: 0x80_0000, R_REF_BW: 100}
        self.vc = 0.5                     # voltage after the RC (fraction)
        self.ph = 3e-6                    # clock phase relative to the reference, s
        self.carry = 0.0
        self.seq = 0
        self.ref_ok = True
        self.lock = threading.Lock()
        self.ref_kv = None
        self.ref_loop = None
        self.regs = self
        self.rng = random.Random(seed)
        self.m = None
        self.delta_log = []

    def read(self, off):
        return self.r[off]

    def write(self, off, v):
        self.r[off] = v

    def ref_dac_write(self, u):
        self.r[R_REF_DAC] = int(u * 2**24)

    def ref_measure(self):
        return self.m

    def window(self):
        T = self.gate / REF_TICK
        u = self.r[R_REF_DAC] / 2**24
        a = math.exp(-T / 0.01)           # RC: tau ~ 10 ms (two 1k*10uF sections, roughly)
        self.vc = u + (self.vc - u) * a
        self.off += self.rng.gauss(0, self.drift)
        d = self.off + self.kv * (self.vc - 0.5)
        self.delta_log.append(d)
        k = np.arange(self.gate)
        phk = self.ph + d * k / REF_TICK + np.array([self.rng.gauss(0, 30e-12) for _ in range(8)]).mean()
        cnt = np.floor(phk * FS) % REF_DIV                      # clock modulo 3072 at the tick
        e = cnt - 1536
        n = REF_DIV * self.gate * (1 + d) + self.carry
        nclk = int(n)
        self.carry = n - nclk
        self.ph = (self.ph + d * T) % (REF_DIV / FS)
        self.seq = (self.seq + 1) & 0xFFFF
        self.m = {"seq": self.seq, "ok": self.ref_ok, "gate": self.gate,
                  "nclk": nclk if self.ref_ok else 0, "phsum": int(e.sum())}
        return self.m


def run(p, lp, n):
    sts = []
    for _ in range(n):
        p.window()
        lp.step(now=0.0)
        sts.append(lp.st)
    return sts


# 1) acquisition from scratch: kv calibration -> FLL -> PLL -> locked
p = Plant()
lp = refloop.RefLoop(p)
sts = run(p, lp, 1200)                 # 2 minutes
first = sts.index("locked") if "locked" in sts else -1
kvr = p.ref_kv / p.kv if p.ref_kv else 0
check("kv calibrated", 0.8 < kvr < 1.2, "kv %.3g (true %.3g)" % (p.ref_kv or 0, p.kv))
check("locked", sts[-1] == "locked", "first at window %d (%.1f s), path %s" % (
    first, first * 0.1, "->".join(dict.fromkeys(sts))))
dl = np.array(p.delta_log[-600:])
check("mean freq error last 60 s < 1 ppb", abs(dl.mean()) < 1e-9, "%.3g ppb" % (dl.mean() * 1e9))
check("phase within ±30 ns", lp.phase_ns is not None and abs(lp.phase_ns) < 30, "%.2f ns" % (lp.phase_ns or 0))

# 1b) the oscillator cannot reach: Vc hits the end of the range, a message
p2 = Plant(off=-60e-6)
lp2 = refloop.RefLoop(p2)
run(p2, lp2, 300)
check("rail reported", "края" in lp2.msg and lp2.st != "locked", "%s: %s" % (lp2.st, lp2.msg))

# 2) reference lost - holdover, Vc unchanged; back - acquisition again
u0 = p.r[R_REF_DAC]
p.ref_ok = False
sts = run(p, lp, 20)
check("holdover", sts[-1] == "holdover" and p.r[R_REF_DAC] == u0, sts[-1])
p.ref_ok = True
sts = run(p, lp, 400)
check("relock after ref return", sts[-1] == "locked", "->".join(dict.fromkeys(sts)))

# 3) mode off: the loop does not touch Vc
p.r[R_REF_CTRL] = 0
u0 = p.r[R_REF_DAC]
sts = run(p, lp, 10)
check("mode off", sts[-1] == "off" and p.r[R_REF_DAC] == u0, sts[-1])

# 4) Vc not connected (kv = 0) - novc, no oscillation
p = Plant(kv=0.0)
lp = refloop.RefLoop(p)
sts = run(p, lp, 50)
check("no Vc -> novc", sts[-1] == "novc" and p.ref_kv is None, "%s, Vc %.3f" % (sts[-1], p.r[R_REF_DAC] / 2**24))

# 5) negative slope and 0.5 Hz bandwidth
p = Plant(kv=-60e-6, off=20e-6, seed=3)
p.r[R_REF_BW] = 500
lp = refloop.RefLoop(p)
sts = run(p, lp, 800)
check("negative kv, bw 0.5 Hz locks", sts[-1] == "locked", "->".join(dict.fromkeys(sts)))

# 6) no windows (no reference at all) - after 0.5 s "no reference", Vc is left alone
p = Plant()
lp = refloop.RefLoop(p)
p.window(); lp.step(now=0.0)
u0 = p.r[R_REF_DAC]
lp.step(now=0.3)
st1 = lp.st
lp.step(now=1.0)
check("no windows -> noref", st1 != "noref" and lp.st == "noref" and p.r[R_REF_DAC] == u0, "%s -> %s" % (st1, lp.st))

print("\n%s" % ("ВСЁ OK" if not fails else "ОШИБОК: %d" % fails))
sys.exit(1 if fails else 0)
