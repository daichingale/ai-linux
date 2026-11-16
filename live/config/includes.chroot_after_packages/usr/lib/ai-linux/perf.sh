#!/bin/sh
# テスト用: 起動後にアプリ起動時間・AIの初回トークンなどを測ってシリアルへ出す。
# カーネル引数 ai-linux.perf のときだけ動く。
# 行バッファで /dev/ttyS0 に書き出す(全体をパイプに載せてブロックバッファにしない)。
set -eu
export PYTHONUNBUFFERED=1
LOG=/run/ai-linux-perf.txt
: > "$LOG"

emit() {
  printf '%s\n' "$*" | tee -a "$LOG" >> /dev/ttyS0
}

runlog() {
  stdbuf -oL -eL "$@" 2>&1 | stdbuf -oL tee -a "$LOG" >> /dev/ttyS0
}

U=user
export DISPLAY=:0

# 画面とユーザーセッションの準備を待つ
i=0
while [ "$i" -lt 60 ]; do
  if su -s /bin/sh -c 'xset q >/dev/null 2>&1' "$U"; then break; fi
  i=$((i+1)); sleep 2
done

emit "=== AI-LINUX-PERF uptime: $(cut -d. -f1 /proc/uptime)s"
emit "--- systemd-analyze"
runlog systemd-analyze || true
emit "--- systemd-analyze blame (top 15)"
runlog systemd-analyze blame || true
emit "--- critical-chain"
runlog systemd-analyze critical-chain || true
emit "--- free"
runlog free -m
llama=$(ps -C llama-server -o rss= 2>/dev/null | awk '{s+=$1} END {print int((s+0)/1024)}')
emit "llama-server RSS: ${llama:-0}MB"
# 常駐アシスタントのアイドル RSS
asst_kb=$(ps -u "$U" -o rss=,args= | awk 'BEGIN{s=0} /ai-assistant/ && !/ai-assistant-toggle/ && !/perf.sh/ {s+=$1} END{print s+0}')
if [ "$asst_kb" -eq 0 ]; then
  asst_kb=$(ps -u "$U" -o rss=,args= | awk 'BEGIN{s=0} /python3 -m ai_assistant/ {s+=$1} END{print s+0}')
fi
emit "AI_ASSISTANT_IDLE_RSS: $((asst_kb/1024))MB (${asst_kb}kB)"

time_app() {
  name="$1"; shift
  pkill -u "$U" -f "$name" >/dev/null 2>&1 || true
  sleep 0.4
  start=$(date +%s.%N)
  su -s /bin/sh -c "DISPLAY=:0 $*" "$U" >/dev/null 2>&1 &
  ok=0
  j=0
  while [ "$j" -lt 40 ]; do
    if su -s /bin/sh -c "DISPLAY=:0 wmctrl -l" "$U" 2>/dev/null | grep -qi "$name"; then ok=1; break; fi
    pgrep -u "$U" -f "$name" >/dev/null 2>&1 && [ "$j" -ge 2 ] && { ok=1; break; }
    j=$((j+1)); sleep 0.25
  done
  end=$(date +%s.%N)
  python3 -c "print('launch $name: {:.2f}s ok=$ok'.format(float('$end')-float('$start')))" | tee -a "$LOG" >> /dev/ttyS0
  pkill -u "$U" -f "$name" >/dev/null 2>&1 || true
  sleep 0.3
}

time_app xfce4-terminal xfce4-terminal
time_app thunar thunar

# ホットキー相当: 常駐プロセスへ D-Bus で開く時間
# 既に開いていれば一度閉じる
if su -s /bin/sh -c 'DISPLAY=:0 wmctrl -l' "$U" 2>/dev/null | grep -qiE 'アシスタント|assistant|AI'; then
  su -s /bin/sh -c 'DISPLAY=:0 /usr/local/bin/ai-assistant-toggle' "$U" >/dev/null 2>&1 || true
  sleep 0.5
fi
start=$(date +%s.%N)
su -s /bin/sh -c 'DISPLAY=:0 /usr/local/bin/ai-assistant-toggle' "$U" >/dev/null 2>&1 || true
j=0; ok=0
while [ "$j" -lt 80 ]; do
  if su -s /bin/sh -c 'DISPLAY=:0 wmctrl -l' "$U" 2>/dev/null | grep -qiE 'アシスタント|assistant|AI'; then ok=1; break; fi
  j=$((j+1)); sleep 0.05
