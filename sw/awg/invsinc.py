"""Inv-sinc: коэффициенты КИХ invsinc_fir (17 отводов, симметричный).

ЦАП держит отсчёт весь такт (NRZ), его АЧХ — sinc(f/fs) = sin(πf/fs)/(πf/fs):
−0.9 дБ на fs/4, −2.4 дБ на 0.4·fs, −3.9 дБ на fs/2. Фильтр H(f) делает
H·sinc = g = const на 0…fmax, g = sinc(fmax/fs) — так пик усиления фильтра в
полосе равен 1 (полная шкала не переполняется); выше fmax общая АЧХ держится
около g. Цена — уровень ниже на 20·log10(g) дБ на всех частотах.

  taps(fmax_rel) -> (коэффициенты c[0..8] Q2.16 int, g)
  c[k] (k < 8) умножает x[n-k] + x[n-16+k], c[8] — центральный x[n-8].

Расчёт — взвешенный МНК с перевзвешиванием (≈ минимакс), только numpy.
"""
import math

NT = 17          # отводов
NC = 9           # независимых коэффициентов (симметрия)
QS = 1 << 16     # Q2.16
DELTA = [0] * (NC - 1) + [QS]
FMAX_MIN, FMAX_MAX = 0.05, 0.45   # доля fs


def sinc(x):
    return 1.0 if x == 0 else math.sin(math.pi * x) / (math.pi * x)


def taps(fmax_rel):
    """fmax_rel — верх полосы коррекции в долях fs."""
    import numpy as np
    fp = min(max(float(fmax_rel), FMAX_MIN), FMAX_MAX)
    M = NC - 1
    g = sinc(fp)
    f = np.concatenate([np.linspace(0, fp, 600), np.linspace(fp, 0.5, 200)[1:]])
    s = np.sinc(f)
    # в полосе — g/sinc; выше — не больше 1 (держим общую АЧХ ≈ g·sinc/sinc(fp))
    t = np.where(f <= fp, g / s, 1.0)
    w0 = np.where(f <= fp, 1.0, 0.05)
    A = np.column_stack([np.ones_like(f)] + [2 * np.cos(2 * np.pi * k * f) for k in range(1, M + 1)])
    w = w0.copy()
    for _ in range(60):
        c, *_ = np.linalg.lstsq(A * w[:, None], t * w, rcond=None)
        e = np.abs(A @ c - t) * w0
        w = w * (1 + e / max(e.max(), 1e-12))
        w /= w.mean()
    # c[0] — центр, c[k] — отвод ±k; в PL порядок обратный: c_pl[k] = c[M-k]
    q = [int(round(c[M - k] * QS)) for k in range(M)] + [int(round(c[0] * QS))]
    return q, g


def response(q, f_rel):
    """АЧХ фильтра с коэффициентами q (Q2.16) на частоте f_rel (доля fs)."""
    M = NC - 1
    h = q[M] / QS
    for k in range(M):
        h += 2 * q[k] / QS * math.cos(2 * math.pi * (M - k) * f_rel)
    return h
