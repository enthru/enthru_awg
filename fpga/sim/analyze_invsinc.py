#!/usr/bin/env python3
"""Checking invsinc_fir on the tb_invsinc files (is_<name>.txt: x y).

  delta - delta coefficients: y[n] = x[n - 16] bit for bit.
  tones - working coefficients (invsinc_coef.mem): y matches the integer
          model bit for bit; gain at the tone frequencies = H(f) of the model.
  sq    - a +/-32767 square at fs/2 (filter gain > 1 there): the output saturates
          to +/-32767, does not wrap, matches the model.
"""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../sw/awg"))
import invsinc  # noqa: E402

LAT = 15   # center tap: y[n] <- x[n-15] (as written by the tb)
fail = False


def report(name, ok, msg):
    global fail
    fail |= not ok
    print("%-6s %s  %s" % (name, msg, "ok" if ok else "FAIL"))


def load(n):
    a = np.loadtxt("is_%s.txt" % n, dtype=np.int64)
    return a[:, 0], a[:, 1], a[:, 2]


def model(x, c):
    y = np.zeros(len(x), dtype=np.int64)
    for n in range(24, len(x)):
        d = [x[n - 7 - i] for i in range(17)]     # d[i] - delay line + pipeline
        acc = sum(c[k] * (d[k] + d[16 - k]) for k in range(8)) + c[8] * d[8] + 32768
        y[n] = max(-32767, min(32767, acc >> 16))
    return y


c = [int(l, 16) for l in open("invsinc_coef.mem")]
c = [v - (1 << 18) if v & (1 << 17) else v for v in c]

x, y, _ = load("delta")
ok = np.array_equal(y[LAT + 30:], x[30:-LAT])
report("delta", ok, "y[n] = x[n-%d]: %s" % (LAT, "exact" if ok else "mismatch"))

x, y, cl = load("dfull")
ok = np.array_equal(y[LAT + 30:], x[30:-LAT]) and cl[LAT + 30:].sum() == 0
report("dfull", ok, "δ at ±32767: %s, clip %d" % ("exact" if np.array_equal(y[LAT + 30:], x[30:-LAT]) else "mismatch",
                                                cl[LAT + 30:].sum()))

x, y, _ = load("tones")
ym = model(x, c)
sl = slice(64, None)
d = np.abs(ym[sl] - y[sl]).max()
# gain per tone: projection onto sine/cosine
gains = []
for f in (0.013, 0.211, 0.377, 0.444):
    n = np.arange(len(x))[sl]
    def amp(v, lag=0):
        e = np.exp(-2j * np.pi * f * (n - lag))
        return abs((v[sl] * e).mean()) * 2
    gains.append(amp(y, LAT) / amp(x))
exp = [invsinc.response(c, f) for f in (0.013, 0.211, 0.377, 0.444)]
gerr = max(abs(20 * np.log10(a / b)) for a, b in zip(gains, exp))
report("tones", d == 0 and gerr < 0.05,
       "model diff %d LSB, gain vs H(f) max %.3f dB (gains %s)" % (d, gerr, " ".join("%.3f" % g for g in gains)))

x, y, cl = load("sq")
ym = model(x, c)
d = np.abs(ym[64:] - y[64:]).max()
report("sq", d == 0 and np.abs(y).max() == 32767 and (np.abs(y) == 32767).sum() > 10 and cl.sum() > 10,
       "model diff %d, peak %d, saturated %d samples" % (d, np.abs(y).max(), (np.abs(y) == 32767).sum()))

print("FAIL" if fail else "PASS")
sys.exit(1 if fail else 0)
