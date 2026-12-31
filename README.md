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
  <img alt="Firmware" src="https://img.shields.io/badge/firmware%20ATS--Mini-v2.27%20a%20v2.51-orange">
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
| 🎨 **Temas** | Noite azul, Grafite, Âmbar vintage, Verde fósforo e Claro, trocando na hora em **Ajustes** (⌘,) ou no menu **Janela › Tema** |
| 📡 **Decodificador FT8** | Decodifica FT8 do áudio do rádio a cada 15 s, mostra a lista com SNR e os indicativos sobre o waterfall, inclusive no navegador |
| 🌐 **Controle pelo navegador** | Celular, tablet ou outro computador da rede: frequência, S-meter, controles, waterfall com toque para sintonizar, memórias e tela do rádio |
| 📶 **USB ou Wi-Fi** | Conecta pelo cabo ou pela rede (firmware v2.39+), com o mesmo protocolo e todos os recursos |
| 🔌 **Reconexão** | Encontra o rádio sozinho e reconecta se a conexão cair |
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
- **Sintonia direta:** no firmware **v2.34 ou mais novo**, o app usa o comando `F` e sintoniza na hora. Como o rádio só aceita o `F` dentro da banda atual, o app escolhe sozinho a banda certa (por exemplo 7,074 MHz → 40M em LSB, 99,5 MHz → VHF em FM). Ele aprende uma vez a ordem das bandas do rádio, guarda em `~/.config/ats-mini/`, e vai pelo caminho mais curto.
- **Firmware antigo (v2.27 a v2.33):** não há comando de frequência. O app gira o encoder pela serial, a cerca de 26 passos por segundo. Em saltos grandes ele sobe o passo temporariamente (por exemplo 5k → 1k → 500 → 50 Hz), confere o resultado e volta ao passo original. Nesse modo a sintonia só funciona dentro da banda atual.

## Requisitos

