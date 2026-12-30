#!/usr/bin/env python3
"""Controle do receptor ATS Mini (firmware ATS-Mini v2.27) pela porta serial USB.

Uso rápido:
    python ats_mini.py status
    python ats_mini.py tune 7.074M        # sintoniza (dentro da banda atual)
    python ats_mini.py band +             # próxima banda
    python ats_mini.py volume 30
    python ats_mini.py watch              # status ao vivo
    python ats_mini.py                    # modo interativo
"""
from __future__ import annotations

import argparse
import glob
import re
import sys
import time
from dataclasses import dataclass

import serial

BAUD = 115200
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


class ATSMini:
    def __init__(self, port: str | None = None):
        self.port = port or find_port()
        # DTR/RTS ficam no padrão: forçar False reinicia o ESP32-S3 do rádio
        self.ser = serial.Serial(self.port, BAUD, timeout=0.2)
        self._log_on = self._detect_log()
        self._log_was_on = self._log_on
        self.on_status = None  # callback opcional chamado a cada status lido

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

    # ---------- sintonia (v2.27 não tem comando direto: gira o encoder) ----------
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

    def tune(self, target_hz: int, verbose=False) -> Status:
        """Sintoniza dentro da banda atual. Em saltos grandes sobe o passo de
        sintonia, aproxima e volta descendo até o passo original."""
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
    p.add_argument("-p", "--port", help="porta serial (padrão: primeira /dev/cu.usbmodem*)")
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
