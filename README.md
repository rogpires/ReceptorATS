<p align="center">
  <img src="assets/icon.png" width="128" alt="ATS Mini Control">
</p>

<h1 align="center">ATS Mini Control</h1>

<p align="center">
  Controle o receptor <b>ATS Mini</b> (SI4732 + ESP32-S3) pelo Mac:<br>
  display de frequência, S-meter, espectro, <b>waterfall</b>, varredura de banda, memórias e captura da tela do rádio.
</p>

<p align="center">
  <img alt="macOS" src="https://img.shields.io/badge/macOS-12%2B-black?logo=apple">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white">
  <img alt="Qt" src="https://img.shields.io/badge/UI-PySide6%20%2B%20pyqtgraph-41CD52?logo=qt&logoColor=white">
  <img alt="Firmware" src="https://img.shields.io/badge/firmware%20ATS--Mini-v2.27-orange">
  <img alt="Licença MIT" src="https://img.shields.io/badge/licen%C3%A7a-MIT-blue">
</p>

<p align="center">
  <img src="assets/screenshot.png" alt="Janela do ATS Mini Control" width="900">
</p>

---

## Recursos

| | |
|---|---|
| 📟 **Display** | Frequência em 7 segmentos, banda, modo, S-meter (S1–S9+40), SNR e bateria |
| 🎛️ **Controles** | Banda, modo, passo, filtro, AGC/atenuador, volume e sintonia fina e grossa |
| 🖱️ **Sintonia** | Roda do mouse ou trackpad, setas do teclado, ou digitando a frequência (`7.074M`, `7074k`) |
| 🌈 **Espectro e waterfall** | FFT de 8192 pontos (cerca de 6 Hz por bin) do áudio do rádio, com eixo em **frequência de RF real** em LSB e USB |
| 🎯 **Clique para sintonizar** | Clique num sinal do waterfall ou do espectro e o rádio vai para aquela frequência (LSB e USB) |
| 📡 **Varredura RF** | Mede o RSSI e o SNR passo a passo numa faixa da banda e mostra em barras. Clique numa barra para sintonizar |
| 💾 **Memórias** | Lê as memórias do rádio. Duplo clique muda banda, modo e frequência |
| 📸 **Tela do rádio** | Captura o display do ATS Mini e salva em PNG |
| 🔌 **Reconexão** | Encontra o rádio sozinho e reconecta se o cabo sair |
| ⌨️ **CLI** | `ats_mini.py` funciona sozinho no terminal, para scripts e automação |

## Como funciona

O ATS Mini não envia amostras de RF (IQ) pela USB. A porta serial só informa frequência, RSSI, SNR e outros dados de estado. Por isso o app junta duas fontes:

```
 ┌────────────┐   USB serial (CDC)    ┌──────────────────┐
 │  ATS Mini  │ ────────────────────▶ │                  │  status 2x/s, comandos
 │  SI4732    │                       │  ATS Mini Control│
 │  ESP32-S3  │ ── saída de fone ───▶ │  (Mac)           │  áudio → FFT → waterfall
 └────────────┘  placa de som USB /   └──────────────────┘
                 microfone
```

- **Waterfall:** vem do **áudio demodulado**, como nos programas de FT8. Em SSB, cada Hz de áudio corresponde a um Hz de RF, então o eixo mostra a frequência real dos sinais. O mais indicado é ligar a saída de fone do rádio numa placa de som USB. O microfone de uma webcam perto do alto-falante também funciona.
- **Varredura RF:** usa o RSSI do próprio SI4732, ponto a ponto. Leva cerca de 1 s por ponto, porque o firmware envia o status a cada 500 ms.
- **Sintonia direta:** o firmware v2.27 não tem comando para definir a frequência. O app gira o encoder pela serial, a cerca de 26 passos por segundo. Em saltos grandes ele sobe o passo temporariamente (por exemplo 5k → 1k → 500 → 50 Hz), confere o resultado e volta ao passo original.

## Requisitos

