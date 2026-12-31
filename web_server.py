"""Servidor web do ATS Mini Control: controle pelo navegador (celular, tablet, outro PC).

Roda dentro do app do Mac e usa a mesma conexão com o rádio. O navegador recebe
status e linhas do waterfall por Server-Sent Events (/events) e envia comandos
por POST /api/cmd.
"""
from __future__ import annotations

import base64
import json
import os
import queue
import socket
import subprocess
import sys
import tempfile
import threading
from collections import deque
from concurrent.futures import Future
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

from ats_mini import Status, parse_freq

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
DB_MIN, DB_MAX = -140.0, -10.0   # faixa do waterfall enviada (0..255)


def local_ip() -> str:
    """IP do Mac na rede local (não envia nenhum pacote)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def status_dict(st: Status) -> dict:
    d = asdict(st)
    d["hz"] = st.hz
    d["freq_text"] = st.freq_text()
    return d


def goto_memory(radio, band, hz, mode):
    if radio.status().version < 234 or radio.goto_band_fast(band) is None:
        radio.goto_band(band)
    radio.goto_mode(mode)
    return radio.tune(hz, change_band=False)


class _QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        # navegador fechou a aba ou caiu a rede: não é erro do servidor
        if isinstance(sys.exc_info()[1], (ConnectionResetError, BrokenPipeError, TimeoutError)):
            return
        super().handle_error(request, client_address)


class WebBridge:
    def __init__(self, submit, port: int = 8073):
        """submit(fn) agenda fn(radio) na thread dona da conexão com o rádio."""
        self._submit = submit
        self.port = port
        self.clients: list[queue.Queue] = []
        self.lock = threading.Lock()
        self.last_status: dict | None = None
        self.conn_text = "procurando rádio…"
        self.ft8_recent: deque = deque(maxlen=12)   # últimos ciclos, para quem abre a página depois
        self.httpd = None

    # ---------- ciclo de vida ----------
    @property
    def url(self) -> str:
        return f"http://{local_ip()}:{self.port}"

    def start(self):
        bridge = self

        class Handler(_Handler):
            pass

        Handler.bridge = bridge
        self.httpd = _QuietServer(("0.0.0.0", self.port), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
        with self.lock:
            for q in self.clients:
                q.put(None)
            self.clients.clear()

    # ---------- eventos para os navegadores ----------
    def _broadcast(self, event: str, data: str):
        with self.lock:
            for q in self.clients:
                if q.qsize() < 200:  # cliente lento: descarta em vez de acumular
                    q.put((event, data))

    def publish_status(self, st: Status):
        self.last_status = status_dict(st)
        self._broadcast("status", json.dumps(self.last_status))

    def publish_busy(self, label: str):
        self._broadcast("busy", json.dumps({"label": label}))

    def publish_conn(self, text: str):
        self.conn_text = text
        self._broadcast("conn", json.dumps({"text": text}))

    def publish_error(self, text: str):
        self._broadcast("error", json.dumps({"text": text}))

    def publish_ft8(self, utc: str, decodes, dial_hz: int):
        payload = {"utc": utc, "dial": dial_hz,
                   "decodes": [{"snr": d.snr, "dt": d.dt, "freq": d.freq, "message": d.message,
                                "cq": d.is_cq} for d in decodes]}
        self.ft8_recent.append(payload)
        self._broadcast("ft8", json.dumps(payload))

    def publish_row(self, db: np.ndarray, bin_hz: float):
        """Uma linha do espectro de áudio, em ordem de frequência de áudio (0 Hz primeiro)."""
        if not self.clients:
            return
        q = np.clip((db - DB_MIN) / (DB_MAX - DB_MIN) * 255, 0, 255).astype(np.uint8)
        payload = {"bin_hz": bin_hz, "db_min": DB_MIN, "db_max": DB_MAX,
                   "row": base64.b64encode(q.tobytes()).decode()}
        self._broadcast("wf", json.dumps(payload))

    # ---------- comandos ----------
    def call(self, fn, timeout: float = 120):
        fut: Future = Future()

        def run(radio):
            try:
                fut.set_result(fn(radio))
            except Exception as e:  # noqa: BLE001
                fut.set_exception(e)
                raise

        self._submit(run)
        return fut.result(timeout)

    def command(self, cmd: str, arg):
        def signed(v):
            return int(v) if v not in (None, "") else 1

        if cmd == "tune":
            hz = int(arg) if isinstance(arg, (int, float)) else parse_freq(str(arg))
            return self.call(lambda r: r.tune(hz))
        if cmd == "rotate":
            return self.call(lambda r: r.rotate(signed(arg)))
        if cmd in ("band", "mode"):
            if isinstance(arg, str) and arg and not arg.lstrip("+-").isdigit():
                if cmd == "band":
                    return self.call(lambda r: r.goto_band_fast(arg) or r.goto_band(arg))
                return self.call(lambda r: r.goto_mode(arg))
            return self.call(lambda r: getattr(r, cmd)(signed(arg)))
        if cmd in ("step", "bandwidth", "agc"):
            return self.call(lambda r: getattr(r, cmd)(signed(arg)))
        if cmd == "volume":
            return self.call(lambda r: r.set_volume(int(arg)))
        if cmd == "ft8band":
            hz = int(arg)

            def go(r):
                r.tune(hz)
                return r.goto_mode("USB")
            return self.call(go)
        if cmd == "memory":
            return self.call(lambda r: goto_memory(r, arg["band"], int(arg["hz"]), arg["mode"]))
        raise ValueError(f"comando desconhecido: {cmd}")

    def memories(self) -> list[dict]:
        lines = self.call(lambda r: r.memories())
        out = []
        for line in lines:
            parts = line.lstrip("#").split(",")
            if len(parts) >= 4:
                out.append({"slot": int(parts[0]), "band": parts[1], "hz": int(parts[2]),
                            "mode": parts[3], "name": parts[4] if len(parts) > 4 else ""})
        return out

    def screenshot_png(self) -> bytes:
        bmp = os.path.join(tempfile.gettempdir(), "ats-mini-web.bmp")
        png = bmp[:-4] + ".png"
        self.call(lambda r: r.screenshot(bmp))
        subprocess.run(["sips", "-s", "format", "png", bmp, "--out", png], capture_output=True, check=True)
        with open(png, "rb") as f:
            return f.read()


class _Handler(BaseHTTPRequestHandler):
    bridge: WebBridge = None  # definido em WebBridge.start
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _send(self, code, body: bytes, ctype="application/json; charset=utf-8", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj).encode())

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            with open(os.path.join(WEB_DIR, "index.html"), "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8")
        if path == "/icon.png":
            icon = os.path.join(os.path.dirname(WEB_DIR), "assets", "icon.png")
            if os.path.exists(icon):
                with open(icon, "rb") as f:
                    return self._send(200, f.read(), "image/png")
        if path == "/events":
            return self._events()
        if path == "/api/memories":
            try:
                return self._json(self.bridge.memories())
            except Exception as e:  # noqa: BLE001
                return self._json({"error": str(e)}, 500)
        if path == "/api/screenshot":
            try:
                return self._send(200, self.bridge.screenshot_png(), "image/png")
            except Exception as e:  # noqa: BLE001
                return self._json({"error": str(e)}, 500)
        self._json({"error": "não encontrado"}, 404)

    def do_POST(self):
        if self.path != "/api/cmd":
            return self._json({"error": "não encontrado"}, 404)
        try:
            n = int(self.headers.get("Content-Length", 0))
            req = json.loads(self.rfile.read(n) or b"{}")
            res = self.bridge.command(req.get("cmd", ""), req.get("arg"))
            out = {"ok": True}
            if isinstance(res, Status):
                out["status"] = status_dict(res)
            self._json(out)
        except Exception as e:  # noqa: BLE001
            self._json({"ok": False, "error": str(e)}, 400)

    def _events(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        q: queue.Queue = queue.Queue()
        b = self.bridge
        with b.lock:
            b.clients.append(q)
        try:
            self._write_event("conn", json.dumps({"text": b.conn_text}))
            if b.last_status:
                self._write_event("status", json.dumps(b.last_status))
            for p in list(b.ft8_recent):
                self._write_event("ft8", json.dumps(p))
            while True:
                try:
                    item = q.get(timeout=15)
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                if item is None:
                    break
                self._write_event(*item)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            with b.lock:
                if q in b.clients:
                    b.clients.remove(q)

    def _write_event(self, event, data):
        self.wfile.write(f"event: {event}\ndata: {data}\n\n".encode())
        self.wfile.flush()
