#!/usr/bin/env python3
"""Gera o ícone e instala o app "ATS Mini Control".

    .venv/bin/python build_app.py

O macOS não deixa um app aberto pelo Finder ler ~/Documents sem permissão, então o
programa (scripts + .venv) é copiado para ~/Library/Application Support/ATS Mini Control
e o bundle vai para ~/Applications. Rode de novo depois de mudar o código.
"""
import math
import os
import plistlib
import shutil
import subprocess
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtGui  # noqa: E402

ROOT = os.path.dirname(os.path.abspath(__file__))
APP = os.path.expanduser("~/Applications/ATS Mini Control.app")
RUNTIME = os.path.expanduser("~/Library/Application Support/ATS Mini Control")
ICON_PNG = os.path.join(ROOT, "assets", "icon.png")


def draw_icon(out, size=1024):
    img = QtGui.QImage(size, size, QtGui.QImage.Format_ARGB32)
    img.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(img)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    m = size * 0.09
    rect = QtCore.QRectF(m, m, size - 2 * m, size - 2 * m)
    r = size * 0.2
    clip = QtGui.QPainterPath()
    clip.addRoundedRect(rect, r, r)
    bg = QtGui.QLinearGradient(rect.topLeft(), rect.bottomRight())
    bg.setColorAt(0, QtGui.QColor("#13233d"))
    bg.setColorAt(1, QtGui.QColor("#060a12"))
    p.fillPath(clip, bg)
    p.setClipPath(clip)

    # waterfall (metade de baixo)
    top = rect.top() + rect.height() * 0.52
    rows, cols = 34, 60
    cw, rh = rect.width() / cols, (rect.bottom() - top) / rows
    for j in range(rows):
        for i in range(cols):
            x = i / cols
            v = 0.02 + 0.07 * math.sin(i * 1.7 + j * 2.3) ** 2
            for c, w, s in ((0.28, 0.025, 0.9), (0.55, 0.04, 0.75), (0.74, 0.02, 0.95)):
                if (j // 3 + int(c * 10)) % 4 != 0:
                    v += s * math.exp(-((x - c) / w) ** 2)
            v = min(1, v)
            col = QtGui.QColor.fromHsvF(max(0.0, 0.62 - 0.62 * v), 0.9, 0.25 + 0.75 * v)
            p.fillRect(QtCore.QRectF(rect.left() + i * cw, top + j * rh, cw + 1, rh + 1), col)

    # espectro
    path = QtGui.QPainterPath()
    base = top - size * 0.02
    pts = []
    for k in range(201):
        x = k / 200
        y = 0.08 + 0.03 * math.sin(k * 0.9) ** 2
        for c, w, s in ((0.28, 0.02, 0.55), (0.55, 0.035, 0.38), (0.74, 0.015, 0.7)):
            y += s * math.exp(-((x - c) / w) ** 2)
        pts.append(QtCore.QPointF(rect.left() + x * rect.width(), base - y * rect.height() * 0.42))
    path.moveTo(rect.left(), base)
    for pt in pts:
        path.lineTo(pt)
    path.lineTo(rect.right(), base)
    path.closeSubpath()
    fill = QtGui.QLinearGradient(0, base - rect.height() * 0.4, 0, base)
    fill.setColorAt(0, QtGui.QColor(56, 189, 248, 170))
    fill.setColorAt(1, QtGui.QColor(56, 189, 248, 10))
    p.fillPath(path, fill)
    line = QtGui.QPainterPath()
    line.moveTo(pts[0])
    for pt in pts[1:]:
        line.lineTo(pt)
    pen = QtGui.QPen(QtGui.QColor("#7dd3fc"), size * 0.012)
    pen.setJoinStyle(QtCore.Qt.RoundJoin)
    p.setPen(pen)
    p.drawPath(line)

    # texto
    p.setClipping(False)
    f = QtGui.QFont("Helvetica Neue", int(size * 0.1))
    f.setBold(True)
    p.setFont(f)
    p.setPen(QtGui.QColor("#5eead4"))
    p.drawText(QtCore.QRectF(rect.left(), rect.top() + size * 0.06, rect.width(), size * 0.14),
               QtCore.Qt.AlignCenter, "ATS")
    p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 40), size * 0.006))
    p.setBrush(QtCore.Qt.NoBrush)
    p.drawRoundedRect(rect, r, r)
    p.end()
    os.makedirs(os.path.dirname(out), exist_ok=True)
    img.save(out)


