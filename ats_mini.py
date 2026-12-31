#!/usr/bin/env python3
"""Controle do receptor ATS Mini (firmware ATS-Mini v2.27 ou mais novo) pela porta serial USB.

Uso rápido:
    python ats_mini.py status
    python ats_mini.py tune 7.074M        # sintoniza (escolhe a banda no firmware v2.34+)
    python ats_mini.py band +             # próxima banda
    python ats_mini.py volume 30
    python ats_mini.py watch              # status ao vivo
    python ats_mini.py                    # modo interativo
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import socket
import sys
import time
from dataclasses import dataclass

import serial

BAUD = 115200
BAND_CACHE = os.path.expanduser("~/.config/ats-mini/bandas-v{version}.json")

# Faixas nominais (Hz) para escolher a banda certa ao sintonizar; o rádio confirma.
# Radioamador primeiro, depois radiodifusão; "ALL" é o último recurso.
BAND_GUESS = [
    ("160M", 1_800_000, 2_000_000), ("80M", 3_500_000, 4_000_000), ("40M", 7_000_000, 7_300_000),
    ("30M", 10_100_000, 10_150_000), ("20M", 14_000_000, 14_350_000), ("17M", 18_068_000, 18_168_000),
    ("15M", 21_000_000, 21_450_000), ("12M", 24_890_000, 24_990_000), ("10M", 28_000_000, 29_700_000),
    ("CB", 26_000_000, 28_000_000), ("VHF", 64_000_000, 108_000_000),
    ("MW1", 520_000, 1_710_000), ("MW2", 520_000, 1_710_000), ("MW3", 520_000, 1_710_000),
    ("LW", 150_000, 520_000), ("120M", 2_300_000, 2_500_000), ("90M", 3_200_000, 3_400_000),
    ("75M", 3_900_000, 4_000_000), ("60M", 4_750_000, 5_060_000), ("49M", 5_900_000, 6_200_000),
    ("41M", 7_200_000, 7_450_000), ("31M", 9_400_000, 9_900_000), ("25M", 11_600_000, 12_100_000),
    ("22M", 13_570_000, 13_870_000), ("19M", 15_100_000, 15_800_000), ("16M", 17_480_000, 17_900_000),
    ("15M", 18_900_000, 19_020_000), ("13M", 21_450_000, 21_850_000), ("11M", 25_670_000, 26_100_000),
]


def band_candidates(hz: int) -> list[str]:
    names = []
    for name, lo, hi in BAND_GUESS:
        if lo <= hz <= hi and name not in names:
            names.append(name)
    return names + ["ALL"]
STATUS_RE = re.compile(r"^\d+,\d+,-?\d+,-?\d+,[^,]*,[^,]*,[^,]*,[^,]*,\d+,\d+,\d+,\d+,\d+,[\d.]+,\d+$")


@dataclass
class Status:
    version: int
    frequency: int      # kHz (AM/SSB) ou unidades de 10 kHz (FM)
    bfo: int            # Hz (SSB)
    cal: int
    band: str
    mode: str
    step: str
    bandwidth: str
    agc: int
    volume: int
    rssi: int           # dBuV
    snr: int            # dB
    tune_cap: int
    voltage: float
    seq: int

    @classmethod
    def parse(cls, line: str) -> "Status | None":
        line = line.strip()
        if not STATUS_RE.match(line):
            return None
        f = line.split(",")
        return cls(int(f[0]), int(f[1]), int(f[2]), int(f[3]), f[4], f[5], f[6], f[7],
                   int(f[8]), int(f[9]), int(f[10]), int(f[11]), int(f[12]), float(f[13]), int(f[14]))

    @property
    def hz(self) -> int:
        if self.mode == "FM":
            return self.frequency * 10_000
        return self.frequency * 1000 + self.bfo

    def freq_text(self) -> str:
        if self.mode == "FM":
            return f"{self.hz / 1e6:.2f} MHz"
        if self.mode in ("LSB", "USB"):
            return f"{self.hz / 1e3:.3f} kHz"
        return f"{self.frequency} kHz"

    def __str__(self) -> str:
        return (f"{self.freq_text():>14}  {self.band:<5} {self.mode:<4} "
                f"step {self.step:<5} bw {self.bandwidth:<5} agc {self.agc:<2} vol {self.volume:<2} "
                f"RSSI {self.rssi:>2} dBuV  SNR {self.snr:>2} dB  bat {self.voltage:.2f} V")


def step_hz(st: Status) -> int:
    """Converte a descrição do passo ('50', '1k', '10k', '1M') em Hz."""
    m = re.fullmatch(r"([\d.]+)\s*([kKmM]?)", st.step.strip())
    if not m:
        raise ValueError(f"passo desconhecido: {st.step!r}")
    mult = {"": 1, "k": 1000, "m": 1_000_000}[m.group(2).lower()]
    return round(float(m.group(1)) * mult)


def find_port() -> str:
    ports = sorted(glob.glob("/dev/cu.usbmodem*"))
    if not ports:
        raise SystemExit("ATS Mini não encontrado (nenhuma /dev/cu.usbmodem*). Está ligado no USB?")
    return ports[0]


def parse_freq(text: str) -> int:
    """'7074k', '7.074M', '107.9M', '7074' (kHz) -> Hz."""
    m = re.fullmatch(r"\s*([\d.]+)\s*([kKmM]?)(?:[hH][zZ])?\s*", text)
    if not m:
        raise ValueError(f"frequência inválida: {text!r}")
    value, unit = float(m.group(1)), m.group(2).lower()
    if unit == "m":
        return round(value * 1e6)
    return round(value * 1e3)


TCP_PORT = 60000


class TcpLink:
    """Conexão TCP com o rádio (firmware >= 2.39, Settings › TCP Port › Ad hoc) com a
    mesma interface que o ATSMini usa do pyserial. O protocolo é o mesmo da USB."""

    def __init__(self, host: str, port: int = TCP_PORT, timeout: float = 0.2):
        self.port = f"{host}:{port}"
        self.timeout = timeout
        self._buf = b""
        try:
            self.sock = socket.create_connection((host, port), timeout=5)
        except OSError as e:
            raise ConnectionError(f"não consegui conectar em {self.port}: {e}. "
                                  "Confira Settings › Wi-Fi e Settings › TCP Port › Ad hoc no rádio") from e
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.is_open = True

    def _pump(self, timeout: float) -> bool:
        self.sock.settimeout(timeout if timeout > 0 else 0.0)
        try:
            data = self.sock.recv(65536)
        except (BlockingIOError, socket.timeout):
            return False
        if not data:
            raise ConnectionError("o rádio fechou a conexão TCP")
        self._buf += data
        return True

    @property
    def in_waiting(self) -> int:
        while self._pump(0):
            pass
        return len(self._buf)

    def read(self, n: int = 1) -> bytes:
        if not self._buf:
            self._pump(self.timeout)
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def readline(self) -> bytes:
        end = time.monotonic() + self.timeout
        while b"\n" not in self._buf and time.monotonic() < end:
            self._pump(max(0.01, end - time.monotonic()))
        i = self._buf.index(b"\n") + 1 if b"\n" in self._buf else len(self._buf)
        out, self._buf = self._buf[:i], self._buf[i:]
        return out

    def write(self, data: bytes):
        self.sock.sendall(data)

    def flush(self):
        pass

    def reset_input_buffer(self):
        while self._pump(0):
            pass
        self._buf = b""

    def close(self):
        if self.is_open:
            self.sock.close()
            self.is_open = False


def is_network_target(port: str | None) -> bool:
    return bool(port) and not port.startswith("/dev/")


class ATSMini:
    def __init__(self, port: str | None = None):
        if is_network_target(port):
            # Wi-Fi: "192.168.18.35", "ats-mini.local" ou "host:porta"
            host, _, p = port.removeprefix("tcp://").partition(":")
            self.ser = TcpLink(host, int(p) if p else TCP_PORT)
            self.port = self.ser.port
        else:
            self.port = port or find_port()
            # DTR/RTS ficam no padrão: forçar False reinicia o ESP32-S3 do rádio
            self.ser = serial.Serial(self.port, BAUD, timeout=0.2)
        self._log_on = self._detect_log()
        self._log_was_on = self._log_on
        self.on_status = None  # callback opcional chamado a cada status lido
        self._band_order: list[str] | None = None

    # ---------- baixo nível ----------
    def close(self):
        if self.ser.is_open:
            if self._log_on != self._log_was_on:
                self._toggle_log()
            self.ser.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def send(self, chars: str):
        self.ser.write(chars.encode("ascii"))
        self.ser.flush()

    def _read_for(self, seconds: float) -> str:
        end = time.monotonic() + seconds
        buf = b""
        while time.monotonic() < end:
            buf += self.ser.read(self.ser.in_waiting or 1)
        return buf.decode("ascii", "replace")

    def _detect_log(self) -> bool:
        self.ser.reset_input_buffer()
        return any(Status.parse(l) for l in self._read_for(1.2).splitlines())

    def _toggle_log(self):
        self.send("t")
        self._log_on = not self._log_on

    def _set_log(self, on: bool):
        if self._log_on != on:
            self._toggle_log()
            time.sleep(0.1)

    # ---------- status ----------
    def status(self, timeout: float = 2.5) -> Status:
        self._set_log(True)
        self.ser.reset_input_buffer()
        self.ser.readline()  # descarta linha possivelmente parcial
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            st = Status.parse(self.ser.readline().decode("ascii", "replace"))
            if st:
                if self.on_status:
                    self.on_status(st)
                return st
        raise TimeoutError("sem resposta de status do rádio")

    def watch(self):
        self._set_log(True)
        self.ser.reset_input_buffer()
        try:
            while True:
                st = Status.parse(self.ser.readline().decode("ascii", "replace"))
                if st:
                    print(f"\r{st}   ", end="", flush=True)
        except KeyboardInterrupt:
            print()

    # ---------- comandos simples ----------
    def _updown(self, up: str, down: str, n: int):
        if n:
            self.send((up if n > 0 else down) * abs(n))
            time.sleep(0.15 + 0.02 * abs(n))

    def band(self, n=1):      self._updown("B", "b", n)
    def mode(self, n=1):      self._updown("M", "m", n)
    def step(self, n=1):      self._updown("S", "s", n)
    def bandwidth(self, n=1): self._updown("W", "w", n)
    def agc(self, n=1):       self._updown("A", "a", n)
    def backlight(self, n=1): self._updown("L", "l", n)
    def calibration(self, n=1): self._updown("I", "i", n)
    def rotate(self, n=1):    self._updown("R", "r", n)
    def click(self):          self.send("e")
    def sleep(self, on: bool): self.send("O" if on else "o")

    def set_volume(self, target: int) -> Status:
        target = max(0, min(63, target))
        st = self.status()
        for _ in range(5):
            if st.volume == target:
                break
            self._updown("V", "v", target - st.volume)
            st = self.status()
        return st

    def goto_band(self, name: str) -> Status:
        st = self.status()
        first = st.band
        for _ in range(60):
            if st.band.lower() == name.lower():
                return st
            self.band(1)
            st = self.status()
            if st.band == first:
                break
        raise ValueError(f"banda {name!r} não encontrada")

    def goto_mode(self, name: str) -> Status:
        st = self.status()
        for _ in range(6):
            if st.mode.lower() == name.lower():
                return st
            self.mode(1)
            st = self.status()
        raise ValueError(f"modo {name!r} não disponível na banda {st.band}")

    # ---------- sintonia ----------
    def stable_status(self, timeout: float = 60.0) -> Status:
        """Espera o rádio terminar de processar comandos (frequência parada).
        O firmware processa ~26 passos de encoder por segundo."""
        end = time.monotonic() + timeout
        last = self.status()
        while time.monotonic() < end:
            st = self.status()
            if st.hz == last.hz:
                return st
            last = st
        return last

    def _send_rotation(self, n: int):
        ch = "R" if n > 0 else "r"
        for i in range(0, abs(n), 50):
            self.send(ch * min(50, abs(n) - i))
            time.sleep(0.05)
        time.sleep(abs(n) / 25)  # tempo de processamento do firmware

    def tune(self, target_hz: int, verbose=False, change_band=True) -> Status:
        """Sintoniza em target_hz. Firmware >= 2.34: comando F (instantâneo); se a
        frequência estiver fora da banda atual, procura uma banda que a aceite.
        Firmware antigo: gira o encoder (só dentro da banda atual)."""
        st = self.status()
        if st.version < 234:
            return self._tune_encoder(target_hz, verbose)
        specific = band_candidates(target_hz)[:-1]
        if not change_band or not specific or st.band in specific:
            done = self._tune_direct(target_hz)   # fica na banda atual se ela serve
            if done:
                return done
        if not change_band:
            raise ValueError(f"{target_hz / 1e3:.3f} kHz está fora da banda {st.band}")
        tried = {st.band} if (not specific or st.band in specific) else set()
        for name in band_candidates(target_hz):
            if name in tried:
                continue
            tried.add(name)
            st = self.goto_band_fast(name)
            if st is None:
                continue
            if verbose:
                print(f"  banda {st.band}")
            done = self._tune_direct(target_hz)
            if done:
                return done
        # último recurso: testa todas as bandas
        for name in self.band_order():
            if name in tried:
                continue
            tried.add(name)
            if self.goto_band_fast(name) and self._tune_direct(target_hz):
                return self.status()
        raise ValueError(f"nenhuma banda aceita {target_hz / 1e3:.3f} kHz")

    # ---------- mapa de bandas ----------
    def band_order(self) -> list[str]:
        """Sequência de bandas do rádio (aprendida uma vez e guardada em disco)."""
        if self._band_order:
            return self._band_order
        st = self.status()
        path = BAND_CACHE.format(version=st.version)
        try:
            with open(path) as f:
                order = json.load(f)
            if st.band in order:
                self._band_order = order
                return order
        except (OSError, ValueError):
            pass
        order = [st.band]
        for _ in range(80):
            self.band(1)
            nxt = self.status()
            if nxt.band == order[0]:
                break
            order.append(nxt.band)
        self.stable_status()
        self._band_order = order
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                json.dump(order, f)
        except OSError:
            pass
        return order

    def goto_band_fast(self, name: str) -> "Status | None":
        """Vai para a banda pelo caminho mais curto; None se ela não existir."""
        order = self.band_order()
        st = self.status()
        if st.band == name:
            return st
        if name not in order or st.band not in order:
            return None
        n = len(order)
        cur = order.index(st.band)
        best = None
        for i, b in enumerate(order):
            if b == name:
                fwd = (i - cur) % n
                d = fwd if fwd <= n - fwd else -(n - fwd)
                if best is None or abs(d) < abs(best):
                    best = d
        self.band(best)
        st = self.stable_status()
        for _ in range(3):  # corrige se algum comando se perdeu
            if st.band == name:
                return st
            self.band(1)
            st = self.status()
        return st if st.band == name else None

    def _tune_direct(self, target_hz: int) -> "Status | None":
        """Comando F (firmware >= 2.34). Devolve None se o rádio não aceitou
        (o firmware ignora frequências fora da banda atual)."""
        self.send(f"F{int(target_hz)}\r")
        time.sleep(0.3)
        st = self.stable_status()
        res = 10_000 if st.mode == "FM" else (1000 if st.mode == "AM" else 10)
        return st if abs(st.hz - target_hz) <= res else None

    def _tune_encoder(self, target_hz: int, verbose=False) -> Status:
        """Sintoniza dentro da banda atual girando o encoder. Em saltos grandes sobe
        o passo de sintonia, aproxima e volta descendo até o passo original."""
        st = self.stable_status()
        orig_step = st.step
        raised = 0

        def rotate_towards(st: Status, final: bool) -> Status:
            step = step_hz(st)
            diff = target_hz - st.hz
            n = round(diff / step) if final else int(diff / step)
            if n:
                before = st.hz
                self._send_rotation(n)
                st = self.stable_status()
                if verbose:
                    print(f"  {n:+d} x {st.step:<4} -> {st.freq_text()}")
                moved = st.hz - before
                if moved * n < 0 or abs(moved) > abs(n) * step * 1.5 + step:
                    raise RuntimeError("a frequência deu a volta no limite da banda: o alvo "
                                       f"provavelmente está fora da banda atual ({st.band})")
            return st

        try:
            # sobe o passo enquanto o salto for grande
            while abs(target_hz - st.hz) > 40 * step_hz(st) and raised < 12:
                cur = step_hz(st)
                self.step(1)
                nxt = self.status()
                if step_hz(nxt) <= cur or step_hz(nxt) > abs(target_hz - st.hz):
                    self.step(-1)   # deu a volta na lista ou passo grande demais
                    st = self.stable_status()
                    break
                raised += 1
                st = self.stable_status()
            # aproxima em cada passo, do maior para o original
            while True:
                st = rotate_towards(st, final=(raised == 0))
                if raised == 0:
                    break
                self.step(-1)
                raised -= 1
                st = self.stable_status()
            return rotate_towards(st, final=True)
        finally:
            if raised:
                self.step(-raised)
            if self.status().step != orig_step and verbose:
                print("  aviso: o passo não voltou ao original", orig_step)

    # ---------- memórias ----------
    def memories(self) -> list[str]:
        self._set_log(False)
        time.sleep(0.3)
        self.ser.reset_input_buffer()
        self.send("$")
        text = self._read_for(1.0)
        return [l.strip() for l in text.splitlines() if l.strip().startswith("#")]

    def set_memory(self, slot: int, band: str, freq_hz: int, mode: str) -> str:
        self._set_log(False)
        time.sleep(0.3)
        self.ser.reset_input_buffer()
        self.send(f"#{slot:02d},{band},{freq_hz},{mode}\r")
        reply = self._read_for(0.8)
        if "Error" in reply:
            raise ValueError(reply.strip())
        return reply.strip()

    # ---------- captura de tela ----------
    def _capture_once(self) -> bytes:
        self._set_log(False)
        time.sleep(0.6)               # deixa chegar qualquer linha de status em trânsito
        self.ser.reset_input_buffer()
        self.send("C")
        self._log_on = False          # o firmware desliga o log ao capturar
        buf = b""
        idle_since = time.monotonic()
        while time.monotonic() - idle_since < 1.0:
            chunk = self.ser.read(self.ser.in_waiting or 1)
            if chunk:
                buf += chunk
                idle_since = time.monotonic()
        # só linhas puramente hexadecimais (descarta status ou lixo misturado)
        hexdata = b"".join(l.strip() for l in buf.splitlines()
                           if re.fullmatch(rb"[0-9a-fA-F]+", l.strip() or b"-"))
        i = hexdata.lower().find(b"424d")
        while i >= 0 and i % 2:
            i = hexdata.lower().find(b"424d", i + 1)
        if i < 0:
            raise RuntimeError("captura sem cabeçalho BMP")
        data = bytes.fromhex(hexdata[i: i + (len(hexdata) - i) // 2 * 2].decode())
        size = int.from_bytes(data[2:6], "little")
        if len(data) < size:
            raise RuntimeError(f"captura incompleta ({len(data)} de {size} bytes)")
        return data[:size]

    def screenshot(self, path: str, attempts: int = 3) -> str:
        err = None
        for _ in range(attempts):
            try:
                data = self._capture_once()
                break
            except RuntimeError as e:
                err = e
        else:
            raise RuntimeError(f"falha na captura de tela: {err}")
        with open(path, "wb") as f:
            f.write(data)
        return path


# ---------------- CLI ----------------
def signed(arg: str | None, default=1) -> int:
    if arg in (None, "+", "up"):
        return default
    if arg in ("-", "down"):
        return -default
    return int(arg)


HELP = """Comandos:
  status | s                  mostra o status
  watch | w                   status ao vivo (Ctrl+C para sair)
  tune <freq> | f <freq>      sintoniza, ex.: 7074k, 7.074M, 107.9M
  band [+|-|n|NOME]           troca de banda (ex.: band 40M)
  mode [+|-|n|NOME]           troca de modo (ex.: mode USB)
  step [+|-|n]                passo de sintonia
  bw [+|-|n]                  largura de banda
  agc [+|-|n]                 AGC/atenuador
  vol <0-63|+|-|n>            volume
  light [+|-|n]               brilho da tela
  cal [+|-|n]                 calibração (SSB)
  rot <n>                     gira o encoder n passos
  click                       aperta o botão do encoder
  sleep on|off                liga/desliga o modo sleep
  mem                         lista as memórias
  memset <slot> <banda> <freq> <modo>   grava memória (freq 0 apaga)
  shot [arquivo.bmp]          captura a tela
  raw <chars>                 envia caracteres crus
  help | quit"""


def run_command(radio: ATSMini, argv: list[str]):
    cmd, args = argv[0].lower(), argv[1:]
    a0 = args[0] if args else None
    if cmd in ("status", "s"):
        print(radio.status())
    elif cmd in ("watch", "w"):
        radio.watch()
    elif cmd in ("tune", "f", "freq"):
        print(radio.tune(parse_freq(a0), verbose=True))
    elif cmd == "band":
        if a0 and not re.fullmatch(r"[+-]?\d*|[+-]|up|down", a0):
            print(radio.goto_band(a0))
        else:
            radio.band(signed(a0)); print(radio.status())
    elif cmd == "mode":
        if a0 and not re.fullmatch(r"[+-]?\d*|[+-]|up|down", a0):
            print(radio.goto_mode(a0))
        else:
            radio.mode(signed(a0)); print(radio.status())
    elif cmd == "step":
        radio.step(signed(a0)); print(radio.status())
    elif cmd in ("bw", "bandwidth"):
        radio.bandwidth(signed(a0)); print(radio.status())
    elif cmd == "agc":
        radio.agc(signed(a0)); print(radio.status())
    elif cmd in ("vol", "volume"):
        if a0 and a0.isdigit():
            print(radio.set_volume(int(a0)))
        else:
            radio._updown("V", "v", signed(a0)); print(radio.status())
    elif cmd == "light":
        radio.backlight(signed(a0)); print("ok")
    elif cmd == "cal":
        radio.calibration(signed(a0)); print(radio.status())
    elif cmd == "rot":
        radio.rotate(signed(a0)); print(radio.status())
    elif cmd == "click":
        radio.click(); print("ok")
    elif cmd == "sleep":
        radio.sleep(a0 == "on"); print("ok")
    elif cmd in ("mem", "memories"):
        mems = radio.memories()
        print("\n".join(mems) if mems else "(nenhuma memória gravada)")
    elif cmd == "memset":
        slot, band, freq, mode = args
        print(radio.set_memory(int(slot), band, parse_freq(freq) if freq != "0" else 0, mode.upper()) or "ok")
    elif cmd in ("shot", "screenshot"):
        print("salvo em", radio.screenshot(a0 or time.strftime("ats-%Y%m%d-%H%M%S.bmp")))
    elif cmd == "raw":
        radio.send(" ".join(args)); print(radio._read_for(0.5))
    elif cmd in ("help", "?", "h"):
        print(HELP)
    else:
        print(f"comando desconhecido: {cmd}  (digite 'help')")


def main():
    p = argparse.ArgumentParser(description="Controle do ATS Mini pela serial")
    p.add_argument("-p", "--port", help="porta serial (padrão: primeira /dev/cu.usbmodem*) "
                   "ou endereço Wi-Fi do rádio, ex.: 192.168.18.35 ou ats-mini.local")
    p.add_argument("command", nargs=argparse.REMAINDER, help="comando (sem nada: modo interativo)")
    opts = p.parse_args()

    with ATSMini(opts.port) as radio:
        if opts.command:
            run_command(radio, opts.command)
            return
        print(f"ATS Mini em {radio.port}. Digite 'help' para ver os comandos.")
        print(radio.status())
        while True:
            try:
                line = input("ats> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not line:
                continue
            if line in ("quit", "exit", "q"):
                break
            try:
                run_command(radio, line.split())
            except Exception as e:  # noqa: BLE001
                print("erro:", e)


if __name__ == "__main__":
    main()
