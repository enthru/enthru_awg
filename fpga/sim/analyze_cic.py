#!/usr/bin/env python3
"""Checking arb_cic on the tb_cic files: output bit for bit against the exact model
cicresamp.cic_model (with a search for the constant pipeline delay)."""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../sw/awg"))
import cicresamp  # noqa: E402

fail = False
lags = set()
for line in open("cic_cases.txt"):
    name, k = line.split()
    k = int(k)
    x = np.loadtxt("cic_%s_x.txt" % name, dtype=np.int64, ndmin=2)
    y = np.loadtxt("cic_%s_y.txt" % name, dtype=np.int64, ndmin=2)
    ok, lag = False, None
    for ch in (0, 1):
        m = cicresamp.cic_model(x[:, ch], k)
        n = min(m.size, y.shape[0]) - 64
        for L in range(0, 64):
            if np.array_equal(y[L:L + n, ch], m[:n]) and not np.any(y[:L, ch]):
                lag = L if ch == 0 else lag
                ok = (ch == 0) or (L == lag)
                break
        else:
            ok = False
        if not ok:
            break
    lags.add(lag)
    fail |= not ok
    print("%-5s k=%-2d inputs %6d  lag %s  %s" % (name, k, x.shape[0], lag, "ok" if ok else "FAIL"))
if len(lags) != 1:
    print("lag differs between k: %s" % sorted(lags, key=str))
    fail = True
print("FAIL" if fail else "PASS")
