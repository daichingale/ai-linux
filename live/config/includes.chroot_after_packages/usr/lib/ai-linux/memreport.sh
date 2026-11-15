#!/bin/sh
# テスト用: 起動して一定時間後のメモリと起動時間をシリアルポートに出す
sleep "${1:-150}"
{
  echo "=== AI-LINUX-MEMREPORT uptime: $(cut -d. -f1 /proc/uptime)s"
  free -m
  echo "--- systemd-analyze"
  systemd-analyze 2>/dev/null || true
  echo "--- systemd-analyze blame (top 15)"
  systemd-analyze blame 2>/dev/null | head -15
  echo "--- top RSS (MB)"
  ps -eo rss,comm --sort=-rss | head -12 | while read r c; do [ "$r" = RSS ] || echo "$((r/1024)) $c"; done
  echo "=== END"
} > /dev/ttyS0
