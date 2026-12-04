#!/usr/bin/env python3
"""2^x table for exp2 in sweep_gen.sv (logarithmic sweep).

1024 rows, i = 0..1023: T(i) = round(2^(i/1024) * 2^35) (1.35, 36 bits),
D(i) = T(i+1) - T(i) (26 bits). A row is 62 bits {D, T} in hex.
Linear interpolation between nodes: error <= (ln2/1024)^2/8 ~ 6e-8.
"""
import os

N, FB = 1024, 35


def t(i):
    return round(2 ** (i / N) * 2 ** FB)


out = os.path.join(os.path.dirname(__file__), "..", "rtl", "exp2_table_1024.mem")
dmax = 0
with open(out, "w") as f:
    for i in range(N):
        d = t(i + 1) - t(i)
        dmax = max(dmax, d)
        assert t(i) < 1 << 36 and d < 1 << 26
        f.write("%016x\n" % (d << 36 | t(i)))
print("written %s, D max = %d (%.1f bit)" % (out, dmax, dmax.bit_length()))
