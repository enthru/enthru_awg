"""Inv-sinc: coefficients of the invsinc_fir FIR (17 taps, symmetric).

The DAC holds a sample for the whole clock (NRZ), its response is sinc(f/fs) = sin(pi*f/fs)/(pi*f/fs):
-0.9 dB at fs/4, -2.4 dB at 0.4*fs, -3.9 dB at fs/2. The filter H(f) makes
H*sinc = g = const over 0...fmax, g = sinc(fmax/fs) - so the filter gain peak in
the band is 1 (full scale does not overflow); above fmax the total response stays
near g. The price is a level lower by 20*log10(g) dB at all frequencies.

  taps(fmax_rel) -> (coefficients c[0..8] Q2.16 int, g)
  c[k] (k < 8) multiplies x[n-k] + x[n-16+k], c[8] - the center x[n-8].

Computed by iteratively reweighted least squares (~ minimax), numpy only.
"""
import math

NT = 17          # taps
NC = 9           # independent coefficients (symmetry)
QS = 1 << 16     # Q2.16
DELTA = [0] * (NC - 1) + [QS]
FMAX_MIN, FMAX_MAX = 0.05, 0.45   # fraction of fs


def sinc(x):
    return 1.0 if x == 0 else math.sin(math.pi * x) / (math.pi * x)


def taps(fmax_rel):
    """fmax_rel - upper edge of the correction band as a fraction of fs."""
    import numpy as np
    fp = min(max(float(fmax_rel), FMAX_MIN), FMAX_MAX)
    M = NC - 1
    g = sinc(fp)
    f = np.concatenate([np.linspace(0, fp, 600), np.linspace(fp, 0.5, 200)[1:]])
    s = np.sinc(f)
    # in the band - g/sinc; above - at most 1 (keeps the total response ~ g*sinc/sinc(fp))
    t = np.where(f <= fp, g / s, 1.0)
    w0 = np.where(f <= fp, 1.0, 0.05)
    A = np.column_stack([np.ones_like(f)] + [2 * np.cos(2 * np.pi * k * f) for k in range(1, M + 1)])
    w = w0.copy()
    for _ in range(60):
        c, *_ = np.linalg.lstsq(A * w[:, None], t * w, rcond=None)
        e = np.abs(A @ c - t) * w0
        w = w * (1 + e / max(e.max(), 1e-12))
        w /= w.mean()
    # c[0] - center, c[k] - tap +/-k; the PL order is reversed: c_pl[k] = c[M-k]
    q = [int(round(c[M - k] * QS)) for k in range(M)] + [int(round(c[0] * QS))]
    return q, g


def response(q, f_rel):
    """Response of the filter with coefficients q (Q2.16) at f_rel (fraction of fs)."""
    M = NC - 1
    h = q[M] / QS
    for k in range(M):
        h += 2 * q[k] / QS * math.cos(2 * math.pi * (M - k) * f_rel)
    return h
