"""Arb rate conversion for the z010 profile (the PL has no polyphase arb_resamp).

The PL has a 5th-order CIC interpolator xR, R = 2^k (arb_cic.sv): from
samples at Fc = fs/R it produces fs. When loading, the software
resamples a file at Fin to Fc with a margin of at least OS = 4
(Fc >= 4*Fin) and also compensates the CIC passband droop:

  Fin -> [compensator 1/H_cic, rate Fin] -> [insert up, low-pass, decimate
  down] -> Fc = Fin·up/down -> PL: CIC ×2^k -> fs

Both stages are one polyphase filter (the compensator, stretched up times,
convolved with the low-pass). Low-pass as in arb_resamp: passband 0.4*Fin, rejection from
0.6*Fin (Kaiser, ~95 dB). CIC images with a passband <= 0.1*Fc are below -95 dB.

If Fin > fs/(2*OS) (no CIC needed) - resampling straight to fs, k = 0
(PL in bypass). up/down - the exact fraction Fc/Fin if the numerator <= UP_MAX,
otherwise the nearest one (frequency error - in plan()['err']).

Resampling is streamed, in chunks (board memory): read(s, c) - samples s...s+c-1
of the original recording (outside 0...n-1 - wrapped for periodic, otherwise zeros).

numpy + scipy.signal only (scipy 1.3 on the board).
"""
from fractions import Fraction
import math

import numpy as np

N = 5            # CIC order (= arb_cic.N)
K_MAX = 16       # R <= 2^16 (= arb_cic.K_MAX)
OS = 4           # Fc >= OS·Fin
UP_MAX = 4096
PASS = 0.40      # passband, fraction of Fin (as resamp.PASS)
ATTEN = 95.0     # dB, low-pass
COMP_TAPS = 31   # CIC droop compensator (at rate Fin)
BLOCK = 1 << 18  # output samples per chunk


def cic_response(nu, k):
    """CIC x2^k response (order N) at frequencies nu in fractions of the input rate Fc."""
    r = 1 << k
    nu = np.asarray(nu, dtype=float)
    num = np.sin(np.pi * nu)
    den = r * np.sin(np.pi * nu / r)
    with np.errstate(invalid="ignore", divide="ignore"):
        h = np.where(np.abs(den) < 1e-300, 1.0, num / den)
    return np.abs(h) ** N


def plan(fin, fs):
    """Resampling parameters for rate Fin: dict k, fc, up, down,
    rate (the exact rate the recording is brought to), err (relative error)."""
    fin = float(fin)
    if not 0 < fin <= fs * (1 + 1e-6):
        raise ValueError("частота отсчётов %g Гц вне 0…%g" % (fin, fs))
    if abs(fin - fs) <= 1e-6 * fs:
        return {"k": 0, "fc": float(fs), "up": 1, "down": 1, "rate": float(fs), "err": 0.0}
    k = 0
    if fin * OS <= fs / 2:
        k = min(K_MAX, int(math.floor(math.log2(fs / (OS * fin)))))
        while k > 0 and fs / (1 << k) < OS * fin:      # log2 rounding
            k -= 1
    fc = Fraction(int(round(fs))) / (1 << k)
    ratio = fc / Fraction(fin).limit_denominator(1 << 40)
    if ratio.numerator > UP_MAX:
        ratio = ratio.limit_denominator(max(1, int(UP_MAX / float(ratio))))
    up, down = ratio.numerator, ratio.denominator
    rate = float(fc / ratio)
    return {"k": k, "fc": float(fc), "up": up, "down": down, "rate": rate,
            "err": rate / fin - 1.0}


def comp_taps(fin, fc, k, taps=COMP_TAPS):
    """CIC droop compensator at rate Fin: 1/H_cic(f/Fc) up to Fin/2."""
    from scipy import signal
    if k == 0:
        return np.ones(1)
    f = np.linspace(0, 0.5, 257)                         # fractions of Fin
    g = 1.0 / cic_response(f * fin / fc, k)
    return signal.firwin2(taps, f * 2, g, window=("kaiser", 6.0))


def _lowpass(up, cutoff, width):
    """Kaiser low-pass at rate up*F (cutoff, width - in fractions of Nyquist), gain up."""
    from scipy import signal
    ntaps, beta = signal.kaiserord(ATTEN, width)
    return signal.firwin(ntaps | 1, cutoff, window=("kaiser", beta)) * up


