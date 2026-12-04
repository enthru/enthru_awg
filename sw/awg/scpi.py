#!/usr/bin/env python3
"""AWG SCPI server: raw TCP (port 5025), IEEE 488.2 + a command tree in the style
of common function generators. Command list - docs/en/scpi.md.

Usually started from web.py (--scpi-port, the same Awg object, shared
settings persistence and Arb directory). Standalone:
  sudo python3 scpi.py [--port 5025] [--sim]

stdlib only (Python 3.8+). Error messages are in English (as is customary
in SCPI); AwgError texts are translated through i18n.
"""
import argparse
import collections
import itertools
import math
import os
import re
import socket
import socketserver
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from awg import (ARB_DIR, CH2_DEFAULTS, COUPLE_DEFAULTS, ROUTE_DEFAULTS, MOD_DEFAULTS, SWEEP_DEFAULTS, TRIG_DEFAULTS,  # noqa: E402
                 TT_DEFAULTS, Awg, AwgError)
from i18n import tr  # noqa: E402

PORT = 5025
ERRQ_MAX = 20
MSG_MAX = 1 << 16          # message length without data blocks
NCYC_MAX = 2**32 - 1
INF_NR = "9.9E+37"         # SCPI: "infinity" in responses

ERRORS = {
    -100: "Command error", -102: "Syntax error", -104: "Data type error",
    -108: "Parameter not allowed", -109: "Missing parameter", -113: "Undefined header",
    -131: "Invalid suffix", -151: "Invalid string data", -200: "Execution error",
    -221: "Settings conflict", -222: "Data out of range", -224: "Illegal parameter value",
    -250: "Mass storage error", -256: "File name not found", -257: "File name error",
    -350: "Queue overflow", -363: "Input buffer overrun",
}


class ScpiError(Exception):
    def __init__(self, code, info=None):
        super().__init__(code, info)
        self.code, self.info = code, info

    def text(self):
        s = ERRORS.get(self.code, "Error")
        if self.info:
            s += "; " + str(self.info)
        return '%d,"%s"' % (self.code, s.replace('"', "'"))


# ---- mnemonics and command tree ---------------------------------------------
_SUFFIX = re.compile(r"^([A-Z_]+?)(\d+)$")


class Mn:
    """Mnemonic: the short form is the capital letters (FREQuency -> FREQ)."""
    __slots__ = ("short", "long", "opt")

    def __init__(self, m, opt=False):
        self.short = "".join(c for c in m if not c.islower())
        self.long, self.opt = m.upper(), opt

    def match(self, tok):
        if tok in (self.short, self.long):
            return True
        m = _SUFFIX.match(tok)       # SOUR1, OUTP1 - channel one
        return bool(m) and m.group(2) == "1" and m.group(1) in (self.short, self.long)


def _pattern(p):
    return [Mn(n.strip("[]"), n.startswith("[")) for n in p.split(":")]


def _match(pat, toks, i=0, j=0):
    if j == len(toks):
        return all(n.opt for n in pat[i:])
    if i == len(pat):
        return False
    n = pat[i]
    return ((n.match(toks[j]) and _match(pat, toks, i + 1, j + 1))
            or (n.opt and _match(pat, toks, i + 1, j)))


CMDS = []      # (nodes, set, query)
COMMON = {}    # "*IDN?" -> fn


def cmd(pattern, set=None, query=None):   # noqa: A002
    CMDS.append((_pattern(pattern), set, query))


def common(name):
    def deco(fn):
        COMMON[name] = fn
        return fn
    return deco


def _lookup(toks, q):
    for pat, s, g in CMDS:
        fn = g if q else s
        if fn and _match(pat, toks):
            return fn
    return None


# ---- parameter parsing -------------------------------------------------------
def _split(s, sep):
    """Split by sep outside quotes."""
    out, cur, q = [], [], None
    for c in s:
        if q:
            if c == q:
                q = None
        elif c in "\"'":
            q = c
        elif c == sep:
            out.append("".join(cur))
            cur = []
            continue
        cur.append(c)
    if q:
        raise ScpiError(-151, "unterminated string")
    out.append("".join(cur))
    return out


class Block:
    """Data block #<n><len><data>; the data goes to a temporary file."""

    def __init__(self, path, size):
        self.path, self.size, self.used = path, size, False

    def drop(self):
        if not self.used:
            try:
                os.remove(self.path)
            except OSError:
                pass


_NUM = re.compile(r"^([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*([A-Za-z%]*)$")
_PRE = {"": 1.0, "G": 1e9, "MA": 1e6, "K": 1e3, "M": 1e-3, "U": 1e-6, "N": 1e-9, "P": 1e-12}


def _text(p):
    if isinstance(p, Block):
        raise ScpiError(-104, "block data not allowed")
    return p


def number(p, unit=None, lo=None, hi=None, mn=None, mx=None, dflt=None):
    """Number with a unit (unit - base unit: HZ, S, PCT, DEG, DB..., a tuple - alternatives)
    and the words MIN/MAX/DEF. Outside [lo, hi] - error -222."""
    s = _text(p).strip()
    u = s.upper()
    for kws, val in ((("MIN", "MINIMUM"), mn), (("MAX", "MAXIMUM"), mx), (("DEF", "DEFAULT"), dflt)):
        if u in kws:
            if val is None:
                raise ScpiError(-224, s)
            return float(val)
    m = _NUM.match(s)
    if not m:
        raise ScpiError(-104, s)
    x, sfx = float(m.group(1)), m.group(2).upper()
    if sfx:
        k = None
        for base in ((unit,) if isinstance(unit, str) else unit or ()):
            if sfx.endswith(base):
                pre = sfx[:-len(base)]
                k = 1e6 if base == "HZ" and pre == "M" else _PRE.get(pre)   # MHZ - mega
                if k is not None:
                    break
        if k is None:
            raise ScpiError(-131, sfx)
        x *= k
    if (lo is not None and x < lo) or (hi is not None and x > hi):
        raise ScpiError(-222, s)
    return x


def integer(p, lo, hi, special=None):
    u = _text(p).strip().upper()
    if special and u in special:
        return special[u]
    x = number(p, lo=lo, hi=hi, mn=lo, mx=hi)
    return int(round(x))


def boolean(p):
    u = _text(p).strip().upper()
    if u == "ON":
        return True
    if u == "OFF":
        return False
    return number(p) != 0


def choice(p, table):
    u = _text(p).strip().upper()
    for mnem, val in table:
        if Mn(mnem).match(u):
            return val
    raise ScpiError(-224, p.strip())


