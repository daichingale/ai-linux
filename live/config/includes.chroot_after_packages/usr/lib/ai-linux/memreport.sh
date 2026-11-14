#!/bin/sh
# テスト用: 起動して一定時間後のメモリ使用量をシリアルポートに出す
sleep "${1:-150}"
{
  echo "=== AI-LINUX-MEMREPORT uptime: $(cut -d. -f1 /proc/uptime)s"
  free -m
  echo "--- top RSS (MB)"
  ps -eo rss,comm --sort=-rss | head -8 | while read r c; do [ "$r" = RSS ] || echo "$((r/1024)) $c"; done
  echo "=== END"
} > /dev/ttyS0
