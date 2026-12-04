#!/usr/bin/env python3
"""Generates sine tables (full period, signed, hex) for the PL.

  sine_lut_4096x14.mem - bring-up NCO, 14 bits
  sine_lut_4096x18.mem - DDS with Taylor correction, 18 bits
"""
import math
import os

N = 4096
here = os.path.join(os.path.dirname(__file__), "..", "rtl")

for bits, digits in ((14, 4), (18, 5)):
    amp = (1 << (bits - 1)) - 1
    mask = (1 << bits) - 1
    with open(os.path.join(here, "sine_lut_4096x%d.mem" % bits), "w") as f:
        for i in range(N):
            v = round(amp * math.sin(2 * math.pi * i / N))
            f.write("%0*x\n" % (digits, v & mask))
