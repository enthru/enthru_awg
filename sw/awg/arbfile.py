"""Reading Arb waveforms from open formats (numpy 1.17+).

Real (the waveform is output as is) and complex I/Q (upconverted to the
DDS carrier). The file is never read into memory whole: data - np.memmap,
conversion in chunks (the board has ~470 MB RAM, the Arb buffer is 512 MB).

Formats (data type in SigMF notation: c/r - complex/real,
i/u/f - integer/unsigned/float, bit width, _le/_be):
  SigMF       .sigmf-meta + .sigmf-data, or a .sigmf archive (tar):
              core:datatype, core:sample_rate, core:frequency (carrier)
  WAV         PCM 8/16/24/32, float 32/64; 1 channel - real,
              2 channels - I/Q (left - I); auxi chunk (SDR#, HDSDR) - carrier
  raw         .cu8 (rtl_sdr), .cs8 (hackrf), .cs16/.sc16, .cf32/.cfile
              (GNU Radio), .cf64; real .u8 .s8 .s16 .s32 .f32 .f64
              (sample rate given separately, rate=)
  CSV/TXT     1 column - real, 2 - I/Q; a line "# rate=..." or
              "# sample_rate=..." sets the sample rate
  NPY         .npy: complex - I/Q, real; integers - full-scale codes

Scale: integers - to +/-1 by the full scale of the bit width, float - as is.
"""
import json
import os
import re
import struct
import tarfile

import numpy as np

# extension -> SigMF type
EXT_TYPES = {
    ".cu8": "cu8", ".cs8": "ci8", ".cs16": "ci16_le", ".sc16": "ci16_le",
    ".ci16": "ci16_le", ".cf32": "cf32_le", ".cfile": "cf32_le", ".fc32": "cf32_le",
    ".cf64": "cf64_le",
    ".u8": "ru8", ".s8": "ri8", ".s16": "ri16_le", ".s32": "ri32_le",
    ".f32": "rf32_le", ".f64": "rf64_le",
}
# short names -> SigMF type
ALIASES = {"cs8": "ci8", "cs16": "ci16_le", "sc16": "ci16_le", "cfile": "cf32_le",
           "cf32": "cf32_le", "fc32": "cf32_le", "cf64": "cf64_le", "ci16": "ci16_le",
           "u8": "ru8", "s8": "ri8", "s16": "ri16_le", "s32": "ri32_le",
           "f32": "rf32_le", "f64": "rf64_le"}
FORMATS = ["cu8", "ci8", "ci16_le", "ci32_le", "cf32_le", "cf64_le",
           "ru8", "ri8", "ri16_le", "ri32_le", "rf32_le", "rf64_le"]
FILE_EXTS = (tuple(EXT_TYPES) + (".wav", ".sigmf", ".sigmf-meta", ".sigmf-data",
                                 ".csv", ".txt", ".npy"))


class ArbFileError(Exception):
    pass


def parse_type(t):
    """SigMF type -> (iq, kind, bits, byteorder)."""
    t = ALIASES.get(t.lower(), t.lower())
    m = re.fullmatch(r"([cr])([fiu])(8|16|24|32|64)(_le|_be)?", t)
    if not m:
        raise ArbFileError("неизвестный тип данных %r" % t)
    iq, kind, bits, end = m.group(1) == "c", m.group(2), int(m.group(3)), m.group(4) or "_le"
    if kind == "f" and bits not in (32, 64) or bits == 24 and kind != "i":
        raise ArbFileError("неподдерживаемый тип данных %r" % t)
    return iq, kind, bits, "<" if end == "_le" else ">"


