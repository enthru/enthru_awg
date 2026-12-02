#!/usr/bin/env python3
"""Веб-интерфейс AWG. Только stdlib (Python 3.8+).

  sudo python3 web.py [--port 8080] [--sim]

API (JSON):
  GET  /api/state            текущее состояние
  POST /api/state            {"freq":..,"wave":..,"ampl":..,"offset":..,
                              "duty":..,"phase":..,"enabled":..,
                              "dac_phase":.., "atten":.., "mod":.., ...} — любые поля
                             (модуляция, свип, двухтон — см. Awg.set)
  POST /api/phase_reset
  POST /api/sweep_trigger    запуск/перезапуск свипа
  POST /api/trigger          программный триггер (бурст, одиночный свип)
  POST /api/burst_stop       остановить пачку
  POST /api/clear_clip
  GET  /api/clock            замер частоты такта PL (~1 с)

Настройки сохраняются в --state (по умолчанию /var/lib/enthru_awg/state.json,
в --sim не сохраняются) не чаще раза в 3 с и восстанавливаются при запуске —
вместе с включённым выходом.
"""
import argparse
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from awg import MOD_DEFAULTS, SWEEP_DEFAULTS, TRIG_DEFAULTS, TT_DEFAULTS, Awg, AwgError  # noqa: E402

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
SET_KEYS = (("freq", "wave", "ampl", "offset", "duty", "phase", "bandlimit", "level", "level_auto")
            + tuple(MOD_DEFAULTS) + tuple(SWEEP_DEFAULTS) + tuple(TT_DEFAULTS) + tuple(TRIG_DEFAULTS))


class Handler(BaseHTTPRequestHandler):
    awg = None  # type: Awg

    def log_message(self, fmt, *args):  # без лога на каждый опрос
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
        self._json({"error": msg}, code)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            with open(os.path.join(STATIC, "index.html"), "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/api/state":
            self._json(self.awg.state())
        elif self.path == "/api/clock":
            self._json(self.awg.measure_clock(1.0))
        else:
            self._error("not found", 404)

    def do_POST(self):
        try:
            n = int(self.headers.get("Content-Length", 0))
            req = json.loads(self.rfile.read(n) or b"{}") if n else {}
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
            elif self.path == "/api/clear_clip":
                self.awg.clear_clip()
            else:
                return self._error("not found", 404)
            self._json(self.awg.state())
        except (AwgError, ValueError, TypeError) as e:
            self._error(str(e))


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
    """Сохраняет снимок, если он изменился (в т.ч. после awgctl)."""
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
        except Exception as e:  # noqa: BLE001 — сохранение не должно ронять сервер
            print("сохранение настроек: %s" % e, flush=True)


def main():
    ap = argparse.ArgumentParser(description="AWG web UI")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--bind", default="0.0.0.0")
    ap.add_argument("--sim", action="store_true", help="без железа")
    ap.add_argument("--state", default=None,
                    help="файл настроек (по умолчанию %s, в --sim — нет)" % STATE_FILE)
    a = ap.parse_args()
    try:
        Handler.awg = Awg(sim=a.sim)
    except AwgError as e:
        sys.exit("AWG: %s" % e)
    path = a.state or (None if a.sim else STATE_FILE)
    if path:
        restore_state(Handler.awg, path)
        threading.Thread(target=save_loop, args=(Handler.awg, path), daemon=True).start()
    srv = ThreadingHTTPServer((a.bind, a.port), Handler)
    print("AWG web UI: http://%s:%d/%s" % (a.bind, a.port, " (sim)" if a.sim else ""))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
