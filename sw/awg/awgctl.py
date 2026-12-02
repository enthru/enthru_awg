#!/usr/bin/env python3
"""Управление AWG из командной строки.

  sudo ./awgctl.py                         состояние
  sudo ./awgctl.py set freq=10e6 wave=sine ampl=0.5
  sudo ./awgctl.py on | off | reset | clock
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from awg import Awg, AwgError  # noqa: E402


def show(st):
    for k in ("enabled", "wave", "freq", "ampl", "offset", "duty", "phase", "clip",
              "fs", "version"):
        print("%-8s %s" % (k, st[k]))


def main(argv):
    sim = "--sim" in argv
    argv = [x for x in argv if x != "--sim"]
    awg = Awg(sim=sim)
    cmd = argv[0] if argv else "state"
    if cmd == "set":
        kv = dict(x.split("=", 1) for x in argv[1:])
        awg.set(**{k: (v if k == "wave" else float(v)) for k, v in kv.items()})
    elif cmd in ("on", "off"):
        awg.enable(cmd == "on")
    elif cmd == "reset":
        awg.phase_reset()
    elif cmd == "clock":
        m = awg.measure_clock(2.0)
        print("clk %.1f Hz (%+.2f ppm)" % (m["freq"], m["ppm"]))
        return
    elif cmd != "state":
        sys.exit(__doc__)
    show(awg.state())


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except AwgError as e:
        sys.exit("AWG: %s" % e)
