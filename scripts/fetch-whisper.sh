#!/bin/bash
# 音声入力用の whisper.cpp(CPU 全世代向けの共有ライブラリ構成)と、ISO に同梱する base-q5_1 モデルを用意する。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VER=v1.8.2
SRC="$ROOT/third_party-src/whisper.cpp"
OUT="$ROOT/cache/whisper-bin"
MODEL="$ROOT/cache/whisper/ggml-base-q5_1.bin"
MODEL_SHA=422f1ae452ade6f30a004d7e5c6a43195e4433bc370bf23fac9cc591f01a8898
if [ ! -x "$OUT/whisper-cli" ]; then
  [ -d "$SRC" ] || git clone -q --depth 1 --branch "$VER" https://github.com/ggml-org/whisper.cpp.git "$SRC"
  cmake -S "$SRC" -B "$SRC/wbuild" -DCMAKE_BUILD_TYPE=Release -DGGML_NATIVE=OFF -DGGML_BACKEND_DL=ON -DGGML_CPU_ALL_VARIANTS=ON \
    -DBUILD_SHARED_LIBS=ON -DWHISPER_BUILD_TESTS=OFF -DWHISPER_BUILD_EXAMPLES=ON -DWHISPER_SDL2=OFF >/dev/null
  cmake --build "$SRC/wbuild" -j"$(nproc)" --target whisper-cli >/dev/null
  rm -rf "$OUT"; mkdir -p "$OUT"
  cp "$SRC/wbuild/bin/whisper-cli" "$SRC"/wbuild/bin/libggml-cpu-*.so "$OUT/"
  cp -L "$SRC/wbuild/src/libwhisper.so.1" "$SRC/wbuild/ggml/src/libggml.so" "$SRC/wbuild/ggml/src/libggml-base.so" "$OUT/"
  cp "$SRC/LICENSE" "$OUT/LICENSE-whisper.cpp"
  strip --strip-unneeded "$OUT"/*.so* "$OUT/whisper-cli" 2>/dev/null || true
fi
mkdir -p "$(dirname "$MODEL")"
if ! echo "$MODEL_SHA  $MODEL" | sha256sum -c --status 2>/dev/null; then
  curl -fL -o "$MODEL" https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base-q5_1.bin
  echo "$MODEL_SHA  $MODEL" | sha256sum -c
fi
du -sh "$OUT" "$MODEL"