def short(table, val):
    for mnem, v in table:
        if v == val:
            return Mn(mnem).short
    return str(val).upper()


def string(p):
    s = _text(p).strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        return s[1:-1].replace(s[0] * 2, s[0])
    if s and not any(c in s for c in "\"'"):
        return s
    raise ScpiError(-151, s)


def nr(x):
    return "%.12G" % x


def nb(x):
    return "1" if x else "0"


def qs(s):
    return '"%s"' % str(s).replace('"', '""')


def _one(args):
    if not args:
        raise ScpiError(-109)
    if len(args) > 1:
        raise ScpiError(-108)
    return args[0]


def _none(args):
    if args:
        raise ScpiError(-108)


# ---- instrument state and session -------------------------------------------
MEM_DEFAULTS = {
    "spacing": "lin", "bmode": "trig", "binf": False,
    "arb_fmt": None, "arb_rate": None, "arb_gain": 1.0, "arb_norm": True,
    "arb_start": 0, "arb_count": None, "arb_mode": "loop",
    "seq_steps": [],   # ARB:SEQ:STEP: {file, loops, wait, mark, stop, next (0-based|None)}
}


class Device:
    """Shared by all connections: Awg, the Arb directory and SCPI settings that
    are not in Awg (sweep type and burst mode while they are off; ARB:LOAD parameters)."""

    def __init__(self, awg, arb_dir):
        self.awg, self.arb_dir = awg, arb_dir
        self.mem = dict(MEM_DEFAULTS)
        self.mem2 = dict(MEM_DEFAULTS)   # the same for SOURce2
        self.last = {}       # values as set: a query returns them, not the register quantum
        self._n = itertools.count()

    def shown(self, key, v):
        """Value for the response: the one set if the instrument holds it to within
        a register step (VOLT 0.5 -> 0.5, not 0.500015); otherwise the actual one."""
        lv = self.last.get(key)
        if isinstance(v, float) and isinstance(lv, (int, float)) and not isinstance(lv, bool):
            if abs(v - lv) <= max(1e-4 * abs(lv), 1.0 / 32767):
                return float(lv)
        return v

    def spill(self):
        os.makedirs(self.arb_dir, exist_ok=True)
        return os.path.join(self.arb_dir, ".scpi-%d-%d.part" % (os.getpid(), next(self._n)))

    def path(self, name):
        name = re.sub(r"[^\w.+-]", "_", os.path.basename(str(name)))
        if not name or name.startswith(".") or name.endswith(".part"):
            raise ScpiError(-257, name)
        return os.path.join(self.arb_dir, name)


class Session:
    """Connection: error queue, 488.2 status registers, current path."""

    def __init__(self, dev):
        self.dev, self.a = dev, dev.awg
        self.err = collections.deque()
        self.esr = self.ese = self.sre = 0
        self.path = []
        self.dl_name = None

    def push(self, e):
        if len(self.err) >= ERRQ_MAX:
            self.err[-1] = ScpiError(-350)
        else:
            self.err.append(e)
        c = -e.code
        self.esr |= (0x20 if 100 <= c < 200 else 0x10 if 200 <= c < 300
                     else 0x08 if 300 <= c < 400 else 0x04 if 400 <= c < 500 else 0)

    def stb(self):
        s = (4 if self.err else 0) | (0x20 if self.esr & self.ese else 0)
        return s | (0x40 if s & self.sre else 0)

    def execute(self, text, blocks=()):
        """One message (units separated by ';') -> list of responses to queries.
        A failing unit is skipped (the error goes to the queue), the rest execute."""
        out = []
        self.path = []        # a new message starts from the root (IEEE 488.2)
        try:
            units = _split(text, ";")
        except ScpiError as e:
            self.push(e)
            return out
        for unit in units:
            unit = unit.strip()
            if not unit:
                continue
            try:
                r = self._unit(unit, blocks)
            except ScpiError as e:
                self.push(e)
                continue
            except AwgError as e:
                self.push(ScpiError(-200, tr(str(e), "en")))
                continue
            except OSError as e:
                self.push(ScpiError(-250, e.strerror or str(e)))
                continue
            except (ValueError, TypeError) as e:
                self.push(ScpiError(-224, str(e)))
                continue
            except Exception as e:  # noqa: BLE001 - the connection must not drop
                self.push(ScpiError(-200, "%s: %s" % (type(e).__name__, e)))
                continue
            if r is not None:
                out.append(r)
        return out

    def _unit(self, unit, blocks):
        m = re.match(r"(\S+)\s*(.*)$", unit, re.S)
        hdr, rest = m.group(1), m.group(2).strip()
        q = hdr.endswith("?")
        h = hdr[:-1] if q else hdr
        if "?" in h or not h:
            raise ScpiError(-102, hdr)
        args = []
        if rest:
            for x in _split(rest, ","):
                x = x.strip()
                if not x:
                    raise ScpiError(-109)
                b = re.match(r"^\x01(\d+)\x01$", x)
                args.append(blocks[int(b.group(1))] if b else x)
        if h.startswith("*"):
            fn = COMMON.get(h.upper() + ("?" if q else ""))
            if not fn:
                raise ScpiError(-113, hdr)
            r = fn(self, args)
            return r if q else None
        toks = h.lstrip(":").upper().split(":")
        if "" in toks:
            raise ScpiError(-102, hdr)
        # from the current node up to the root: after SOUR2:FUNC:SQU:DCYC the command POW
        # is found as SOUR2:POW (channel 2), not as the root POW (channel 1)
        cands = ([toks] if h.startswith(":") or not self.path
                 else [self.path[:k] + toks for k in range(len(self.path), -1, -1)])
        for t in cands:
            fn = _lookup(t, q)
            if fn:
                self.path = t[:-1]
                r = fn(self, args)
                return r if q else None
        raise ScpiError(-113, hdr)

    # helpers
    def st(self):
        return self.a.state()

    def set(self, **kw):
        self.a.set(**kw)


# ---- IEEE 488.2 common commands ----------------------------------------------
@common("*IDN?")
def _idn(s, a):
    _none(a)
    return "enthru,AWG1,0,%s" % s.st()["version"]


@common("*RST")
def _rst(s, a):
    _none(a)
    reset(s.dev)


