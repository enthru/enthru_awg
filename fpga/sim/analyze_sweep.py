#!/usr/bin/env python3
"""Checking sweep_gen on the tb_sweep files (swp_<name>.txt).

A Python model of the state machine (clock-accurate) gives the expected sequence
of the accumulator x. Linear mode - FTW matches bit for bit; logarithmic -
relative error of 2^(x/2^74) at most 2e-7. Plus marker, sync, running.
"""
import math
import sys

NAMES = ["lin_up", "lin_tri", "lin_single", "log_wide", "log_fine"]
LOG_TOL = 2e-7
fail = False


def model(md, sg, s, e, st, rs, he, hs, n, trig_rel):
    """x per clock starting from the restart clock; trig_rel - the trigger clock
    relative to the first model clock (single mode), otherwise None."""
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

    # alignment: the first change after START is x1; in continuous mode
    # the model starts from x0 one clock before it, in single mode - from IDLE at START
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
            if err > LOG_TOL + 1.5 / want:   # + FTW rounded to an integer
                ok = False
                msgs.append("k=%d ftw=%d want=%.1f err=%.2e" % (k, got, want, err))
        elif got != x >> 32:
            ok = False
            msgs.append("k=%d ftw=%x want=%x" % (k, got, x >> 32))
        if len(msgs) > 5:
            break
    # sync: pulse positions = model + delay (the same for all)
    sp = [i - i0 for i, v in enumerate(syn) if v]
    if len(sp) != len(exp_sync) or len({a - b for a, b in zip(sp, exp_sync)}) != 1:
        ok = False
        msgs.append("sync %s vs model %s" % (sp[:6], exp_sync[:6]))

    # marker by the previous output FTW
    up = e >= s
    bad_m = sum(1 for i in range(i0 + 1, len(ftw))
                if mkr[i] != int((ftw[i - 1] >> 16) < mk if up else (ftw[i - 1] >> 16) > mk))
    if mk and bad_m:
        ok = False
        msgs.append("marker mismatches: %d" % bad_m)
    if mk and not (any(mkr[i0:]) and not all(mkr[i0 + 1:])):
        ok = False
        msgs.append("marker never toggles")

    # running: in continuous mode always 1 after the start; in single mode 0 before the trigger and after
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