- macOS 12 ou mais novo, Intel ou Apple Silicon
- Python 3.9+
- Xcode Command Line Tools (`xcode-select --install`), só para gerar o `.app`
- ATS Mini com firmware [ATS-Mini](https://github.com/esp32-si4732/ats-mini) **v2.27**, ligado por USB-C
- Opcional: placa de som USB e um cabo P2 da saída de fone do rádio para a entrada da placa

## Instalação

```bash
git clone https://github.com/rogpires/ReceptorATS.git
cd ReceptorATS
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

### Rodar direto

```bash
.venv/bin/python ats_gui.py
```

### Instalar como app do Mac

```bash
.venv/bin/python build_app.py
```

O script cria o **ATS Mini Control.app** em `~/Applications`, com ícone, e uma cópia do programa em `~/Library/Application Support/ATS Mini Control`. A cópia existe porque o macOS não deixa um app aberto pelo Finder ler a pasta Documentos. Depois é só abrir pelo Spotlight (⌘ Espaço, "ATS Mini").

Na primeira vez, o macOS pede acesso ao **microfone**: clique em **Permitir**. Isso é a entrada de áudio do waterfall. Se você mudar o código, rode o `build_app.py` de novo para atualizar o app.

## Uso

### Atalhos

| Ação | Atalho |
|---|---|
| Sintonia ±1 passo | `←` `→` ou a roda do mouse sobre a frequência ou o espectro |
| Sintonia ±10 passos | `↑` `↓` ou `Shift` + roda |
| Banda anterior ou próxima | `PageDown` `PageUp` |
| Ir para uma frequência | Digite no campo (`7.074M`, `7074k`, `14074`) e tecle `Enter` |
| Ir para um sinal | Clique nele no waterfall ou no espectro (LSB e USB) |

### Linha de comando

```bash
.venv/bin/python ats_mini.py status         # estado atual
.venv/bin/python ats_mini.py tune 7.074M    # sintoniza (dentro da banda atual)
.venv/bin/python ats_mini.py band 20M       # vai para a banda pelo nome
.venv/bin/python ats_mini.py mode USB
.venv/bin/python ats_mini.py vol 40
.venv/bin/python ats_mini.py watch          # status ao vivo
.venv/bin/python ats_mini.py mem            # lista as memórias
.venv/bin/python ats_mini.py shot tela.bmp  # captura a tela do rádio
.venv/bin/python ats_mini.py                # modo interativo (digite help)
```

Para usar como biblioteca:

```python
from ats_mini import ATSMini, parse_freq

with ATSMini() as radio:          # acha /dev/cu.usbmodem* sozinho
    radio.goto_band("40M")
    radio.goto_mode("USB")
    st = radio.tune(parse_freq("7.074M"))
    print(st.freq_text(), st.rssi, st.snr)
```

## Protocolo serial (firmware v2.27)

USB CDC a 115200 baud. Comandos de um caractere:

| Tecla | Ação | Tecla | Ação |
|:-:|---|:-:|---|
| `R` / `r` | encoder horário / anti-horário | `e` | clique do encoder |
| `B` / `b` | banda + / − | `M` / `m` | modo + / − |
| `S` / `s` | passo + / − | `W` / `w` | filtro + / − |
| `A` / `a` | AGC/atenuador + / − | `V` / `v` | volume + / − |
| `L` / `l` | brilho + / − | `O` / `o` | sleep liga / desliga |
| `I` / `i` | calibração + / − | `t` | liga/desliga o log de status |
| `$` | lista as memórias | `#` | grava memória: `#NN,BANDA,FREQ_HZ,MODO\r` |
| `C` | captura a tela (BMP em hexadecimal) | | |

Linha de status (a cada 500 ms com o log ligado):

```
227,7058,200,0,40M,LSB,50,3.0k,0,60,43,0,1,3.99,1
 │    │   │  │  │   │  │   │  │  │  │ │ │  │   └ sequência
 │    │   │  │  │   │  │   │  │  │  │ │ │  └ bateria (V)
 │    │   │  │  │   │  │   │  │  │  │ │ └ capacitor de antena
 │    │   │  │  │   │  │   │  │  │  │ └ SNR (dB)
 │    │   │  │  │   │  │   │  │  │  └ RSSI (dBµV)
 │    │   │  │  │   │  │   │  │  └ volume
 │    │   │  │  │   │  │   │  └ AGC
 │    │   │  │  │   │  │   └ filtro
 │    │   │  │  │   │  └ passo
 │    │   │  │  │   └ modo
 │    │   │  │  └ banda
 │    │   │  └ calibração
 │    │   └ BFO (Hz, em SSB)
 │    └ frequência (kHz; em FM, unidades de 10 kHz)
 └ versão do firmware
```

> ⚠️ **Não force DTR/RTS ao abrir a porta.** No ESP32-S3 com USB nativa, deixar DTR e RTS em `False` reinicia o rádio, que volta para a frequência salva. O `ats_mini.py` deixa os dois no padrão do pyserial.

## Solução de problemas

<details>
<summary><b>Waterfall vazio ou aviso "Sem áudio na entrada"</b></summary>

- Confira se a entrada certa está selecionada em **Entrada** e se o volume do rádio não está no zero.
- Veja a permissão em **Ajustes do Sistema › Privacidade e Segurança › Microfone › ATS Mini Control**.
- Para pedir a permissão de novo: `tccutil reset Microphone local.receptorats.atsminicontrol` e reabra o app.
</details>

<details>
<summary><b>"ATS Mini não encontrado"</b></summary>

Rode `ls /dev/cu.usbmodem*`. Se nada aparecer, troque o cabo USB-C (alguns só carregam e não passam dados) e confira se o rádio está ligado. O app tenta reconectar a cada 2 s.
</details>

<details>
<summary><b>"A frequência deu a volta no limite da banda"</b></summary>

O comando `tune` só sintoniza dentro da banda atual. Troque a banda antes, por exemplo com `band 20M`.
</details>

<details>
<summary><b>Logs</b></summary>

O app instalado grava o log em `~/Library/Logs/ATSMiniControl.log`.
</details>

## Estrutura

```
ats_mini.py      biblioteca + CLI do protocolo serial
ats_gui.py       app de janela (PySide6 + pyqtgraph + sounddevice)
build_app.py     gera o ícone e instala o .app
launcher.m       lançador nativo do .app (pede o microfone em nome do app)
assets/          ícone e screenshot
```

## Créditos

- Firmware [ATS-Mini](https://github.com/esp32-si4732/ats-mini) e o protocolo serial usado aqui: projeto esp32-si4732
- [PySide6](https://doc.qt.io/qtforpython-6/), [pyqtgraph](https://www.pyqtgraph.org/), [python-sounddevice](https://python-sounddevice.readthedocs.io/), [pySerial](https://pyserial.readthedocs.io/)

Este projeto não tem ligação oficial com os fabricantes do ATS Mini nem com os autores do firmware.

## Licença

[MIT](LICENSE): use, modifique e distribua à vontade, mantendo o aviso de copyright.

73! 📻
