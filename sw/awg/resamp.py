"""Коэффициенты полифазного интерполятора Arb (arb_resamp в PL).

Прототип ФНЧ: окно Кайзера × sinc, длина TAPS·P + 1 при частоте P·Fin
(P фаз на входной отсчёт). Таблица отвода k: запись e = h[k·P + e],
e = 0..P (последняя запись — нужна для интерполяции между фазами).
Формат Q2.16, 18 бит. Каждая фаза нормирована на единичное усиление по
постоянному току.

Только numpy (работает с numpy 1.17 на плате).
"""
import numpy as np

TAPS = 32          # = arb_resamp.TAPS
PH_BITS = 9        # = arb_resamp.PH_BITS
P = 1 << PH_BITS
ROW = 1024         # записей на отвод в адресном пространстве (адрес {k, e[9:0]})
FRAC = 16          # Q2.16
CMAX = (1 << 17) - 1

# полоса пропускания до PASS·Fin, подавление начиная с (1 - PASS)·Fin
PASS = 0.40
BETA = 9.5


def prototype(passband=PASS, beta=BETA, taps=TAPS, p=P):
    """Непрерывный прототип, отсчитанный с шагом 1/p входного отсчёта."""
    n = taps * p
    t = (np.arange(n + 1) - n / 2) / p              # в входных отсчётах
    fc = 0.5                                         # середина перехода
    h = 2 * fc * np.sinc(2 * fc * t) * np.kaiser(n + 1, beta)
    # усиление 1 на каждой фазе: Σ_k h[k·p + e] = 1
    hp = h[:n].reshape(taps, p)
    g = hp.sum(axis=0)
    h[:n] = (hp / g).reshape(-1)
    h[n] = h[0] / g[0]
    return h


def tables(h=None, taps=TAPS, p=P):
    """Целые коэффициенты: массив [taps][ROW] (int32), записи > p — нули."""
    if h is None:
        h = prototype()
    q = np.zeros((taps, ROW), dtype=np.int32)
    for k in range(taps):
        q[k, :p + 1] = np.clip(np.round(h[k * p: k * p + p + 1] * (1 << FRAC)),
                               -CMAX, CMAX)
    return q


def response(h, nfft=1 << 20, p=P):
    """АЧХ прототипа (дБ) на частотах в долях Fin: (f, db)."""
    H = np.abs(np.fft.rfft(h / p, nfft))
    f = np.arange(len(H)) * p / nfft
    return f, 20 * np.log10(np.maximum(H, 1e-12))


if __name__ == "__main__":
    h = prototype()
    f, db = response(h)
    pb = db[f <= PASS]
    sb = db[f >= 1 - PASS]
    print("passband ripple %.4f dB, stopband %.1f dB" % (pb.max() - pb.min(), sb.max()))
    q = tables(h)
    print("max coef %d (limit %d)" % (np.abs(q).max(), CMAX))
