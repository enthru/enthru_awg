#!/usr/bin/env python3
"""Checking modulation on the tb_mod samples (files mod_<name>.txt).

  fm, pm - sinusoidal modulation with beta = 2.4048 (zero of J0): the carrier
           must vanish (<= -40 dB below the largest component),
           first sidebands J1(beta) = 0.519.
  am     - depth 50 %: sidebands -12.04 dBc (+/-0.2 dB).
  fsk    - two peaks at 5 and 7 MHz of about equal power.
  psk    - per-symbol demodulation: phases 0/180 deg (+/-5 deg), the bit
           sequence satisfies the PRBS-15 recurrence.
  pwm    - duty per period within 25..75 % (+/-1 sample).
  tt     - two-tone: tone balance -6.02 dB, IMD3 below -80 dBc.
  mt     - multitone, 8 tones: samples match the exact model
           sum A_k*sin(phase_k) (phases of all tones from one reset) to within 2 LSB.
  pwmfull - square +/-32767, 0 <-> 100 %: the extremes are reached exactly - whole
           periods without a pulse and a solid "1".
"""
import sys

import numpy as np

FS = 122.88e6
FM = FS / 1024
fail = False


def load(n):
    return np.loadtxt("mod_%s.txt" % n)


def spectrum(y):
    w = np.blackman(len(y))
    Y = np.abs(np.fft.rfft((y - y.mean()) * w))
    return Y, np.fft.rfftfreq(len(y), 1 / FS)


def peak(Y, f, f0, tol=3):
    k = int(round(f0 / (f[1] - f[0])))
    return Y[max(0, k - tol):k + tol + 1].max()


def db(x):
    return 20 * np.log10(x)


def report(name, ok, msg):
    global fail
    fail |= not ok
    print("%-4s %s  %s" % (name, msg, "ok" if ok else "FAIL"))


for n in ("fm", "pm"):
    Y, f = spectrum(load(n))
    fc = 10e6
    ref = Y.max()
    car = db(peak(Y, f, fc) / ref)
    j1 = db((peak(Y, f, fc + FM) + peak(Y, f, fc - FM)) / 2 / ref)
    # at beta = 2.4048 the largest component is J1 = 0.519
    report(n, car <= -40 and abs(j1) < 0.3,
           "carrier %6.1f dB, J1 %5.2f dB (rel. max)" % (car, j1))

Y, f = spectrum(load("am"))
c = peak(Y, f, 10e6)
sb = db((peak(Y, f, 10e6 + FM) + peak(Y, f, 10e6 - FM)) / 2 / c)
report("am", abs(sb - db(0.25)) < 0.2, "sidebands %6.2f dBc (exp %.2f)" % (sb, db(0.25)))

Y, f = spectrum(load("fsk"))
p5, p7, ref = peak(Y, f, 5e6, 40), peak(Y, f, 7e6, 40), Y.max()
report("fsk", max(p5, p7) == ref and abs(db(p5 / p7)) < 1.0,
       "5 MHz %5.1f dB, 7 MHz %5.1f dB (rel. max)" % (db(p5 / ref), db(p7 / ref)))

# BPSK: symbol = 128 samples, carrier fs/16
y = load("psk")
L = 128
best = None
for off in range(L):
    nsym = (len(y) - off) // L
    s = y[off:off + nsym * L].reshape(nsym, L)
    t = np.arange(L)
    z = s @ np.exp(-2j * np.pi * t / 16)
    q = np.abs(z).min()
    if best is None or q > best[0]:
        best = (q, off, z)