def reset(dev):
    """Initial state: output off, 1 MHz sine, 0 dBFS, everything else off."""
    aw = dev.awg
    if aw.version >= 0x0003_0008:
        aw.arb_stop()
    kw = dict(MOD_DEFAULTS, **SWEEP_DEFAULTS)
    kw.update(TRIG_DEFAULTS)
    kw.update(TT_DEFAULTS)
    aw.enable(False)
    aw.set(wave="sine", freq=1e6, ampl=1.0, offset=0.0, duty=0.5, phase=0.0,
           bandlimit=True, **kw)
    aw.set_atten(0.0)
    if aw._ch2_avail():
        aw.set(**CH2_DEFAULTS, **{"ch2_" + k: v for k, v in kw.items() if "ch2_" + k in aw.CH2_KEYS},
               **ROUTE_DEFAULTS, **COUPLE_DEFAULTS)
    dev.mem = dict(MEM_DEFAULTS)
    dev.mem2 = dict(MEM_DEFAULTS)
    dev.last = {}


@common("*CLS")
def _cls(s, a):
    _none(a)
    s.err.clear()
    s.esr = 0


@common("*ESE")
def _ese(s, a):
    s.ese = integer(_one(a), 0, 255)


@common("*ESE?")
def _ese_q(s, a):
    _none(a)
    return str(s.ese)


@common("*ESR?")
def _esr_q(s, a):
    _none(a)
    v, s.esr = s.esr, 0
    return str(v)


@common("*OPC")
def _opc(s, a):          # everything executes immediately
    _none(a)
    s.esr |= 1


@common("*OPC?")
def _opc_q(s, a):
    _none(a)
    return "1"


@common("*SRE")
def _sre(s, a):
    s.sre = integer(_one(a), 0, 255) & ~0x40


@common("*SRE?")
def _sre_q(s, a):
    _none(a)
    return str(s.sre)


@common("*STB?")
def _stb_q(s, a):
    _none(a)
    return str(s.stb())


@common("*TST?")
def _tst_q(s, a):
    _none(a)
    return "0"


@common("*WAI")
def _wai(s, a):
    _none(a)


@common("*TRG")
def _trg(s, a):
    _none(a)
    s.a.trigger()


# ---- SYSTem / STATus ---------------------------------------------------------
def _err_next(s, a):
    _none(a)
    return s.err.popleft().text() if s.err else '0,"No error"'


cmd("SYSTem:ERRor:[NEXT]", query=_err_next)
cmd("SYSTem:ERRor:COUNt", query=lambda s, a: (_none(a), str(len(s.err)))[1])
cmd("SYSTem:VERSion", query=lambda s, a: (_none(a), "1999.0")[1])
# bitstream profile and what it contains: "z010,cic,ch2,multitone,..."
cmd("SYSTem:FEATures", query=lambda s, a: (_none(a), '"%s"' % ",".join(
    [s.st().get("profile", "z020")] + s.st().get("features", [])))[1])
cmd("STATus:PRESet", set=lambda s, a: _none(a))


# ---- general settings -------------------------------------------------------
def setting(pattern, key, parse, fmt=nr, conv=None):
    """Command/query for one Awg.set/state key. parse(s, p) -> value,
    conv - reverse conversion for the response."""
    def _set(s, a):
        v = parse(s, _one(a))
        s.set(**{key: v})
        s.dev.last[key] = v

    def _q(s, a):
        _none(a)
        v = s.dev.shown(key, s.st()[key])
        return fmt(conv(v) if conv else v)
    cmd(pattern, set=_set, query=_q)


def hz(s, p):
    return number(p, "HZ", 0.0, s.a.fmax, 0.0, s.a.fmax)   # 0.4*fs: above that - the image


def sec(lo, hi):
    return lambda s, p: number(p, "S", lo, hi, lo, hi)


def pct(lo, hi):
    return lambda s, p: number(p, "PCT", lo, hi, lo, hi) / 100


def deg(lo, hi):
    return lambda s, p: number(p, "DEG", lo, hi, lo, hi)


def kw(table):
    return lambda s, p: choice(p, table)


def kwr(table):
    return lambda v: short(table, v)


# ---- output ------------------------------------------------------------------
def _outp(s, a):
    s.a.enable(boolean(_one(a)))


cmd("OUTPut:[STATe]", set=_outp, query=lambda s, a: (_none(a), nb(s.st()["enabled"]))[1])
cmd("OUTPut:ATTenuation", set=lambda s, a: s.a.set_atten(number(_one(a), "DB", 0, 31.5, 0, 31.5)),
    query=lambda s, a: (_none(a), nr(s.st()["atten"]))[1])
cmd("OUTPut:CLIP", query=lambda s, a: (_none(a), nb(s.st()["clip"]))[1])
cmd("OUTPut:CLIP:CLEar", set=lambda s, a: (_none(a), s.a.clear_clip())[1])
SYNC_T = [("OFF", "off"), ("CARRier", "carrier"), ("BURSt", "burst"), ("TRIGger", "trigger"),
          ("MARKer", "marker"), ("SWEep", "sweep"), ("ASTart", "arb_start"), ("APLay", "arb_play"),
          ("AMARker", "arb_mark"), ("C2CArrier", "ch2_carrier"), ("C2BUrst", "ch2_burst"),
          ("C2MArker", "ch2_marker"), ("C2SWeep", "ch2_sweep")]
POL_T = [("NORMal", False), ("INVerted", True)]
setting("OUTPut:SYNC:SOURce", "sync_src", kw(SYNC_T), kwr(SYNC_T))
setting("OUTPut:SYNC:POLarity", "sync_inv", kw(POL_T), kwr(POL_T))

# ---- waveform, frequency, level ----------------------------------------------
WAVE_T = [("SINusoid", "sine"), ("SQUare", "square"), ("TRIangle", "triangle"), ("RAMP", "saw"),
          ("NOISe", "noise"), ("DC", "dc"), ("TWOTone", "twotone"), ("ARBitrary", "arb"),
          ("MTONe", "multitone")]


def _func(s, a):
    w = choice(_one(a), WAVE_T)
    st = s.st()
    if w == "twotone" and st["wave"] != "twotone":
        s.set(wave=w, freq=st["freq"])     # FREQ - two-tone center
    else:
        s.set(wave=w)


cmd("[SOURce]:FUNCtion:[SHAPe]", set=_func, query=lambda s, a: (_none(a), short(WAVE_T, s.st()["wave"]))[1])
setting("[SOURce]:FUNCtion:SQUare:DCYCle", "duty", pct(0, 100), conv=lambda v: v * 100)
setting("[SOURce]:FUNCtion:BLIMit", "bandlimit", lambda s, p: boolean(p), nb)


