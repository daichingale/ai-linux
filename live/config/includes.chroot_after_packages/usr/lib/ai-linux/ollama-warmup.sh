#!/bin/sh
# 起動ターゲットは待たない(Type=simple)。Ollama の準備ができ次第モデルを載せる。
set -eu

# 機種判定があればモデルと文脈を合わせる(無ければ従来の 3b / 2048)
PROFILE="${AI_LINUX_HWPROFILE:-/var/lib/ai-linux/hwprofile.json}"
MODEL="${AI_ASSISTANT_MODEL:-qwen2.5:3b}"
CTX="${AI_ASSISTANT_NUM_CTX:-2048}"
THREADS="${AI_ASSISTANT_NUM_THREAD:-}"
if [ -f "$PROFILE" ]; then
  ev=$(python3 -c 'import json,sys
p=json.load(open(sys.argv[1]))
c=p.get("choice") or {}
print(c.get("model") or "")
print(c.get("num_ctx") if c.get("num_ctx") is not None else "")
print(c.get("num_thread") if c.get("num_thread") is not None else "")
' "$PROFILE" 2>/dev/null || true)
  m=$(printf '%s\n' "$ev" | sed -n '1p')
  x=$(printf '%s\n' "$ev" | sed -n '2p')
  th=$(printf '%s\n' "$ev" | sed -n '3p')
  [ -n "$m" ] && [ -z "${AI_ASSISTANT_MODEL:-}" ] && MODEL="$m"
  [ -n "$x" ] && [ -z "${AI_ASSISTANT_NUM_CTX:-}" ] && CTX="$x"
  [ -n "$th" ] && [ -z "${AI_ASSISTANT_NUM_THREAD:-}" ] && THREADS="$th"
fi

for i in $(seq 1 90); do
  if curl -fsS -m 2 http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
    break
  fi
  sleep 1
done

# 既定の文脈で1トークンだけ生成し、keep_alive で保持する
OPTS="\"num_predict\":1,\"num_ctx\":${CTX},\"temperature\":0"
if [ -n "$THREADS" ]; then
  OPTS="${OPTS},\"num_thread\":${THREADS}"
fi
# MODEL は英数字と : . - のみ
case "$MODEL" in
  *[!A-Za-z0-9.:_-]*) MODEL="qwen2.5:3b" ;;
esac
curl -fsS -m 180 http://127.0.0.1:11434/api/generate \
  -H 'Content-Type: application/json' \
  -d "{\"model\":\"${MODEL}\",\"prompt\":\"hi\",\"stream\":false,\"keep_alive\":\"30m\",\"options\":{${OPTS}}}" \
  >/dev/null 2>&1 || true