_, off, z = best
ph = np.angle(z * np.exp(-1j * np.angle(z[0])), deg=True)
bits = (np.abs(ph) > 90).astype(int)
err = np.minimum(np.abs(ph), 180 - np.abs(ph)).max()
b = bits[1:-1]
rec = [b[i + 15] == (b[i] ^ b[i + 1]) for i in range(len(b) - 15)]
rec_inv = [(1 - b[i + 15]) == ((1 - b[i]) ^ (1 - b[i + 1])) for i in range(len(b) - 15)]
okrec = all(rec) or all(rec_inv)
report("psk", err < 5 and okrec and 0 < b.sum() < len(b),
       "phase err %.2f°, %d symbols, PRBS-15 recurrence %s"
       % (err, len(b), "ok" if okrec else "broken"))

# PWM: carrier period 128 samples
y = load("pwm")
L = 128
pos = y > 0
start = np.argmax(pos[1:] & ~pos[:-1]) + 1   # first rise
nper = (len(y) - start) // L
d = pos[start:start + nper * L].reshape(nper, L).sum(1) / L
report("pwm", abs(d.min() - 0.25) <= 1.5 / L and abs(d.max() - 0.75) <= 1.5 / L,
       "duty %.3f .. %.3f over %d periods" % (d.min(), d.max(), nper))

# PWM 0..100 %: at the extremes - whole periods without a pulse and a solid "1"
y = load("pwmfull")
pos = y > 0
start = np.argmax(pos[1:] & ~pos[:-1]) + 1
nper = (len(y) - start) // L
d = pos[start:start + nper * L].reshape(nper, L).sum(1) / L
report("pwm0..100", (d == 0).sum() >= 25 and (d == 1).sum() >= 25 and ((d == 0) | (d == 1)).sum() >= nper - 4,
       "duty %.3f .. %.3f, periods at 0%%: %d, at 100%%: %d"
       % (d.min(), d.max(), (d == 0).sum(), (d == 1).sum()))

# two-tone 10 / 10.48 MHz, A2/A1 = 1/2: balance -6.02 dB, IMD3 - quantization only
y = load("tt")
Y, f = spectrum(y)
f1, f2 = 10e6, 10e6 + 4 * FM
p1, p2 = peak(Y, f, f1), peak(Y, f, f2)
im = max(peak(Y, f, 2 * f1 - f2), peak(Y, f, 2 * f2 - f1))
bal, imd = db(p2 / p1), db(im / p1)
report("tt", abs(bal - db(0.5)) < 0.1 and imd < -80 and np.abs(y).max() <= 8192,   # −32767 >> 2 = −8192
       "tone2 %5.2f dB (exp %.2f), IMD3 %6.1f dBc, peak %d"
       % (bal, db(0.5), imd, np.abs(y).max()))

# multitone: exact model from FTW/POFF/A in mod_mt_params.txt, searching for the offset n0
y = load("mt")
prm = np.loadtxt("mod_mt_params.txt", dtype=np.int64)
best = (1e9, -1)
for n0 in range(0, 200):
    m = np.arange(len(y), dtype=object) + n0
    x = np.zeros(len(y))
    for ftw, poff, a in prm:
        ph = np.array([((int(ftw) * int(k)) % 2**48 >> 16) + int(poff) for k in m[:256]], dtype=np.float64)
        x[:256] += a * np.sin(2 * np.pi * (ph % 2**32) / 2**32)
    e = np.abs(x[:256] * 32767.75 / 32768 * 32767 / 32768 / 4 - y[:256]).max()
    if e < best[0]:
        best = (e, n0)
n0 = best[1]
m = np.arange(len(y)) + n0
x = np.zeros(len(y))
for ftw, poff, a in prm:
    ph = np.array([((int(ftw) * int(k)) % 2**48 >> 16) + int(poff) for k in m], dtype=np.float64)
    x += a * np.sin(2 * np.pi * (ph % 2**32) / 2**32)
err = np.abs(x * 32767.75 / 32768 * 32767 / 32768 / 4 - y).max()
report("mt", err <= 2.0, "8 tones vs model: max err %.2f LSB (n0 %d), peak %d"
       % (err, n0, np.abs(y).max()))

print("FAIL" if fail else "PASS")
sys.exit(1 if fail else 0)
