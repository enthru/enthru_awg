#!/usr/bin/env python3
"""Управление AWG из командной строки.

  sudo ./awgctl.py                         состояние
  sudo ./awgctl.py set freq=10e6 wave=sine ampl=0.5
  sudo ./awgctl.py set mod=fm mod_shape=sine mod_freq=1e3 fm_dev=5e3
  sudo ./awgctl.py set freq=1e3 mod=pwm pwm_min=0 pwm_max=1 mod_shape=triangle mod_freq=0.5
  sudo ./awgctl.py set mod=fsk fsk_freq=10.001e6 mod_freq=100 key_src=prbs
  sudo ./awgctl.py set sweep=log swp_start=100 swp_stop=10e6 swp_time=2
  sudo ./awgctl.py set sweep=lin swp_single=1 ...; sudo ./awgctl.py trig
  sudo ./awgctl.py set wave=twotone tt_center=7.1e6 tt_spacing=1e3 ampl=0.9
  sudo ./awgctl.py set burst=ncyc bst_cycles=5 trig_src=timer trig_period=1e-3 sync_src=burst
  sudo ./awgctl.py att 10.5                аттенюатор PE4302, дБ
  sudo ./awgctl.py set level=-23.7         итоговый уровень: аттенюатор + ЦАП
  sudo ./awgctl.py on | off | reset | trig | burst | stop | clock
      (trig — запуск свипа SWP_TRIG, burst — общий триггер, stop — стоп пачки)
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from awg import Awg, AwgError  # noqa: E402


def show(st):
    for k in ("enabled", "wave", "freq", "ampl", "offset", "duty", "phase", "atten", "level", "clip",
              "fs", "version"):
        print("%-8s %s" % (k, st[k]))
    keys = {"am": ("am_depth", "am_dsbsc"), "fm": ("fm_dev",), "pm": ("pm_dev",),
            "fsk": ("fsk_freq", "key_src"), "psk": ("psk_phase", "key_src"),
            "pwm": ("pwm_min", "pwm_max")}.get(st["mod"])
    if keys:
        shape = () if st["mod"] in ("fsk", "psk") else ("mod_shape",)
        for k in ("mod",) + shape + ("mod_freq",) + keys:
            print("%-8s %s" % (k, st[k]))
    else:
        print("%-8s off" % "mod")
    if st["wave"] == "twotone":
        for k in ("tt_center", "tt_spacing", "tt_balance", "tt_phase", "tt_f1", "tt_f2",
                  "tt_imd3", "tt_level1", "tt_level2", "tt_pep"):
            print("%-14s %s" % (k, st[k]))
    if st["burst"] != "off" or st["sync_src"] != "off":
        for k in ("burst", "bst_cycles", "trig_src", "trig_edge", "trig_period",
                  "trig_delay", "sync_src", "sync_inv", "bst_running", "trig_count",
                  "trig_ext_level"):
            print("%-14s %s" % (k, st[k]))
    if st["sweep"] != "off":
        for k in ("sweep", "swp_start", "swp_stop", "swp_time", "swp_return",
                  "swp_hold_stop", "swp_hold_start", "swp_single", "swp_marker",
                  "swp_running", "swp_freq"):
            print("%-14s %s" % (k, st[k]))


def conv(k, v):
    if k in ("wave", "mod", "mod_shape", "key_src", "sweep", "burst", "trig_src",
             "trig_edge", "sync_src"):
        return v
    if k in ("am_dsbsc", "bandlimit", "swp_single", "sync_inv", "level_auto"):
        return v.lower() in ("1", "true", "on", "yes")
    if k == "bst_cycles":
        return int(v)
    return float(v)


def main(argv):
    sim = "--sim" in argv
    argv = [x for x in argv if x != "--sim"]
    awg = Awg(sim=sim)
    cmd = argv[0] if argv else "state"
    if cmd == "set":
        kv = dict(x.split("=", 1) for x in argv[1:])
        awg.set(**{k: conv(k, v) for k, v in kv.items()})
    elif cmd in ("on", "off"):
        awg.enable(cmd == "on")
    elif cmd == "reset":
        awg.phase_reset()
    elif cmd == "att":
        awg.set_atten(float(argv[1]))
    elif cmd == "trig":
        awg.sweep_trigger()
    elif cmd == "burst":
        awg.trigger()
    elif cmd == "stop":
        awg.burst_stop()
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