- macOS 12 ou mais novo, Intel ou Apple Silicon
- Python 3.9+
- Xcode Command Line Tools (`xcode-select --install`), só para gerar o `.app`
- ATS Mini com firmware [ATS-Mini](https://github.com/esp32-si4732/ats-mini) **v2.27 ou mais novo** (testado na v2.27 e na v2.51), ligado por USB-C
- No firmware **v2.34 ou mais novo**, o controle pela USB vem desligado: ative no rádio em **Settings › USB Port › Ad hoc**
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

## Controle pelo Wi-Fi

Com o firmware **v2.39 ou mais novo**, o rádio aceita o mesmo protocolo da USB pela rede, na porta TCP 60000. Para configurar:

1. No rádio, escolha **Settings › Wi-Fi › AP Only**. No celular ou no Mac, conecte na rede `ATS-Mini` e abra `http://10.1.1.1`.
2. Na página, clique em **Wi-Fi**, informe a rede e a senha da sua casa e salve.
3. No rádio, mude para **Settings › Wi-Fi › Connect**. Ele passa a responder em `http://ats-mini.local`.
4. Ative o controle remoto em **Settings › TCP Port › Ad hoc**.

No app, escolha **Conexão: Wi-Fi** e informe `ats-mini.local` ou o IP do rádio. Na linha de comando, use `-p`:

```bash
.venv/bin/python ats_mini.py -p ats-mini.local tune 7.074M
```

Cuidados:

- **Bateria:** com Wi-Fi o consumo sobe de cerca de 100 mA para cerca de 170 mA.
- **Segurança:** a porta TCP não tem senha nem criptografia. Use só em rede de confiança.
- **Bluetooth:** a documentação do firmware desaconselha ligar Bluetooth e Wi-Fi juntos.
- **Captura de tela:** pelo Wi-Fi leva cerca de 9 s, contra 2 s pela USB.
- **Waterfall:** vem do áudio do rádio, então continua precisando do som chegando ao Mac.

## Ajustes e Sobre

- **Ajustes** (⌘, ou o botão **⚙︎ Ajustes** no rodapé): tema, cores do waterfall, conexão USB/Wi-Fi e endereço do rádio, controle pelo navegador e porta, seu indicativo e se o FT8 abre em janela separada. Tudo vale na hora e fica salvo.
- **Sobre** (menu do app ou **ⓘ Sobre** no rodapé): versão do app, firmware e bateria do rádio conectado, créditos e licença.

## Decodificador FT8

A aba **FT8** do app decodifica o modo digital FT8 a partir do áudio do rádio. O decodificador é o [ft8_lib](https://github.com/kgoba/ft8_lib) (MIT).

1. Compile o decodificador uma vez com `tools/build_ft8.sh`. O `build_app.py` faz isso sozinho se ele estiver faltando.
2. Na aba FT8, escolha a banda (40m 7,074, 20m 14,074…) e clique em **Ir (USB)**. O rádio vai para a frequência certa em USB.
3. Clique em **Decodificar FT8**.

- A cada ciclo de 15 s (UTC :00, :15, :30, :45), o app recorta o áudio, converte para 12 kHz e decodifica.
- A lista mostra a hora UTC, o SNR, o DT, a frequência de áudio e a mensagem. Chamadas de **CQ** aparecem em verde, e mensagens com o **seu indicativo** em vermelho.
- Os indicativos aparecem sobre a trilha de cada sinal no waterfall, e as decodificações também chegam à página web.
- O SNR é **estimado** pelo app, no padrão do WSJT-X (em 2500 Hz). Nos testes ficou a poucos dB do WSJT-X.
- O **relógio do Mac precisa estar certo**, com erro abaixo de cerca de 1 s. Confira com `sntp time.apple.com`.
- **Sobre o áudio:** com o microfone da webcam ouvindo o alto-falante só passam os sinais mais fortes. Um cabo da saída de fone do rádio para uma placa de som USB rende muito mais decodificações.
- O app só recebe, não transmite.
- **Janela separada:** o botão **↗ Janela separada** leva o FT8 para uma janela própria, que pode ir para outro monitor. Ela mostra a lista de mensagens e o painel **Estações ouvidas**: cada indicativo uma vez, com locator, último SNR, frequência, hora e quantas vezes foi ouvido. O app lembra a posição da janela e reabre nela.
- **Só CQ e meu indicativo** esconde o resto da conversa na lista.

## Controle pelo navegador

Clique em **🌐 Web** no topo do app. Ele passa a servir uma página de controle em `http://<ip-do-mac>:8073`; o endereço aparece ao lado do botão. Abra esse endereço em qualquer celular, tablet ou computador da mesma rede.

- A página tem frequência, S-meter, SNR, bateria, banda, modo, passo, filtro, AGC, volume, digitação de frequência, memórias, captura da tela e o **waterfall**. Em LSB e USB, toque num sinal para sintonizar.
- No celular, arraste a frequência para cima ou para baixo para sintonizar. No computador, use a roda do mouse ou as setas do teclado.
- O app e a página funcionam juntos, sobre a mesma conexão com o rádio (USB ou Wi-Fi). Isso importa porque, pelo Wi-Fi, o rádio aceita um único cliente.
- Na primeira vez, o macOS pode perguntar se o app pode **aceitar conexões de entrada**. Clique em **Permitir**.
- No Chrome do Mac, a página do próprio rádio (`http://ats-mini.local`) e a do app só abrem com a permissão **Ajustes do Sistema › Privacidade e Segurança › Rede Local › Google Chrome** ligada.
- A página não tem senha, então use só na rede de casa.

## Atualizar o firmware do rádio

Resumo do que funcionou aqui, da v2.27 para a v2.51. Guia oficial: <https://esp32-si4732.github.io/ats-mini/flash.html>.

```bash
.venv/bin/pip install esptool
mkdir -p backups

# 1. backup das memórias e do firmware atual
.venv/bin/python ats_mini.py mem > backups/memorias.txt
.venv/bin/esptool.py --chip esp32s3 --port /dev/cu.usbmodemXXXX read_flash 0x0 ALL backups/firmware-antigo.bin

# 2. tipo de PSRAM: "Embedded PSRAM 8MB" indica a variante OSPI
.venv/bin/esptool.py --chip esp32s3 --port /dev/cu.usbmodemXXXX flash_id

# 3. grava a imagem completa (apaga as configurações, que já seriam resetadas)
.venv/bin/esptool.py --chip esp32s3 --port /dev/cu.usbmodemXXXX --baud 921600 write_flash 0x0 ats-mini.ino.merged.bin
```

- Baixe o `.zip` da variante certa (OSPI ou QSPI) em <https://github.com/esp32-si4732/ats-mini/releases>.
- **Use o `merged.bin`.** Gravar só os arquivos separados por cima da v2.27 deixou o rádio reiniciando em loop (`assert failed: lfs_fs_grow_`), porque a área de arquivos antiga tem um tamanho incompatível. A imagem completa sobrescreve essa área e resolve.
- Depois de gravar: confira a PSRAM em **Settings › About**, ative **Settings › USB Port › Ad hoc** e regrave as memórias, linha por linha, com `ats_mini.py memset` ou o comando `#`.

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
.venv/bin/python ats_mini.py tune 7.074M    # sintoniza (troca de banda sozinho no firmware v2.34+)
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

## Protocolo serial

USB CDC a 115200 baud. Comandos de um caractere (v2.27; os da v2.34+ estão na tabela seguinte):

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

Novidades da v2.34 em diante (detalhes na [documentação oficial](https://esp32-si4732.github.io/ats-mini/remote.html)):

| Comando | Ação |
|:-:|---|
| `F<Hz>` + Enter | sintoniza direto na frequência, por exemplo `F7074000`. É ignorado se a frequência estiver fora da banda atual |
| `E` | toque longo no encoder |
| `c` | captura a tela em BMP binário, com metade dos bytes do `C` |
| `#NN,BANDA,FREQ_HZ,MODO,NOME` | grava memória com nome opcional, de até 9 caracteres (v2.42+) |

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
<summary><b>O app não conecta depois de atualizar o firmware</b></summary>

Desde a v2.34 o controle pela USB vem desligado. No rádio, ative **Settings › USB Port › Ad hoc**.
</details>

<details>
<summary><b>"A frequência deu a volta no limite da banda"</b></summary>

Só acontece em firmware anterior à v2.34, em que o `tune` sintoniza apenas dentro da banda atual. Troque a banda antes (por exemplo `band 20M`) ou atualize o firmware.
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