class Wave:
    """Waveform from a file: memmap + decoder. n - samples (complex for I/Q)."""

    def __init__(self, raw, iq, kind, bits, order, rate=None, center=None,
                 fmt="", path="", channels=None):
        self.iq, self.kind, self.bits, self.order = iq, kind, bits, order
        self.rate, self.center, self.fmt, self.path = rate, center, fmt, path
        self.ch = channels or (2 if iq else 1)       # words per sample
        if bits == 24:                               # 3 bytes, little-endian
            self.raw = raw.reshape(-1, 3 * self.ch)
        else:
            self.raw = raw.reshape(-1, self.ch) if self.ch > 1 else raw
        self.n = self.raw.shape[0]

    def _dec(self, r):
        """A raw chunk -> float32 (n, ch) or (n,)."""
        k, b = self.kind, self.bits
        if b == 24:
            u = r.reshape(r.shape[0], self.ch, 3).astype(np.int32)
            v = u[..., 0] | u[..., 1] << 8 | u[..., 2] << 16
            v = np.where(v & 0x80_0000, v - 0x100_0000, v).astype(np.float32) / 2.0 ** 23
            return v if self.ch > 1 else v[:, 0]
        if k == "f":
            return r.astype(np.float32)
        if k == "u":
            h = 2.0 ** (b - 1) - 0.5
            return ((r.astype(np.float32) - h) / h).astype(np.float32)
        return r.astype(np.float32) / np.float32(2.0 ** (b - 1))

    def chunks(self, start=0, count=None, size=1 << 21):
        """Samples in chunks: complex64 (I/Q) or float32."""
        end = self.n if count is None else min(self.n, start + count)
        for i in range(start, end, size):
            v = self._dec(self.raw[i:min(end, i + size)])
            if self.iq:
                yield (v[:, 0] + 1j * v[:, 1]).astype(np.complex64)
            elif v.ndim > 1:
                yield v[:, 0]
            else:
                yield v

    def peak(self, start=0, count=None):
        p = 0.0
        for c in self.chunks(start, count):
            if c.size:
                p = max(p, float(np.abs(c).max()))
        return p

    def info(self):
        return {"path": self.path, "fmt": self.fmt, "iq": self.iq, "samples": self.n,
                "rate": self.rate, "center": self.center,
                "duration": self.n / self.rate if self.rate else None}


# ---- format parsing ------------------------------------------------------------

def _mm(path, dtype, offset=0, nbytes=None):
    size = os.path.getsize(path) - offset if nbytes is None else nbytes
    n = size // np.dtype(dtype).itemsize
    if n <= 0:
        raise ArbFileError("%s: нет данных" % os.path.basename(path))
    return np.memmap(path, dtype=dtype, mode="r", offset=offset, shape=(n,))


