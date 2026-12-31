"""Decodificação de FT8 a partir do áudio do rádio.

O áudio é recortado em janelas de 15 s alinhadas ao relógio (UTC :00, :15, :30, :45),
convertido para 12 kHz e entregue ao decode_ft8 do ft8_lib (MIT, kgoba/ft8_lib).
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import threading
import time
import wave
from dataclasses import dataclass

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
DECODER = os.path.join(HERE, "bin", "decode_ft8")
SLOT = 15.0
SR_FT8 = 12000
LINE_RE = re.compile(r"^\d{6}\s+[+-]?[\d.]+\s+([+-]?[\d.]+)\s+(\d+)\s+~\s+(.+?)\s*$")

# frequências FT8 de radioamador (Hz), modo USB
FT8_BANDS = [
    ("160m", 1_840_000), ("80m", 3_573_000), ("60m", 5_357_000), ("40m", 7_074_000),
    ("30m", 10_136_000), ("20m", 14_074_000), ("17m", 18_100_000), ("15m", 21_074_000),
    ("12m", 24_915_000), ("10m", 28_074_000), ("6m", 50_313_000),
]


def sender(message: str) -> str:
    """Indicativo de quem transmitiu a mensagem: em "CQ [DX|POTA…] PY2XX GG66" é PY2XX;
    em "PY2AA PY2XX -10" é o segundo (PY2XX)."""
    w = message.split()
    if not w:
        return message
    if w[0] == "CQ":
        rest = w[1:]
        if len(rest) >= 2 and rest[0].isalpha() and len(rest[0]) <= 4:   # CQ DX, CQ POTA, CQ NA…
            rest = rest[1:]
        return rest[0] if rest else message
    return w[1] if len(w) > 1 else w[0]


_GRID = re.compile(r"^[A-R]{2}[0-9]{2}$")


def grid(message: str) -> str:
    """Locator de 4 caracteres no fim da mensagem (ex.: "CQ PY2XX GG66" → GG66), se houver."""
    w = message.split()
    if w and _GRID.match(w[-1]) and w[-1] != "RR73":
        return w[-1]
    return ""


@dataclass
class Decode:
    utc: str          # "HHMMSS" do início do ciclo
    snr: int          # dB em 2500 Hz (estimado, padrão WSJT-X)
    dt: float         # deslocamento de tempo informado pelo decodificador (s)
    freq: int         # Hz de áudio
    message: str

    @property
    def is_cq(self) -> bool:
        return self.message.startswith("CQ ")


def available() -> bool:
    return os.access(DECODER, os.X_OK)


def resample_to_12k(x: np.ndarray, sr: int) -> np.ndarray:
    """Passa-baixa (5 kHz) + reamostragem para 12 kHz."""
    x = np.asarray(x, np.float64)
    if sr == SR_FT8:
        return x
    taps = 127
    fc = 5000 / sr
    n = np.arange(taps) - (taps - 1) / 2
    h = 2 * fc * np.sinc(2 * fc * n) * np.hamming(taps)
    y = np.convolve(x, h / h.sum(), mode="same")
    if sr % SR_FT8 == 0:
        return y[:: sr // SR_FT8]
    t_out = np.arange(int(len(y) * SR_FT8 / sr)) / SR_FT8
    return np.interp(t_out, np.arange(len(y)) / sr, y)


def write_wav(path: str, x12k: np.ndarray):
    peak = float(np.max(np.abs(x12k))) or 1.0
    pcm = np.clip(x12k / peak * 0.7 * 32767, -32768, 32767).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR_FT8)
        w.writeframes(pcm.tobytes())


def snr_db(x12k: np.ndarray, freq: float) -> int:
    """SNR em 2500 Hz como no WSJT-X: potência média nos 8 tons / ruído."""
    nfft = 1920  # 6,25 Hz por bin = espaçamento dos tons FT8
    a, b = int(0.5 * SR_FT8), min(len(x12k), int(13.2 * SR_FT8))
    seg = x12k[a:b]
    frames = len(seg) // nfft
    if frames < 4:
        return -24
    win = np.hanning(nfft)
    spec = np.abs(np.fft.rfft(seg[: frames * nfft].reshape(frames, nfft) * win, axis=1)) ** 2
    psd = spec.mean(axis=0)
    df = SR_FT8 / nfft
    noise = float(np.median(psd[int(200 / df): int(2800 / df)])) or 1e-20
    k0 = int(round(freq / df))
    sig = float(psd[k0: k0 + 8].sum()) - 8 * noise
    if sig <= 0:
        return -24
    return int(round(max(-30.0, 10 * np.log10(sig / (noise * 2500 / df)))))


def decode_samples(x12k: np.ndarray, utc: str) -> list[Decode]:
    fd, path = tempfile.mkstemp(suffix=".wav", prefix="ft8-")
    os.close(fd)
    try:
        write_wav(path, x12k)
        out = subprocess.run([DECODER, path], capture_output=True, text=True, timeout=30).stdout
    finally:
        os.unlink(path)
    res = []
    seen = set()
    for line in out.splitlines():
        m = LINE_RE.match(line.strip())
        if not m:
            continue
        dt, freq, msg = float(m.group(1)), int(m.group(2)), m.group(3)
        if msg in seen or msg.startswith("Error"):
            continue
        seen.add(msg)
        res.append(Decode(utc, snr_db(x12k, freq), dt, freq, msg))
    res.sort(key=lambda d: d.freq)
    return res


class Ft8Decoder:
    """Thread que decodifica cada ciclo de 15 s.

    get_audio(t0, t1) deve devolver (amostras, taxa) do áudio entre os instantes
    de relógio t0 e t1 (time.time()), ou None se não houver áudio suficiente.
    on_result(utc, decodes) e on_tick(segundos_para_o_fim_do_ciclo) são chamados
    na thread do decodificador."""

    def __init__(self, get_audio, on_result, on_tick=None):
        self.get_audio = get_audio
        self.on_result = on_result
        self.on_tick = on_tick
        self._stop = threading.Event()
        self.thread = None

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self._stop.clear()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def stop(self):
        self._stop.set()

    @property
    def running(self) -> bool:
        return bool(self.thread and self.thread.is_alive() and not self._stop.is_set())

    def _run(self):
        while not self._stop.is_set():
            now = time.time()
            slot_start = now - (now % SLOT)
            slot_end = slot_start + SLOT
            while not self._stop.is_set() and time.time() < slot_end + 0.25:
                if self.on_tick:
                    self.on_tick(max(0.0, slot_end - time.time()))
                time.sleep(0.25)
            if self._stop.is_set():
                break
            got = self.get_audio(slot_start, slot_end)
            if got is None:
                continue
            x, sr = got
            if float(np.max(np.abs(x))) < 1e-6:
                self.on_result(time.strftime("%H%M%S", time.gmtime(slot_start)), [])
                continue
            utc = time.strftime("%H%M%S", time.gmtime(slot_start))
            try:
                decodes = decode_samples(resample_to_12k(x, sr), utc)
            except Exception as e:  # noqa: BLE001
                print("[ft8] falha ao decodificar:", e, flush=True)
                decodes = []
            self.on_result(utc, decodes)
