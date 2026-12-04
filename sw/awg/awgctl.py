#!/usr/bin/env python3
"""AWG command-line control. Help text: DOC_RU / DOC_EN below (printed by usage)."""
import os
import sys

DOC_RU = """Управление AWG из командной строки.

  sudo ./awgctl.py                         состояние
  sudo ./awgctl.py set freq=10e6 wave=sine ampl=0.5
  sudo ./awgctl.py set mod=fm mod_shape=sine mod_freq=1e3 fm_dev=5e3
  sudo ./awgctl.py set freq=1e3 mod=pwm pwm_min=0 pwm_max=1 mod_shape=triangle mod_freq=0.5
  sudo ./awgctl.py set mod=fsk fsk_freq=10.001e6 mod_freq=100 key_src=prbs
  sudo ./awgctl.py set sweep=log swp_start=100 swp_stop=10e6 swp_time=2
  sudo ./awgctl.py set sweep=lin swp_single=1 ...; sudo ./awgctl.py trig
  sudo ./awgctl.py set wave=twotone tt_center=7.1e6 tt_spacing=1e3 ampl=0.9
  sudo ./awgctl.py set wave=multitone mt_comb=1e6,100e3,8,schroeder mt_norm=peak
      гребёнка: начало,шаг,число[,zero|schroeder|random[,уровень дБ]]
  sudo ./awgctl.py set mt3=2.5e6,-6,90 mt8=off   тон N: частота[,уровень дБ[,фаза °]] / off
  sudo ./awgctl.py set burst=ncyc bst_cycles=5 trig_src=timer trig_period=1e-3 sync_src=burst
  sudo ./awgctl.py att 10.5                аттенюатор PE4302, дБ
  sudo ./awgctl.py set level=-23.7         итоговый уровень: аттенюатор + ЦАП
  sudo ./awgctl.py set invsinc=1 invsinc_fmax=49e6   inv-sinc: ровная АЧХ до 49 МГц
  sudo ./awgctl.py set ref_mode=off|manual|lock ref_vc=0.5 ref_bw=0.1
      опора 10 МГц (v3.13+): off — вывод Vc в Z, manual — Vc = ref_vc·3.3 В,
      lock — подстройка по опоре (петля работает в веб-сервисе)
  sudo ./awgctl.py set ch2_on=1 ch2_mode=track ch2_phase=90 ch2_wave=sine ch2_level=-6
      второй канал (v3.14+): ch2_mode — dds (свой DDS, ch2_freq) / track (фаза CH1
      + ch2_phase) / copy (форма CH1, ch2_ampl<0 — инверсия) / arb (Q пар Arb, CH1 — I);
      ch2_wave sine|square|triangle|saw|noise|dc, ch2_ampl, ch2_offset, ch2_duty;
      свои модуляция/свип/бурст — те же ключи с ch2_: ch2_mod=fm ch2_fm_dev=1e3,
      ch2_sweep=lin ch2_swp_start=..., ch2_burst=ncyc ch2_bst_cycles=5; ch2_copy=1 — CH1 -> CH2
  sudo ./awgctl.py set route_ch1=dac1|dac2 combine=0|1
      разъём CH1 (dac1 — через PE4302, dac2 — без него, DC); combine — на разъёме CH1 сумма CH1+CH2
  sudo ./awgctl.py set ch2_fcouple=off|ratio|offset ch2_fratio=2 ch2_foffset=1e3 ch2_acouple=1
      связки: частота CH2 = f1·ratio / f1 + offset, амплитуда и смещение CH2 = CH1
  sudo ./awgctl.py on | off | reset | trig | burst | stop | clock
      (trig — запуск свипа SWP_TRIG, burst — общий триггер, stop — стоп пачки)

Arb (SigMF, WAV, raw .cu8/.cs8/.cs16/.cf32/.cfile, CSV, NPY — см. arbfile.py):
  sudo ./awgctl.py arb                     состояние
  sudo ./awgctl.py arb info FILE [fmt=ci16_le] [rate=2e6]
  sudo ./awgctl.py arb load FILE [fmt=..] [rate=..] [gain=1] [norm=1] [start=0]
                   [count=..] [periodic=1] [play=1] [mode=loop|single] [freq=Гц|center]
      play — запустить и выбрать форму Arb; freq — несущая I/Q (center — из файла)
  sudo ./awgctl.py arb start [loop|single|seq] | arb stop
  sudo ./awgctl.py arb seq FILE,повторов[,флаги[,следующий]] ... [rate=..] [norm=1] [gain=1] [play=1]
      секвенсор (v3.12+): шаги по порядку, повторов 0 — до триггера; флаги — буквы
      w (ждать триггер), m (маркер, sync_src=arb_mark), s (стоп после шага);
      следующий — номер шага с 1 (по умолчанию — следующий, после последнего — 1).
      Пример: arb seq pulse.npy,1,w idle.npy,0,m pulse.npy,5,s play=1

Язык: AWG_LANG=ru|en (по умолчанию — из LANG).
"""

