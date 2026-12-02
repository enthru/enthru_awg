#!/usr/bin/env python3
"""Проверка sweep_gen по файлам tb_sweep (swp_<name>.txt).

Модель автомата на Python (такт в такт) даёт ожидаемую последовательность
аккумулятора x. Линейный режим — FTW совпадает побитно; логарифмический —
относительная ошибка 2^(x/2^74) не более 2·10⁻⁷. Плюс маркер, sync, running.
"""
import math
import sys

NAMES = ["lin_up", "lin_tri", "lin_single", "log_wide", "log_fine"]
LOG_TOL = 2e-7
fail = False


def model(md, sg, s, e, st, rs, he, hs, n, trig_rel):
    """x по тактам начиная с такта перезапуска; trig_rel — такт триггера
    относительно первого такта модели (одиночный режим), иначе None."""
    xs, xe = s << 32, e << 32
    up = e >= s
    lim = 1 << 80
    x, state, cnt = xs, ("IDLE" if sg else "RUN"), 0
    out, syncs = [x], ([] if sg else [0])
    for k in range(1, n):
        if trig_rel is not None and k == trig_rel:
            x, state, cnt = xs, "RUN", 0
            syncs.append(k)
        elif state == "IDLE":
            x = xs
        elif state == "RUN":
            f = x + st if up else x - st
            end = (f >= lim or f >= xe) if up else (f < 0 or f <= xe)
            if end:
                x, cnt, state = xe, 0, "HE"
            else:
                x = f
        elif state == "HE":
            if cnt >= he:
                cnt = 0
                if rs == 0:
                    x, state = xs, "HS"
                else:
                    state = "BACK"
            else:
                cnt += 1
        elif state == "BACK":
            b = x - rs if up else x + rs
            end = (b < 0 or b <= xs) if up else (b >= lim or b >= xs)
            if end:
                x, cnt, state = xs, 0, "HS"
            else:
                x = b
        elif state == "HS":
            if cnt >= hs:
                cnt = 0
                if sg:
                    state = "IDLE"
                else:
                    state = "RUN"
                    syncs.append(k)
            else:
                cnt += 1
        out.append(x)
    return out, syncs


def exp2(code48):
    return 2.0 ** (code48 / 2.0 ** 42)


for name in NAMES:
    with open("swp_%s.txt" % name) as fh:
        hdr = fh.readline().split()
        rows = [l.split() for l in fh if l.strip()]
    md, sg = int(hdr[0]), int(hdr[1])
    s, e, st, rs = (int(v, 16) for v in hdr[2:6])
    he, hs, mk, trig_at = int(hdr[6]), int(hdr[7]), int(hdr[8], 16), int(hdr[9])
    ftw = [int(r[0], 16) for r in rows]
    run = [int(r[1]) for r in rows]
    mkr = [int(r[2]) for r in rows]
    syn = [int(r[3]) for r in rows]
    log = md == 2
    first = lambda x48: exp2(x48) if log else x48   # noqa: E731
    ok, msgs = True, []

    # выравнивание: первое изменение после START — x1; в непрерывном режиме
    # модель стартует с x0 за такт до него, в одиночном — с IDLE на START
    i0 = next(i for i, v in enumerate(ftw) if v != 0)
    i1 = next(i for i in range(i0, len(ftw)) if ftw[i] != ftw[i0])
    trig_rel = None
    if sg:
        trig_rel = i1 - 1 - i0
    else:
        i0 = i1 - 1
    exp_x, exp_sync = model(md, sg, s, e, st, rs, he, hs, len(ftw) - i0, trig_rel)

    worst = 0.0
    for k, x in enumerate(exp_x):
        got = ftw[i0 + k]
        if log:
            want = exp2(x >> 32)
            err = abs(got / want - 1)
            worst = max(worst, err)
            if err > LOG_TOL + 1.5 / want:   # + округление FTW до целого
                ok = False
                msgs.append("k=%d ftw=%d want=%.1f err=%.2e" % (k, got, want, err))
        elif got != x >> 32:
            ok = False
            msgs.append("k=%d ftw=%x want=%x" % (k, got, x >> 32))
        if len(msgs) > 5:
            break
    # sync: положения импульсов = модель + задержка (одинаковая для всех)
    sp = [i - i0 for i, v in enumerate(syn) if v]
    if len(sp) != len(exp_sync) or len({a - b for a, b in zip(sp, exp_sync)}) != 1:
        ok = False
        msgs.append("sync %s vs model %s" % (sp[:6], exp_sync[:6]))

    # маркер по предыдущему FTW выхода
    up = e >= s
    bad_m = sum(1 for i in range(i0 + 1, len(ftw))
                if mkr[i] != int((ftw[i - 1] >> 16) < mk if up else (ftw[i - 1] >> 16) > mk))
    if mk and bad_m:
        ok = False
        msgs.append("marker mismatches: %d" % bad_m)
    if mk and not (any(mkr[i0:]) and not all(mkr[i0 + 1:])):
        ok = False
        msgs.append("marker never toggles")

    # running: в непрерывном — всегда 1 после старта; в одиночном — 0 до триггера и после
    if not sg and not all(run[i0 + 2:]):
        ok = False
        msgs.append("running dropped in continuous mode")
    if sg and not (run[i0 + 2] == 0 and any(run) and run[-1] == 0):
        ok = False
        msgs.append("single: running %d..%d" % (run[i0 + 2], run[-1]))

    f0 = first(s) * 122.88e6 / 2 ** 48
    f1 = first(e) * 122.88e6 / 2 ** 48
    info = "%.6g -> %.6g Hz, passes %d" % (f0, f1, len(exp_sync))
    if log:
        info += ", max rel err %.2e" % worst
    print("%-10s %s %s" % (name, "ok  " if ok else "FAIL", info))
    for m in msgs[:6]:
        print("    " + m)
    fail |= not ok

print("FAIL" if fail else "PASS")
sys.exit(1 if fail else 0)