def _freq_q(s, a):
    _none(a)
    st = s.st()
    return nr(st["tt_center"] if st["wave"] == "twotone" else st["freq"])   # multitone: freq = center


cmd("[SOURce]:FREQuency:[CW]", set=lambda s, a: s.set(freq=hz(s, _one(a))), query=_freq_q)
cmd("[SOURce]:FREQuency:FIXed", set=lambda s, a: s.set(freq=hz(s, _one(a))), query=_freq_q)
setting("[SOURce]:VOLTage:[LEVel]:[IMMediate]:[AMPLitude]", "ampl",
        lambda s, p: number(p, "FS", -1, 1, 0, 1, 1))
setting("[SOURce]:VOLTage:[LEVel]:[IMMediate]:OFFSet", "offset",
        lambda s, p: number(p, "FS", -1, 1, -1, 1, 0))
setting("[SOURce]:POWer:[LEVel]:[IMMediate]:[AMPLitude]", "level",
        lambda s, p: number(p, ("DBFS", "DB"), -100, 0, -100, 0, 0))
setting("[SOURce]:PHASe:[ADJust]", "phase", deg(-360, 360))
cmd("[SOURce]:PHASe:SYNChronize", set=lambda s, a: (_none(a), s.a.phase_reset())[1])

# ---- modulation ---------------------------------------------------------------
_CH2_FROM = len(CMDS)    # modulation, sweep and burst commands are repeated for SOURce2
MSHAPE_T = [("SINusoid", "sine"), ("SQUare", "square"), ("TRIangle", "triangle"),
            ("RAMP", "ramp_up"), ("NRAMp", "ramp_down"), ("NOISe", "noise")]
KEY_T = [("INTernal", "rate"), ("PRBS", "prbs")]


def mod_state(name):
    def _set(s, a):
        if boolean(_one(a)):
            s.set(mod=name)
        elif s.st()["mod"] == name:
            s.set(mod="off")
    return _set


for _mn, _name in (("AM", "am"), ("FM", "fm"), ("PM", "pm"), ("FSKey", "fsk"),
                   ("PSK", "psk"), ("PWM", "pwm")):
    cmd("[SOURce]:%s:STATe" % _mn, set=mod_state(_name),
        query=(lambda n: lambda s, a: (_none(a), nb(s.st()["mod"] == n))[1])(_name))
    if _name in ("fsk", "psk"):
        setting("[SOURce]:%s:INTernal:RATE" % _mn, "mod_freq", hz)
        setting("[SOURce]:%s:SOURce" % _mn, "key_src", kw(KEY_T), kwr(KEY_T))
    else:
        setting("[SOURce]:%s:INTernal:FREQuency" % _mn, "mod_freq", hz)
        setting("[SOURce]:%s:INTernal:FUNCtion" % _mn, "mod_shape", kw(MSHAPE_T), kwr(MSHAPE_T))

setting("[SOURce]:AM:[DEPTh]", "am_depth", pct(0, 120), conv=lambda v: v * 100)
setting("[SOURce]:AM:DSSC", "am_dsbsc", lambda s, p: boolean(p), nb)
setting("[SOURce]:FM:[DEViation]", "fm_dev", hz)
setting("[SOURce]:PM:[DEViation]", "pm_dev", deg(0, 180))
setting("[SOURce]:FSKey:[FREQuency]", "fsk_freq", hz)
setting("[SOURce]:PSK:[PHASe]", "psk_phase", deg(0, 360))
setting("[SOURce]:PWM:DCYCle:MINimum", "pwm_min", pct(0, 100), conv=lambda v: v * 100)
setting("[SOURce]:PWM:DCYCle:MAXimum", "pwm_max", pct(0, 100), conv=lambda v: v * 100)

# ---- sweep ----------------------------------------------------------------------
SPACE_T = [("LINear", "lin"), ("LOGarithmic", "log")]
FMODE_T = [("CW", False), ("FIXed", False), ("SWEep", True)]


def _sweep_on(s, on):
    if on:
        s.set(sweep=s.dev.mem["spacing"])
    elif s.st()["sweep"] != "off":
        s.set(sweep="off")


def _spacing(s, a):
    v = choice(_one(a), SPACE_T)
    s.dev.mem["spacing"] = v
    if s.st()["sweep"] != "off":
        s.set(sweep=v)


def _spacing_q(s, a):
    _none(a)
    w = s.st()["sweep"]
    return short(SPACE_T, w if w != "off" else s.dev.mem["spacing"])


cmd("[SOURce]:SWEep:STATe", set=lambda s, a: _sweep_on(s, boolean(_one(a))),
    query=lambda s, a: (_none(a), nb(s.st()["sweep"] != "off"))[1])
cmd("[SOURce]:FREQuency:MODE", set=lambda s, a: _sweep_on(s, choice(_one(a), FMODE_T)),
    query=lambda s, a: (_none(a), "SWE" if s.st()["sweep"] != "off" else "CW")[1])
cmd("[SOURce]:SWEep:SPACing", set=_spacing, query=_spacing_q)
setting("[SOURce]:FREQuency:STARt", "swp_start", hz)
setting("[SOURce]:FREQuency:STOP", "swp_stop", hz)
setting("[SOURce]:SWEep:TIME", "swp_time", sec(0, 10000))
setting("[SOURce]:SWEep:RTIMe", "swp_return", sec(0, 10000))
setting("[SOURce]:SWEep:HTIMe:[STOP]", "swp_hold_stop", sec(0, 34.9))
setting("[SOURce]:SWEep:HTIMe:STARt", "swp_hold_start", sec(0, 34.9))
SMODE_T = [("CONTinuous", False), ("SINGle", True)]
setting("[SOURce]:SWEep:MODE", "swp_single", kw(SMODE_T), kwr(SMODE_T))
setting("[SOURce]:MARKer:FREQuency", "swp_marker", hz)

# ---- burst and trigger ----------------------------------------------------------
BMODE_T = [("TRIGgered", "trig"), ("GATed", "gat")]


def _bsync(s):
    """Burst mode from the instrument (it may have been changed from the web) while burst is on."""
    b = s.st()["burst"]
    if b != "off":
        s.dev.mem.update(bmode="gat" if b == "gated" else "trig", binf=b == "inf")
    return b != "off"


def _bapply(s, on, **extra):
    m = s.dev.mem
    b = "off" if not on else "gated" if m["bmode"] == "gat" else "inf" if m["binf"] else "ncyc"
    s.set(burst=b, **extra)


