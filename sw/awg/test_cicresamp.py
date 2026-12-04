#!/usr/bin/env python3
"""Checking the Arb resampling for z010: cicresamp (software) + cic_model
(exact model of arb_cic). A tone at f from a recording at Fin must
come out at fs as a single tone of the same level (CIC droop compensation +/-0.05 dB),
images and everything else below SPUR_MAX. Also: chunk joins, seamless periodic.

    python3 test_cicresamp.py
"""
import sys

import numpy as np

import cicresamp as cr

FS = 122_880_000
SPUR_MAX = -85.0
A = 0.9
fail = 0


def check(name, ok, msg=""):
    global fail
    print("%-34s %s %s" % (name, "ok" if ok else "FAIL", msg))
    fail += not ok


def tone(fin, f, n, iq):
    t = np.arange(n) / fin
    return A * (np.exp(2j * np.pi * f * t) if iq else np.cos(2 * np.pi * f * t))


def to_i16(y, iq):
    q = lambda v: np.clip(np.round(v * 32767), -32768, 32767).astype(np.int64)
    return (q(y.real), q(y.imag)) if iq else (q(y),)


def spectrum_case(fin, f, iq, nout=1 << 20):
    p = cr.plan(fin, FS)
    k = p["k"]
    n_in = int(1.5 * nout / (1 << k) * fin / p["fc"]) + 4000
    x = tone(fin, f, n_in, iq)
    s = cr.Stream(lambda a, c: x[a:a + c], n_in, fin, FS, iq, periodic=False)
    y = np.concatenate(list(s.chunks()))
    parts = [cr.cic_model(c, k) if k else c for c in to_i16(y, iq)]
    z = parts[0] + 1j * parts[1] if iq else parts[0].astype(float)
    z = z[len(z) // 4: len(z) // 4 + nout] / 32767.0         # without transients
    w = np.kaiser(nout, 16)
    Y = np.fft.fft(z * w)
    pw = np.abs(Y) ** 2
    fr = np.fft.fftfreq(nout, 1 / FS)
    kk = int(np.argmax(pw))
    lob = np.zeros(nout, bool)
    for j in range(-24, 25):
        lob[(kk + j) % nout] = True
    if not iq:                                               # and the mirrored half
        km = (-kk) % nout
        for j in range(-24, 25):
            lob[(km + j) % nout] = True
    lvl = 10 * np.log10(pw[lob].sum() / (nout * (w ** 2).sum()))
    ref = 20 * np.log10(A) if iq else 20 * np.log10(A) - 3.0103
    spur = 10 * np.log10(pw[~lob].max() / (w.sum() ** 2)) - (20 * np.log10(A) if iq else 20 * np.log10(A / 2))
    ok = abs(abs(fr[kk]) - abs(f * p["rate"] / fin)) < 2 * FS / nout and abs(lvl - ref) < 0.05 \
        and spur < SPUR_MAX
    check("tone Fin=%g f=%.3gFin %s" % (fin, f / fin, "IQ" if iq else "re"), ok,
          "k=%d up/down=%d/%d level %+.3f dB spur %.1f dBc" % (k, p["up"], p["down"], lvl - ref, spur))


# --- spectrum: different k, band edges ----------------------------------------
for fin, frel, iq in [(48_000, 0.37, False), (48_000, 0.05, False), (1_000_000, 0.39, True),
                      (1_000_000, -0.3, True), (2_400_000, 0.2, True), (10_000_000, 0.33, False),
                      (8_000, 0.4, False), (20_000_000, 0.38, True), (100_000_000, 0.3, False)]:
    spectrum_case(fin, frel * fin, iq)

# --- plan ---------------------------------------------------------------------
p = cr.plan(48_000, FS)
check("plan 48k", p["k"] == 9 and (p["up"], p["down"]) == (5, 1) and p["err"] == 0, str(p))
p = cr.plan(FS, FS)
check("plan fs", p["k"] == 0 and p["up"] == p["down"] == 1, str(p))
p = cr.plan(100, FS)
check("plan 100 Hz (k = K_MAX)", p["k"] == cr.K_MAX and abs(p["err"]) < 1e-6, str(p))
p = cr.plan(1234567.891, FS)
check("plan odd rate", abs(p["err"]) < 1e-6 and p["up"] <= cr.UP_MAX, "%s err %.2g" % ((p["up"], p["down"]), p["err"]))

# --- chunks: the result does not depend on the chunk size -----------------------
x = tone(44_100, 3000, 20000, False)
s = cr.Stream(lambda a, c: x[a:a + c], x.size, 44_100, FS, False, periodic=False)
a = np.concatenate(list(s.chunks(block=1 << 20)))
b = np.concatenate(list(s.chunks(block=777)))
check("chunk boundaries", a.size == b.size == s.n_out and np.abs(a - b).max() < 1e-12,
      "n_out %d" % s.n_out)

# --- periodic: seamless loop ----------------------------------------------------
# period of 441 samples at 44.1 kHz (100 Hz), Fc = 240 kHz: 441*240000/44100 = 2400 - an integer
x = tone(44_100, 100, 441, False)
s = cr.Stream(lambda a, c: x[a:a + c], x.size, 44_100, FS, False, periodic=True)
y = np.concatenate(list(s.chunks()))
yy = np.concatenate([y, y])
t = np.arange(yy.size) / s.p["fc"]
err = np.abs(yy - A * np.cos(2 * np.pi * 100 * t * s.p["rate"] / 44_100) * 1.0)
check("periodic seam", s.n_out == 2400 and s.rep == 1 and err.max() < 1e-3,
      "n_out %d max err %.2g" % (s.n_out, err.max()))
# fractional length: 1000 samples at 48 kHz -> Fc/Fin = 5 - an integer; 7 samples at
# 1.1 MHz: Fc/Fin = 7680000/1100000 = 768/110 -> repeat
s = cr.Stream(lambda a, c: np.ones(c), 7, 1_100_000, FS, False, periodic=True)
check("periodic repeat", (7 * s.rep * s.p["up"]) % s.p["down"] == 0 and s.rep > 1,
      "rep %d n_out %d" % (s.rep, s.n_out))
y = np.concatenate(list(s.chunks()))
check("periodic DC (comp gain 1)", np.abs(y - 1).max() < 1e-3, "max dev %.2g" % np.abs(y - 1).max())

# --- CIC model: gain and delay -----------------------------------------------
y = cr.cic_model(np.full(50, 1000), 3)
check("cic_model DC", y[-1] == 1000 and y[0] == 0, str(y[-3:]))

print("FAIL" if fail else "PASS")
sys.exit(1 if fail else 0)