DOC_EN = """Command-line control of the AWG.

  sudo ./awgctl.py                         state
  sudo ./awgctl.py set freq=10e6 wave=sine ampl=0.5
  sudo ./awgctl.py set mod=fm mod_shape=sine mod_freq=1e3 fm_dev=5e3
  sudo ./awgctl.py set freq=1e3 mod=pwm pwm_min=0 pwm_max=1 mod_shape=triangle mod_freq=0.5
  sudo ./awgctl.py set mod=fsk fsk_freq=10.001e6 mod_freq=100 key_src=prbs
  sudo ./awgctl.py set sweep=log swp_start=100 swp_stop=10e6 swp_time=2
  sudo ./awgctl.py set sweep=lin swp_single=1 ...; sudo ./awgctl.py trig
  sudo ./awgctl.py set wave=twotone tt_center=7.1e6 tt_spacing=1e3 ampl=0.9
  sudo ./awgctl.py set wave=multitone mt_comb=1e6,100e3,8,schroeder mt_norm=peak
      comb: start,step,count[,zero|schroeder|random[,level dB]]
  sudo ./awgctl.py set mt3=2.5e6,-6,90 mt8=off   tone N: freq[,level dB[,phase °]] / off
  sudo ./awgctl.py set burst=ncyc bst_cycles=5 trig_src=timer trig_period=1e-3 sync_src=burst
  sudo ./awgctl.py att 10.5                PE4302 attenuator, dB
  sudo ./awgctl.py set level=-23.7         total level: attenuator + DAC
  sudo ./awgctl.py set invsinc=1 invsinc_fmax=49e6   inv-sinc: flat response up to 49 MHz
  sudo ./awgctl.py set ref_mode=off|manual|lock ref_vc=0.5 ref_bw=0.1
      10 MHz reference (v3.13+): off — Vc pin high-Z, manual — Vc = ref_vc·3.3 V,
      lock — discipline to the reference (the loop runs in the web service)
  sudo ./awgctl.py set ch2_on=1 ch2_mode=track ch2_phase=90 ch2_wave=sine ch2_level=-6
      channel 2 (v3.14+): ch2_mode — dds (own DDS, ch2_freq) / track (CH1 phase
      + ch2_phase) / copy (CH1 waveform, ch2_ampl<0 — inverted) / arb (Q of Arb pairs, CH1 — I);
      ch2_wave sine|square|triangle|saw|noise|dc, ch2_ampl, ch2_offset, ch2_duty;
      own modulation/sweep/burst — the same keys with ch2_: ch2_mod=fm ch2_fm_dev=1e3,
      ch2_sweep=lin ch2_swp_start=..., ch2_burst=ncyc ch2_bst_cycles=5; ch2_copy=1 — CH1 -> CH2
  sudo ./awgctl.py set route_ch1=dac1|dac2 combine=0|1
      CH1 connector (dac1 — through the PE4302, dac2 — without it, DC); combine — CH1+CH2 on the CH1 connector
  sudo ./awgctl.py set ch2_fcouple=off|ratio|offset ch2_fratio=2 ch2_foffset=1e3 ch2_acouple=1
      coupling: CH2 frequency = f1·ratio / f1 + offset, CH2 amplitude and offset = CH1
  sudo ./awgctl.py on | off | reset | trig | burst | stop | clock
      (trig — sweep start SWP_TRIG, burst — common trigger, stop — stop burst)

Arb (SigMF, WAV, raw .cu8/.cs8/.cs16/.cf32/.cfile, CSV, NPY — see arbfile.py):
  sudo ./awgctl.py arb                     state
  sudo ./awgctl.py arb info FILE [fmt=ci16_le] [rate=2e6]
  sudo ./awgctl.py arb load FILE [fmt=..] [rate=..] [gain=1] [norm=1] [start=0]
                   [count=..] [periodic=1] [play=1] [mode=loop|single] [freq=Hz|center]
      play — start and select the Arb waveform; freq — I/Q carrier (center — from the file)
  sudo ./awgctl.py arb start [loop|single|seq] | arb stop
  sudo ./awgctl.py arb seq FILE,loops[,flags[,next]] ... [rate=..] [norm=1] [gain=1] [play=1]
      sequencer (v3.12+): steps in order, loops 0 — until a trigger; flags are letters
      w (wait for trigger), m (marker, sync_src=arb_mark), s (stop after the step);
      next — step number from 1 (default — the following one, after the last — 1).
      Example: arb seq pulse.npy,1,w idle.npy,0,m pulse.npy,5,s play=1

Language: AWG_LANG=ru|en (default — from LANG).
"""

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from awg import Awg, AwgError  # noqa: E402
from i18n import lang_from_env, tr  # noqa: E402

