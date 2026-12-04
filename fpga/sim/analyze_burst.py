#!/usr/bin/env python3
"""Checking burst on the tb_burst files (bst_<name>.txt).

The carrier is a cosine with a 64-sample period (14 bits, +/-8191). A packet is a section
matching the cosine from phase 0 (+/-2 LSB), preceded by silence (0).
The packet length must be a multiple of the period (it ends exactly at a phase crossing).
"""
import math
import sys

P = 64
REF = [round(8191 * math.cos(2 * math.pi * k / P)) for k in range(P)]
fail = False


def bursts(name):
    with open("bst_%s.txt" % name) as f:
        rows = [list(map(int, l.split())) for l in f if l.strip()]
    y = [r[0] for r in rows]
    out, i = [], 1
    while i < len(y):
        if y[i] > 8000 and y[i - 1] == 0:
            k = 0
            while i + k < len(y) and abs(y[i + k] - REF[k % P]) <= 2:
                k += 1
            out.append((i, k))
            i += k
        else:
            if y[i] != 0 and (not out or i >= out[-1][0] + out[-1][1]):
                out.append((i, -1))    # garbage outside the packet
                break
            i += 1
    return out, rows


def check(name, ok, msg):
    global fail
    fail |= not ok
    print("%-6s %s  %s" % (name, "ok  " if ok else "FAIL", msg))


b, _ = bursts("n3")
check("n3", len(b) == 2 and all(L == 3 * P for _, L in b) and b[1][0] - b[0][0] == 402,
      "bursts %s (exp 2 × 192, spacing 402)" % b)

b, _ = bursts("timer")
sp = {b[j + 1][0] - b[j][0] for j in range(len(b) - 1)}
check("timer", len(b) >= 4 and all(L == 2 * P for _, L in b) and sp == {1000},
      "%d bursts × %s, spacing %s" % (len(b), {L for _, L in b}, sp))

b, rows = bursts("gated")
rise = next(i for i, r in enumerate(rows) if r[1])
check("gated", len(b) == 1 and b[0][1] == 5 * P and 5 <= b[0][0] - rise <= 45,
      "bursts %s, gate 1 at %d for 300 (exp 320 = 5 periods), latency %d"
      % (b, rise, b[0][0] - rise if b else -1))

b, _ = bursts("inf")
check("inf", len(b) == 1 and b[0][1] % P == 0 and 500 <= b[0][1] < 600,
      "bursts %s (stop after ~500, ends on period)" % b)

b, _ = bursts("ext")
check("ext", len(b) == 3 and all(L == P for _, L in b),
      "bursts %s (4 falls, 2nd within burst -> 3)" % b)

print("FAIL" if fail else "PASS")
sys.exit(1 if fail else 0)
