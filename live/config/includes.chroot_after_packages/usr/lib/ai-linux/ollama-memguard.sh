#!/bin/sh
# 空きメモリが少ないときだけ、温めてあるモデルを下ろす(次の質問でまた読み込む)
# 閾値は MB。8GB 機でブラウザなどを開いたときの逼迫を想定。
set -eu
TH="${AI_LINUX_OLLAMA_MEM_MIN:-512}"
avail="$(awk '/MemAvailable:/ {print int($2/1024)}' /proc/meminfo)"
[ -n "$avail" ] || exit 0
if [ "$avail" -lt "$TH" ]; then
  model="$(curl -fsS -m 3 http://127.0.0.1:11434/api/ps 2>/dev/null | python3 -c 'import sys,json; d=json.load(sys.stdin); print((d.get("models") or [{}])[0].get("name",""))' 2>/dev/null || true)"
  [ -n "$model" ] || exit 0
  curl -fsS -m 8 http://127.0.0.1:11434/api/generate -d "{\"model\":\"$model\",\"keep_alive\":0,\"prompt\":\"\"}" >/dev/null 2>&1 || true
  logger -t ai-linux-memguard "MemAvailable=${avail}MB < ${TH}MB, unloaded $model"
fi
