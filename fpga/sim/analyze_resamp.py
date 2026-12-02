#!/usr/bin/env python3
"""Проверка arb_resamp по файлам tb_resamp (rs_<имя>.txt).

Вход — комплексный тон f (циклов на входной отсчёт), STEP = Fin/fs·2^32.
На выходе должен быть один тон на частоте f·STEP/2^32 (циклов на такт),
всё остальное (образы, шум) — ниже SPUR_MAX дБн. Уровень — A·усиление
фильтра (полоса плоская, ±0.01 дБ).
"""
import numpy as np

SPUR_MAX = -85.0
A = 30000.0
fail = False

for line in open("rs_cases.txt"):
    name, st, f = line.split()
    ratio = int(st) / 2.0 ** 32
    f = float(f)
    d = np.loadtxt("rs_%s.txt" % name)
    y = d[:, 0] + 1j * d[:, 1]
    n = len(y)
    w = np.kaiser(n, 16)
    Y = np.fft.fft(y * w) / w.sum()
    p = np.abs(Y)
    db = 20 * np.log10(np.maximum(p, 1e-12) / A)
    fexp = f * ratio
    k = int(np.argmax(p))
    fk = np.fft.fftfreq(n)[k]
    excl = np.ones(n, bool)
    for j in range(-24, 25):
        excl[(k + j) % n] = False
    spur = db[excl].max()
    # уровень — по энергии главного лепестка (без потерь окна между бинами)
    Yr = np.fft.fft(y * w)
    lob = ~excl
    lvl = 10 * np.log10((np.abs(Yr[lob]) ** 2).sum() / (n * (w ** 2).sum())) - 20 * np.log10(A)
    ok = abs(fk - fexp) < 2.0 / n and spur < SPUR_MAX and abs(lvl) < 0.05
    fail |= not ok
    print("%-6s ratio %.6f  tone %.5f (exp %.5f)  level %+.3f dB  worst spur %.1f dBc  %s"
          % (name, ratio, fk, fexp, lvl, spur - lvl, "ok" if ok else "FAIL"))

print("FAIL" if fail else "PASS")