LANG = lang_from_env()


def usage():
    sys.exit(DOC_RU if LANG == "ru" else DOC_EN)


def die(msg):
    sys.exit(tr(msg, LANG))


def show(st):
    for k in ("enabled", "wave", "freq", "ampl", "offset", "duty", "phase", "atten", "level", "clip",
              "fs", "version", "profile"):
        print("%-8s %s" % (k, st.get(k)))
    keys = {"am": ("am_depth", "am_dsbsc"), "fm": ("fm_dev",), "pm": ("pm_dev",),
            "fsk": ("fsk_freq", "key_src"), "psk": ("psk_phase", "key_src"),
            "pwm": ("pwm_min", "pwm_max")}.get(st["mod"])
    if keys:
        shape = () if st["mod"] in ("fsk", "psk") else ("mod_shape",)
        for k in ("mod",) + shape + ("mod_freq",) + keys:
            print("%-8s %s" % (k, st.get(k)))
    else:
        print("%-8s off" % "mod")
    if st["wave"] == "twotone":
        for k in ("tt_center", "tt_spacing", "tt_balance", "tt_phase", "tt_f1", "tt_f2",
                  "tt_imd3", "tt_level1", "tt_level2", "tt_pep"):
            print("%-14s %s" % (k, st[k]))
    if st.get("ref_avail") and st["ref_mode"] != "off" or st.get("ref_present"):
        fe = st["ref_ferr_ppb"]
        print("%-14s %s, Vc %.3f V, ref %s%s, loop %s%s" % (
            "ref", st["ref_mode"], st["ref_vc_volt"], "present" if st["ref_present"] else "absent",
            ", ferr %.1f ppb" % fe if fe is not None else "", st["ref_loop"],
            ", phase %.1f ns" % st["ref_phase_ns"] if st.get("ref_phase_ns") is not None else ""))
    if st.get("ch2_avail"):
        print("%-14s %s, %s, %s, %.9g Hz, %.2f dBFS, ampl %.4f, offset %.4f, %.1f°%s" % (
            "ch2", "on" if st["ch2_on"] else "off", st["ch2_mode"], st["ch2_wave"], st["ch2_freq"],
            st["ch2_level"], st["ch2_ampl"], st["ch2_offset"], st["ch2_phase"],
            ", CLIP" if st["ch2_clip"] else ""))
        print("%-14s mod %s, sweep %s, burst %s; CH1 -> %s%s; fcouple %s, acouple %s" % (
            "ch2", st["ch2_mod"], st["ch2_sweep"], st["ch2_burst"], st["route_ch1"],
            " (combine)" if st["combine"] else "", st["ch2_fcouple"], st["ch2_acouple"]))
    if st.get("invsinc"):
        print("%-14s on, up to %.4g MHz, level %.2f dB" % ("invsinc", st["invsinc_fmax"] / 1e6, st["invsinc_loss"]))
    if st["wave"] == "multitone":
        print("%-14s %s (%s, +%.2f dB)" % ("mt_norm", st["mt_norm"], st["mt_norm_used"], st["mt_gain"]))
        for n, (t, lv) in enumerate(zip(st["mt_tones"], st["mt_levels"]), 1):
            if t["on"]:
                print("mt%-12d %.9g Hz  %+.2f dB (%.2f dBFS)  %.1f°"
                      % (n, t["freq"], t["level"], lv if lv is not None else -999, t["phase"]))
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


