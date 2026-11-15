#!/bin/sh
# テスト用: 起動後にアプリ起動時間・AIの初回トークンなどを測ってシリアルへ出す
# カーネル引数 ai-linux.perf のときだけ動く。
set -eu
LOG=/run/ai-linux-perf.txt
U=user
export DISPLAY=:0
# 画面とユーザーセッションの準備を待つ
i=0
while [ "$i" -lt 60 ]; do
  if su -s /bin/sh -c 'xset q >/dev/null 2>&1' "$U"; then break; fi
  i=$((i+1)); sleep 2
done
{
  echo "=== AI-LINUX-PERF uptime: $(cut -d. -f1 /proc/uptime)s"
  echo "--- systemd-analyze"
  systemd-analyze 2>/dev/null || true
  echo "--- free"
  free -m
  # アプリ起動(既に起動していれば一度終了してから)
  time_app() {
    name="$1"; shift
    pkill -u "$U" -f "$name" >/dev/null 2>&1 || true
    sleep 0.4
    start=$(date +%s.%N)
    su -s /bin/sh -c "DISPLAY=:0 $*" "$U" >/dev/null 2>&1 &
    # ウィンドウが載るまで(最大20秒)
    ok=0
    j=0
    while [ "$j" -lt 40 ]; do
      if su -s /bin/sh -c "DISPLAY=:0 wmctrl -l" "$U" 2>/dev/null | grep -qi "$name"; then ok=1; break; fi
      # プロセスだけでも検知
      pgrep -u "$U" -f "$name" >/dev/null 2>&1 && [ "$j" -ge 2 ] && { ok=1; break; }
      j=$((j+1)); sleep 0.25
    done
    end=$(date +%s.%N)
    python3 -c "print('launch $name: {:.2f}s ok=$ok'.format(float('$end')-float('$start')))"
    pkill -u "$U" -f "$name" >/dev/null 2>&1 || true
    sleep 0.3
  }
  time_app xfce4-terminal xfce4-terminal
  time_app thunar thunar
  time_app audacity audacity
  time_app shotcut shotcut
  # アシスタント: 常駐がいれば D-Bus で開く時間、無ければ起動時間
  start=$(date +%s.%N)
  su -s /bin/sh -c 'DISPLAY=:0 /usr/local/bin/ai-assistant-toggle' "$U" >/dev/null 2>&1 || true
  j=0; ok=0
  while [ "$j" -lt 40 ]; do
    if su -s /bin/sh -c 'DISPLAY=:0 wmctrl -l' "$U" 2>/dev/null | grep -qi 'アシスタント\|assistant\|AI'; then ok=1; break; fi
    j=$((j+1)); sleep 0.1
  done
  end=$(date +%s.%N)
  python3 -c "print('assistant-toggle: {:.3f}s ok=$ok'.format(float('$end')-float('$start')))"
  # Ollama 初回トークン(既にウォームアップ済みなら短い)
  python3 - <<'PY'
import json, time, urllib.request
url="http://127.0.0.1:11434/api/chat"
payload={"model":"qwen2.5:3b","stream":True,"keep_alive":"30m",
         "messages":[{"role":"user","content":"日本の首都を一言で。"}],
         "options":{"num_predict":16,"num_ctx":1024,"temperature":0}}
t0=time.time(); ttft=None; n=0
try:
    req=urllib.request.Request(url, data=json.dumps(payload).encode(), headers={"Content-Type":"application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        for line in r:
            if not line.strip():
                continue
            ch=json.loads(line)
            if ch.get("message",{}).get("content"):
                if ttft is None:
                    ttft=time.time()-t0
                n+=1
            if ch.get("done"):
                ev=ch.get("eval_count") or 0
                dur=(ch.get("eval_duration") or 1)/1e9
                tps=ev/dur if dur else 0
                print(f"ai-ttft: {ttft:.2f}s  tps: {tps:.1f}  total: {time.time()-t0:.2f}s")
                break
except Exception as e:
    print("ai-ttft: error", e)
PY
  echo "--- rule-intent (host-side style, in-guest)"
  su -s /bin/sh -c 'cd /usr/lib/ai-linux && python3 - <<"PY"
import time
from ai_assistant import settings_intent as si, media_intent as mi, fast_cmds
texts=["音量を30%にして","この動画をmp4にして","Firefoxを開いて","履歴書を探して","画面全体のスクリーンショットを撮って"]
for t in texts:
    a=time.perf_counter(); si.parse_rules(t); mi.parse_rules(t); b=time.perf_counter()
    print(f"rules {t!r}: {(b-a)*1000:.3f}ms")
PY
' "$U" || true
  echo "=== END PERF"
} | tee "$LOG" > /dev/ttyS0
