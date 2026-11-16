#!/bin/sh
# テスト用: 起動して一定時間後のメモリと起動時間をシリアルポートに出す
set -eu
export PYTHONUNBUFFERED=1
sleep "${1:-150}"
{
  printf '=== AI-LINUX-MEMREPORT uptime: %ss\n' "$(cut -d. -f1 /proc/uptime)"
  free -m
  echo "--- systemd-analyze"
  systemd-analyze 2>/dev/null || true
  echo "--- systemd-analyze blame (top 15)"
  systemd-analyze blame 2>/dev/null | head -15
  echo "--- critical-chain"
  systemd-analyze critical-chain 2>/dev/null || true
  echo "--- top RSS (MB)"
  ps -eo rss,comm --sort=-rss | head -12 | while read r c; do [ "$r" = RSS ] || echo "$((r/1024)) $c"; done
  echo "--- AI assistant RSS"
  ps -eo rss,pid,args | awk '/ai-assistant/ && !/ai-assistant-toggle/ && !/awk/ {printf "AI_ASSISTANT_RSS: %d kB pid=%s\n",$1,$2}'
  ps -eo rss,pid,args | awk '/python3 -m ai_assistant/ && !/awk/ {printf "AI_ASSISTANT_PY_RSS: %d kB pid=%s\n",$1,$2}'
  echo "=== END"
} | stdbuf -oL tee /run/ai-linux-memreport.txt >> /dev/ttyS0