def _bstate(s, a):
    on = boolean(_one(a))
    _bsync(s)
    _bapply(s, on)


def _bmode(s, a):
    on = _bsync(s)
    s.dev.mem["bmode"] = choice(_one(a), BMODE_T)
    if on:
        _bapply(s, True)


def _bncyc(s, a):
    on = _bsync(s)
    n = integer(_one(a), 1, NCYC_MAX, {"INF": None, "INFINITY": None})
    s.dev.mem["binf"] = n is None
    if on:
        _bapply(s, True, **({} if n is None else {"bst_cycles": n}))
    elif n is not None:
        s.set(bst_cycles=n)


def _bncyc_q(s, a):
    _none(a)
    _bsync(s)
    return INF_NR if s.dev.mem["binf"] else str(s.st()["bst_cycles"])


cmd("[SOURce]:BURSt:STATe", set=_bstate, query=lambda s, a: (_none(a), nb(_bsync(s)))[1])
cmd("[SOURce]:BURSt:MODE", set=_bmode,
    query=lambda s, a: (_none(a), _bsync(s), short(BMODE_T, s.dev.mem["bmode"]))[2])
cmd("[SOURce]:BURSt:NCYCles", set=_bncyc, query=_bncyc_q)
setting("[SOURce]:BURSt:PHASe", "phase", deg(-360, 360))
EDGE_T = [("POSitive", "rise"), ("NEGative", "fall")]
GPOL_T = [("NORMal", "rise"), ("INVerted", "fall")]
setting("[SOURce]:BURSt:GATE:POLarity", "trig_edge", kw(GPOL_T), kwr(GPOL_T))

_CH2_TO = len(CMDS)
TSRC_T = [("BUS", "manual"), ("EXTernal", "ext"), ("TIMer", "timer")]
setting("TRIGger:SOURce", "trig_src", kw(TSRC_T), kwr(TSRC_T))
setting("TRIGger:SLOPe", "trig_edge", kw(EDGE_T), kwr(EDGE_T))
setting("TRIGger:DELay", "trig_delay", sec(0, 34.9))
setting("TRIGger:TIMer", "trig_period",
        lambda s, p: number(p, "S", 2 / s.a.fs, 34.9, 2 / s.a.fs, 34.9))
cmd("TRIGger:[IMMediate]", set=lambda s, a: (_none(a), s.a.trigger())[1])
cmd("ABORt", set=lambda s, a: (_none(a), s.a.burst_stop())[1])

# ---- two-tone --------------------------------------------------------------------
setting("[SOURce]:TWOTone:SPACing", "tt_spacing", hz)
setting("[SOURce]:TWOTone:BALance", "tt_balance", lambda s, p: number(p, "DB", -60, 60, -60, 60, 0))
setting("[SOURce]:TWOTone:PHASe", "tt_phase", deg(-360, 360))

# ---- inv-sinc ----------------------------------------------------------------------
setting("[SOURce]:ISINc:[STATe]", "invsinc", lambda s, p: boolean(p), nb)
setting("[SOURce]:ISINc:FMAX", "invsinc_fmax",
        lambda s, p: number(p, "HZ", 0.05 * s.a.fs, 0.45 * s.a.fs, 0.05 * s.a.fs, 0.45 * s.a.fs))
cmd("[SOURce]:ISINc:LOSS", query=lambda s, a: (_none(a), nr(s.st()["invsinc_loss"]))[1])

# ---- multitone ---------------------------------------------------------------------
# MTONe<n> (n = 1..8, no suffix - tone 1): STATe, FREQuency, LEVel (dB rel.), PHASe.
def _mt_tone(n, key, parse, fmt):
    def _set(s, a):
        v = parse(s, _one(a))
        s.set(mt_tones=[{}] * (n - 1) + [{key: v}])

    def _q(s, a):
        _none(a)
        return fmt(s.st()["mt_tones"][n - 1][key])
    return _set, _q


for _n in range(1, 9):
    _mn = "[SOURce]:MTONe" if _n == 1 else "[SOURce]:MTONe%d" % _n
    cmd(_mn + ":STATe", *_mt_tone(_n, "on", lambda s, p: boolean(p), nb))
    cmd(_mn + ":FREQuency", *_mt_tone(_n, "freq", hz, nr))
    cmd(_mn + ":LEVel", *_mt_tone(_n, "level", lambda s, p: number(p, "DB", -80, 0, -80, 0, 0), nr))
    cmd(_mn + ":PHASe", *_mt_tone(_n, "phase", deg(-360, 360), nr))
NORM_T = [("SUM", "sum"), ("PEAK", "peak")]
MPH_T = [("ZERO", "zero"), ("SCHRoeder", "schroeder"), ("RANDom", "random")]
setting("[SOURce]:MTONe:NORMalize", "mt_norm", kw(NORM_T), kwr(NORM_T))


def _mt_comb(s, a):
    """MTON:COMB <start>,<step>,<n>[,ZERO|SCHRoeder|RANDom[,<level dB>]]"""
    if not 3 <= len(a) <= 5:
        raise ScpiError(-109 if len(a) < 3 else -108,
                        "missing parameter" if len(a) < 3 else "parameter not allowed")
    c = {"start": hz(s, a[0]), "step": number(a[1], "HZ", -s.a.fs / 2, s.a.fs / 2),
         "n": int(number(a[2], None, 1, 8, 1, 8))}
    if len(a) > 3:
        c["phases"] = choice(a[3], MPH_T)
    if len(a) > 4:
        c["level"] = number(a[4], "DB", -80, 0, -80, 0, 0)
    s.set(mt_comb=c)


cmd("[SOURce]:MTONe:COMB", set=_mt_comb)
cmd("[SOURce]:MTONe:COUNt", query=lambda s, a: (_none(a), str(sum(t["on"] for t in s.st()["mt_tones"])))[1])

# ---- Arb ---------------------------------------------------------------------------
AMODE_T = [("LOOP", "loop"), ("SINGle", "single"), ("SEQuence", "seq")]


def _mem(key, parse, fmt):
    def _set(s, a):
        s.dev.mem[key] = parse(_one(a))

    def _q(s, a):
        _none(a)
        return fmt(s.dev.mem[key])
    return _set, _q


def _auto(conv):
    return lambda p: None if _text(p).strip().upper() in ("AUTO", "DEF", "DEFAULT") else conv(p)


cmd("[SOURce]:ARB:FORMat", *_mem("arb_fmt", _auto(lambda p: string(p).lower()),
                                 lambda v: qs(v) if v else "AUTO"))
