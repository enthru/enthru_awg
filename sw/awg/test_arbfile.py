#!/usr/bin/env python3
"""Проверка arbfile: тон в каждом формате -> чтение -> сравнение.

  python3 test_arbfile.py        (numpy; без железа)
"""
import json
import os
import struct
import sys
import tarfile
import tempfile

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import arbfile  # noqa: E402

N, F, RATE = 5000, 0.0123, 2.4e6
t = np.arange(N)
Z = 0.7 * np.exp(2j * np.pi * F * t)          # I/Q
X = 0.7 * np.cos(2 * np.pi * F * t)            # вещественный
fails = 0


def q(x, bits, unsigned=False):
    s = 2 ** (bits - 1)
    if unsigned:
        h = s - 0.5
        return np.clip(np.round(x * h + h), 0, 2 * s - 1)
    return np.clip(np.round(x * s), -s, s - 1)


def inter(z):
    a = np.empty(2 * z.size)
    a[0::2], a[1::2] = z.real, z.imag
    return a


def check(name, path, ref, tol, rate=None, center=None, **kw):
    global fails
    try:
        w = arbfile.open_wave(path, **kw)
        got = np.concatenate(list(w.chunks(size=777)))
        err = float(np.abs(got - ref).max())
        ok = (w.iq == np.iscomplexobj(ref) and w.n == ref.size and err <= tol
              and (rate is None or w.rate == rate) and (center is None or w.center == center))
        msg = "%s n=%d err=%.2g rate=%s center=%s" % (w.fmt, w.n, err, w.rate, w.center)
    except Exception as e:  # noqa: BLE001
        ok, msg = False, "%s: %s" % (type(e).__name__, e)
    fails += not ok
    print("%-14s %s  %s" % (name, "ok  " if ok else "FAIL", msg))


def wav(path, data, chans, bits, rate, fmt_tag=1, center=None):
    with open(path, "wb") as f:
        body = b""
        if center is not None:
            aux = b"\0" * 32 + struct.pack("<I", int(center)) + b"\0" * 20
            body += b"auxi" + struct.pack("<I", len(aux)) + aux
        ba = bits // 8
        fmt = struct.pack("<HHIIHH", fmt_tag, chans, int(rate), int(rate) * chans * ba, chans * ba, bits)
        body = b"fmt " + struct.pack("<I", len(fmt)) + fmt + body
        body += b"data" + struct.pack("<I", len(data)) + data
        f.write(b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WAVE" + body)


with tempfile.TemporaryDirectory() as d:
    p = lambda n: os.path.join(d, n)  # noqa: E731
    # raw
    q(inter(Z), 8, True).astype("u1").tofile(p("a.cu8"))
    check("cu8", p("a.cu8"), Z, 1 / 127)
    q(inter(Z), 8).astype("i1").tofile(p("a.cs8"))
    check("cs8", p("a.cs8"), Z, 1 / 127)
    q(inter(Z), 16).astype("<i2").tofile(p("a.cs16"))
    check("cs16", p("a.cs16"), Z, 1 / 32767)
    Z.astype(np.complex64).tofile(p("a.cfile"))
    check("cfile", p("a.cfile"), Z, 1e-6)
    q(X, 16).astype("<i2").tofile(p("a.s16"))
    w = arbfile.open_wave(p("a.s16"), rate=RATE)
    check("s16 rate=", p("a.s16"), X, 1 / 32767)
    q(inter(Z), 16).astype(">i2").tofile(p("a.bin"))
    check("fmt=ci16_be", p("a.bin"), Z, 1 / 32767, fmt="ci16_be")
    # SigMF
    meta = {"global": {"core:datatype": "cf32_le", "core:sample_rate": RATE, "core:version": "1.0.0"},
            "captures": [{"core:sample_start": 0, "core:frequency": 433.92e6}], "annotations": []}
    Z.astype(np.complex64).tofile(p("s.sigmf-data"))
    with open(p("s.sigmf-meta"), "w") as f:
        json.dump(meta, f)
    check("sigmf", p("s.sigmf-meta"), Z, 1e-6, rate=RATE, center=433.92e6)
    with tarfile.open(p("s.sigmf"), "w") as tf:
        tf.add(p("s.sigmf-meta"), "s/s.sigmf-meta")
        tf.add(p("s.sigmf-data"), "s/s.sigmf-data")
    check("sigmf tar", p("s.sigmf"), Z, 1e-6, rate=RATE, center=433.92e6)
    meta["global"]["core:datatype"] = "ri16_le"
    q(X, 16).astype("<i2").tofile(p("r.sigmf-data"))
    with open(p("r.sigmf-meta"), "w") as f:
        json.dump(meta, f)
    check("sigmf real", p("r.sigmf-data"), X, 1 / 32767, rate=RATE)
    # WAV
    wav(p("iq16.wav"), q(inter(Z), 16).astype("<i2").tobytes(), 2, 16, RATE, center=7_100_000)
    check("wav iq16 auxi", p("iq16.wav"), Z, 1 / 32767, rate=RATE, center=7_100_000)
    wav(p("m8.wav"), q(X, 8, True).astype("u1").tobytes(), 1, 8, 48000)
    check("wav mono u8", p("m8.wav"), X, 1 / 127, rate=48000)
    v = q(inter(Z), 24).astype("<i4")
    b24 = np.stack([v & 255, v >> 8 & 255, v >> 16 & 255], axis=1).astype("u1").tobytes()
    wav(p("iq24.wav"), b24, 2, 24, 192000)
    check("wav iq24", p("iq24.wav"), Z, 2 ** -23 * 1.01, rate=192000)
    wav(p("f32.wav"), inter(Z).astype("<f4").tobytes(), 2, 32, RATE, fmt_tag=3)
    check("wav iq f32", p("f32.wav"), Z, 1e-6, rate=RATE)
    # CSV
    with open(p("a.csv"), "w") as f:
        f.write("# sample_rate=1e6\nI,Q\n")
        for z in Z:
            f.write("%.9f,%.9f\n" % (z.real, z.imag))
    check("csv iq", p("a.csv"), Z, 1e-6, rate=1e6)
    np.savetxt(p("a.txt"), X)
    check("txt real", p("a.txt"), X, 1e-6)
    # NPY
    np.save(p("a.npy"), Z.astype(np.complex64))
    check("npy c64", p("a.npy"), Z, 1e-6)
    np.save(p("b.npy"), q(X, 16).astype("<i2"))
    check("npy i16", p("b.npy"), X, 1 / 32767)
    # превью: тон IQ 0.7 -> пик спектра -3.1 дБ на бине F·nfft
    w = arbfile.open_wave(p("a.cfile"))
    pv = arbfile.preview(w)
    k = int(np.argmax(pv["spec"]))
    pk = pv["spec"][k]
    ok = abs(pk - 20 * np.log10(0.7)) < 1.6 and abs((k - 512) - F * 1024) <= 1 \
        and abs(max(pv["i_max"]) - 0.7) < 0.01
    fails += not ok
    print("%-14s %s  peak %.1f dB at bin %d" % ("preview", "ok  " if ok else "FAIL", pk, k))

print("PASS" if not fails else "FAIL %d" % fails)
sys.exit(1 if fails else 0)
