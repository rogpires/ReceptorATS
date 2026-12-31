#!/usr/bin/env python3
"""ATS Mini Control: app de janela para o receptor ATS Mini (firmware v2.27).

- Frequência, S-meter, SNR, bateria e controles do rádio pela USB serial
- Analisador de espectro + waterfall do áudio do rádio (entrada de áudio do Mac)
- Varredura RF da banda (RSSI por frequência), memórias e captura da tela do rádio
"""
from __future__ import annotations

import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np
import pyqtgraph as pg
import serial
import sounddevice as sd
import PySide6
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt, Signal

from ats_mini import ATSMini, Status, parse_freq, step_hz
from web_server import WebBridge
import ft8

APP_NAME = "ATS Mini Control"
pg.setConfigOptions(imageAxisOrder="row-major", antialias=True)

# ---------- cores e temas ----------
APP_VERSION = "1.3.0"
REPO_URL = "https://github.com/rogpires/ReceptorATS"

THEMES = {
    "Noite azul": dict(
        BG="#0a0e16", PANEL="#111827", PANEL2="#161f31", BORDER="#22304a", TEXT="#d8e2f0", MUTED="#7b8aa5",
        ACCENT="#38bdf8", DIGITS="#5eead4", AMBER="#fbbf24", RED="#f87171", GREEN="#4ade80",
        HEADER_A="#0f1a2b", BTN="#1e293b", BTN_HOVER="#26354f", PRIMARY="#0369a1", PRIMARY_HOVER="#0284c7",
        INPUT="#0d1422", GROOVE="#24324a", HINT_BG="#2a2110", BADGE_ACC_BG="#0c4a6e", BADGE_ACC_FG="#bae6fd",
        ON_ACCENT="#00121c", GLOW=(94, 234, 212, 150)),
    "Grafite": dict(
        BG="#0c0c0e", PANEL="#161618", PANEL2="#1e1e21", BORDER="#2f2f34", TEXT="#e4e4e7", MUTED="#8b8b94",
        ACCENT="#fb923c", DIGITS="#f4f4f5", AMBER="#fbbf24", RED="#f87171", GREEN="#4ade80",
        HEADER_A="#1c1c20", BTN="#26262b", BTN_HOVER="#323238", PRIMARY="#c2410c", PRIMARY_HOVER="#ea580c",
        INPUT="#101012", GROOVE="#2f2f34", HINT_BG="#2a1d10", BADGE_ACC_BG="#7c2d12", BADGE_ACC_FG="#fed7aa",
        ON_ACCENT="#1a0a00", GLOW=(244, 244, 245, 80)),
    "Âmbar vintage": dict(
        BG="#0e0a05", PANEL="#17110a", PANEL2="#1f170d", BORDER="#3a2b16", TEXT="#f3e3c3", MUTED="#a68a5b",
        ACCENT="#f59e0b", DIGITS="#ffb84d", AMBER="#fcd34d", RED="#f87171", GREEN="#a3e635",
        HEADER_A="#22180b", BTN="#2a1f10", BTN_HOVER="#3a2a15", PRIMARY="#b45309", PRIMARY_HOVER="#d97706",
        INPUT="#120d06", GROOVE="#3a2b16", HINT_BG="#2a1d08", BADGE_ACC_BG="#78350f", BADGE_ACC_FG="#fde68a",
        ON_ACCENT="#1a0f00", GLOW=(255, 184, 77, 150)),
    "Verde fósforo": dict(
        BG="#030a05", PANEL="#07130b", PANEL2="#0b1b10", BORDER="#15361f", TEXT="#c6f6d5", MUTED="#5f9a72",
        ACCENT="#22c55e", DIGITS="#4ade80", AMBER="#facc15", RED="#f87171", GREEN="#86efac",
        HEADER_A="#0a1f12", BTN="#0e2416", BTN_HOVER="#15331f", PRIMARY="#15803d", PRIMARY_HOVER="#16a34a",
        INPUT="#04100a", GROOVE="#15361f", HINT_BG="#1f2508", BADGE_ACC_BG="#14532d", BADGE_ACC_FG="#bbf7d0",
        ON_ACCENT="#021006", GLOW=(74, 222, 128, 150)),
    "Claro": dict(
        BG="#eef2f7", PANEL="#ffffff", PANEL2="#f6f8fb", BORDER="#d5dde8", TEXT="#0f172a", MUTED="#5b6b82",
        ACCENT="#0284c7", DIGITS="#0f766e", AMBER="#b45309", RED="#dc2626", GREEN="#15803d",
        HEADER_A="#ffffff", BTN="#eef2f7", BTN_HOVER="#e2e8f0", PRIMARY="#0369a1", PRIMARY_HOVER="#0284c7",
        INPUT="#ffffff", GROOVE="#d5dde8", HINT_BG="#fef3c7", BADGE_ACC_BG="#e0f2fe", BADGE_ACC_FG="#075985",
        ON_ACCENT="#ffffff", GLOW=(15, 118, 110, 40)),
}
DEFAULT_THEME = "Noite azul"


def set_theme(name):
    """Troca as cores globais usadas pelos widgets e pelos gráficos."""
    globals().update(THEMES.get(name, THEMES[DEFAULT_THEME]))
    dark = QtGui.QColor(BG).lightness() < 128
    globals()["HANDLE"] = "#ffffff" if dark else ACCENT
    pg.setConfigOption("foreground", MUTED)


set_theme(DEFAULT_THEME)


# =====================================================================
# Rádio: thread que é dona da porta serial
# =====================================================================
class RadioWorker(QtCore.QThread):
    status = Signal(object)
    connected = Signal(str)
    disconnected = Signal(str)
    busy = Signal(str)
    result = Signal(str, object)
    error = Signal(str)
    scan_point = Signal(object)

    def __init__(self):
        super().__init__()
        self.q: queue.Queue = queue.Queue()
        self._stop = False
        self._reconnect = False
        self.target = None          # None = USB automático; ou endereço Wi-Fi do rádio
        self.cancel = threading.Event()

    def set_target(self, target):
        self.target = target or None
        self._reconnect = True
        self.cancel.set()

    def submit(self, fn, tag: str = "", label: str = ""):
        self.q.put((fn, tag, label))

    def stop(self):
        self._stop = True
        self.cancel.set()
        self.wait(5000)

    def _sleep(self, sec):
        end = time.monotonic() + sec
        while not self._stop and time.monotonic() < end:
            time.sleep(0.05)

    def run(self):
        while not self._stop:
            self._reconnect = False
            try:
                radio = ATSMini(self.target)
            except BaseException as e:  # find_port usa SystemExit
                self.disconnected.emit(str(e))
                self._sleep(2)
                continue
            radio.on_status = self.status.emit
            self.connected.emit(radio.port)
            try:
                self._loop(radio)
            except (serial.SerialException, OSError) as e:
                self.disconnected.emit(f"Conexão perdida: {e}")
            finally:
                try:
                    radio.close()
                except Exception:
                    pass
            self._sleep(1)

    def _loop(self, radio: ATSMini):
        radio._set_log(True)
        buf = b""
        while not self._stop and not self._reconnect:
            try:
                fn, tag, label = self.q.get_nowait()
            except queue.Empty:
                fn = None
            if fn is not None:
                self.busy.emit(label)
                self.cancel.clear()
                try:
                    res = fn(radio)
                    if tag:
                        self.result.emit(tag, res)
                except (serial.SerialException, OSError):
                    raise
                except Exception as e:  # noqa: BLE001
                    self.error.emit(str(e))
                finally:
                    self.busy.emit("")
                radio._set_log(True)
                buf = b""
                continue
            chunk = radio.ser.read(radio.ser.in_waiting or 1)
            if not chunk:
                continue
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                st = Status.parse(line.decode("ascii", "replace"))
                if st:
                    self.status.emit(st)


def do_scan(radio: ATSMini, start_hz, end_hz, step_desc, emit, cancel: threading.Event):
    """Varre a banda lendo RSSI/SNR em cada passo e volta para onde estava."""
    st0 = radio.stable_status()
    orig_hz = st0.hz
    presses = 0
    pts = []
    try:
        radio.tune(start_hz)
        st = radio.status()
        while st.step != step_desc and presses < 12:
            radio.step(1)
            presses += 1
            st = radio.status()
        if st.step != step_desc:
            raise ValueError(f"o passo {step_desc} não existe no modo {st.mode}")
        st = radio.stable_status()
        while not cancel.is_set():
            pts.append((st.hz, st.rssi, st.snr))
            emit(list(pts))
            if st.hz >= end_hz:
                break
            prev = st.hz
            radio.send("R")
            limit = time.monotonic() + 3
            while time.monotonic() < limit:
                st = radio.status()
                if st.hz != prev:
                    break
            if st.hz <= prev:  # chegou no fim da banda e deu a volta
                break
            st = radio.status()  # mais uma leitura para o RSSI assentar
    finally:
        if presses:
            radio.step(-presses)
        radio.tune(orig_hz)
    return pts


def do_goto_memory(radio: ATSMini, band, hz, mode):
    if radio.status().version < 234 or radio.goto_band_fast(band) is None:
        radio.goto_band(band)
    radio.goto_mode(mode)
    return radio.tune(hz, change_band=False)


# =====================================================================
# Áudio: captura + buffer circular
# =====================================================================
class AudioEngine:
    RING_SECONDS = 24          # cobre um ciclo FT8 inteiro (15 s) com folga

    def __init__(self):
        self.stream = None
        self.sr = 48000
        self.lock = threading.Lock()
        self.ring = np.zeros(self.RING_SECONDS * self.sr, np.float32)
        self.w = 0                 # total de amostras recebidas
        self.t_last = 0.0          # horário (time.time) da última amostra recebida

    @staticmethod
    def inputs():
        devs = []
        for i, d in enumerate(sd.query_devices()):
            if d["max_input_channels"] > 0:
                devs.append((i, d["name"]))
        return devs

    def start(self, device):
        self.stop()
        info = sd.query_devices(device)
        self.sr = int(info["default_samplerate"])
        with self.lock:
            self.ring = np.zeros(self.RING_SECONDS * self.sr, np.float32)
            self.w = 0
        self.stream = sd.InputStream(device=device, channels=1, samplerate=self.sr,
                                     blocksize=1024, dtype="float32", callback=self._cb)
        self.stream.start()

    def stop(self):
        if self.stream:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
        self.stream = None

    def _cb(self, indata, frames, t, status):
        now = time.time()
        x = indata[:, 0]
        n = len(x)
        L = len(self.ring)
        with self.lock:
            i = self.w % L
            if i + n <= L:
                self.ring[i:i + n] = x
            else:
                k = L - i
                self.ring[i:] = x[:k]
                self.ring[:n - k] = x[k:]
            self.w += n
            self.t_last = now

    def _span(self, start, n):
        """Copia n amostras a partir do índice absoluto start (com o lock já tomado)."""
        L = len(self.ring)
        i = start % L
        if i + n <= L:
            return self.ring[i:i + n].copy()
        return np.concatenate((self.ring[i:], self.ring[:n - (L - i)]))

    def latest(self, n):
        with self.lock:
            have = min(n, self.w, len(self.ring))
            x = self._span(self.w - have, have)
            w = self.w
        if have < n:
            x = np.concatenate((np.zeros(n - have, np.float32), x))
        return x, w

    def between(self, t0, t1):
        """Áudio entre os instantes de relógio t0 e t1, ou None se não houver."""
        with self.lock:
            if not self.stream or not self.w:
                return None
            end = self.w - int(round((self.t_last - t1) * self.sr))
            start = self.w - int(round((self.t_last - t0) * self.sr))
            if start < max(0, self.w - len(self.ring)) or end > self.w:
                return None
            return self._span(start, end - start), self.sr


