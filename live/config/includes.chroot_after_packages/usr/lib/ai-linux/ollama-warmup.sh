#!/bin/sh
# 起動ターゲットは待たない(Type=simple)。Ollama の準備ができ次第モデルを載せる。
set -eu
for i in $(seq 1 90); do
  if curl -fsS -m 2 http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
    break
  fi
  sleep 1
done
# 既定の文脈で1トークンだけ生成し、keep_alive で保持する
curl -fsS -m 180 http://127.0.0.1:11434/api/generate \
  -H 'Content-Type: application/json' \
  -d '{"model":"qwen2.5:3b","prompt":"hi","stream":false,"keep_alive":"30m","options":{"num_predict":1,"num_ctx":2048,"temperature":0}}' \
  >/dev/null 2>&1 || true
