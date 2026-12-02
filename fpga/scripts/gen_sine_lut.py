#!/usr/bin/env python3
"""Генерирует таблицу синуса для bring-up NCO: N точек, знаковые 14 бит, hex."""
import math
import sys

N = 4096
AMP = 8191  # 2^13 - 1, без клипа
out = sys.argv[1] if len(sys.argv) > 1 else "fpga/rtl/sine_lut_4096x14.mem"

with open(out, "w") as f:
    for i in range(N):
        v = round(AMP * math.sin(2 * math.pi * i / N))
        f.write("%04x\n" % (v & 0x3FFF))
