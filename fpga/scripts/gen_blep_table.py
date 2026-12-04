#!/usr/bin/env python3
"""BLEP correction table for wave_blep.sv.

Kernel: sinc with cutoff FC (fraction of fs), Blackman window, half-width of W samples.
step_bl(d) - band-limited step (integral of the kernel), d in samples.
T(d) = round(2*A*(1 - step_bl(d))), d = 0 .. W with step 1/RES, A - waveform
amplitude in BLEP mode. Correction to the naive waveform for a discontinuity of height +/-2A:
a past discontinuity at distance d: -sign*T(d); a future one: +sign*T(d).
"""
import math
import os

W, RES, FC, A = 4, 64, 0.35, 28000
N = W * RES
SUB = 256  # integration: substeps per 1/RES

def kernel(t):
    w = 0.42 + 0.5 * math.cos(math.pi * t / W) + 0.08 * math.cos(2 * math.pi * t / W)
    x = 2 * FC * t
    s = 1.0 if x == 0 else math.sin(math.pi * x) / (math.pi * x)
    return 2 * FC * s * w

dt = 1.0 / (RES * SUB)
ts = [-W + (i + 0.5) * dt for i in range(2 * W * RES * SUB)]
ks = [kernel(t) for t in ts]
norm = sum(ks) * dt
step, acc = {}, 0.0
for i, k in enumerate(ks):
    acc += k * dt / norm
    j = i + 1
    if j % SUB == 0:
        step[j // SUB - W * RES] = acc   # value at the point t = j*dt - W

out = os.path.join(os.path.dirname(__file__), "..", "rtl", "blep_table_256.mem")
with open(out, "w") as f:
    for i in range(N):
        v = round(2 * A * (1.0 - step[i]))
        f.write("%04x\n" % (v & 0xFFFF))
print("T(0)=%d T(1)=%d T(2)=%d min=%d" % (
    round(2*A*(1-step[0])), round(2*A*(1-step[RES])), round(2*A*(1-step[2*RES])),
    min(round(2*A*(1-step[i])) for i in range(N))))