def design(p, fin):
    """Resampling stages: list of (up, down, h). The first is the CIC droop
    compensator (FIR at rate Fin).

    Fc/Fin >= 2 - two stages: x2 with a steep 0.4...0.6*Fin transition (a short
    filter at 2*Fin), then xFc/(2*Fin) with a wide 0.4...1.4*Fin transition -
    ~5 times fewer multiplications per sample than a single stage."""
    up, down = p["up"], p["down"]
    if up == 1 and down == 1:
        st = [[1, 1, np.ones(1)]]
    elif up >= 2 * down:
        r = Fraction(up, 2 * down)
        u2, d2 = r.numerator, r.denominator
        st = [[2, 1, _lowpass(2, 0.5, 1 - 2 * PASS)]]
        if u2 != 1 or d2 != 1:
            # the stage 2 input is occupied up to 0.6*Fin (stage 1 transition), its image starts
            # at 2*Fin - 0.6*Fin: passband 0.4*Fin, rejection from 1.4*Fin
            st.append([u2, d2, _lowpass(u2, 0.9 / u2, 1.0 / u2)])
    else:
        st = [[up, down, _lowpass(up, 1.0 / up, 2 * (1 - 2 * PASS) / up)]]
    c = comp_taps(fin, p["fc"], p["k"])
    if c.size > 1:
        st.insert(0, [1, 1, c])                 # as a separate stage at Fin: cheaper than in the convolution
    return [tuple(x) for x in st]


class _Stage:
    """One up/down stage: get(m0, m1) - output samples m0...m1-1 given
    input src(s, c) (any indices: wrapping or zeros is up to src)."""

    def __init__(self, src, up, down, h):
        self.src, self.up, self.down = src, up, down
        d = (h.size - 1) // 2                     # delay is a multiple of down
        z = (-d) % down
        h = np.concatenate([np.zeros(z), h]) if z else h
        self.h = h.astype(np.float32)             # with complex64 - computed in single precision
        self.dly = (d + z) // down

    def get(self, m0, m1):
        from scipy import signal
        up, down, h = self.up, self.down, self.h
        if up == 1 and down == 1 and h.size == 1:
            return self.src(m0, m1 - m0) * h[0]
        L, D = h.size, self.dly * down
        jlo = -(-(m0 * down + D - (L - 1)) // up)
        jhi = ((m1 - 1) * down + D) // up
        s0 = (jlo // down) * down
        y = signal.upfirdn(h, self.src(s0, jhi + 1 - s0), up, down)
        a = m0 + self.dly - s0 * up // down
        return y[a:a + (m1 - m0)]


class Stream:
    """Resampled recording: n_out samples at rate p['fc'], chunks()."""

    def __init__(self, read, n, fin, fs, iq, periodic, rep_max=1 << 20):
        self.p = p = plan(fin, fs)
        self.read, self.n, self.iq, self.periodic = read, n, iq, periodic
        up, down = p["up"], p["down"]
        self.stages = design(p, fin)
        src = self._src
        for u, d, h in self.stages:
            src = self._chain(src, u, d, h)
        self._out = src
        # length: for periodic - a whole number of periods (n*up/down is an integer)
        rep = 1
        if periodic:
            g = down // math.gcd(n * up, down)
            if g > 1 and n * g <= rep_max:
                rep = g
        self.rep = rep
        tot = n * rep * up
        self.n_out = tot // down if periodic else -(-tot // down)

    @staticmethod
    def _chain(src, u, d, h):
        st = _Stage(src, u, d, h)
        return lambda s, c: st.get(s, s + c)

    def _src(self, s, c):
        """Samples s...s+c-1 (wrapping or zeros outside the recording), float/complex."""
        n = self.n
        dt = np.complex64 if self.iq else np.float32
        out = np.zeros(c, dt)
        i = 0
        while i < c:
            j = s + i
            if self.periodic:
                j %= n
                m = min(c - i, n - j)
            elif j < 0:
                m = min(c - i, -j)
                i += m
                continue
            elif j >= n:
                break
            else:
                m = min(c - i, n - j)
            out[i:i + m] = self.read(j, m)
            i += m
        return out

    def chunks(self, block=BLOCK):
        for m0 in range(0, self.n_out, block):
            yield self._out(m0, min(block, self.n_out - m0))


def cic_model(x, k):
    """Exact (integer) model of arb_cic: int16 input codes at Fc ->
    output at fs, from the zero state; the first output sample is in the clock
    when x[0] reaches the integrators. As in the PL: combs, zero insertion,
    integrators modulo (int64 instead of 80 bits - exact for k <= 11)."""
    r = 1 << k
    c = np.asarray(x, dtype=np.int64)
    for _ in range(N):
        c = np.diff(c, prepend=0)
    y = np.zeros(c.size * r, dtype=np.int64)
    y[::r] = c
    with np.errstate(over="ignore"):
        for _ in range(N):
            y = np.cumsum(y)
    return y >> ((N - 1) * k)
