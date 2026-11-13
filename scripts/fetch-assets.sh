#!/bin/bash
# ISOに入れる大きなファイル(Ollama本体・モデル・Flathub定義)を cache/ に用意する。
# 環境変数: NO_MODEL=1 でモデル取得を省略 / MODEL=qwen2.5:3b / HTTPS_PROXY は引き継がれる
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CACHE="$ROOT/cache"; mkdir -p "$CACHE"
MODEL="${MODEL:-qwen2.5:3b}"
OLLAMA_URL="https://github.com/ollama/ollama/releases/latest/download/ollama-linux-amd64.tar.zst"

if [ ! -x "$CACHE/ollama-x/bin/ollama" ]; then
  [ -f "$CACHE/ollama-linux-amd64.tar.zst" ] || curl -fL -o "$CACHE/ollama-linux-amd64.tar.zst" "$OLLAMA_URL"
  mkdir -p "$CACHE/ollama-x"
  # CPU用のみ取り出す (CUDA/ROCm/Vulkan は 1GB 以上あるので除外)
  zstd -dc "$CACHE/ollama-linux-amd64.tar.zst" | tar -x -C "$CACHE/ollama-x" \
    --exclude='lib/ollama/cuda*' --exclude='lib/ollama/rocm*' --exclude='lib/ollama/vulkan*' --exclude='lib/ollama/mlx*'
fi
[ -f "$CACHE/flathub.flatpakrepo" ] || curl -fL -o "$CACHE/flathub.flatpakrepo" https://dl.flathub.org/repo/flathub.flatpakrepo

if [ -z "${NO_MODEL:-}" ] && [ ! -f "$CACHE/models/manifests/registry.ollama.ai/library/${MODEL%%:*}/${MODEL##*:}" ]; then
  mkdir -p "$CACHE/models"
  PORT=11555
  OLLAMA_MODELS="$CACHE/models" OLLAMA_HOST=127.0.0.1:$PORT "$CACHE/ollama-x/bin/ollama" serve >"$CACHE/serve.log" 2>&1 &
  SPID=$!; trap 'kill $SPID 2>/dev/null || true' EXIT
  sleep 4
  OLLAMA_HOST=127.0.0.1:$PORT "$CACHE/ollama-x/bin/ollama" pull "$MODEL"
fi
echo "assets ready: $CACHE"
