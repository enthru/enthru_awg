"""Coefficients of the Arb polyphase interpolator (arb_resamp in the PL).

Low-pass prototype: Kaiser window x sinc, length TAPS*P + 1 at rate P*Fin
(P phases per input sample). Table of tap k: entry e = h[k*P + e],
e = 0..P (the last entry is needed for interpolation between phases).
Format Q2.16, 18 bits. Every phase is normalized to unity DC
gain.

numpy only (works with numpy 1.17 on the board).
"""
import numpy as np

TAPS = 32          # = arb_resamp.TAPS
PH_BITS = 9        # = arb_resamp.PH_BITS
P = 1 << PH_BITS
ROW = 1024         # entries per tap in the address space (address {k, e[9:0]})
FRAC = 16          # Q2.16
CMAX = (1 << 17) - 1

# passband up to PASS*Fin, rejection from (1 - PASS)*Fin
PASS = 0.40
BETA = 9.5


def prototype(passband=PASS, beta=BETA, taps=TAPS, p=P):
    """Continuous prototype sampled with a step of 1/p input sample."""
    n = taps * p
    t = (np.arange(n + 1) - n / 2) / p              # in input samples
    fc = 0.5                                         # middle of the transition
    h = 2 * fc * np.sinc(2 * fc * t) * np.kaiser(n + 1, beta)
    # unity gain at every phase: sum_k h[k*p + e] = 1
    hp = h[:n].reshape(taps, p)
    g = hp.sum(axis=0)
    h[:n] = (hp / g).reshape(-1)
    h[n] = h[0] / g[0]
    return h


def tables(h=None, taps=TAPS, p=P):
    """Integer coefficients: array [taps][ROW] (int32), entries > p - zeros."""
    if h is None:
        h = prototype()
    q = np.zeros((taps, ROW), dtype=np.int32)
    for k in range(taps):
        q[k, :p + 1] = np.clip(np.round(h[k * p: k * p + p + 1] * (1 << FRAC)),
                               -CMAX, CMAX)
    return q


def response(h, nfft=1 << 20, p=P):
    """Prototype response (dB) at frequencies in fractions of Fin: (f, db)."""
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
