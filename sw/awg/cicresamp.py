"""Пересчёт частоты Arb для профиля z010 (в PL нет полифазного arb_resamp).

В PL — CIC-интерполятор 5-го порядка ×R, R = 2^k (arb_cic.sv): из
отсчётов с частотой Fc = fs/R делает fs. Программа при загрузке
пересчитывает файл с частотой Fin в Fc с запасом не меньше OS = 4
(Fc >= 4·Fin) и заодно компенсирует спад АЧХ CIC в полосе:

  Fin -> [компенсатор 1/H_cic, частота Fin] -> [вставка up, ФНЧ, прореживание
  down] -> Fc = Fin·up/down -> PL: CIC ×2^k -> fs

Обе ступени — один полифазный фильтр (компенсатор, растянутый в up раз,
свёрнут с ФНЧ). ФНЧ — как у arb_resamp: полоса 0.4·Fin, подавление с
0.6·Fin (Кайзер, ~95 дБ). Образы CIC при полосе <= 0.1·Fc — ниже −95 дБ.

Если Fin > fs/(2·OS) (CIC не нужен) — пересчёт прямо в fs, k = 0
(PL в обходе). up/down — точная дробь Fc/Fin, если числитель <= UP_MAX,
иначе ближайшая (ошибка частоты — в plan()['err']).

Пересчёт потоковый, кусками (память платы): read(s, c) — отсчёты s…s+c−1
исходной записи (вне 0…n−1 — по кругу для periodic, иначе нули).

Только numpy + scipy.signal (scipy 1.3 на плате).
"""
from fractions import Fraction
import math

import numpy as np

N = 5            # порядок CIC (= arb_cic.N)
K_MAX = 16       # R <= 2^16 (= arb_cic.K_MAX)
OS = 4           # Fc >= OS·Fin
UP_MAX = 4096
PASS = 0.40      # полоса пропускания, доля Fin (как resamp.PASS)
ATTEN = 95.0     # дБ, ФНЧ
COMP_TAPS = 31   # компенсатор спада CIC (на частоте Fin)
BLOCK = 1 << 18  # выходных отсчётов на кусок


def cic_response(nu, k):
    """АЧХ CIC ×2^k (порядок N) на частотах nu в долях входной частоты Fc."""
    r = 1 << k
    nu = np.asarray(nu, dtype=float)
    num = np.sin(np.pi * nu)
    den = r * np.sin(np.pi * nu / r)
    with np.errstate(invalid="ignore", divide="ignore"):
        h = np.where(np.abs(den) < 1e-300, 1.0, num / den)
    return np.abs(h) ** N


def plan(fin, fs):
    """Параметры пересчёта для частоты Fin: dict k, fc, up, down,
    rate (точная частота, к которой приводится запись), err (отн. ошибка)."""
    fin = float(fin)
    if not 0 < fin <= fs * (1 + 1e-6):
        raise ValueError("частота отсчётов %g Гц вне 0…%g" % (fin, fs))
    if abs(fin - fs) <= 1e-6 * fs:
        return {"k": 0, "fc": float(fs), "up": 1, "down": 1, "rate": float(fs), "err": 0.0}
    k = 0
    if fin * OS <= fs / 2:
        k = min(K_MAX, int(math.floor(math.log2(fs / (OS * fin)))))
        while k > 0 and fs / (1 << k) < OS * fin:      # округление log2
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
    """Компенсатор спада CIC на частоте Fin: 1/H_cic(f/Fc) до Fin/2."""
    from scipy import signal
    if k == 0:
        return np.ones(1)
    f = np.linspace(0, 0.5, 257)                         # доли Fin
    g = 1.0 / cic_response(f * fin / fc, k)
    return signal.firwin2(taps, f * 2, g, window=("kaiser", 6.0))


def _lowpass(up, cutoff, width):
    """ФНЧ Кайзера на частоте up·F (cutoff, width — в долях Найквиста), усиление up."""
    from scipy import signal
    ntaps, beta = signal.kaiserord(ATTEN, width)
    return signal.firwin(ntaps | 1, cutoff, window=("kaiser", beta)) * up


def design(p, fin):
    """Ступени пересчёта: список (up, down, h). Первая — компенсатор спада
    CIC (КИХ на частоте Fin).

    Fc/Fin >= 2 — две ступени: ×2 с крутым переходом 0.4…0.6·Fin (короткий
    фильтр на 2·Fin), затем ×Fc/(2·Fin) с широким переходом 0.4…1.4·Fin —
    в ~5 раз меньше умножений на отсчёт, чем одной ступенью."""
    up, down = p["up"], p["down"]
    if up == 1 and down == 1:
        st = [[1, 1, np.ones(1)]]
    elif up >= 2 * down:
        r = Fraction(up, 2 * down)
        u2, d2 = r.numerator, r.denominator
        st = [[2, 1, _lowpass(2, 0.5, 1 - 2 * PASS)]]
        if u2 != 1 or d2 != 1:
            # вход ступени 2 занят до 0.6·Fin (переход ступени 1), его образ —
            # от 2·Fin − 0.6·Fin: полоса 0.4·Fin, подавление с 1.4·Fin
            st.append([u2, d2, _lowpass(u2, 0.9 / u2, 1.0 / u2)])
    else:
        st = [[up, down, _lowpass(up, 1.0 / up, 2 * (1 - 2 * PASS) / up)]]
    c = comp_taps(fin, p["fc"], p["k"])
    if c.size > 1:
        st.insert(0, [1, 1, c])                 # отдельной ступенью на Fin: дешевле, чем в свёртке
    return [tuple(x) for x in st]


class _Stage:
    """Одна ступень up/down: get(m0, m1) — выходные отсчёты m0…m1−1 при
    входе src(s, c) (любые индексы: по кругу или нули — решает src)."""

    def __init__(self, src, up, down, h):
        self.src, self.up, self.down = src, up, down
        d = (h.size - 1) // 2                     # задержка — кратна down
        z = (-d) % down
        h = np.concatenate([np.zeros(z), h]) if z else h
        self.h = h.astype(np.float32)             # с complex64 — расчёт в одинарной точности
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
    """Пересчитанная запись: n_out отсчётов на частоте p['fc'], chunks()."""

    def __init__(self, read, n, fin, fs, iq, periodic, rep_max=1 << 20):
        self.p = p = plan(fin, fs)
        self.read, self.n, self.iq, self.periodic = read, n, iq, periodic
        up, down = p["up"], p["down"]
        self.stages = design(p, fin)
        src = self._src
        for u, d, h in self.stages:
            src = self._chain(src, u, d, h)
        self._out = src
        # длина: для periodic — целое число периодов (n·up/down целое)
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
        """Отсчёты s…s+c−1 (по кругу или нули вне записи), float/complex."""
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
    """Точная (целочисленная) модель arb_cic: входные коды int16 на Fc ->
    выход на fs, с нулевого состояния; первый выходной отсчёт — в такте
    прихода x[0] на интеграторы. Как в PL: гребёнки, вставка нулей,
    интеграторы по модулю (int64 вместо 80 бит — точно при k <= 11)."""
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
