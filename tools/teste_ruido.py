#!/usr/bin/env python3
"""Teste de ouvido: o ruído no rádio vem da porta serial aberta ou do log de status?

Feche o ATS Mini Control, deixe o rádio tocando e rode:
    .venv/bin/python tools/teste_ruido.py

O Mac anuncia cada etapa em voz alta (12 s cada). Repare em qual etapa a portadora aparece.
"""
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import serial  # noqa: E402

from ats_mini import find_port  # noqa: E402

STEP = 12


def say(text):
    print(f"\n>>> {text}", flush=True)
    subprocess.run(["say", "-v", "Luciana", text], check=False)


def main():
    port = find_port()
    say("Teste de ruído. Etapa 1: porta fechada.")
    time.sleep(STEP)
    for i in range(2):
        say("Etapa: porta aberta, sem log.")
        s = serial.Serial(port, 115200, timeout=0.2)
        end = time.monotonic() + STEP
        while time.monotonic() < end:
            s.read(s.in_waiting or 1)
        say("Etapa: porta aberta, com log de status.")
        s.write(b"t")
        end = time.monotonic() + STEP
        while time.monotonic() < end:
            s.read(s.in_waiting or 1)
        s.write(b"t")
        time.sleep(0.3)
        s.close()
        say("Etapa: porta fechada.")
        time.sleep(STEP)
    say("Fim do teste.")


if __name__ == "__main__":
    main()