def build_icns(png, icns):
    iconset = icns.replace(".icns", ".iconset")
    shutil.rmtree(iconset, ignore_errors=True)
    os.makedirs(iconset)
    for s in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            px = s * scale
            name = f"icon_{s}x{s}{'@2x' if scale == 2 else ''}.png"
            subprocess.run(["sips", "-z", str(px), str(px), png, "--out", os.path.join(iconset, name)],
                           check=True, capture_output=True)
    subprocess.run(["iconutil", "-c", "icns", iconset, "-o", icns], check=True)
    shutil.rmtree(iconset)


def install_runtime():
    os.makedirs(RUNTIME, exist_ok=True)
    for name in ("ats_gui.py", "ats_mini.py", "web_server.py", "ft8.py"):
        shutil.copy2(os.path.join(ROOT, name), os.path.join(RUNTIME, name))
    # decodificador FT8 (ft8_lib): compila se ainda não existir
    decoder = os.path.join(ROOT, "bin", "decode_ft8")
    if not os.path.exists(decoder):
        subprocess.run([os.path.join(ROOT, "tools", "build_ft8.sh")], check=True)
    os.makedirs(os.path.join(RUNTIME, "bin"), exist_ok=True)
    shutil.copy2(decoder, os.path.join(RUNTIME, "bin", "decode_ft8"))
    shutil.rmtree(os.path.join(RUNTIME, "web"), ignore_errors=True)
    shutil.copytree(os.path.join(ROOT, "web"), os.path.join(RUNTIME, "web"))
    os.makedirs(os.path.join(RUNTIME, "assets"), exist_ok=True)
    shutil.copy2(ICON_PNG, os.path.join(RUNTIME, "assets", "icon.png"))
    venv = os.path.join(RUNTIME, ".venv")
    shutil.rmtree(venv, ignore_errors=True)
    shutil.copytree(os.path.join(ROOT, ".venv"), venv, symlinks=True)


def build_app():
    os.makedirs(os.path.dirname(APP), exist_ok=True)
    shutil.rmtree(APP, ignore_errors=True)
    macos = os.path.join(APP, "Contents", "MacOS")
    res = os.path.join(APP, "Contents", "Resources")
    os.makedirs(macos)
    os.makedirs(res)
    launcher = os.path.join(macos, "ats-mini-control")
    # lançador nativo: pede o microfone em nome do app e roda o Python como filho
    subprocess.run(["clang", "-fobjc-arc", "-O2", "-framework", "Foundation", "-framework", "AVFoundation",
                    os.path.join(ROOT, "launcher.m"), "-o", launcher], check=True)
    build_icns(ICON_PNG, os.path.join(res, "AppIcon.icns"))
    with open(os.path.join(APP, "Contents", "Info.plist"), "wb") as f:
        plistlib.dump({
            "CFBundleName": "ATS Mini Control",
            "CFBundleDisplayName": "ATS Mini Control",
            "CFBundleIdentifier": "local.receptorats.atsminicontrol",
            "CFBundleVersion": "1.0",
            "CFBundleShortVersionString": "1.0",
            "CFBundlePackageType": "APPL",
            "CFBundleExecutable": "ats-mini-control",
            "CFBundleIconFile": "AppIcon",
            "LSMinimumSystemVersion": "12.0",
            "NSHighResolutionCapable": True,
            "NSMicrophoneUsageDescription":
                "O ATS Mini Control usa a entrada de áudio para desenhar o espectro e o waterfall do rádio.",
        }, f)
    subprocess.run(["codesign", "--force", "--deep", "-s", "-", APP], check=True, capture_output=True)
    print("App instalado:", APP)


if __name__ == "__main__":
    app = QtGui.QGuiApplication(sys.argv)
    draw_icon(ICON_PNG)
    install_runtime()
    build_app()