cmd("[SOURce]:ARB:GAIN", *_mem("arb_gain", lambda p: number(p, None, 0, 100), nr))
cmd("[SOURce]:ARB:NORMalize", *_mem("arb_norm", boolean, nb))


def _srate(s, a):
    s.dev.mem["arb_rate"] = _auto(lambda p: number(p, "HZ", 1e-3, s.a.fs, 1e-3, s.a.fs))(_one(a))


def _arb_st(s):
    st = s.st()
    if "arb_on" not in st:
        raise ScpiError(-200, "Arb: bitstream v3.8+ required")
    return st


cmd("[SOURce]:ARB:SRATe", set=_srate, query=lambda s, a: (_none(a), nr(_arb_st(s)["arb_rate"]))[1])


def _range(s, a):
    if len(a) != 2:
        raise ScpiError(-109 if len(a) < 2 else -108)
    start = integer(a[0], 0, 2**40)
    count = integer(a[1], 1, 2**40, {"ALL": None})
    s.dev.mem.update(arb_start=start, arb_count=count)


cmd("[SOURce]:ARB:RANGe", set=_range, query=lambda s, a: (_none(a), "%d,%s" % (
    s.dev.mem["arb_start"], "ALL" if s.dev.mem["arb_count"] is None else s.dev.mem["arb_count"]))[1])


def _load(s, a):
    path = s.dev.path(string(_one(a)))
    if not os.path.isfile(path):
        raise ScpiError(-256, os.path.basename(path))
    m = s.dev.mem
    s.a.arb_load_file(path, m["arb_fmt"], m["arb_rate"], m["arb_norm"], m["arb_gain"],
                      m["arb_start"], m["arb_count"], True)


def _load_q(s, a):
    _none(a)
    src = s.a.arb_source()
    return qs(os.path.basename(src["path"]) if src and src.get("path") else "")


def _amode(s, a):
    v = choice(_one(a), AMODE_T)
    s.dev.mem["arb_mode"] = v
    if _arb_st(s)["arb_on"]:
        s.a.arb_start(v)


def _center_q(s, a):
    _none(a)
    src = s.a.arb_source() or {}
    return nr((src.get("info") or {}).get("center") or 0)


cmd("[SOURce]:ARB:LOAD", set=_load, query=_load_q)
cmd("[SOURce]:ARB:MODE", set=_amode,
    query=lambda s, a: (_none(a), short(AMODE_T, _arb_st(s)["arb_mode"]))[1])
cmd("[SOURce]:ARB:RUN", set=lambda s, a: (_none(a), s.a.arb_start(s.dev.mem["arb_mode"]))[1],
    query=lambda s, a: (_none(a), nb(_arb_st(s)["arb_on"]))[1])
cmd("[SOURce]:ARB:STOP", set=lambda s, a: (_none(a), s.a.arb_stop())[1])
cmd("[SOURce]:ARB:POINts", query=lambda s, a: (_none(a), str(_arb_st(s)["arb_len"]))[1])
cmd("[SOURce]:ARB:DURation", query=lambda s, a: (_none(a), nr(_arb_st(s)["arb_duration"]))[1])
cmd("[SOURce]:ARB:IQ", query=lambda s, a: (_none(a), nb(_arb_st(s)["arb_iq"]))[1])
cmd("[SOURce]:ARB:UNDerrun", query=lambda s, a: (_none(a), nb(_arb_st(s)["arb_underrun"]))[1])
cmd("[SOURce]:ARB:CENTer", query=_center_q)

# ---- sequencer: steps accumulate in Device.mem, ARB:SEQ:LOAD sends them to the instrument --
def _seq_step(s, a):
    if len(a) < 2:
        raise ScpiError(-109)
    if len(a) > 6:
        raise ScpiError(-108)
    steps = s.dev.mem["seq_steps"]
    if len(steps) >= 256:
        raise ScpiError(-223, "max 256 steps")
    st = {"file": os.path.basename(s.dev.path(string(a[0]))),
          "loops": integer(a[1], 0, 2**32 - 1, {"INF": 0, "INFINITY": 0, "TRIG": 0, "TRIGGER": 0})}
    for k, p in zip(("wait", "mark", "stop"), a[2:5]):
        st[k] = boolean(p)
    st["next"] = integer(a[5], 1, 256) - 1 if len(a) > 5 else None
    s.dev.mem["seq_steps"] = steps + [dict({"wait": False, "mark": False, "stop": False}, **st)]


def _seq_step_q(s, a):
    n = integer(_one(a), 1, 256)
    steps = s.dev.mem["seq_steps"]
    if n > len(steps):
        raise ScpiError(-222, str(n))
    x = steps[n - 1]
    return ",".join([qs(x["file"]), str(x["loops"]), nb(x["wait"]), nb(x["mark"]), nb(x["stop"]),
                     str((n % len(steps)) + 1 if x["next"] is None else x["next"] + 1)])


def _seq_load(s, a):
    _none(a)
    steps = s.dev.mem["seq_steps"]
    if not steps:
        raise ScpiError(-221, "no steps")
    files, out = [], []
    for x in steps:
        path = s.dev.path(x["file"])
        if not os.path.isfile(path):
            raise ScpiError(-256, x["file"])
        if path not in files:
            files.append(path)
        out.append(dict(x, seg=files.index(path)))
    for x in out:
        if x["next"] is not None and x["next"] >= len(out):
            raise ScpiError(-222, "next step %d" % (x["next"] + 1))
    m = s.dev.mem
    s.a.arb_seq_load([{"path": f, "fmt": m["arb_fmt"]} for f in files], m["arb_rate"],
                     m["arb_norm"], m["arb_gain"])
    s.a.arb_seq_set(out)


def _seq_st(s):
    st = _arb_st(s)
    if "arb_step" not in st:
        raise ScpiError(-200, "Arb: sequencer requires bitstream v3.12+")
    return st


cmd("[SOURce]:ARB:SEQuence:CLEar", set=lambda s, a: (_none(a), s.dev.mem.update(seq_steps=[]))[1])
cmd("[SOURce]:ARB:SEQuence:STEP", set=_seq_step, query=_seq_step_q)
cmd("[SOURce]:ARB:SEQuence:COUNt", query=lambda s, a: (_none(a), str(len(s.dev.mem["seq_steps"])))[1])
cmd("[SOURce]:ARB:SEQuence:LOAD", set=_seq_load)
cmd("[SOURce]:ARB:SEQuence:CURRent", query=lambda s, a: (_none(a), str(_seq_st(s)["arb_step"] + 1))[1])
cmd("[SOURce]:ARB:SEQuence:WAITing", query=lambda s, a: (_none(a), nb(_seq_st(s)["arb_armed"]))[1])
cmd("[SOURce]:ARB:SEQuence:DONE", query=lambda s, a: (_none(a), nb(_seq_st(s)["arb_done"]))[1])