def show_arb(st):
    if "arb_on" not in st:
        print(tr("Arb: нет в битстриме", LANG))
        return
    src = st.get("arb_src")
    print("%-14s %s" % ("arb_on", st["arb_on"]))
    print("%-14s %s" % ("arb_mode", st["arb_mode"]))
    print("%-14s %s" % ("arb_iq", st["arb_iq"]))
    print("%-14s %.6g Hz" % ("arb_rate", st["arb_rate"]))
    if st.get("arb_cic"):
        c = st["arb_cic"]
        print("%-14s %.6g Hz%s" % ("arb_hw_rate", st["arb_hw_rate"], " (CIC x%d)" % (1 << c["k"]) if c["k"] else ""))
    print("%-14s %d (%.6g s)" % ("arb_len", st["arb_len"], st["arb_duration"]))
    print("%-14s ready=%s playing=%s underrun=%s" % ("arb_status", st["arb_ready"],
                                                     st["arb_playing"], st["arb_underrun"]))
    if src and "seq" in src:
        segs = src["seq"]["segs"]
        print("%-14s %d, gain %.4g" % ("arb_seq_segs", len(segs), src.get("info", {}).get("gain_eff", 1)))
        cur = st.get("arb_step") if st["arb_mode"] == "seq" and st["arb_on"] else None
        for i, x in enumerate(src.get("steps") or []):
            fl = "".join(c for c, k in (("w", "wait"), ("m", "mark"), ("s", "stop")) if x[k])
            print("%s %3d  %-24s loops=%-6s %-3s -> %d" % (">" if i == cur else " ", i + 1,
                  os.path.basename(segs[x["seg"]]["path"]), x["loops"] or "trig", fl, x["next"] + 1))
        if st.get("arb_done"):
            print("%-14s %s" % ("arb_seq", "done (stop)"))
        elif st.get("arb_armed"):
            print("%-14s %s" % ("arb_seq", "waiting for trigger"))
    elif src:
        i = src.get("info", {})
        print("%-14s %s (%s, gain %.4g%s)" % ("arb_file", src["path"], i.get("fmt"),
                                              i.get("gain_eff", 1),
                                              ", center %.6g Hz" % i["center"] if i.get("center") else ""))