# =====================================================================
# Widgets
# =====================================================================
class Ft8Signals(QtCore.QObject):
    result = Signal(str, object)
    tick = Signal(float)


class SettingsDialog(QtWidgets.QDialog):
    """Ajustes do app. Tudo vale na hora; os controles espelham os da janela principal."""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Ajustes")
        self.setMinimumWidth(560)
        lay = QtWidgets.QVBoxLayout(self)
        tabs = QtWidgets.QTabWidget()
        lay.addWidget(tabs)

        # ---- aparência
        ap = QtWidgets.QWidget()
        al = QtWidgets.QVBoxLayout(ap)
        al.addWidget(QtWidgets.QLabel("TEMA", objectName="section"))
        self.themes = QtWidgets.QListWidget()
        self.themes.setIconSize(QtCore.QSize(96, 28))
        for name, t in THEMES.items():
            it = QtWidgets.QListWidgetItem(self._swatch(t), "  " + name)
            it.setData(Qt.UserRole, name)
            self.themes.addItem(it)
            if name == win.settings.value("theme", DEFAULT_THEME):
                self.themes.setCurrentItem(it)
        self.themes.setFixedHeight(len(THEMES) * 46 + 8)
        self.themes.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.themes.currentItemChanged.connect(lambda it, _: it and win.apply_theme(it.data(Qt.UserRole)))
        al.addWidget(self.themes)
        form = QtWidgets.QFormLayout()
        self.cmap = QtWidgets.QComboBox()
        self.cmap.addItems([win.cmap_combo.itemText(i) for i in range(win.cmap_combo.count())])
        self.cmap.setCurrentText(win.cmap_combo.currentText())
        self.cmap.currentTextChanged.connect(win.cmap_combo.setCurrentText)
        form.addRow("Cores do waterfall:", self.cmap)
        al.addLayout(form)
        al.addStretch(1)
        tabs.addTab(ap, "Aparência")

        # ---- rádio
        rd = QtWidgets.QWidget()
        rf = QtWidgets.QFormLayout(rd)
        self.conn = QtWidgets.QComboBox()
        self.conn.addItems(["USB", "Wi-Fi"])
        self.conn.setCurrentText(win.conn_mode.currentText())
        self.conn.currentTextChanged.connect(win.conn_mode.setCurrentText)
        rf.addRow("Conexão:", self.conn)
        self.host = QtWidgets.QLineEdit(win.conn_host.text())
        self.host.setPlaceholderText("ats-mini.local ou 192.168.x.x")
        self.host.editingFinished.connect(self._host_done)
        rf.addRow("Endereço Wi-Fi:", self.host)
        note = QtWidgets.QLabel("Pelo Wi-Fi, ative no rádio Settings › TCP Port › Ad hoc. "
                                "Pela USB, Settings › USB Port › Ad hoc.", objectName="muted")
        note.setWordWrap(True)
        rf.addRow(note)
        tabs.addTab(rd, "Rádio")

        # ---- navegador
        wb = QtWidgets.QWidget()
        wf = QtWidgets.QFormLayout(wb)
        self.web_on = QtWidgets.QCheckBox("Ligar o controle pelo navegador")
        self.web_on.setChecked(win.web_btn.isChecked())
        self.web_on.toggled.connect(win.web_btn.setChecked)
        wf.addRow(self.web_on)
        self.port = QtWidgets.QSpinBox(minimum=1024, maximum=65535)
        self.port.setValue(int(win.settings.value("web_port", 8073)))
        self.port.editingFinished.connect(self._port_done)
        wf.addRow("Porta:", self.port)
        note = QtWidgets.QLabel("Sem senha: use só na rede de casa.", objectName="muted")
        wf.addRow(note)
        tabs.addTab(wb, "Navegador")

        # ---- FT8
        ft = QtWidgets.QWidget()
        ff = QtWidgets.QFormLayout(ft)
        self.call = QtWidgets.QLineEdit(win.ft8_call.text())
        self.call.setPlaceholderText("PY2XXX")
        self.call.textChanged.connect(lambda t: win.ft8_call.setText(t.strip().upper()))
        ff.addRow("Meu indicativo:", self.call)
        self.detached = QtWidgets.QCheckBox("Abrir o FT8 em janela separada")
        self.detached.setChecked(win.ft8_panel.parent() is win.ft8_win)
        self.detached.toggled.connect(win._ft8_detach)
        ff.addRow(self.detached)
        tabs.addTab(ft, "FT8")

        close = QtWidgets.QDialogButtonBox()
        close.addButton("Fechar", QtWidgets.QDialogButtonBox.RejectRole)
        close.rejected.connect(self.close)
        lay.addWidget(close)

    @staticmethod
    def _swatch(t):
        pm = QtGui.QPixmap(96, 28)
        pm.fill(QtGui.QColor(t["BG"]))
        p = QtGui.QPainter(pm)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setBrush(QtGui.QColor(t["PANEL2"]))
        p.setPen(QtGui.QColor(t["BORDER"]))
        p.drawRoundedRect(QtCore.QRectF(3, 3, 90, 22), 5, 5)
        for i, k in enumerate(("DIGITS", "ACCENT", "GREEN", "AMBER")):
            p.setBrush(QtGui.QColor(t[k]))
            p.setPen(Qt.NoPen)
            p.drawEllipse(QtCore.QRectF(10 + i * 20, 8, 12, 12))
        p.end()
        return QtGui.QIcon(pm)

    def _host_done(self):
        new = self.host.text().strip()
        if new and new != self.win.conn_host.text().strip():
            self.win.conn_host.setText(new)
            self.win._conn_changed()

    def _port_done(self):
        w = self.win
        if int(w.settings.value("web_port", 8073)) == self.port.value():
            return
        w.settings.setValue("web_port", self.port.value())
        if w.web_btn.isChecked():          # reinicia o servidor na porta nova
            w.web_btn.setChecked(False)
            w.web_btn.setChecked(True)


class AboutDialog(QtWidgets.QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.setWindowTitle(f"Sobre o {APP_NAME}")
        self.setFixedWidth(500)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setSpacing(10)
        lay.setContentsMargins(28, 24, 28, 20)
        icon = QtWidgets.QLabel()
        icon.setPixmap(make_icon().pixmap(112, 112))
        icon.setAlignment(Qt.AlignCenter)
        lay.addWidget(icon)
        name = QtWidgets.QLabel(APP_NAME)
        name.setAlignment(Qt.AlignCenter)
        name.setStyleSheet(f"font-size: 22px; font-weight: 700; color: {TEXT};")
        lay.addWidget(name)
        ver = QtWidgets.QLabel(f"versão {APP_VERSION}", objectName="muted")
        ver.setAlignment(Qt.AlignCenter)
        lay.addWidget(ver)
        by = QtWidgets.QLabel(f"por <b style='color:{DIGITS}; font-size:16px'>PY2EQ</b> · Rogerio Cesar Gomes Pires")
        by.setAlignment(Qt.AlignCenter)
        lay.addWidget(by)
        desc = QtWidgets.QLabel("Controle, espectro, waterfall e decodificador FT8 para os receptores "
                                "ATS Mini (SI4732 + ESP32-S3), pela USB, pelo Wi-Fi ou pelo navegador.")
        desc.setWordWrap(True)
        desc.setAlignment(Qt.AlignCenter)
        lay.addWidget(desc)

        st = win.last
        if st:
            v = f"{st.version // 100}.{st.version % 100:02d}"
            radio = (f"Rádio conectado: firmware <b>v{v}</b> via {win.conn_mode.currentText()}"
                     f" · {st.band} {st.mode} · bateria {st.voltage:.2f} V")
        else:
            radio = "Nenhum rádio conectado agora."
        r = QtWidgets.QLabel(radio)
        r.setAlignment(Qt.AlignCenter)
        r.setStyleSheet(f"background: {PANEL2}; border: 1px solid {BORDER}; border-radius: 8px; padding: 8px;")
        lay.addWidget(r)

        link = f"color:{ACCENT}; text-decoration:none"
        cred = QtWidgets.QLabel(
            f"<p style='line-height:140%'>"
            f"<b>Código-fonte:</b> <a style='{link}' href='{REPO_URL}'>github.com/rogpires/ReceptorATS</a><br>"
            f"<b>Firmware do rádio:</b> <a style='{link}' href='https://github.com/esp32-si4732/ats-mini'>"
            f"esp32-si4732/ats-mini</a><br>"
            f"<b>Decodificador FT8:</b> <a style='{link}' href='https://github.com/kgoba/ft8_lib'>ft8_lib</a>"
            f" (Karlis Goba, MIT)<br>"
            f"<b>Feito com:</b> Python {sys.version.split()[0]}, PySide6 {PySide6.__version__}, "
            f"pyqtgraph {pg.__version__}, numpy {np.__version__}, sounddevice</p>")
        cred.setOpenExternalLinks(True)
        cred.setWordWrap(True)
        lay.addWidget(cred)
        lic = QtWidgets.QLabel("Licença MIT · © 2026 Rogerio Cesar Gomes Pires", objectName="muted")
        lic.setAlignment(Qt.AlignCenter)
        lay.addWidget(lic)
        ok = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok)
        ok.accepted.connect(self.accept)
        lay.addWidget(ok)


class Ft8Window(QtWidgets.QWidget):
    """Janela própria do FT8, para usar grande ou em outro monitor."""
    closed = Signal()

    def __init__(self, parent):
        super().__init__(parent, Qt.Window)
        self.setWindowTitle("FT8 — ATS Mini Control")
        self.lay = QtWidgets.QVBoxLayout(self)
        self.lay.setContentsMargins(12, 12, 12, 12)
        self.closing_app = False

    def closeEvent(self, ev):
        if not self.closing_app:
            self.closed.emit()
        super().closeEvent(ev)