# ---- 10 MHz reference (v3.13+) --------------------------------------------------------
ROSC_T = [("OFF", "off"), ("INTernal", "manual"), ("EXTernal", "lock")]


def _ref_st(s):
    st = s.st()
    if not st.get("ref_avail"):
        raise ScpiError(-200, "reference: bitstream v3.13+ required")
    return st


setting("[SOURce]:ROSCillator:SOURce", "ref_mode", kw(ROSC_T), kwr(ROSC_T))
setting("[SOURce]:ROSCillator:VC", "ref_vc", lambda s, p: number(p, "V", 0, 3.3, 0, 3.3) / 3.3,
        conv=lambda v: v * 3.3)
setting("[SOURce]:ROSCillator:BWIDth", "ref_bw", lambda s, p: number(p, "HZ", 0.01, 0.5, 0.01, 0.5, 0.1))
cmd("[SOURce]:ROSCillator:EXTernal:PRESent", query=lambda s, a: (_none(a), nb(_ref_st(s)["ref_present"]))[1])
cmd("[SOURce]:ROSCillator:FERRor",
    query=lambda s, a: (_none(a), nr(_ref_st(s)["ref_ferr_ppb"] if _ref_st(s)["ref_ferr_ppb"] is not None
                                     else 9.91e37))[1])
cmd("[SOURce]:ROSCillator:LOCKed", query=lambda s, a: (_none(a), nb(_ref_st(s)["ref_locked"]))[1])
cmd("[SOURce]:ROSCillator:CONDition", query=lambda s, a: (_none(a), _ref_st(s)["ref_loop"].upper())[1])

# ---- channel 2 (v3.15+): SOURce2 / OUTPut2 ----------------------------------------------
CH2_WAVE_T = [("SINusoid", "sine"), ("SQUare", "square"), ("TRIangle", "triangle"), ("RAMP", "saw"),
              ("NOISe", "noise"), ("DC", "dc")]
CH2_MODE_T = [("INDependent", "dds"), ("TRACk", "track"), ("COPY", "copy"), ("ARB", "arb")]


def _ch2_st(s):
    st = s.st()
    if not st.get("ch2_avail"):
        raise ScpiError(-200, "channel 2: bitstream v3.15+ required")
    return st


def setting2(pattern, key, parse, fmt=nr, conv=None):
    """Like setting(), but checks that CH2 is in the bitstream."""
    def _set(s, a):
        _ch2_st(s)
        v = parse(s, _one(a))
        s.set(**{key: v})
        s.dev.last[key] = v

    def _q(s, a):
        _none(a)
        v = s.dev.shown(key, _ch2_st(s)[key])
        return fmt(conv(v) if conv else v)
    cmd(pattern, set=_set, query=_q)


setting2("OUTPut2:[STATe]", "ch2_on", lambda s, p: boolean(p), nb)
cmd("OUTPut2:CLIP", query=lambda s, a: (_none(a), nb(_ch2_st(s)["ch2_clip"]))[1])
setting2("SOURce2:MODE", "ch2_mode", kw(CH2_MODE_T), kwr(CH2_MODE_T))
setting2("SOURce2:FUNCtion:[SHAPe]", "ch2_wave", kw(CH2_WAVE_T), kwr(CH2_WAVE_T))
setting2("SOURce2:FUNCtion:SQUare:DCYCle", "ch2_duty", pct(0, 100), conv=lambda v: v * 100)
setting2("SOURce2:FREQuency:[CW]", "ch2_freq", hz)
setting2("SOURce2:VOLTage:[LEVel]:[IMMediate]:[AMPLitude]", "ch2_ampl",
         lambda s, p: number(p, "FS", -1, 1, 0, 1, 1))
setting2("SOURce2:VOLTage:[LEVel]:[IMMediate]:OFFSet", "ch2_offset",
         lambda s, p: number(p, "FS", -1, 1, -1, 1, 0))
setting2("SOURce2:POWer:[LEVel]:[IMMediate]:[AMPLitude]", "ch2_level",
         lambda s, p: number(p, ("DBFS", "DB"), -100, 0, -100, 0, 0))
setting2("SOURce2:PHASe:[ADJust]", "ch2_phase", deg(-360, 360))


# CH2 modulation, sweep and burst use the same handlers as CH1, through a "view" session
# in which the CH2 keys (ch2_*) look like CH1 keys
_CH2_MAP = set(MOD_DEFAULTS) | set(SWEEP_DEFAULTS) | {"burst", "bst_cycles", "phase"}


class _Ch2Last:
    """dev.last under CH1 names: the write goes to the ch2_* key."""
    def __init__(self, last):
        self.d = last

    def __setitem__(self, k, v):
        self.d["ch2_" + k if k in _CH2_MAP else k] = v


class _Ch2Dev:
    def __init__(self, dev):
        self.dev, self.mem, self.last = dev, dev.mem2, _Ch2Last(dev.last)

    def shown(self, key, v):
        return self.dev.shown("ch2_" + key if key in _CH2_MAP else key, v)


class _Ch2View:
    def __init__(self, s):
        self.s, self.a, self.dev = s, s.a, _Ch2Dev(s.dev)

    def st(self):
        st = dict(_ch2_st(self.s))
        st.update({k: st["ch2_" + k] for k in _CH2_MAP})
        return st

    def set(self, **kw):
        self.s.set(**{("ch2_" + k if k in _CH2_MAP else k): v for k, v in kw.items()})


def _ch2_wrap(fn):
    if fn is None:
        return None

    def _w(s, a):
        _ch2_st(s)
        return fn(_Ch2View(s), a)
    return _w


for _pat, _set, _q in list(CMDS[_CH2_FROM:_CH2_TO]):
    if _pat[0].long == "SOURCE" and _pat[0].opt:
        CMDS.append(([Mn("SOURce2")] + _pat[1:], _ch2_wrap(_set), _ch2_wrap(_q)))
cmd("SOURce2:SWEep:TRIGger", set=lambda s, a: (_none(a), _ch2_st(s), s.a.ch2_sweep_trigger())[2])