def arb_cmd(awg, args):
    sub = args[0] if args else "state"
    if sub == "state":
        show_arb(awg.state())
        return
    if sub == "stop":
        awg.arb_stop()
        show_arb(awg.state())
        return
    if sub == "start":
        awg.arb_start(args[1] if len(args) > 1 else "loop")
        show_arb(awg.state())
        return
    if sub == "seq":
        kv = dict(x.split("=", 1) for x in args[1:] if "=" in x and "," not in x)
        steps, files = [], []
        for x in args[1:]:
            if "=" in x and "," not in x:
                continue
            p = x.split(",")
            path = os.path.abspath(p[0])
            if path not in files:
                files.append(path)
            fl = p[2] if len(p) > 2 else ""
            if set(fl) - set("wms"):
                die("флаги шага: w, m, s")
            steps.append({"seg": files.index(path), "loops": int(p[1]) if len(p) > 1 else 1,
                          "wait": "w" in fl, "mark": "m" in fl, "stop": "s" in fl,
                          "next": int(p[3]) - 1 if len(p) > 3 else None})
        if not steps:
            usage()
        on = lambda k, d: kv.get(k, d) not in ("0", "false", "off", "no", False)  # noqa: E731
        awg.arb_seq_load(files, float(kv["rate"]) if "rate" in kv else None,
                         on("norm", True), float(kv.get("gain", 1.0)))
        awg.arb_seq_set(steps)
        if on("play", False):
            awg.arb_start("seq")
            awg.set(wave="arb")
        show_arb(awg.state())
        return
    if sub not in ("info", "load") or len(args) < 2:
        usage()
    path = args[1]
    kv = dict(x.split("=", 1) for x in args[2:])
    on = lambda k, d: kv.get(k, d) not in ("0", "false", "off", "no", False)  # noqa: E731
    fmt = kv.get("fmt")
    rate = float(kv["rate"]) if "rate" in kv else None
    if sub == "info":
        import arbfile
        w = arbfile.open_wave(path, fmt, rate)
        for k, v in w.info().items():
            print("%-10s %s" % (k, v))
        print("%-10s %.4g (|x| max)" % ("peak", w.peak()))
        return
    info = awg.arb_load_file(path, fmt, rate, normalize=on("norm", True),
                             gain=float(kv.get("gain", 1.0)), start=int(kv.get("start", 0)),
                             count=int(kv["count"]) if "count" in kv else None,
                             periodic=on("periodic", True))
    print(tr("загружено %d отсчётов (%s, %.6g Hz, gain %.4g)" % (info["loaded"], info["fmt"],
                                                              info["rate"], info["gain_eff"]), LANG))
    if "freq" in kv:
        f = info["center"] if kv["freq"] == "center" else float(kv["freq"])
        if f is None:
            die("в файле нет несущей (center)")
        awg.set(freq=f)
    if on("play", False):
        awg.arb_start(kv.get("mode", "loop"))
        awg.set(wave="arb")
    show_arb(awg.state())


def conv(k, v):
    if k.startswith("ch2_") and k[4:] in ("mod", "mod_shape", "key_src", "sweep", "burst",
                                          "am_dsbsc", "swp_single", "bst_cycles"):
        k = k[4:]                       # CH2 modulation/sweep/burst - same as CH1
    if k in ("wave", "mod", "mod_shape", "key_src", "sweep", "burst", "trig_src",
             "trig_edge", "sync_src", "mt_norm", "ref_mode", "ch2_mode", "ch2_wave",
             "route_ch1", "ch2_fcouple"):
        return v
    if k == "mt_comb":
        p = v.split(",")
        c = {"start": float(p[0]), "step": float(p[1]), "n": int(p[2])}
        if len(p) > 3:
            c["phases"] = p[3]
        if len(p) > 4:
            c["level"] = float(p[4])
        return c
    if k in ("am_dsbsc", "bandlimit", "swp_single", "sync_inv", "level_auto", "invsinc", "ch2_on",
             "combine", "ch2_acouple", "ch2_copy"):
        return v.lower() in ("1", "true", "on", "yes")
    if k == "bst_cycles":
        return int(v)
    return float(v)


def main(argv):
    sim = "--sim" in argv
    argv = [x for x in argv if x != "--sim"]
    awg = Awg(sim=sim)
    cmd = argv[0] if argv else "state"
    if cmd == "arb":
        return arb_cmd(awg, argv[1:])
    if cmd == "set":
        kv = dict(x.split("=", 1) for x in argv[1:])
        tones = [{} for _ in range(8)]   # mtN=freq[,level[,phase]] | off
        for k in [k for k in kv if k[:2] == "mt" and k[2:].isdigit()]:
            n, v = int(k[2:]), kv.pop(k)
            if not 1 <= n <= 8:
                usage()
            if v.lower() in ("off", "0"):
                tones[n - 1] = {"on": False}
            else:
                p = [float(x) for x in v.split(",")]
                tones[n - 1] = dict(zip(("freq", "level", "phase"), p), on=True)
        args = {k: conv(k, v) for k, v in kv.items()}
        if any(tones):
            args["mt_tones"] = tones
        awg.set(**args)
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
        usage()
    st = awg.state()
    show(st)
    if st["wave"] == "arb":
        show_arb(st)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except AwgError as e:
        sys.exit("AWG: %s" % tr(e, LANG))
    except Exception as e:  # noqa: BLE001 - arbfile etc.: a message instead of a traceback
        if type(e).__name__ != "ArbFileError":
            raise
        sys.exit("Arb: %s" % tr(e, LANG))
