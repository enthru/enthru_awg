#!/usr/bin/env python3
"""AWG web interface. stdlib only (Python 3.8+).

  sudo python3 web.py [--port 8080] [--sim]

API (JSON):
  GET  /api/state            current state
  POST /api/state            {"freq":..,"wave":..,"ampl":..,"offset":..,
                              "duty":..,"phase":..,"enabled":..,
                              "dac_phase":.., "atten":.., "mod":.., ...} - any fields
                             (modulation, sweep, two-tone - see Awg.set)
  POST /api/phase_reset
  POST /api/sweep_trigger    start/restart the sweep
  POST /api/ch2_sweep_trigger  the same for the channel 2 sweep
  POST /api/trigger          software trigger (burst, single sweep)
  POST /api/burst_stop       stop the packet
  POST /api/clear_clip
  GET  /api/clock            PL clock frequency measurement (~1 s)

Arb (waveform files - in --arb-dir, default /var/lib/enthru_awg/arb):
  GET  /api/arb/files        list of files
  POST /api/arb/upload?name=X  request body - the file contents
  POST /api/arb/delete       {"name"}
  POST /api/arb/probe        {"name","fmt","rate","start","count","gain","normalize"}
                             -> file information and preview (the buffer is not touched)
  POST /api/arb/load         the same fields + "periodic", "mode", "play" - load
                             into the buffer; play - start and select the Arb waveform
  POST /api/arb/seq          {"steps": [{"file","loops","wait","mark","stop","next"}],
                              "rate", "normalize", "play"} - sequencer: step files
                             -> segments in the buffer (loaded only if the set of
                             files/rate changed), step table; play - start
  POST /api/arb/start        {"mode": "loop"|"single"|"seq"}
  POST /api/arb/stop
  GET  /api/arb/preview      preview of the loaded waveform

SCPI (raw TCP, port 5025 by default, --scpi-port 0 - off) - scpi.py,
the same Awg object; commands - docs/en/scpi.md.

Settings are saved to --state (default /var/lib/enthru_awg/state.json,
not saved with --sim) at most once per 3 s and restored at startup -
together with the output on.
"""
import argparse
import json
import os
import re
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from awg import (ARB_DIR, INVS_DEFAULTS, MOD_DEFAULTS, MT_DEFAULTS, REF_DEFAULTS, SWEEP_DEFAULTS, TRIG_DEFAULTS, TT_DEFAULTS,  # noqa: E402
                 Awg, AwgError)
import arbfile  # noqa: E402
import scpi  # noqa: E402
from i18n import tr  # noqa: E402

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
SET_KEYS = (("freq", "wave", "ampl", "offset", "duty", "phase", "bandlimit", "level", "level_auto")
            + tuple(MOD_DEFAULTS) + tuple(SWEEP_DEFAULTS) + tuple(TT_DEFAULTS) + tuple(MT_DEFAULTS)
            + tuple(INVS_DEFAULTS) + tuple(TRIG_DEFAULTS) + tuple(REF_DEFAULTS) + Awg.CH2_SET_KEYS
            + ("mt_comb",))


ARB_KEYS = ("fmt", "rate", "start", "count", "gain", "normalize")


def _num(v, conv=float):
    return None if v in (None, "", "auto") else conv(v)