def _typed(path, t, offset=0, nbytes=None, **kw):
    iq, kind, bits, order = parse_type(t)
    if bits == 24:
        dt = np.dtype("u1")
    else:
        dt = np.dtype("%s%s%d" % (order, {"f": "f", "i": "i", "u": "u"}[kind], bits // 8))
    raw = _mm(path, dt, offset, nbytes)
    w = 2 if iq else 1
    unit = 3 * w if bits == 24 else w
    raw = raw[: raw.size - raw.size % unit]
    return Wave(raw, iq, kind, bits, order, fmt=ALIASES.get(t, t), path=path, **kw)


def _sigmf_meta(meta):
    g = meta.get("global", {})
    t = g.get("core:datatype")
    if not t:
        raise ArbFileError("SigMF: нет core:datatype")
    caps = meta.get("captures") or [{}]
    return t, g.get("core:sample_rate"), caps[0].get("core:frequency"), \
        int(caps[0].get("core:sample_start", 0) or 0)


def _sigmf(path):
    if path.endswith(".sigmf"):                       # tar archive
        with tarfile.open(path) as tf:
            mems = tf.getmembers()
            mm = [m for m in mems if m.name.endswith(".sigmf-meta")]
            dm = [m for m in mems if m.name.endswith(".sigmf-data")]
            if not mm or not dm:
                raise ArbFileError("SigMF-архив: нет .sigmf-meta/.sigmf-data")
            meta = json.load(tf.extractfile(mm[0]))
            off, size = dm[0].offset_data, dm[0].size
        t, rate, center, s0 = _sigmf_meta(meta)
        w = _typed(path, t, off, size, rate=rate, center=center)
    else:
        base = re.sub(r"\.sigmf-(meta|data)$", "", path)
        with open(base + ".sigmf-meta") as f:
            meta = json.load(f)
        t, rate, center, s0 = _sigmf_meta(meta)
        w = _typed(base + ".sigmf-data", t, rate=rate, center=center)
    w.fmt = "SigMF " + w.fmt
    return w


def _wav(path):
    with open(path, "rb") as f:
        hdr = f.read(12)
        if len(hdr) < 12 or hdr[:4] not in (b"RIFF", b"RF64") or hdr[8:12] != b"WAVE":
            raise ArbFileError("WAV: не RIFF/WAVE")
        fmt = data = None
        center = None
        fsize = os.path.getsize(path)
        size64 = None
        while True:
            ch = f.read(8)
            if len(ch) < 8:
                break
            cid, sz = ch[:4], struct.unpack("<I", ch[4:])[0]
            pos = f.tell()
            if cid == b"ds64":
                b = f.read(min(sz, 28))
                size64 = struct.unpack("<Q", b[8:16])[0]
            elif cid == b"fmt ":
                b = f.read(min(sz, 40))
                tag, chans, rate, _, align, bits = struct.unpack("<HHIIHH", b[:16])
                if tag == 0xFFFE and len(b) >= 26:
                    tag = struct.unpack("<H", b[24:26])[0]
                fmt = (tag, chans, rate, bits, align)
            elif cid == b"auxi" and sz >= 36:
                b = f.read(36)
                center = struct.unpack("<I", b[32:36])[0] or None
            elif cid == b"data":
                n = size64 if (sz == 0xFFFF_FFFF and size64) else sz
                data = (pos, min(n, fsize - pos))
                sz = n
            f.seek(pos + sz + (sz & 1))
            if f.tell() >= fsize:
                break
    if not fmt or not data:
        raise ArbFileError("WAV: нет блока fmt или data")
    tag, chans, rate, bits, align = fmt
    if chans not in (1, 2):
        raise ArbFileError("WAV: %d каналов (нужно 1 — вещественный, 2 — I/Q)" % chans)
    if tag == 3:
        kind = "f"
    elif tag == 1:
        kind = "u" if bits == 8 else "i"
    else:
        raise ArbFileError("WAV: формат 0x%x не поддерживается" % tag)
    t = "%s%s%d%s" % ("c" if chans == 2 else "r", kind, bits, "" if bits == 8 else "_le")
    w = _typed(path, t, data[0], data[1], rate=float(rate), center=center)
    w.fmt = "WAV " + w.fmt
    return w


def _csv(path):
    rate = None
    rows = []
    with open(path) as f:
        for line in f:
            s = line.strip()
            if not s:
                continue
            m = re.match(r"#\s*(?:sample_)?rate\s*[=:]\s*([0-9.eE+-]+)", s)
            if m:
                rate = float(m.group(1))
                continue
            if s[0] in "#;/" or s[0].isalpha():
                continue
            parts = [p for p in re.split(r"[,;\s]+", s) if p]
            try:
                rows.append([float(p) for p in parts[:2]])
            except ValueError:
                continue
    if not rows:
        raise ArbFileError("CSV: нет чисел")
    ncol = min(len(r) for r in rows)
    a = np.array([r[:ncol] for r in rows], dtype=np.float32)
    iq = ncol >= 2
    raw = a[:, :2].reshape(-1) if iq else a[:, 0]
    w = Wave(raw, iq, "f", 32, "<", rate=rate, fmt="CSV", path=path)
    return w


def _npy(path):
    a = np.load(path, mmap_mode="r")
    a = a.reshape(-1)
    if a.dtype.kind == "c":
        bits = a.dtype.itemsize * 4
        raw = a.view("<f%d" % (bits // 8))
        return Wave(raw, True, "f", bits, "<", fmt="NPY " + str(a.dtype), path=path)
    if a.dtype.kind not in "iuf":
        raise ArbFileError("NPY: тип %s не поддерживается" % a.dtype)
    return Wave(a, False, a.dtype.kind, a.dtype.itemsize * 8, "<",
                fmt="NPY " + str(a.dtype), path=path)


def open_wave(path, fmt=None, rate=None):
    """Open a file. fmt - SigMF type/short name (for raw, overrides
    the extension); rate - sample rate, Hz (overrides the file)."""
    if not os.path.exists(path):
        raise ArbFileError("нет файла %s" % path)
    low = path.lower()
    ext = os.path.splitext(low)[1]
    if fmt and fmt not in ("auto", ""):
        w = _typed(path, fmt)
    elif low.endswith((".sigmf", ".sigmf-meta", ".sigmf-data")):
        w = _sigmf(path)
    elif ext == ".wav":
        w = _wav(path)
    elif ext in (".csv", ".txt"):
        w = _csv(path)
    elif ext == ".npy":
        w = _npy(path)
    elif ext in EXT_TYPES:
        w = _typed(path, EXT_TYPES[ext])
    else:
        raise ArbFileError("неизвестный формат %r — укажите fmt (%s)" % (ext, ", ".join(FORMATS)))
    if rate:
        w.rate = float(rate)
    return w


# ---- preview --------------------------------------------------------------------

def preview(w, start=0, count=None, gain=1.0, bins=600, nfft=1024, spec_max=1 << 22,
            full_max=1 << 23, win_len=8192):
    """Envelope (min/max over bins intervals) and spectrum (averaged over Hann
    windows, the first spec_max samples). I/Q: envelope of I and Q, two-sided
    spectrum (center - the carrier). Levels are in dB of full scale.
    Longer than full_max - the envelope over a win_len window at the start of each
    interval (the file is not read whole)."""
    end = w.n if count is None else min(w.n, start + count)
    n = max(0, end - start)
    if n == 0:
        return {"n": 0}
    edges = np.linspace(0, n, bins + 1).astype(np.int64)
    nb = min(bins, n)
    lo = np.full((2, nb), np.inf, np.float32)
    hi = np.full((2, nb), -np.inf, np.float32)
    if nb < bins:
        edges = np.arange(nb + 1, dtype=np.int64)
    win = np.hanning(nfft).astype(np.float32)
    acc = np.zeros(nfft)
    navg = 0
    pos = 0
    tail = np.zeros(0, np.complex64 if w.iq else np.float32)
    big = n > full_max
    if big:
        for b in range(nb):
            for c in w.chunks(start + int(edges[b]), win_len):
                c = c * np.float32(gain)
                for j, part in enumerate((c.real, c.imag) if w.iq else (c,)):
                    lo[j, b] = min(lo[j, b], part.min())
                    hi[j, b] = max(hi[j, b], part.max())
    for c in w.chunks(start, min(n, spec_max) if big else n):
        c = c * np.float32(gain)
        # envelope
        b0 = np.searchsorted(edges, pos, "right") - 1
        b1 = -1 if big else np.searchsorted(edges, pos + c.size - 1, "right") - 1
        for b in range(max(b0, 0), min(b1, nb - 1) + 1):
            s = c[max(edges[b] - pos, 0): min(edges[b + 1] - pos, c.size)]
            if s.size:
                for j, part in enumerate((s.real, s.imag) if w.iq else (s,)):
                    lo[j, b] = min(lo[j, b], part.min())
                    hi[j, b] = max(hi[j, b], part.max())
        # spectrum
        if pos < spec_max:
            d = np.concatenate([tail, c[: max(0, spec_max - pos)]])
            k = d.size // nfft
            if k:
                seg = d[: k * nfft].reshape(k, nfft) * win
                f = np.fft.fft(seg, axis=1) if w.iq else np.fft.rfft(seg, axis=1)
                p = (np.abs(f) ** 2).sum(axis=0)
                acc = acc[: p.size] + p if navg else p
                navg += k
            tail = d[k * nfft:]
        pos += c.size
    out = {"n": int(n), "iq": w.iq, "bins": int(nb), "sampled": big,
           "i_min": lo[0].tolist(), "i_max": hi[0].tolist()}
    if w.iq:
        out.update(q_min=lo[1].tolist(), q_max=hi[1].tolist())
    if navg:
        p = acc / navg / (win.sum() ** 2) * (1 if w.iq else 4)   # full-scale sine = 0 dB
        db = 10 * np.log10(np.maximum(p, 1e-20))
        if w.iq:
            db = np.fft.fftshift(db)
        out["spec"] = np.round(db, 1).tolist()
        out["spec_iq"] = w.iq
    return out