done
end=$(date +%s.%N)
python3 -c "print('HOTKEY_TOGGLE: {:.3f}s ok=$ok'.format(float('$end')-float('$start')))" | tee -a "$LOG" >> /dev/ttyS0

# Ollama: 1回目(既にウォームなら短い)と 2回目(温かい状態)
python3 -u - <<'PY' | tee -a "$LOG" >> /dev/ttyS0
import json, time, urllib.request
url="http://127.0.0.1:11434/api/chat"
payload={"model":"qwen2.5:3b","stream":True,"keep_alive":"30m",
         "messages":[{"role":"user","content":"日本の首都を一言で。"}],
         "options":{"num_predict":16,"num_ctx":1024,"temperature":0}}
def one(label):
    t0=time.time(); ttft=None
    try:
        req=urllib.request.Request(url, data=json.dumps(payload).encode(), headers={"Content-Type":"application/json"})
        with urllib.request.urlopen(req, timeout=180) as r:
            for line in r:
                if not line.strip():
                    continue
                ch=json.loads(line)
                if ch.get("message",{}).get("content") and ttft is None:
                    ttft=time.time()-t0
                if ch.get("done"):
                    ev=ch.get("eval_count") or 0
                    dur=(ch.get("eval_duration") or 1)/1e9
                    tps=ev/dur if dur else 0
                    print(f"{label}: ttft={ttft:.3f}s tps={tps:.1f} total={time.time()-t0:.3f}s")
                    return
        print(f"{label}: no-done ttft={ttft}")
    except Exception as e:
        print(f"{label}: error {e}")
one("TTFT_1")
one("TTFT_2_WARM")
PY

emit "--- rule-intent"
if su -s /bin/sh -c 'command -v ai-assistant >/dev/null && ai-assistant --help 2>&1 | grep -q bench-intent' "$U"; then
  su -s /bin/sh -c 'ai-assistant --bench-intent' "$U" 2>&1 | stdbuf -oL tee -a "$LOG" >> /dev/ttyS0 || true
else
  su -s /bin/sh -c 'cd /usr/lib/ai-linux && PYTHONUNBUFFERED=1 python3 - <<"PY"
import time
from ai_assistant import settings_intent as si, media_intent as mi, fast_cmds
texts=["音量を30%にして","この動画をmp4にして","Firefoxを開いて","履歴書を探して","画面全体のスクリーンショットを撮って"]
for t in texts:
    a=time.perf_counter(); si.parse_rules(t); mi.parse_rules(t); b=time.perf_counter()
    print(f"rules {t!r}: {(b-a)*1000:.3f}ms")
PY
' "$U" 2>&1 | stdbuf -oL tee -a "$LOG" >> /dev/ttyS0 || true
fi

# コールドスタート: 常駐を止めてから窓が出るまで
emit "--- cold-start"
pkill -u "$U" -f '/usr/local/bin/ai-assistant' >/dev/null 2>&1 || true
pkill -u "$U" -f 'python3 -m ai_assistant' >/dev/null 2>&1 || true
sleep 0.8
start=$(date +%s.%N)
su -s /bin/sh -c 'DISPLAY=:0 /usr/local/bin/ai-assistant' "$U" >/dev/null 2>&1 &
j=0; ok=0
while [ "$j" -lt 80 ]; do
  if su -s /bin/sh -c 'DISPLAY=:0 wmctrl -l' "$U" 2>/dev/null | grep -qiE 'アシスタント|assistant|AI'; then ok=1; break; fi
  j=$((j+1)); sleep 0.05
done
end=$(date +%s.%N)
python3 -c "print('COLD_START: {:.3f}s ok=$ok'.format(float('$end')-float('$start')))" | tee -a "$LOG" >> /dev/ttyS0
# 測定後は常駐に戻す
pkill -u "$U" -f '/usr/local/bin/ai-assistant' >/dev/null 2>&1 || true
sleep 0.3
su -s /bin/sh -c 'DISPLAY=:0 /usr/local/bin/ai-assistant --no-show' "$U" >/dev/null 2>&1 || true

emit "=== END PERF"