class SMeter(QtWidgets.QWidget):
    """S-meter: 0..34 dBµV = S0..S9, depois +10..+40 dB."""
    SEGS = 34

    def __init__(self):
        super().__init__()
        self.rssi = 0.0
        self.peak = 0.0
        self.setMinimumSize(300, 64)

    @staticmethod
    def frac(rssi):
        if rssi <= 34:
            return 0.62 * max(rssi, 0) / 34
        return 0.62 + 0.38 * min(rssi - 34, 40) / 40

    @staticmethod
    def s_text(rssi):
        if rssi <= 34:
            return f"S{max(0, min(9, round(rssi / 34 * 9)))}"
        return f"S9+{round(rssi - 34)}"

    def set_value(self, rssi):
        self.rssi = rssi
        self.peak = max(self.peak - 1.5, rssi)
        self.update()

    def paintEvent(self, ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        w, h = self.width(), self.height()
        bar = QtCore.QRectF(6, 26, w - 30, 16)
        seg_w = bar.width() / self.SEGS
        lit = self.frac(self.rssi)
        peak = self.frac(self.peak)
        for i in range(self.SEGS):
            pos = (i + 0.5) / self.SEGS
            if pos < 0.62:
                c = QtGui.QColor(GREEN)
            elif pos < 0.8:
                c = QtGui.QColor(AMBER)
            else:
                c = QtGui.QColor(RED)
            if pos > lit:
                c.setAlpha(38)
            r = QtCore.QRectF(bar.left() + i * seg_w + 1, bar.top(), seg_w - 2, bar.height())
            p.fillRect(r, c)
        px = bar.left() + peak * bar.width()
        p.fillRect(QtCore.QRectF(px - 1, bar.top() - 2, 2, bar.height() + 4), QtGui.QColor(TEXT))
        p.setPen(QtGui.QColor(MUTED))
        f = p.font()
        f.setPointSize(10)
        p.setFont(f)
        for label, rssi in (("1", 34 / 9), ("3", 34 / 3), ("5", 34 * 5 / 9), ("7", 34 * 7 / 9),
                            ("9", 34), ("+20", 54), ("+40", 74)):
            x = bar.left() + self.frac(rssi) * bar.width()
            p.drawText(QtCore.QRectF(x - 20, bar.bottom() + 2, 40, 16), Qt.AlignCenter, label)
        p.setPen(QtGui.QColor(TEXT))
        f.setPointSize(13)
        f.setBold(True)
        p.setFont(f)
        p.drawText(QtCore.QRectF(4, 0, w - 8, 22), Qt.AlignLeft | Qt.AlignVCenter, self.s_text(self.rssi))
        f.setBold(False)
        f.setPointSize(11)
        p.setFont(f)
        p.setPen(QtGui.QColor(MUTED))
        p.drawText(QtCore.QRectF(4, 0, w - 8, 22), Qt.AlignRight | Qt.AlignVCenter, f"{self.rssi:.0f} dBµV")


class Stepper(QtWidgets.QFrame):
    def __init__(self, title, on_step):
        super().__init__()
        self.setObjectName("card")
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(2)
        t = QtWidgets.QLabel(title.upper())
        t.setObjectName("cardTitle")
        t.setAlignment(Qt.AlignCenter)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(4)
        self.down = QtWidgets.QToolButton(text="◀")
        self.up = QtWidgets.QToolButton(text="▶")
        self.value = QtWidgets.QLabel("—")
        self.value.setObjectName("cardValue")
        self.value.setAlignment(Qt.AlignCenter)
        self.value.setMinimumWidth(56)
        self.down.clicked.connect(lambda: on_step(-1))
        self.up.clicked.connect(lambda: on_step(1))
        row.addWidget(self.down)
        row.addWidget(self.value, 1)
        row.addWidget(self.up)
        lay.addWidget(t)
        lay.addLayout(row)

    def set(self, text):
        self.value.setText(text)


class PixmapView(QtWidgets.QLabel):
    """Mostra uma imagem sempre inteira, ajustada ao espaço; clique abre ampliada."""

    def __init__(self, text=""):
        super().__init__(text)
        self._pix = None
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumSize(1, 1)
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Ignored)

    def set_pixmap(self, pix):
        self._pix = pix
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Clique para ampliar")
        self._refresh()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._refresh()

    def _refresh(self):
        if self._pix is None or self._pix.isNull():
            return
        scaled = self._pix.scaled(self.size() - QtCore.QSize(8, 8), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        super().setPixmap(scaled)

    def mousePressEvent(self, ev):
        if self._pix is None or self._pix.isNull():
            return
        dlg = QtWidgets.QDialog(self.window())
        dlg.setWindowTitle("Tela do ATS Mini")
        lay = QtWidgets.QVBoxLayout(dlg)
        lab = QtWidgets.QLabel()
        lab.setPixmap(self._pix.scaled(self._pix.width() * 3, self._pix.height() * 3,
                                       Qt.KeepAspectRatio, Qt.FastTransformation))
        lay.addWidget(lab)
        dlg.exec()


class WheelGraphics(pg.GraphicsLayoutWidget):
    def __init__(self, on_wheel):
        super().__init__()
        self.on_wheel = on_wheel

    def wheelEvent(self, ev):
        self.on_wheel(ev)
        ev.accept()


class RFAxis(pg.AxisItem):
    """Eixo X: mostra frequência RF (SSB) ou Hz de áudio (AM/FM)."""

    def __init__(self, win, **kw):
        super().__init__("bottom", **kw)
        self.win = win

    def tickStrings(self, values, scale, spacing):
        st = self.win.last
        if st and st.mode in ("USB", "LSB"):
            dec = 3 if spacing < 1000 else 2
            return [f"{(st.hz + v) / 1e3:.{dec}f}" for v in values]
        return [f"{abs(v):.0f}" for v in values]


# =====================================================================
# Janela principal
# =====================================================================
class MainWindow(QtWidgets.QMainWindow):
    FFT_N = 8192
    WF_ROWS = 360

    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.settings = QtCore.QSettings("ReceptorATS", "ATSMiniControl")
        self.last: Status | None = None
        self.hist = deque(maxlen=600)
        self.t0 = time.monotonic()
        self._wacc = 0.0
        self._pending_rot = 0
        self._busy = ""
        self.scan_pts = []

        self.worker = RadioWorker()
        self.web: WebBridge | None = None
        self._web_tick = 0
        self.audio = AudioEngine()
        self.ft8_sig = Ft8Signals()
        self.ft8_sig.result.connect(self._ft8_result)
        self.ft8_sig.tick.connect(lambda left: self.ft8_next.setText(f"próximo ciclo em {left:4.1f} s"))
        self.ft8_dec = ft8.Ft8Decoder(self.audio.between, self.ft8_sig.result.emit, self.ft8_sig.tick.emit)
        self.ft8_labels = []
        self.ft8_count = 0

        self._build_ui()
        self._apply_style()
        self._connect_worker()
        self._setup_shortcuts()

        self.rot_timer = QtCore.QTimer(self, singleShot=True, interval=90, timeout=self._flush_rotation)
        self.dsp_timer = QtCore.QTimer(self, interval=40, timeout=self._dsp_tick)
        self._dsp_reset()
        self._last_w = -1
        self._silent_since = None

        geo = self.settings.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        else:
            self.resize(1280, 860)

        self.worker.target = self._conn_target()
        self.worker.start()
        if self.settings.value("web_on", False) in (True, "true"):
            self.web_btn.setChecked(True)
        QtCore.QTimer.singleShot(300, self._start_audio)

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        central = QtWidgets.QWidget()
        self.setCentralWidget(central)
        root = QtWidgets.QVBoxLayout(central)
        root.setContentsMargins(14, 12, 14, 10)
        root.setSpacing(10)

        # ---- cabeçalho
        header = QtWidgets.QFrame(objectName="header")
        hl = QtWidgets.QHBoxLayout(header)
        hl.setContentsMargins(18, 10, 18, 10)
        hl.setSpacing(22)

        freq_box = QtWidgets.QVBoxLayout()
        freq_box.setSpacing(0)
        badges = QtWidgets.QHBoxLayout()
        badges.setSpacing(6)
        self.band_badge = QtWidgets.QLabel("—", objectName="badge")
        self.mode_badge = QtWidgets.QLabel("—", objectName="badgeAccent")
        self.conn_badge = QtWidgets.QLabel("procurando rádio…", objectName="conn")
        badges.addWidget(self.band_badge)
        badges.addWidget(self.mode_badge)
        badges.addStretch(1)
        freq_box.addLayout(badges)
        frow = QtWidgets.QHBoxLayout()
        self.lcd = QtWidgets.QLCDNumber(9)
        self.lcd.setSegmentStyle(QtWidgets.QLCDNumber.Flat)
        self.lcd.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.lcd.setMinimumSize(430, 96)
        self.lcd.setToolTip("Role o mouse/trackpad para sintonizar (Shift = 10 passos)")
        pal = self.lcd.palette()
        pal.setColor(QtGui.QPalette.WindowText, QtGui.QColor(DIGITS))
        self.lcd.setPalette(pal)
        glow = QtWidgets.QGraphicsDropShadowEffect(blurRadius=28, offset=QtCore.QPointF(0, 0))
        glow.setColor(QtGui.QColor(*GLOW))
        self.lcd_glow = glow
        self.lcd.setGraphicsEffect(glow)
        self.lcd.installEventFilter(self)
        self.unit = QtWidgets.QLabel("kHz", objectName="unit")
        frow.addWidget(self.lcd)
        frow.addWidget(self.unit, 0, Qt.AlignBottom)
        freq_box.addLayout(frow)
        hl.addLayout(freq_box, 3)

        meters = QtWidgets.QVBoxLayout()
        meters.setSpacing(6)
        self.smeter = SMeter()
        meters.addWidget(self.smeter)
        mrow = QtWidgets.QHBoxLayout()
        self.snr_label = QtWidgets.QLabel("SNR —", objectName="stat")
        self.bat_label = QtWidgets.QLabel("Bateria —", objectName="stat")
        mrow.addWidget(self.snr_label)
        mrow.addStretch(1)
        mrow.addWidget(self.bat_label)
        meters.addLayout(mrow)
        hl.addLayout(meters, 2)

        right = QtWidgets.QVBoxLayout()
        right.addWidget(self.conn_badge, 0, Qt.AlignRight)
        conn = QtWidgets.QHBoxLayout()
        self.conn_mode = QtWidgets.QComboBox()
        self.conn_mode.addItems(["USB", "Wi-Fi"])
        self.conn_host = QtWidgets.QLineEdit(placeholderText="ats-mini.local")
        self.conn_host.setFixedWidth(130)
        self.conn_host.setText(self.settings.value("wifi_host", "ats-mini.local"))
        self.conn_mode.setCurrentText(self.settings.value("conn_mode", "USB"))
        self.conn_host.setVisible(self.conn_mode.currentText() == "Wi-Fi")
        self.conn_mode.currentTextChanged.connect(self._conn_changed)
        self.conn_host.returnPressed.connect(self._conn_changed)
        conn.addStretch(1)
        conn.addWidget(QtWidgets.QLabel("Conexão:"))
        conn.addWidget(self.conn_mode)
        conn.addWidget(self.conn_host)
        right.addLayout(conn)
        goto = QtWidgets.QHBoxLayout()
        self.freq_edit = QtWidgets.QLineEdit(placeholderText="7.074M, 7074k…")
        self.freq_edit.setFixedWidth(150)
        self.freq_edit.returnPressed.connect(self._goto_freq)
        go = QtWidgets.QPushButton("Sintonizar", objectName="primary")
        go.clicked.connect(self._goto_freq)
        goto.addWidget(self.freq_edit)
        goto.addWidget(go)
        right.addLayout(goto)
        web_row = QtWidgets.QHBoxLayout()
        web_row.addStretch(1)
        self.web_link = QtWidgets.QLabel("", objectName="weblink")
        self.web_link.setOpenExternalLinks(True)
        self.web_link.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.web_btn = QtWidgets.QPushButton("🌐 Web")
        self.web_btn.setCheckable(True)
        self.web_btn.setToolTip("Controle pelo navegador de qualquer aparelho da rede")
        self.web_btn.toggled.connect(self._web_toggle)
        web_row.addWidget(self.web_link)
        web_row.addWidget(self.web_btn)
        right.addLayout(web_row)
        self.busy_label = QtWidgets.QLabel("", objectName="busy")
        right.addWidget(self.busy_label, 0, Qt.AlignRight)
        hl.addLayout(right, 0)
        root.addWidget(header)

        # ---- controles
        ctr = QtWidgets.QHBoxLayout()
        ctr.setSpacing(8)
        self.st_band = Stepper("Banda", lambda d: self._cmd(lambda r: r.band(d), "Trocando banda"))
        self.st_mode = Stepper("Modo", lambda d: self._cmd(lambda r: r.mode(d), "Trocando modo"))
        self.st_step = Stepper("Passo", lambda d: self._cmd(lambda r: r.step(d)))
        self.st_bw = Stepper("Filtro", lambda d: self._cmd(lambda r: r.bandwidth(d)))
        self.st_agc = Stepper("AGC/Atten", lambda d: self._cmd(lambda r: r.agc(d)))
        for s in (self.st_band, self.st_mode, self.st_step, self.st_bw, self.st_agc):
            ctr.addWidget(s)

        vol = QtWidgets.QFrame(objectName="card")
        vl = QtWidgets.QVBoxLayout(vol)
        vl.setContentsMargins(10, 6, 10, 6)
        vl.setSpacing(2)
        self.vol_title = QtWidgets.QLabel("VOLUME", objectName="cardTitle")
        self.vol_title.setAlignment(Qt.AlignCenter)
        self.vol = QtWidgets.QSlider(Qt.Horizontal, minimum=0, maximum=63)
        self.vol.setMinimumWidth(170)
        self.vol.sliderReleased.connect(lambda: self._cmd(lambda r, v=self.vol.value(): r.set_volume(v)))
        self.vol.valueChanged.connect(lambda v: self.vol_title.setText(f"VOLUME  {v}"))
        vl.addWidget(self.vol_title)
        vl.addWidget(self.vol)
        ctr.addWidget(vol, 1)

        tun = QtWidgets.QFrame(objectName="card")
        tl = QtWidgets.QVBoxLayout(tun)
        tl.setContentsMargins(8, 6, 8, 6)
        tl.setSpacing(2)
        tt = QtWidgets.QLabel("SINTONIA", objectName="cardTitle")
        tt.setAlignment(Qt.AlignCenter)
        trow = QtWidgets.QHBoxLayout()
        for txt, n in (("«", -10), ("‹", -1), ("›", 1), ("»", 10)):
            b = QtWidgets.QToolButton(text=txt)
            b.setAutoRepeat(True)
            b.setAutoRepeatInterval(120)
            b.clicked.connect(lambda _=False, n=n: self._queue_rotation(n))
            trow.addWidget(b)
        tl.addWidget(tt)
        tl.addLayout(trow)
        ctr.addWidget(tun)
        root.addLayout(ctr)

        # ---- espectro + waterfall
        spec_card = QtWidgets.QFrame(objectName="panel")
        sl = QtWidgets.QVBoxLayout(spec_card)
        sl.setContentsMargins(10, 8, 10, 8)
        sl.setSpacing(6)
        bar = QtWidgets.QHBoxLayout()
        title = QtWidgets.QLabel("ESPECTRO DE ÁUDIO  ·  WATERFALL", objectName="section")
        bar.addWidget(title)
        bar.addSpacing(16)
        bar.addWidget(QtWidgets.QLabel("Entrada:"))
        self.dev_combo = QtWidgets.QComboBox()
        self.dev_combo.setMinimumWidth(210)
        for idx, name in AudioEngine.inputs():
            self.dev_combo.addItem(name, idx)
        self.dev_combo.currentIndexChanged.connect(lambda _: self._start_audio())
        bar.addWidget(self.dev_combo)
        bar.addWidget(QtWidgets.QLabel("Largura:"))
        self.span_combo = QtWidgets.QComboBox()
        for s in ("3 kHz", "4 kHz", "6 kHz", "12 kHz"):
            self.span_combo.addItem(s, int(s.split()[0]) * 1000)
        self.span_combo.setCurrentIndex(int(self.settings.value("span", 0)))
        self.span_combo.currentIndexChanged.connect(lambda _: self._dsp_reset())
        bar.addWidget(self.span_combo)
        bar.addWidget(QtWidgets.QLabel("Cores:"))
        self.cmap_combo = QtWidgets.QComboBox()
        self.cmap_combo.addItems(["turbo", "inferno", "viridis", "plasma", "magma", "CET-L8", "CET-L16"])
        self.cmap_combo.setCurrentText(self.settings.value("cmap", "turbo"))
        self.cmap_combo.currentTextChanged.connect(self._apply_cmap)
        bar.addWidget(self.cmap_combo)
        bar.addWidget(QtWidgets.QLabel("Nível"))
        self.lvl = QtWidgets.QSlider(Qt.Horizontal, minimum=-30, maximum=30, value=int(self.settings.value("lvl", 0)))
        self.lvl.setFixedWidth(90)
        bar.addWidget(self.lvl)
        bar.addWidget(QtWidgets.QLabel("Contraste"))
        self.rng = QtWidgets.QSlider(Qt.Horizontal, minimum=15, maximum=90, value=int(self.settings.value("rng", 45)))
        self.rng.setFixedWidth(90)
        self.rng.setInvertedAppearance(True)
        bar.addWidget(self.rng)
        bar.addStretch(1)
        self.cursor_label = QtWidgets.QLabel("", objectName="cursor")
        bar.addWidget(self.cursor_label)
        sl.addLayout(bar)

        self.gw = WheelGraphics(self._wheel)
        self.gw.setBackground(PANEL)
        self.gw.ci.layout.setSpacing(0)
        self.axis = RFAxis(self)
        self.spec_plot = self.gw.addPlot(row=0, col=0)
        self.spec_plot.setMouseEnabled(False, False)
        self.spec_plot.hideButtons()
        self.spec_plot.showGrid(x=True, y=True, alpha=0.12)
        self.spec_plot.getAxis("left").setWidth(44)
        self.spec_plot.getAxis("bottom").setStyle(showValues=False)
        self.spec_plot.setLabel("left", "dB")
        fill = QtGui.QLinearGradient(0, 0, 0, 1)
        fill.setCoordinateMode(QtGui.QGradient.ObjectBoundingMode)
        fill.setColorAt(0, QtGui.QColor(56, 189, 248, 120))
        fill.setColorAt(1, QtGui.QColor(56, 189, 248, 5))
        self.spec_curve = self.spec_plot.plot(pen=pg.mkPen(ACCENT, width=1.6), fillLevel=-200,
                                              brush=QtGui.QBrush(fill))
        self.peak_curve = self.spec_plot.plot(pen=pg.mkPen((251, 191, 36, 150), width=1))
        self.passband = pg.LinearRegionItem([0, 3000], movable=False,
                                            brush=pg.mkBrush(94, 234, 212, 18),
                                            pen=pg.mkPen((94, 234, 212, 70)))
        self.spec_plot.addItem(self.passband)
        self.vline = pg.InfiniteLine(angle=90, pen=pg.mkPen((255, 255, 255, 90), style=Qt.DashLine))
        self.spec_plot.addItem(self.vline, ignoreBounds=True)

        self.wf_plot = self.gw.addPlot(row=1, col=0, axisItems={"bottom": self.axis})
        self.wf_plot.setMouseEnabled(False, False)
        self.wf_plot.hideButtons()
        self.wf_plot.getAxis("left").setWidth(44)
        self.wf_plot.getAxis("left").setStyle(showValues=False)
        self.wf_plot.invertY(True)
        self.wf_plot.setXLink(self.spec_plot)
        self.wf_img = pg.ImageItem()
        self.wf_plot.addItem(self.wf_img)
        self.vline2 = pg.InfiniteLine(angle=90, pen=pg.mkPen((255, 255, 255, 60), style=Qt.DashLine))
        self.wf_plot.addItem(self.vline2, ignoreBounds=True)
        self.gw.ci.layout.setRowStretchFactor(0, 2)
        self.gw.ci.layout.setRowStretchFactor(1, 3)
        self.gw.scene().sigMouseMoved.connect(self._mouse_moved)
        self.gw.scene().sigMouseClicked.connect(self._spectrum_click)
        self.gw.setCursor(Qt.CrossCursor)
        sl.addWidget(self.gw, 1)
        self.audio_hint = QtWidgets.QLabel("", objectName="hint")
        self.audio_hint.setWordWrap(True)
        self.audio_hint.hide()
        sl.addWidget(self.audio_hint)
        self._apply_cmap(self.cmap_combo.currentText())

        # ---- abas
        tabs = QtWidgets.QTabWidget()
        tabs.addTab(self._tab_signal(), "Sinal")
        tabs.addTab(self._tab_scan(), "Varredura RF")
        tabs.addTab(self._tab_memories(), "Memórias")
        tabs.addTab(self._tab_screen(), "Tela do rádio")
        tabs.addTab(self._tab_ft8(), "FT8")
        self.tabs = tabs

        split = QtWidgets.QSplitter(Qt.Vertical)
        split.addWidget(spec_card)
        split.addWidget(tabs)
        split.setStretchFactor(0, 4)
        split.setStretchFactor(1, 1)
        split.setSizes([640, 200])
        tabs.setMinimumHeight(150)
        root.addWidget(split, 1)
        self.split = split
        self._split_normal = None
        tabs.currentChanged.connect(self._tab_changed)

        self.statusBar().showMessage("Iniciando…")
        self._build_menu()
        self._style_plots()

    def _build_menu(self):
        mb = self.menuBar()
        app_menu = mb.addMenu("Arquivo")
        about = QtGui.QAction(f"Sobre o {APP_NAME}", self)
        about.setMenuRole(QtGui.QAction.AboutRole)          # no Mac vai para o menu do app
        about.triggered.connect(self.show_about)
        prefs = QtGui.QAction("Ajustes…", self)
        prefs.setMenuRole(QtGui.QAction.PreferencesRole)
        prefs.setShortcut(QtGui.QKeySequence.Preferences)   # ⌘,
        prefs.triggered.connect(self.show_settings)
        app_menu.addAction(about)
        app_menu.addAction(prefs)
        view = mb.addMenu("Janela")
        ft = QtGui.QAction("FT8 em janela separada", self)
        ft.setShortcut("Ctrl+8")
        ft.triggered.connect(lambda: self._ft8_detach(True))
        view.addAction(ft)
        theme_menu = view.addMenu("Tema")
        group = QtGui.QActionGroup(self)
        for name in THEMES:
            a = QtGui.QAction(name, self, checkable=True)
            a.setChecked(name == self.settings.value("theme", DEFAULT_THEME))
            a.triggered.connect(lambda _=False, n=name: self.apply_theme(n))
            group.addAction(a)
            theme_menu.addAction(a)
        self.theme_actions = group
        help_menu = mb.addMenu("Ajuda")
        gh = QtGui.QAction("Página do projeto no GitHub", self)
        gh.triggered.connect(lambda: QtGui.QDesktopServices.openUrl(QtCore.QUrl(REPO_URL)))
        help_menu.addAction(gh)
        # atalhos visíveis no rodapé
        for text, tip, fn in (("⚙︎ Ajustes", "Ajustes (⌘,)", self.show_settings),
                              ("ⓘ Sobre", f"Sobre o {APP_NAME}", self.show_about)):
            b = QtWidgets.QToolButton(text=text)
            b.setToolTip(tip)
            b.setStyleSheet("font-size: 12px; padding: 2px 8px;")
            b.clicked.connect(fn)
            self.statusBar().addPermanentWidget(b)

    def show_settings(self):
        if getattr(self, "_settings_dlg", None) is None:
            self._settings_dlg = SettingsDialog(self)
            self._settings_dlg.finished.connect(lambda _: setattr(self, "_settings_dlg", None))
        self._settings_dlg.show()
        self._settings_dlg.raise_()
        self._settings_dlg.activateWindow()

    def show_about(self):
        AboutDialog(self).exec()

    def apply_theme(self, name):
        if name not in THEMES:
            return
        set_theme(name)
        self.settings.setValue("theme", name)
        for a in self.theme_actions.actions():
            a.setChecked(a.text() == name)
        self._apply_style()
        self._style_plots()
        self.smeter.update()
        if self.web and self.web.url:
            self.web_link.setText(f'<a style="color:{DIGITS}" href="{self.web.url}">{self.web.url}</a>')
        self.statusBar().showMessage(f"Tema: {name}", 3000)

    def _style_plots(self):
        """Aplica as cores do tema aos gráficos (pyqtgraph não usa a folha de estilo)."""
        pal = self.lcd.palette()
        pal.setColor(QtGui.QPalette.WindowText, QtGui.QColor(DIGITS))
        self.lcd.setPalette(pal)
        self.lcd_glow.setColor(QtGui.QColor(*GLOW))
        acc = QtGui.QColor(ACCENT)
        fill = QtGui.QLinearGradient(0, 0, 0, 1)
        fill.setCoordinateMode(QtGui.QGradient.ObjectBoundingMode)
        c0, c1 = QtGui.QColor(acc), QtGui.QColor(acc)
        c0.setAlpha(120)
        c1.setAlpha(5)
        fill.setColorAt(0, c0)
        fill.setColorAt(1, c1)
        self.spec_curve.setPen(pg.mkPen(ACCENT, width=1.6))
        self.spec_curve.setBrush(QtGui.QBrush(fill))
        amber = QtGui.QColor(AMBER)
        amber.setAlpha(150)
        self.peak_curve.setPen(pg.mkPen(amber, width=1))
        dg = QtGui.QColor(DIGITS)
        dg.setAlpha(18)
        self.passband.setBrush(pg.mkBrush(dg))
        txt = QtGui.QColor(TEXT)
        txt.setAlpha(90)
        self.vline.setPen(pg.mkPen(txt, style=Qt.DashLine))
        self.vline2.setPen(pg.mkPen(txt, style=Qt.DashLine))
        self.rssi_curve.setPen(pg.mkPen(GREEN, width=2))
        self.snr_curve.setPen(pg.mkPen(AMBER, width=2))
        self.scan_snr.setPen(pg.mkPen(AMBER, width=1.5))
        self.scan_marker.setPen(pg.mkPen(DIGITS, width=1.5))
        self.gw.setBackground(PANEL)
        plots = [self.spec_plot, self.wf_plot, self.sig_plot.getPlotItem(), self.scan_plot.getPlotItem()]
        self.sig_plot.setBackground(PANEL)
        self.scan_plot.setBackground(PANEL)
        for pl in plots:
            for side in ("left", "bottom"):
                ax = pl.getAxis(side)
                ax.setPen(pg.mkPen(BORDER))
                ax.setTextPen(pg.mkPen(MUTED))

    def _tab_signal(self):
        w = pg.PlotWidget(background=PANEL)
        self.sig_plot = w
        w.setMouseEnabled(False, False)
        w.hideButtons()
        w.showGrid(x=True, y=True, alpha=0.12)
        w.addLegend(offset=(10, 5))
        w.setLabel("bottom", "segundos")
        self.rssi_curve = w.plot(name="RSSI (dBµV)", pen=pg.mkPen(GREEN, width=2))
        self.snr_curve = w.plot(name="SNR (dB)", pen=pg.mkPen(AMBER, width=2))
        return w

    def _tab_scan(self):
        w = QtWidgets.QWidget()
        lay = QtWidgets.QHBoxLayout(w)
        side = QtWidgets.QFormLayout()
        self.scan_start = QtWidgets.QDoubleSpinBox(decimals=1, minimum=100, maximum=30000, value=7000, suffix=" kHz")
        self.scan_end = QtWidgets.QDoubleSpinBox(decimals=1, minimum=100, maximum=30000, value=7300, suffix=" kHz")
        self.scan_step = QtWidgets.QComboBox()
        self.scan_step.addItems(["1k", "5k", "10k"])
        self.scan_step.setCurrentText("5k")
        self.scan_btn = QtWidgets.QPushButton("Varrer", objectName="primary")
        self.scan_btn.clicked.connect(self._scan_toggle)
        use = QtWidgets.QPushButton("Usar banda atual")
        use.clicked.connect(self._scan_use_band)
        self.scan_info = QtWidgets.QLabel("Mede o sinal em cada passo.\n~1 s por ponto. Clique no\ngráfico para sintonizar.",
                                          objectName="muted")
        side.addRow("Início", self.scan_start)
        side.addRow("Fim", self.scan_end)
        side.addRow("Passo", self.scan_step)
        side.addRow(use)
        side.addRow(self.scan_btn)
        side.addRow(self.scan_info)
        lay.addLayout(side)
        self.scan_plot = pg.PlotWidget(background=PANEL)
        self.scan_plot.setMouseEnabled(False, False)
        self.scan_plot.hideButtons()
        self.scan_plot.showGrid(x=True, y=True, alpha=0.12)
        self.scan_plot.setLabel("bottom", "kHz")
        self.scan_plot.setLabel("left", "dBµV")
        self.scan_bars = None
        self.scan_snr = self.scan_plot.plot(pen=pg.mkPen(AMBER, width=1.5))
        self.scan_marker = pg.InfiniteLine(angle=90, pen=pg.mkPen(DIGITS, width=1.5))
        self.scan_plot.addItem(self.scan_marker, ignoreBounds=True)
        self.scan_plot.scene().sigMouseClicked.connect(self._scan_click)
        lay.addWidget(self.scan_plot, 1)
        return w

    def _tab_memories(self):
        w = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(w)
        top = QtWidgets.QHBoxLayout()
        b = QtWidgets.QPushButton("Ler memórias do rádio")
        b.clicked.connect(lambda: self._cmd(lambda r: r.memories(), "Lendo memórias", tag="mem"))
        top.addWidget(b)
        top.addWidget(QtWidgets.QLabel("Duplo clique para sintonizar.", objectName="muted"))
        top.addStretch(1)
        lay.addLayout(top)
        self.mem_table = QtWidgets.QTableWidget(0, 4)
        self.mem_table.setHorizontalHeaderLabels(["#", "Banda", "Frequência", "Modo"])
        self.mem_table.horizontalHeader().setStretchLastSection(True)
        self.mem_table.verticalHeader().hide()
        self.mem_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.mem_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.mem_table.cellDoubleClicked.connect(self._mem_go)
        lay.addWidget(self.mem_table)
        return w

    def _tab_changed(self, idx):
        """A aba FT8 precisa de espaço para a lista; as outras usam o tamanho normal."""
        total = sum(self.split.sizes())
        if self.tabs.tabText(idx) == "FT8":
            if self._split_normal is None:
                self._split_normal = self.split.sizes()
            self.split.setSizes([int(total * 0.52), total - int(total * 0.52)])
        elif self._split_normal is not None:
            self.split.setSizes(self._split_normal)
            self._split_normal = None

    def _tab_ft8(self):
        # a aba guarda o painel; quando ele vai para a janela, fica um aviso no lugar
        self.ft8_tab = QtWidgets.QWidget()
        tl = QtWidgets.QVBoxLayout(self.ft8_tab)
        tl.setContentsMargins(0, 0, 0, 0)
        self.ft8_away = QtWidgets.QWidget()
        al = QtWidgets.QHBoxLayout(self.ft8_away)
        al.addWidget(QtWidgets.QLabel("O FT8 está aberto numa janela separada.", objectName="muted"))
        back = QtWidgets.QPushButton("Trazer de volta para a aba")
        back.clicked.connect(lambda: self._ft8_detach(False))
        al.addWidget(back)
        al.addStretch(1)
        self.ft8_away.hide()
        tl.addWidget(self.ft8_away)
        self.ft8_panel = self._ft8_panel()
        tl.addWidget(self.ft8_panel)
        self.ft8_win = Ft8Window(self)
        self.ft8_win.setWindowIcon(make_icon())
        self.ft8_win.closed.connect(lambda: self._ft8_detach(False))
        self._apply_cmap(self.cmap_combo.currentText())
        if self.settings.value("ft8_detached", False, type=bool):
            QtCore.QTimer.singleShot(300, lambda: self._ft8_detach(True))
        return self.ft8_tab

    def _ft8_detach(self, out):
        """Leva o painel FT8 para a janela separada (out=True) ou de volta para a aba."""
        if out == (self.ft8_panel.parent() is self.ft8_win):
            if out:
                self.ft8_win.raise_()
                self.ft8_win.activateWindow()
            return
        if out:
            self.ft8_tab.layout().removeWidget(self.ft8_panel)
            self.ft8_win.lay.addWidget(self.ft8_panel)
            self.ft8_away.show()
            self.ft8_side.show()
            self.ft8_table.setFont(QtGui.QFont("Menlo", 13))
            self.ft8_table.verticalHeader().setDefaultSectionSize(24)
            self.ft8_pop.setText("↙ Voltar para a aba")
            geo = self.settings.value("ft8_geometry")
            if geo is None or not self.ft8_win.restoreGeometry(geo):
                self.ft8_win.resize(1100, 820)
            self.ft8_win.show()
            self.ft8_win.raise_()
            self.ft8_win.activateWindow()
        else:
            self.settings.setValue("ft8_geometry", self.ft8_win.saveGeometry())
            self.ft8_win.lay.removeWidget(self.ft8_panel)
            self.ft8_tab.layout().addWidget(self.ft8_panel)
            self.ft8_away.hide()
            self.ft8_side.hide()
            self.ft8_table.setFont(QtGui.QFont("Menlo", 11))
            self.ft8_table.verticalHeader().setDefaultSectionSize(20)
            self.ft8_pop.setText("↗ Janela separada")
            self.ft8_win.hide()
        self.settings.setValue("ft8_detached", out)

    def _ft8_panel(self):
        w = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        top = QtWidgets.QHBoxLayout()
        self.ft8_btn = QtWidgets.QPushButton("▶ Decodificar FT8", objectName="primary")
        self.ft8_btn.setCheckable(True)
        self.ft8_btn.toggled.connect(self._ft8_toggle)
        top.addWidget(self.ft8_btn)
        top.addSpacing(10)
        top.addWidget(QtWidgets.QLabel("Banda:"))
        self.ft8_band = QtWidgets.QComboBox()
        for name, hz in ft8.FT8_BANDS:
            self.ft8_band.addItem(f"{name}  {hz / 1e3:.3f} kHz", hz)
        self.ft8_band.setCurrentIndex(3)
        top.addWidget(self.ft8_band)
        go = QtWidgets.QPushButton("Ir (USB)")
        go.setToolTip("Sintoniza a frequência FT8 da banda em USB")
        go.clicked.connect(self._ft8_goto_band)
        top.addWidget(go)
        top.addSpacing(10)
        top.addWidget(QtWidgets.QLabel("Meu indicativo:"))
        self.ft8_call = QtWidgets.QLineEdit(self.settings.value("callsign", ""))
        self.ft8_call.setPlaceholderText("PY2XXX")
        self.ft8_call.setFixedWidth(90)
        self.ft8_call.textChanged.connect(lambda t: self.settings.setValue("callsign", t.strip().upper()))
        top.addWidget(self.ft8_call)
        self.ft8_cq_only = QtWidgets.QCheckBox("Só CQ e meu indicativo")
        self.ft8_cq_only.toggled.connect(self._ft8_filter)
        top.addWidget(self.ft8_cq_only)
        clear = QtWidgets.QPushButton("Limpar")
        clear.clicked.connect(self._ft8_clear)
        top.addWidget(clear)
        top.addStretch(1)
        self.ft8_pop = QtWidgets.QPushButton("↗ Janela separada")
        self.ft8_pop.setToolTip("Abre o FT8 numa janela própria, que pode ir para outro monitor")
        self.ft8_pop.clicked.connect(lambda: self._ft8_detach(self.ft8_panel.parent() is not self.ft8_win))
        self.ft8_next = QtWidgets.QLabel("", objectName="muted")
        top.addWidget(self.ft8_next)
        top.addWidget(self.ft8_pop)
        lay.addLayout(top)
        self.ft8_info = QtWidgets.QLabel("", objectName="muted")
        lay.addWidget(self.ft8_info)

        self.ft8_table = QtWidgets.QTableWidget(0, 5)
        self.ft8_table.setHorizontalHeaderLabels(["UTC", "dB", "DT", "Áudio (Hz)", "Mensagem"])
        hh = self.ft8_table.horizontalHeader()
        hh.setStretchLastSection(True)
        for c, wd in enumerate((82, 45, 45, 95)):
            self.ft8_table.setColumnWidth(c, wd)
        self.ft8_table.verticalHeader().hide()
        self.ft8_table.verticalHeader().setDefaultSectionSize(20)
        self.ft8_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.ft8_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.ft8_table.setFont(QtGui.QFont("Menlo", 11))
        self.ft8_split = QtWidgets.QSplitter(Qt.Horizontal)
        self.ft8_split.addWidget(self.ft8_table)
        self.ft8_side = QtWidgets.QWidget()
        sl = QtWidgets.QVBoxLayout(self.ft8_side)
        sl.setContentsMargins(0, 0, 0, 0)
        self.ft8_st_title = QtWidgets.QLabel("ESTAÇÕES OUVIDAS", objectName="muted")
        sl.addWidget(self.ft8_st_title)
        self.ft8_st = QtWidgets.QTableWidget(0, 6)
        self.ft8_st.setHorizontalHeaderLabels(["Indicativo", "Locator", "dB", "Hz", "Última", "Vezes"])
        self.ft8_st.horizontalHeader().setStretchLastSection(True)
        for c, wd in enumerate((120, 70, 45, 55, 80)):
            self.ft8_st.setColumnWidth(c, wd)
        self.ft8_st.verticalHeader().hide()
        self.ft8_st.verticalHeader().setDefaultSectionSize(24)
        self.ft8_st.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.ft8_st.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.ft8_st.setFont(QtGui.QFont("Menlo", 13))
        self.ft8_st.setSortingEnabled(True)
        self.ft8_st.sortByColumn(4, Qt.DescendingOrder)     # ouvida por último no topo
        sl.addWidget(self.ft8_st, 1)
        self.ft8_split.addWidget(self.ft8_side)
        self.ft8_split.setStretchFactor(0, 3)
        self.ft8_split.setStretchFactor(1, 2)
        self.ft8_side.hide()
        self.ft8_stations = {}
        lay.addWidget(self.ft8_split, 1)
        if not ft8.available():
            self.ft8_btn.setEnabled(False)
            self._ft8_status("Decodificador não encontrado: rode tools/build_ft8.sh e reinstale o app.")
        else:
            self._ft8_status("FT8 usa USB. Escolha a banda, clique em Ir e depois em Decodificar.")
        return w

    def _ft8_filter(self, *_):
        only = self.ft8_cq_only.isChecked()
        t = self.ft8_table
        for r in range(t.rowCount()):
            it = t.item(r, 4)
            keep = (not only) or it is None or bool(it.data(Qt.UserRole))
            t.setRowHidden(r, not keep)

    def _ft8_clear(self):
        self.ft8_table.setRowCount(0)
        self.ft8_stations.clear()
        self.ft8_st.setRowCount(0)
        self.ft8_st_title.setText("ESTAÇÕES OUVIDAS")
        self._ft8_status("")

    def _ft8_stations_update(self, hhmmss, decodes, mine):
        """Uma linha por indicativo: locator, último SNR e frequência, hora e quantas vezes."""
        for d in decodes:
            call = ft8.sender(d.message)
            if not call or call.startswith("<"):
                continue
            e = self.ft8_stations.setdefault(call, {"grid": "", "n": 0})
            g = ft8.grid(d.message)
            if g:
                e["grid"] = g
            e.update(snr=d.snr, freq=d.freq, last=hhmmss, cq=d.is_cq,
                     me=bool(mine and mine in d.message.split()))
            e["n"] += 1
        t = self.ft8_st
        t.setSortingEnabled(False)
        t.setRowCount(len(self.ft8_stations))
        order = sorted(self.ft8_stations.items(), key=lambda kv: kv[1]["last"], reverse=True)
        for r, (call, e) in enumerate(order):
            color = QtGui.QColor(RED) if e["me"] else (QtGui.QColor(GREEN) if e["cq"] else None)
            vals = (call, e["grid"], e["snr"], e["freq"], e["last"], e["n"])
            for c, v in enumerate(vals):
                it = QtWidgets.QTableWidgetItem()
                it.setData(Qt.DisplayRole, v)
                if c >= 2 and c != 4:
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if color is not None:
                    it.setForeground(color)
                t.setItem(r, c, it)
        t.setSortingEnabled(True)
        self.ft8_st_title.setText(f"ESTAÇÕES OUVIDAS ({len(self.ft8_stations)})")

    def _ft8_status(self, text):
        self.ft8_info.setText(text)

    def _ft8_goto_band(self):
        hz = self.ft8_band.currentData()
        def go(r):
            r.tune(hz)
            return r.goto_mode("USB")
        self._cmd(go, f"Indo para FT8 {hz / 1e3:.0f} kHz")

    def _ft8_toggle(self, on):
        if on:
            self.ft8_btn.setText("■ Parar FT8")
            self.ft8_dec.start()
            self._ft8_status("Decodificando a cada 15 s (ciclos UTC :00, :15, :30, :45). "
                             "O relógio do Mac precisa estar certo (Ajustes › Geral › Data e Hora).")
        else:
            self.ft8_btn.setText("▶ Decodificar FT8")
            self.ft8_dec.stop()
            self.ft8_next.setText("")
            self._clear_ft8_labels()

    def _clear_ft8_labels(self):
        for it in self.ft8_labels:
            self.wf_plot.removeItem(it)
        self.ft8_labels = []

    def _ft8_result(self, utc, decodes):
        if not self.ft8_btn.isChecked():
            return
        st = self.last
        if st:
            i = self.ft8_band.findData(st.hz)
            if i >= 0 and i != self.ft8_band.currentIndex():
                self.ft8_band.setCurrentIndex(i)
        mine = self.ft8_call.text().strip().upper()
        hhmmss = f"{utc[:2]}:{utc[2:4]}:{utc[4:]}"
        self.ft8_count += len(decodes)
        warn = ""
        if st and st.mode != "USB":
            warn = f"  ⚠︎ o rádio está em {st.mode}; FT8 usa USB"
        self._ft8_status(f"Ciclo {hhmmss} UTC: {len(decodes)} decodificadas "
                         f"(total {self.ft8_count}){warn}")
        if self.web:
            self.web.publish_ft8(utc, decodes, st.hz if st else 0)
        t = self.ft8_table
        t.setUpdatesEnabled(False)
        for d in reversed(decodes):
            t.insertRow(0)
            vals = (hhmmss, f"{d.snr:+d}", f"{d.dt:+.1f}", str(d.freq), d.message)
            color = None
            if mine and mine in d.message.split():
                color = QtGui.QColor(RED)
            elif d.is_cq:
                color = QtGui.QColor(GREEN)
            for c, v in enumerate(vals):
                it = QtWidgets.QTableWidgetItem(v)
                it.setData(Qt.UserRole, color is not None)
                if c in (1, 2, 3):
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if color is not None:
                    it.setForeground(color)
                t.setItem(0, c, it)
        if decodes:
            t.insertRow(len(decodes))
            for c in range(5):
                it = QtWidgets.QTableWidgetItem("")
                it.setBackground(QtGui.QColor(BORDER))
                t.setItem(len(decodes), c, it)
            t.setRowHeight(len(decodes), 3)
        while t.rowCount() > 1500:
            t.removeRow(t.rowCount() - 1)
        if self.ft8_cq_only.isChecked():
            self._ft8_filter()
        t.setUpdatesEnabled(True)
        self._ft8_stations_update(hhmmss, decodes, mine)
        # nomes no waterfall, sobre a trilha de cada sinal (só faz sentido em USB)
        self._clear_ft8_labels()
        if st and st.mode == "USB":
            for d in decodes:
                label = ft8.sender(d.message)
                color = RED if (mine and mine in d.message.split()) else (GREEN if d.is_cq else TEXT)
                bg = QtGui.QColor(PANEL)
                bg.setAlpha(190)
                ti = pg.TextItem(label, color=color, anchor=(0.5, 0), fill=pg.mkBrush(bg))
                ti.setPos(d.freq + 22, 4)
                self.wf_plot.addItem(ti)
                self.ft8_labels.append(ti)

    def _tab_screen(self):
        w = QtWidgets.QWidget()
        lay = QtWidgets.QHBoxLayout(w)
        col = QtWidgets.QVBoxLayout()
        b = QtWidgets.QPushButton("Capturar tela")
        b.clicked.connect(self._screenshot)
        save = QtWidgets.QPushButton("Salvar PNG…")
        save.clicked.connect(self._save_screen)
        col.addWidget(b)
        col.addWidget(save)
        col.addStretch(1)
        lay.addLayout(col)
        self.screen_label = PixmapView("A captura leva alguns segundos.")
        self.screen_label.setObjectName("muted")
        lay.addWidget(self.screen_label, 1)
        self.screen_pix = None
        return w

    def _apply_style(self):
        self.setStyleSheet(f"""
        QMainWindow, QWidget {{ background: {BG}; color: {TEXT}; font-size: 13px; }}
        QFrame#header {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 {HEADER_A}, stop:1 {PANEL});
                         border: 1px solid {BORDER}; border-radius: 14px; }}
        QFrame#header QWidget {{ background: transparent; }}
        QFrame#header QPushButton#primary {{ background: {PRIMARY}; }}
        QFrame#header QPushButton#primary:hover {{ background: {PRIMARY_HOVER}; }}
        QFrame#header QPushButton {{ background: {BTN}; }}
        QFrame#header QPushButton:checked {{ background: {PRIMARY}; color: white; }}
        QFrame#header QLineEdit, QFrame#header QComboBox {{ background: {INPUT}; }}
        QFrame#panel {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 12px; }}
        QFrame#panel QLabel {{ background: transparent; }}
        QFrame#card {{ background: {PANEL2}; border: 1px solid {BORDER}; border-radius: 10px; }}
        QFrame#card QLabel {{ background: transparent; }}
        QLabel#cardTitle {{ color: {MUTED}; font-size: 10px; font-weight: 600; letter-spacing: 1px; }}
        QLabel#cardValue {{ color: {TEXT}; font-size: 15px; font-weight: 600; }}
        QLabel#section {{ color: {MUTED}; font-size: 11px; font-weight: 700; letter-spacing: 1px; }}
        QLabel#unit {{ color: {MUTED}; font-size: 22px; padding-bottom: 14px; }}
        QLabel#badge {{ background: {BTN}; color: {TEXT}; border-radius: 6px; padding: 2px 10px;
                        font-weight: 700; }}
        QLabel#badgeAccent {{ background: {BADGE_ACC_BG}; color: {BADGE_ACC_FG}; border-radius: 6px; padding: 2px 10px;
                              font-weight: 700; }}
        QLabel#conn {{ color: {MUTED}; font-size: 12px; }}
        QLabel#stat {{ color: {TEXT}; font-size: 13px; }}
        QLabel#busy {{ color: {AMBER}; font-size: 12px; }}
        QLabel#cursor {{ color: {DIGITS}; font-family: Menlo; }}
        QLabel#muted {{ color: {MUTED}; }}
        QLabel#hint {{ color: {AMBER}; background: {HINT_BG}; border-radius: 6px; padding: 6px 10px; }}
        QToolButton {{ background: {BTN}; border: 1px solid {BORDER}; border-radius: 6px;
                       padding: 3px 9px; color: {TEXT}; font-size: 14px; }}
        QToolButton:hover {{ background: {BTN_HOVER}; }}
        QToolButton:pressed {{ background: {ACCENT}; color: {ON_ACCENT}; }}
        QPushButton {{ background: {BTN}; border: 1px solid {BORDER}; border-radius: 7px;
                       padding: 6px 14px; color: {TEXT}; }}
        QPushButton:hover {{ background: {BTN_HOVER}; }}
        QPushButton#primary {{ background: {PRIMARY}; border-color: {PRIMARY_HOVER}; color: white; font-weight: 600; }}
        QPushButton#primary:hover {{ background: {PRIMARY_HOVER}; }}
        QLineEdit, QComboBox, QDoubleSpinBox, QSpinBox {{ background: {INPUT}; border: 1px solid {BORDER};
                       border-radius: 6px; padding: 4px 8px; color: {TEXT}; }}
        QComboBox QAbstractItemView {{ background: {PANEL2}; selection-background-color: {PRIMARY}; }}
        QSlider::groove:horizontal {{ height: 4px; background: {GROOVE}; border-radius: 2px; }}
        QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
        QSlider::handle:horizontal {{ background: {HANDLE}; border: 1px solid {BORDER}; width: 14px; margin: -6px 0; border-radius: 7px; }}
        QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: 10px; background: {PANEL}; top: -1px; }}
        QTabWidget > QWidget > QWidget {{ background: {PANEL}; }}
        QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 7px 16px; }}
        QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {ACCENT}; }}
        QTableWidget {{ background: {PANEL}; gridline-color: {BORDER}; border: none; }}
        QHeaderView::section {{ background: {PANEL2}; color: {MUTED}; border: none; padding: 4px; }}
        QStatusBar {{ color: {MUTED}; }}
        QSplitter::handle {{ background: {BG}; height: 8px; }}
        QCheckBox {{ background: transparent; }}
        QDialog QLabel, QTabWidget QLabel {{ background: transparent; }}
        QListWidget {{ background: {PANEL2}; border: 1px solid {BORDER}; border-radius: 8px; }}
        QListWidget::item {{ padding: 6px; border-radius: 6px; }}
        QListWidget::item:selected {{ background: {PRIMARY}; color: white; }}
        QDialog {{ background: {BG}; }}
        """)

    def _apply_cmap(self, name):
        try:
            cmap = pg.colormap.get(name)
        except Exception:
            cmap = pg.colormap.get("inferno")
        self.wf_img.setColorMap(cmap)
        self.settings.setValue("cmap", name)

    # -------------------------------------------------------------- worker
    def _connect_worker(self):
        w = self.worker
        w.status.connect(self._on_status)
        w.connected.connect(self._on_connected)
        w.disconnected.connect(self._on_disconnected)
        w.busy.connect(self._on_busy)
        w.error.connect(lambda m: self.statusBar().showMessage(f"⚠︎ {m}", 8000))
        w.result.connect(self._on_result)
        w.scan_point.connect(self._on_scan_point)
        w.status.connect(lambda st: self.web and self.web.publish_status(st))
        w.busy.connect(lambda b: self.web and self.web.publish_busy(b))
        w.error.connect(lambda m: self.web and self.web.publish_error(m))
        w.connected.connect(lambda p: self.web and self.web.publish_conn(f"conectado {p}"))
        w.disconnected.connect(lambda m: self.web and self.web.publish_conn(f"desconectado: {m}"))

    # -------------------------------------------------------------- web
    def _web_toggle(self, on):
        self.settings.setValue("web_on", on)
        if on:
            port = int(self.settings.value("web_port", 8073))
            self.web = WebBridge(lambda fn: self.worker.submit(fn, "", "Comando pelo navegador"), port)
            try:
                self.web.start()
            except OSError as e:
                self.web = None
                self.web_btn.setChecked(False)
                self.statusBar().showMessage(f"Não consegui abrir o servidor web na porta {port}: {e}", 8000)
                return
            if self.last:
                self.web.publish_status(self.last)
            self.web.publish_conn(self.conn_badge.text().lstrip("● "))
            url = self.web.url
            self.web_link.setText(f'<a style="color:{DIGITS}" href="{url}">{url}</a>')
            self.statusBar().showMessage(f"Controle pelo navegador em {url}", 8000)
        else:
            if self.web:
                self.web.stop()
            self.web = None
            self.web_link.setText("")

    def _conn_target(self):
        if self.conn_mode.currentText() == "Wi-Fi":
            return self.conn_host.text().strip() or "ats-mini.local"
        return None

    def _conn_changed(self, *_):
        wifi = self.conn_mode.currentText() == "Wi-Fi"
        self.conn_host.setVisible(wifi)
        self.settings.setValue("conn_mode", self.conn_mode.currentText())
        self.settings.setValue("wifi_host", self.conn_host.text().strip())
        self.conn_badge.setText("● conectando…")
        self.conn_badge.setStyleSheet(f"color: {AMBER};")
        self.last = None
        self.worker.set_target(self._conn_target())

    def _cmd(self, fn, label="", tag=""):
        self.worker.submit(fn, tag, label)

    def _on_connected(self, port):
        via = "Wi-Fi" if ":" in port and not port.startswith("/dev/") else "USB"
        self.conn_badge.setText(f"● conectado via {via}  {os.path.basename(port)}")
        self.conn_badge.setStyleSheet(f"color: {GREEN};")
        self.statusBar().showMessage("Rádio conectado", 4000)

    def _on_disconnected(self, msg):
        self.conn_badge.setText("● desconectado: procurando…")
        self.conn_badge.setStyleSheet(f"color: {RED};")
        self.statusBar().showMessage(msg)

    def _on_busy(self, label):
        self._busy = label
        self.busy_label.setText(f"⏳ {label}…" if label else "")
        if not label and self.scan_btn.text() == "Parar":
            self.scan_btn.setText("Varrer")

    def _on_status(self, st: Status):
        prev = self.last
        self.last = st
        if st.mode == "FM":
            self.lcd.display(f"{st.hz / 1e6:.2f}")
            self.unit.setText("MHz")
        elif st.mode in ("LSB", "USB"):
            self.lcd.display(f"{st.hz / 1e3:.3f}")
            self.unit.setText("kHz")
        else:
            self.lcd.display(f"{st.frequency}")
            self.unit.setText("kHz")
        self.band_badge.setText(st.band)
        self.mode_badge.setText(st.mode)
        self.st_band.set(st.band)
        self.st_mode.set(st.mode)
        self.st_step.set(st.step)
        self.st_bw.set(st.bandwidth)
        self.st_agc.set("AGC" if st.agc == 0 else f"{st.agc}")
        if not self.vol.isSliderDown():
            self.vol.blockSignals(True)
            self.vol.setValue(st.volume)
            self.vol.blockSignals(False)
            self.vol_title.setText(f"VOLUME  {st.volume}")
        self.smeter.set_value(st.rssi)
        self.snr_label.setText(f"SNR  <b>{st.snr}</b> dB")
        pct = max(0, min(100, round((st.voltage - 3.3) / (4.15 - 3.3) * 100)))
        plug = "  ⚡︎" if st.voltage > 4.25 else ""
        self.bat_label.setText(f"Bateria  <b>{st.voltage:.2f} V</b>  ({pct}%){plug}")

        t = time.monotonic() - self.t0
        self.hist.append((t, st.rssi, st.snr))
        h = np.array(self.hist)
        self.rssi_curve.setData(h[:, 0] - t, h[:, 1])
        self.snr_curve.setData(h[:, 0] - t, h[:, 2])

        if prev is None or prev.mode != st.mode:
            self._dsp_reset()
        if prev is not None and prev.mode == st.mode and prev.hz != st.hz:
            self._shift_waterfall(st.hz - prev.hz)
        if prev is None or prev.hz != st.hz or prev.mode != st.mode:
            self.axis.picture = None
            self.axis.update()
            self.scan_marker.setValue(st.hz / 1e3)
        self._update_passband(st)

    def _update_passband(self, st: Status):
        try:
            bw = float(st.bandwidth.lower().rstrip("k")) * (1000 if st.bandwidth.lower().endswith("k") else 1)
        except ValueError:
            bw = 3000
        if st.mode == "USB":
            self.passband.setRegion([0, bw])
            self.passband.show()
        elif st.mode == "LSB":
            self.passband.setRegion([-bw, 0])
            self.passband.show()
        elif st.mode == "AM":
            self.passband.setRegion([0, bw / 2])
            self.passband.show()
        else:
            self.passband.hide()

    def _on_result(self, tag, res):
        if tag == "mem":
            self.mem_table.setRowCount(0)
            for line in res:
                parts = line.lstrip("#").split(",")
                if len(parts) < 4:
                    continue
                slot, band, hz, mode = parts[:4]
                hz = int(hz)
                r = self.mem_table.rowCount()
                self.mem_table.insertRow(r)
                txt = f"{hz / 1e6:.2f} MHz" if mode == "FM" else f"{hz / 1e3:.3f} kHz"
                for c, v in enumerate((slot, band, txt, mode)):
                    it = QtWidgets.QTableWidgetItem(v)
                    it.setData(Qt.UserRole, (band, hz, mode))
                    self.mem_table.setItem(r, c, it)
            self.statusBar().showMessage(f"{len(res)} memórias lidas", 4000)
        elif tag == "shot":
            pix = QtGui.QPixmap(res)
            if pix.isNull():
                png = res + ".png"
                subprocess.run(["sips", "-s", "format", "png", res, "--out", png], capture_output=True)
                pix = QtGui.QPixmap(png)
            self.screen_pix = pix
            if pix.isNull():
                self.screen_label.setText("Não consegui ler a imagem capturada.")
            else:
                self.screen_label.set_pixmap(pix)
        elif tag == "scan":
            self.scan_btn.setText("Varrer")
            self.statusBar().showMessage(f"Varredura concluída: {len(res)} pontos", 6000)

    # -------------------------------------------------------------- sintonia
    def _queue_rotation(self, n):
        self._pending_rot += n
        if not self.rot_timer.isActive():
            self.rot_timer.start()

    def _flush_rotation(self):
        n, self._pending_rot = self._pending_rot, 0
        if n:
            self._cmd(lambda r, n=n: r.rotate(n))

    def _wheel(self, ev):
        dy = ev.angleDelta().y() or ev.angleDelta().x()
        self._wacc += dy / 120
        n = int(self._wacc)
        if n:
            self._wacc -= n
            mult = 10 if ev.modifiers() & Qt.ShiftModifier else 1
            self._queue_rotation(n * mult)

    def eventFilter(self, obj, ev):
        if obj is self.lcd and ev.type() == QtCore.QEvent.Wheel:
            self._wheel(ev)
            return True
        return super().eventFilter(obj, ev)

    def _goto_freq(self):
        text = self.freq_edit.text().strip()
        if not text:
            return
        try:
            hz = parse_freq(text)
        except ValueError as e:
            self.statusBar().showMessage(str(e), 5000)
            return
        self._cmd(lambda r: r.tune(hz), f"Sintonizando {hz / 1e3:.3f} kHz")
        self.freq_edit.clear()

    def _setup_shortcuts(self):
        def sc(key, fn):
            QtGui.QShortcut(QtGui.QKeySequence(key), self, activated=fn)
        sc(Qt.Key_Right, lambda: self._queue_rotation(1))
        sc(Qt.Key_Left, lambda: self._queue_rotation(-1))
        sc(Qt.Key_Up, lambda: self._queue_rotation(10))
        sc(Qt.Key_Down, lambda: self._queue_rotation(-10))
        sc(Qt.Key_PageUp, lambda: self._cmd(lambda r: r.band(1)))
        sc(Qt.Key_PageDown, lambda: self._cmd(lambda r: r.band(-1)))

    # -------------------------------------------------------------- áudio/DSP
    def _start_audio(self):
        self.dsp_timer.stop()
        idx = self.dev_combo.currentData()
        if idx is None:
            saved = self.settings.value("audio_dev")
            names = [self.dev_combo.itemText(i) for i in range(self.dev_combo.count())]
            pick = names.index(saved) if saved in names else next(
                (i for i, n in enumerate(names) if "USB" in n.upper()), 0)
            if not names:
                self._show_hint("Nenhuma entrada de áudio encontrada.")
                return
            self.dev_combo.blockSignals(True)
            self.dev_combo.setCurrentIndex(pick)
            self.dev_combo.blockSignals(False)
            idx = self.dev_combo.currentData()
        try:
            self.audio.start(idx)
        except Exception as e:  # noqa: BLE001
            self._show_hint(f"Não consegui abrir a entrada de áudio: {e}")
            return
        self.settings.setValue("audio_dev", self.dev_combo.currentText())
        self._silent_since = time.monotonic()
        self._dsp_reset()
        self.dsp_timer.start()

    def _show_hint(self, text):
        if text:
            self.audio_hint.setText(text)
            self.audio_hint.show()
        else:
            self.audio_hint.hide()

    def _dsp_reset(self):
        self.settings.setValue("span", self.span_combo.currentIndex())
        self.win = np.hanning(self.FFT_N).astype(np.float32)
        self.spec = None
        self.peak = None
        self.floor = None
        self.wf = None

    def _dsp_tick(self):
        x, w = self.audio.latest(self.FFT_N)
        if w == self._last_w:
            return
        self._last_w = w

        amp = float(np.max(np.abs(x[-4096:])))
        if amp < 1e-7:
            if self._silent_since and time.monotonic() - self._silent_since > 3:
                self._show_hint("Sem áudio na entrada. Se for o primeiro uso, permita o Microfone em "
                                "Ajustes do Sistema › Privacidade e Segurança › Microfone e reabra o app. "
                                "Para o melhor waterfall, ligue a saída de fone do rádio numa placa de som USB.")
        else:
            self._silent_since = time.monotonic()
            self._show_hint("")

        sr = self.audio.sr
        X = np.fft.rfft(x * self.win)
        db = 20 * np.log10(np.abs(X) / (self.win.sum() / 2) + 1e-12)
        res = sr / self.FFT_N
        span = self.span_combo.currentData()
        nb = min(len(db), int(span / res))
        db = db[:nb]
        dec = max(1, nb // 1024)
        if dec > 1:
            nb = nb // dec * dec
            db = db[:nb].reshape(-1, dec).max(axis=1)
        bin_hz = res * dec
        self.bin_hz = bin_hz
        freqs = np.arange(len(db)) * bin_hz

        if self.web:
            self._web_tick += 1
            if self._web_tick % 2 == 0:  # ~12 linhas por segundo para o navegador
                self.web.publish_row(db, bin_hz)
        lsb = self.last is not None and self.last.mode == "LSB"
        if lsb:
            xs = -freqs[::-1]
            db = db[::-1]
        else:
            xs = freqs

        if self.spec is None or len(self.spec) != len(db):
            self.spec = db.copy()
            self.peak = db.copy()
            self.wf = np.full((self.WF_ROWS, len(db)), -300, np.float32)
            x0 = xs[0] - bin_hz / 2
            self.wf_img.setImage(self.wf, autoLevels=False, levels=(-120, -60))
            self.wf_img.setRect(QtCore.QRectF(x0, 0, bin_hz * len(db), self.WF_ROWS))
            self.spec_plot.setXRange(xs[0], xs[-1], padding=0)
            self.wf_plot.setYRange(0, self.WF_ROWS, padding=0)
        self.spec = 0.55 * self.spec + 0.45 * db
        self.peak = np.maximum(self.peak - 0.35, self.spec)

        fl = float(np.percentile(db, 30))
        self.floor = fl if self.floor is None else 0.95 * self.floor + 0.05 * fl
        lo = self.floor - 6 + self.lvl.value()
        hi = lo + self.rng.value()
        self.settings.setValue("lvl", self.lvl.value())
        self.settings.setValue("rng", self.rng.value())

        self.spec_curve.setData(xs, self.spec)
        self.peak_curve.setData(xs, self.peak)
        self.spec_plot.setYRange(lo - 6, hi + 18, padding=0)
        self.spec_curve.setFillLevel(lo - 6)

        self.wf = np.roll(self.wf, 1, axis=0)
        self.wf[0] = db
        self.wf_img.setImage(self.wf, autoLevels=False, levels=(lo, hi))

    def _mouse_moved(self, pos):
        vb = self.spec_plot.vb
        if not (self.spec_plot.sceneBoundingRect().contains(pos) or self.wf_plot.sceneBoundingRect().contains(pos)):
            self.cursor_label.setText("")
            return
        x = vb.mapSceneToView(pos).x()
        self.vline.setValue(x)
        self.vline2.setValue(x)
        st = self.last
        if st and st.mode in ("USB", "LSB"):
            self.cursor_label.setText(f"{(st.hz + x) / 1e3:.3f} kHz   ({abs(x):.0f} Hz de áudio)  ·  clique para sintonizar")
        else:
            self.cursor_label.setText(f"{abs(x):.0f} Hz de áudio")

    def _in_spectrum(self, pos):
        return (self.spec_plot.sceneBoundingRect().contains(pos)
                or self.wf_plot.sceneBoundingRect().contains(pos))

    def _spectrum_click(self, ev):
        """Clique no espectro/waterfall: sintoniza a frequência de RF do ponto clicado."""
        if ev.button() != Qt.LeftButton or not self._in_spectrum(ev.scenePos()):
            return
        st = self.last
        if st is None:
            return
        if st.mode not in ("USB", "LSB"):
            self.statusBar().showMessage(
                f"Clique para sintonizar funciona em LSB/USB (em {st.mode} o eixo é só áudio)", 5000)
            return
        x = self.spec_plot.vb.mapSceneToView(ev.scenePos()).x()
        if st.version >= 234:
            step = 10                      # comando F: sintonia direta com precisão de Hz
        else:
            try:
                step = step_hz(st)
            except ValueError:
                step = 50
            step = min(step, 1000)
        target = int(round((st.hz + x) / step) * step)
        ev.accept()
        self._cmd(lambda r: r.tune(target), f"Sintonizando {target / 1e3:.3f} kHz")

    def _shift_waterfall(self, delta_hz):
        """A sintonia mudou: desloca o histórico para os sinais ficarem no lugar certo."""
        if self.wf is None or not getattr(self, "bin_hz", 0):
            return
        n = int(round(delta_hz / self.bin_hz))
        if n == 0:
            return
        if abs(n) >= self.wf.shape[1]:
            self.wf[:] = -300
            return
        self.wf = np.roll(self.wf, -n, axis=1)
        if n > 0:
            self.wf[:, -n:] = -300
        else:
            self.wf[:, :-n] = -300

    # -------------------------------------------------------------- varredura
    def _scan_use_band(self):
        st = self.last
        if not st:
            return
        known = {"160M": (1800, 2000), "80M": (3500, 4000), "60M": (5250, 5450), "49M": (5800, 6300),
                 "40M": (7000, 7300), "41M": (7200, 7500), "31M": (9400, 9900), "30M": (10100, 10150),
                 "25M": (11600, 12100), "22M": (13570, 13870), "20M": (14000, 14350), "19M": (15100, 15800),
                 "17M": (18068, 18168), "16M": (17480, 17900), "15M": (21000, 21450), "13M": (21450, 21850),
                 "12M": (24890, 24990), "11M": (25600, 26100), "CB": (26965, 27405), "10M": (28000, 29700)}
        lo, hi = known.get(st.band.upper(), (st.hz / 1e3 - 150, st.hz / 1e3 + 150))
        self.scan_start.setValue(lo)
        self.scan_end.setValue(hi)

    def _scan_toggle(self):
        if self.scan_btn.text() == "Parar":
            self.worker.cancel.set()
            return
        a, b = self.scan_start.value() * 1000, self.scan_end.value() * 1000
        if b <= a:
            self.statusBar().showMessage("O fim da varredura precisa ser maior que o início", 5000)
            return
        step = self.scan_step.currentText()
        self.scan_pts = []
        self._draw_scan([])
        self.scan_btn.setText("Parar")
        self.scan_plot.setXRange(a / 1e3, b / 1e3)
        w = self.worker
        self._cmd(lambda r: do_scan(r, int(a), int(b), step, w.scan_point.emit, w.cancel),
                  "Varrendo a banda", tag="scan")

    def _on_scan_point(self, pts):
        self.scan_pts = pts
        self._draw_scan(pts)

    def _draw_scan(self, pts):
        if self.scan_bars is not None:
            self.scan_plot.removeItem(self.scan_bars)
            self.scan_bars = None
        if not pts:
            self.scan_snr.setData([], [])
            return
        a = np.array(pts, float)
        khz = a[:, 0] / 1e3
        width = (khz[1] - khz[0]) * 0.8 if len(khz) > 1 else 1
        brushes = [pg.mkBrush(QtGui.QColor.fromHsvF(max(0.0, 0.55 - min(r, 60) / 60 * 0.55), 0.85, 0.95))
                   for r in a[:, 1]]
        self.scan_bars = pg.BarGraphItem(x=khz, height=a[:, 1], width=width, brushes=brushes, pen=None)
        self.scan_plot.addItem(self.scan_bars)
        self.scan_snr.setData(khz, a[:, 2])

    def _scan_click(self, ev):
        if not self.scan_pts or self.scan_btn.text() == "Parar":
            return
        pos = self.scan_plot.plotItem.vb.mapSceneToView(ev.scenePos())
        hzs = np.array([p[0] for p in self.scan_pts])
        hz = int(hzs[np.argmin(np.abs(hzs - pos.x() * 1000))])
        self._cmd(lambda r: r.tune(hz), f"Sintonizando {hz / 1e3:.3f} kHz")

    # -------------------------------------------------------------- memórias / tela
    def _mem_go(self, row, col):
        band, hz, mode = self.mem_table.item(row, 0).data(Qt.UserRole)
        self._cmd(lambda r: do_goto_memory(r, band, hz, mode), f"Indo para memória {row + 1}")

    def _screenshot(self):
        path = os.path.join(tempfile.gettempdir(), "ats-mini-screen.bmp")
        self.screen_label.setText("Capturando…")
        self._cmd(lambda r: r.screenshot(path), "Capturando a tela", tag="shot")

    def _save_screen(self):
        if not self.screen_pix:
            return
        fn, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Salvar tela", os.path.expanduser(time.strftime("~/Desktop/ats-mini-%Y%m%d-%H%M%S.png")),
            "PNG (*.png)")
        if fn:
            self.screen_pix.save(fn, "PNG")

    # --------------------------------------------------------------
    def closeEvent(self, ev):
        self.settings.setValue("geometry", self.saveGeometry())
        if self.ft8_win.isVisible():
            self.settings.setValue("ft8_geometry", self.ft8_win.saveGeometry())
        self.ft8_win.closing_app = True
        self.ft8_win.close()
        self.dsp_timer.stop()
        self.ft8_dec.stop()
        self.audio.stop()
        if self.web:
            self.web.stop()
        self.worker.stop()
        super().closeEvent(ev)


def make_icon() -> QtGui.QIcon:
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "icon.png")
    return QtGui.QIcon(path) if os.path.exists(path) else QtGui.QIcon()


def main():
    QtWidgets.QApplication.setApplicationName(APP_NAME)
    app = QtWidgets.QApplication(sys.argv)
    app.setWindowIcon(make_icon())
    set_theme(QtCore.QSettings("ReceptorATS", "ATSMiniControl").value("theme", DEFAULT_THEME))
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