class Handler(BaseHTTPRequestHandler):
    awg = None  # type: Awg
    arb_dir = ARB_DIR
    _pv_cache = {}           # preview by the source parameters
    _pv_lock = threading.Lock()

    # ---- Arb ----------------------------------------------------------------
    def _arb_path(self, name):
        name = os.path.basename(str(name or ""))
        if not name or name.startswith("."):
            raise ValueError("нет имени файла")
        return os.path.join(self.arb_dir, name)

    def _arb_params(self, req):
        return {"fmt": req.get("fmt") or None, "rate": _num(req.get("rate")),
                "start": _num(req.get("start"), int) or 0, "count": _num(req.get("count"), int),
                "gain": _num(req.get("gain")) or 1.0, "normalize": bool(req.get("normalize", True))}

    def _arb_preview(self, path, p):
        key = json.dumps([path, os.path.getmtime(path), p], sort_keys=True)
        with self._pv_lock:
            if key in self._pv_cache:
                return self._pv_cache[key]
        try:
            w = arbfile.open_wave(path, p["fmt"], p["rate"])
        except arbfile.ArbFileError as e:
            raise AwgError(str(e))
        start = p["start"]
        n = w.n - start if p["count"] is None else min(p["count"], w.n - start)
        g = p["gain"]
        if p["normalize"]:
            pk = w.peak(start, n) if n <= (1 << 24) else 0.0
            if pk > 0:
                g *= 0.95 / pk
        info = w.info()
        info.update(name=os.path.basename(path), start=start, count=n, gain_eff=g,
                    fits=self.awg.arb_fits(n, w.iq, w.rate))
        out = {"info": info, "preview": arbfile.preview(w, start, n, g)}
        with self._pv_lock:
            if len(self._pv_cache) > 16:
                self._pv_cache.clear()
            self._pv_cache[key] = out
        return out

    def _arb_seq(self, req):
        """Sequencer from the web: steps refer to files in the Arb directory; identical
        files - one segment."""
        a = self.awg
        steps = req.get("steps") or []
        files, out = [], []
        for st in steps:
            path = self._arb_path(st.get("file"))
            if path not in files:
                files.append(path)
            out.append({"seg": files.index(path), "loops": _num(st.get("loops"), int) or 0,
                        "wait": bool(st.get("wait")), "mark": bool(st.get("mark")),
                        "stop": bool(st.get("stop")), "next": _num(st.get("next"), int)})
        if not out:
            raise ValueError("нет шагов")
        rate, norm = _num(req.get("rate")), bool(req.get("normalize", True))
        src = a.arb_source() or {}
        q = src.get("seq") or {}
        same = (a.seq is not None and [x["path"] for x in q.get("segs", [])] == files
                and q.get("rate") == rate and q.get("normalize") == norm)
        if not same:
            a.arb_seq_load([{"path": f} for f in files], rate, norm)
        a.arb_seq_set(out)
        if req.get("play"):
            a.arb_start("seq")
            a.set(wave="arb")
        return a.state()

    def _arb_files(self):
        out = []
        if os.path.isdir(self.arb_dir):
            names = sorted(os.listdir(self.arb_dir), key=str.lower)
            for n in names:
                p = os.path.join(self.arb_dir, n)
                if not os.path.isfile(p) or n.startswith(".") or n.endswith(".part"):
                    continue
                if n.endswith(".sigmf-data") and n[:-4] + "meta" in names:
                    continue                      # SigMF pair - show the .sigmf-meta
                out.append({"name": n, "size": os.path.getsize(p), "mtime": os.path.getmtime(p),
                            "known": n.lower().endswith(arbfile.FILE_EXTS)})
        return out

    def _arb_upload(self, query):
        name = urllib.parse.parse_qs(query).get("name", [""])[0]
        name = re.sub(r"[^\w.+-]", "_", os.path.basename(name))
        path = self._arb_path(name)
        n = int(self.headers.get("Content-Length", 0))
        os.makedirs(self.arb_dir, exist_ok=True)
        tmp = path + ".part"
        with open(tmp, "wb") as f:
            left = n
            while left > 0:
                b = self.rfile.read(min(left, 1 << 20))
                if not b:
                    raise ValueError("загрузка оборвалась")
                f.write(b)
                left -= len(b)
        os.replace(tmp, path)
        return {"name": name, "size": n, "files": self._arb_files()}

    def log_message(self, fmt, *args):  # no log on every poll
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _error(self, msg, code=400):
        lang = (self.headers.get("X-Lang") or "ru").lower()[:2]
        self._json({"error": tr(msg, lang)}, code)

    def do_GET(self):
        self.path = urllib.parse.urlsplit(self.path).path
        if self.path in ("/", "/index.html"):
            with open(os.path.join(STATIC, "index.html"), "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/api/state":
            self._json(self.awg.state())
        elif self.path == "/api/clock":
            self._json(self.awg.measure_clock(1.0))
        elif self.path == "/api/arb/files":
            self._json({"files": self._arb_files(), "formats": arbfile.FORMATS, "dir": self.arb_dir})
        elif self.path == "/api/arb/preview":
            try:
                src = self.awg.arb_source()
                if not src:
                    return self._json({"info": None, "preview": None})
                gain = None
                if "seq" in src:          # sequencer - the first segment of the first step
                    q, steps = src["seq"], src.get("steps") or [{"seg": 0}]
                    sg = q["segs"][steps[0]["seg"]]
                    gain = (src.get("info") or {}).get("gain_eff")
                    src = dict(sg, rate=sg.get("rate") or q.get("rate"), normalize=gain is None,
                               gain=gain or q.get("gain"))
                p = {k: src.get(k) for k in ARB_KEYS}
                p["gain"] = p["gain"] or 1.0
                p["start"] = p["start"] or 0
                self._json(self._arb_preview(src["path"], p))
            except (AwgError, OSError, ValueError) as e:
                self._error(str(e))
        else:
            self._error("not found", 404)

    def do_POST(self):
        try:
            url = urllib.parse.urlsplit(self.path)
            if url.path == "/api/arb/upload":
                return self._json(self._arb_upload(url.query))
            n = int(self.headers.get("Content-Length", 0))
            req = json.loads(self.rfile.read(n) or b"{}") if n else {}
            if self.path.startswith("/api/arb/"):
                return self._arb_post(self.path[9:], req)
            if self.path == "/api/state":
                params = {k: req[k] for k in SET_KEYS if k in req}
                if params:
                    self.awg.set(**params)
                if "atten" in req:
                    self.awg.set_atten(float(req["atten"]))
                if "dac_phase" in req:
                    self.awg.set_dac_phase(int(req["dac_phase"]))
                if "enabled" in req:
                    self.awg.enable(bool(req["enabled"]))
            elif self.path == "/api/phase_reset":
                self.awg.phase_reset()
            elif self.path == "/api/trigger":
                self.awg.trigger()
            elif self.path == "/api/burst_stop":
                self.awg.burst_stop()
            elif self.path == "/api/sweep_trigger":
                self.awg.sweep_trigger()
            elif self.path == "/api/ch2_sweep_trigger":
                self.awg.ch2_sweep_trigger()
            elif self.path == "/api/clear_clip":
                self.awg.clear_clip()
            else:
                return self._error("not found", 404)
            self._json(self.awg.state())
        except (AwgError, ValueError, TypeError, OSError) as e:
            self._error(str(e))

    def _arb_post(self, cmd, req):
        a = self.awg
        if cmd == "delete":
            path = self._arb_path(req.get("name"))
            os.remove(path)
            if path.endswith(".sigmf-meta") and os.path.exists(path[:-4] + "data"):
                os.remove(path[:-4] + "data")
            return self._json({"files": self._arb_files()})
        if cmd == "probe":
            return self._json(self._arb_preview(self._arb_path(req.get("name")), self._arb_params(req)))
        if cmd == "load":
            p = self._arb_params(req)
            info = a.arb_load_file(self._arb_path(req.get("name")), p["fmt"], p["rate"],
                                   p["normalize"], p["gain"], p["start"], p["count"],
                                   bool(req.get("periodic", True)))
            if req.get("play"):
                a.arb_start(req.get("mode", "loop"))
                a.set(wave="arb")
            st = a.state()
            st["arb_info"] = info
            return self._json(st)
        if cmd == "seq":
            return self._json(self._arb_seq(req))
        if cmd == "start":
            a.arb_start(req.get("mode", "loop"))
        elif cmd == "stop":
            a.arb_stop()
        else:
            return self._error("not found", 404)
        self._json(a.state())


STATE_FILE = "/var/lib/enthru_awg/state.json"


def restore_state(awg, path):
    try:
        with open(path) as f:
            awg.restore(json.load(f))
        print("настройки восстановлены из %s" % path, flush=True)
    except FileNotFoundError:
        pass
    except (ValueError, TypeError, AwgError) as e:
        print("не удалось восстановить %s: %s" % (path, e), flush=True)


def save_loop(awg, path, period=3.0):
    """Saves the snapshot if it changed (incl. after awgctl)."""
    last = None
    while True:
        time.sleep(period)
        try:
            snap = awg.snapshot()
            if snap != last:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                tmp = path + ".tmp"
                with open(tmp, "w") as f:
                    json.dump(snap, f, indent=1)
                os.replace(tmp, path)
                last = snap
        except Exception as e:  # noqa: BLE001 - saving must not bring the server down
            print("сохранение настроек: %s" % e, flush=True)


def main():
    ap = argparse.ArgumentParser(description="AWG web UI")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--bind", default="0.0.0.0")
    ap.add_argument("--sim", action="store_true", help="без железа")
    ap.add_argument("--arb-dir", default=None,
                    help="файлы форм Arb (по умолчанию %s, в --sim — ./arb)" % ARB_DIR)
    ap.add_argument("--state", default=None,
                    help="файл настроек (по умолчанию %s, в --sim — нет)" % STATE_FILE)
    ap.add_argument("--scpi-port", type=int, default=scpi.PORT,
                    help="SCPI raw TCP (по умолчанию %d, 0 — выключить)" % scpi.PORT)
    a = ap.parse_args()
    try:
        Handler.awg = Awg(sim=a.sim)
    except AwgError as e:
        sys.exit("AWG: %s" % e)
    Handler.arb_dir = a.arb_dir or (os.path.abspath("arb") if a.sim else ARB_DIR)
    path = a.state or (None if a.sim else STATE_FILE)
    if path:
        restore_state(Handler.awg, path)
        threading.Thread(target=save_loop, args=(Handler.awg, path), daemon=True).start()
    if Handler.awg._ref_avail():                  # 10 MHz reference: VCXO tuning loop
        import refloop
        refloop.RefLoop(Handler.awg).start()
    if not a.sim:                                 # D3: green - output on
        import led
        led.run(Handler.awg)
    if a.scpi_port:
        try:
            scpi.serve(Handler.awg, a.bind, a.scpi_port, Handler.arb_dir)
            print("AWG SCPI: %s:%d" % (a.bind, a.scpi_port), flush=True)
        except OSError as e:
            print("SCPI: порт %d: %s" % (a.scpi_port, e), flush=True)
    srv = ThreadingHTTPServer((a.bind, a.port), Handler)
    print("AWG web UI: http://%s:%d/%s" % (a.bind, a.port, " (sim)" if a.sim else ""))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
