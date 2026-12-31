#!/bin/bash
# Baixa e compila o decodificador FT8 (ft8_lib, MIT, https://github.com/kgoba/ft8_lib)
# numa versão fixa e coloca o binário em bin/decode_ft8.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
COMMIT=9fec6ca
SRC="$ROOT/third_party/ft8_lib"

if [ ! -d "$SRC/.git" ]; then
  mkdir -p "$ROOT/third_party"
  git clone -q https://github.com/kgoba/ft8_lib.git "$SRC"
fi
git -C "$SRC" fetch -q origin 2>/dev/null || true
git -C "$SRC" checkout -q "$COMMIT"

# O clang novo do macOS recusa uma declaração implícita no exemplo; o resto compila igual.
make -s -C "$SRC" decode_ft8 \
  CFLAGS="-O3 -DHAVE_STPCPY -I. -Wno-implicit-function-declaration -D_DARWIN_C_SOURCE" LDFLAGS="-lm"

mkdir -p "$ROOT/bin"
cp "$SRC/decode_ft8" "$ROOT/bin/decode_ft8"
echo "decode_ft8 pronto em $ROOT/bin/decode_ft8"
