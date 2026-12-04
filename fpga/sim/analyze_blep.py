#!/usr/bin/env python3
"""Spectral analysis of the tb_wave_blep samples.

For each file: the fundamental, the largest component in the band
0..0.35*fs that is NOT a harmonic of the fundamental (i.e. aliasing), dBc.
PASS criterion: for *_bl files aliasing <= -50 dBc and no saturation;
for *_raw - just printed (for comparison).
"""
import sys

import numpy as np

FS = 122.88e6
BAND = 0.35
LIMIT_DBC = -50.0
names = {"sq_raw": 5.1234e6, "sq_bl": 5.1234e6, "sq30_bl": 5.1234e6,
         "saw_raw": 5.1234e6, "saw_bl": 5.1234e6, "sq_bl_hi": 17.777e6}
fail = False

for n, fexp in names.items():
    y = np.loadtxt("blep_%s.txt" % n)
    N = len(y)
    w = np.blackman(N)
    Y = np.abs(np.fft.rfft((y - y.mean()) * w))
    f = np.fft.rfftfreq(N, 1 / FS)
    k0 = np.argmax(Y)
    f0 = f[k0]
    ref = Y[k0]
    mask = f <= BAND * FS
    guard = 6  # bins around the harmonics (Blackman window)
    for h in range(1, int(FS / 2 / f0) + 2):
        kh = int(round(h * f0 / (FS / N)))
        mask[max(0, kh - guard):kh + guard + 1] = False
    mask[:guard] = False
    alias = 20 * np.log10(Y[mask].max() / ref)
    peak = np.abs(y).max()
    freq_ok = abs(f0 - fexp) < 2 * FS / N
    ok = freq_ok
    if n.endswith("_bl") or "_bl_" in n:
        ok = ok and alias <= LIMIT_DBC and peak < 32767
    fail |= not ok
    print("%-9s f0=%8.4f MHz  alias=%6.1f dBc  peak=%5d  %s"
          % (n, f0 / 1e6, alias, peak, "ok" if ok else "FAIL"))

print("FAIL" if fail else "PASS")
sys.exit(1 if fail else 0)