# output routing and channel couplings
ROUTE_T = [("DAC1", "dac1"), ("DAC2", "dac2")]
setting2("ROUTe:CHANnel1", "route_ch1", kw(ROUTE_T), kwr(ROUTE_T))
setting2("ROUTe:COMBine", "combine", lambda s, p: boolean(p), nb)
FCPL_T = [("OFF", "off"), ("RATio", "ratio"), ("OFFSet", "offset")]
setting2("SOURce2:FREQuency:COUPle:[MODE]", "ch2_fcouple", kw(FCPL_T), kwr(FCPL_T))
setting2("SOURce2:FREQuency:COUPle:RATio", "ch2_fratio", lambda s, p: number(p, None, 1e-6, 1e6))
setting2("SOURce2:FREQuency:COUPle:OFFSet", "ch2_foffset",
         lambda s, p: number(p, "HZ", -s.a.fmax, s.a.fmax, -s.a.fmax, s.a.fmax))
setting2("SOURce2:VOLTage:COUPle", "ch2_acouple", lambda s, p: boolean(p), nb)
cmd("SOURce2:COPY", set=lambda s, a: (_none(a), _ch2_st(s), s.set(ch2_copy=True))[2])

# ---- MMEMory: waveform files in the Arb directory ---------------------------------------


def _files(d):
    if not os.path.isdir(d):
        return []
    return sorted((n for n in os.listdir(d) if not n.startswith(".") and not n.endswith(".part")
                   and os.path.isfile(os.path.join(d, n))), key=str.lower)


def _cat(s, a):
    _none(a)
    d = s.dev.arb_dir
    files = [(n, os.path.getsize(os.path.join(d, n))) for n in _files(d)]
    try:
        v = os.statvfs(d if os.path.isdir(d) else os.path.dirname(d) or ".")
        free = v.f_bavail * v.f_frsize
    except OSError:
        free = 0
    return ",".join(["%d" % sum(sz for _, sz in files), "%d" % free]
                    + [qs("%s,BIN,%d" % f) for f in files])


def _delete(s, a):
    path = s.dev.path(string(_one(a)))
    if not os.path.isfile(path):
        raise ScpiError(-256, os.path.basename(path))
    os.remove(path)


def _fnam(s, a):
    s.dl_name = s.dev.path(string(_one(a)))


def _ddata(s, a):
    b = _one(a)
    if not isinstance(b, Block):
        raise ScpiError(-104, "block data expected")
    if not s.dl_name:
        raise ScpiError(-221, "MMEM:DOWN:FNAM not set")
    os.replace(b.path, s.dl_name)
    b.used = True


cmd("MMEMory:CATalog", query=_cat)
cmd("MMEMory:DELete", set=_delete)
cmd("MMEMory:DOWNload:FNAMe", set=_fnam,
    query=lambda s, a: (_none(a), qs(os.path.basename(s.dl_name or "")))[1])
cmd("MMEMory:DOWNload:DATA", set=_ddata)


# ---- transport: raw TCP ------------------------------------------------------------
def read_message(rf, spill):
    """One message up to '\\n' (outside quotes and blocks). Blocks #<n><len> are written
    to temporary files, replaced in the text by the marker \\x01<i>\\x01.
    -> (text, blocks, overflow) or None when the connection closes."""
    buf, blocks, q, over = bytearray(), [], None, False
    while True:
        c = rf.read(1)
        if not c:
            if buf or blocks:
                return buf.decode("utf-8", "replace"), blocks, over
            for b in blocks:
                b.drop()
            return None
        b = c[0]
        if q:
            if b == 0x0A:            # an unterminated line still ends the message
                return buf.decode("utf-8", "replace"), blocks, over
            if b == q:
                q = None
        elif b in (0x22, 0x27):
            q = b
        elif b == 0x0A:
            return buf.decode("utf-8", "replace").rstrip("\r"), blocks, over
        elif b == 0x23:              # '#'
            d = rf.read(1)
            if d and 0x31 <= d[0] <= 0x39:
                ln = rf.read(d[0] - 0x30)
                if not ln.isdigit():
                    buf += c + d + ln
                    continue
                n, path = int(ln), spill()
                try:
                    with open(path, "wb") as f:
                        left = n
                        while left:
                            chunk = rf.read(min(left, 1 << 20))
                            if not chunk:
                                raise EOFError
                            f.write(chunk)
                            left -= len(chunk)
                except (EOFError, OSError):
                    Block(path, 0).drop()
                    for x in blocks:
                        x.drop()
                    return None
                buf += b"\x01%d\x01" % len(blocks)
                blocks.append(Block(path, n))
                continue
            buf += c
            c = d
            if not c:
                continue
            if c[0] == 0x0A:
                return buf.decode("utf-8", "replace"), blocks, over
        if len(buf) < MSG_MAX:
            buf += c
        else:
            over = True


class _Handler(socketserver.StreamRequestHandler):
    def setup(self):
        super().setup()
        self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    def handle(self):
        sess = Session(self.server.dev)
        while True:
            try:
                m = read_message(self.rfile, self.server.dev.spill)
            except OSError:
                break
            if m is None:
                break
            text, blocks, over = m
            try:
                if over:
                    sess.push(ScpiError(-363))
                    continue
                out = sess.execute(text, blocks)
            finally:
                for b in blocks:
                    b.drop()
            if out:
                try:
                    self.wfile.write((";".join(out) + "\n").encode())
                except OSError:
                    break


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, dev, bind="0.0.0.0", port=PORT):
        self.dev = dev
        super().__init__((bind, port), _Handler)


def serve(awg, bind="0.0.0.0", port=PORT, arb_dir=ARB_DIR):
    """Start the server in a background thread, return it."""
    srv = Server(Device(awg, arb_dir), bind, port)
    threading.Thread(target=srv.serve_forever, daemon=True, name="scpi").start()
    return srv


def main():
    ap = argparse.ArgumentParser(description="AWG SCPI server (raw TCP)")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--bind", default="0.0.0.0")
    ap.add_argument("--sim", action="store_true", help="без железа")
    ap.add_argument("--arb-dir", default=None)
    a = ap.parse_args()
    try:
        awg = Awg(sim=a.sim)
    except AwgError as e:
        sys.exit("AWG: %s" % e)
    srv = Server(Device(awg, a.arb_dir or (os.path.abspath("arb") if a.sim else ARB_DIR)),
                 a.bind, a.port)
    print("AWG SCPI: %s:%d%s" % (a.bind, a.port, " (sim)" if a.sim else ""), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
