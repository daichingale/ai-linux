#!/usr/bin/env python3
"""v0.7 QEMU テスト: ライブ測定 / オフラインインストール / Secure Boot。

  python3 scripts/qemu-v07-test.py measure --iso out/ai-linux-amd64.hybrid.iso
  python3 scripts/qemu-v07-test.py install-uefi --iso out/ai-linux-amd64.hybrid.iso
  python3 scripts/qemu-v07-test.py install-bios --iso out/ai-linux-amd64.hybrid.iso
  python3 scripts/qemu-v07-test.py secboot-live --iso out/ai-linux-amd64.hybrid.iso
"""
from __future__ import annotations

import argparse, os, re, shutil, socket, subprocess, sys, time, threading

ART = "/workspace/ai-linux/artifacts"
OVMF_CODE = "/usr/share/OVMF/OVMF_CODE_4M.fd"
OVMF_VARS = "/usr/share/OVMF/OVMF_VARS_4M.fd"
OVMF_CODE_SB = "/usr/share/OVMF/OVMF_CODE_4M.secboot.fd"
OVMF_VARS_MS = "/usr/share/OVMF/OVMF_VARS_4M.ms.fd"

LIVE_APPEND = (
    "boot=live components quiet splash loglevel=3 vt.global_cursor_default=0 "
    "locales=ja_JP.UTF-8 keyboard-layouts=jp keyboard-model=jp106 "
    "timezone=Asia/Tokyo username=user hostname=ai-linux console=ttyS0 console=tty0 "
    "systemd.debug-shell=ttyS1 plymouth.ignore-serial-consoles"
)

MEASURE_SH = r'''#!/bin/sh
set -u
export LANG=C
U=user
export DISPLAY=:0
echo MARK_START $(cut -d. -f1 /proc/uptime)
i=0
while [ "$i" -lt 90 ]; do
  if su -s /bin/sh -c 'DISPLAY=:0 xset q >/dev/null 2>&1' "$U"; then
    echo X_OK up=$(cut -d. -f1 /proc/uptime); break
  fi
  i=$((i+1)); sleep 2
done
j=0
while [ "$j" -lt 40 ]; do
  if pgrep -u "$U" -f 'ai-assistant' >/dev/null 2>&1; then
    echo ASSISTANT_UP up=$(cut -d. -f1 /proc/uptime); break
  fi
  j=$((j+1)); sleep 1
done
sleep 3
echo '--- processes ---'
ps -u "$U" -o rss=,pid=,args= || true
daemon_kb=$(ps -u "$U" -o rss=,args= | awk 'BEGIN{s=0} /ai-assistant-daemon/ {s+=$1} END{print s+0}')
gui_kb=$(ps -u "$U" -o rss=,args= | awk 'BEGIN{s=0} /ai-assistant/ && !/ai-assistant-daemon/ && !/ai-assistant-toggle/ && !/ai-researchd/ && !/measure/ {s+=$1} END{print s+0}')
echo "AI_ASSISTANT_IDLE_RSS_KB: $daemon_kb"
echo "AI_ASSISTANT_DAEMON_RSS_KB: $daemon_kb"
echo "AI_ASSISTANT_GUI_RSS_KB: $gui_kb"
if systemd-analyze >/tmp/sa.out 2>/tmp/sa.err; then
  echo ANALYZE_OK
  cat /tmp/sa.out
  echo ANALYZE_END
fi
# ライブでは更新タイマーはマスクのまま、ufw は無効のまま
echo "LIVE_APT_DAILY: $(systemctl is-enabled apt-daily.timer 2>/dev/null || true)"
echo "LIVE_UNATTENDED: $(systemctl is-enabled unattended-upgrades.service 2>/dev/null || true)"
echo "LIVE_UFW_ENABLED: $(grep -E ^ENABLED= /etc/ufw/ufw.conf 2>/dev/null || true)"
echo "LIVE_CUPS_SOCKET: $(systemctl is-enabled cups.socket 2>/dev/null || true)"
echo "LIVE_BLUETOOTH: $(systemctl is-enabled bluetooth.service 2>/dev/null || true)"
if su -s /bin/sh -c 'DISPLAY=:0 timeout 5 wmctrl -l' "$U" 2>/dev/null | grep -qiE 'AIアシスタント|AI Assistant'; then
  su -s /bin/sh -c 'DISPLAY=:0 timeout 8 /usr/local/bin/ai-assistant-toggle' "$U" >/dev/null 2>&1 || true
  sleep 0.8
fi
start=$(date +%s.%N)
su -s /bin/sh -c 'DISPLAY=:0 timeout 8 /usr/local/bin/ai-assistant-toggle' "$U" >/dev/null 2>&1 || true
j=0; ok=0
while [ "$j" -lt 80 ]; do
  if su -s /bin/sh -c 'DISPLAY=:0 timeout 5 wmctrl -l' "$U" 2>/dev/null | grep -qiE 'AIアシスタント|AI Assistant'; then ok=1; break; fi
  j=$((j+1)); sleep 0.05
done
end=$(date +%s.%N)
python3 -c "print('HOTKEY_TOGGLE: {:.3f}s ok=$ok'.format(float('$end')-float('$start')))"
echo '--- rule-intent ---'
if su -s /bin/sh -c 'command -v ai-assistant >/dev/null && ai-assistant --help 2>&1 | grep -q bench-intent' "$U"; then
  su -s /bin/sh -c 'ai-assistant --bench-intent' "$U" || true
else
  su -s /bin/sh -c 'cd /usr/lib/ai-linux && PYTHONUNBUFFERED=1 python3 - <<"PY"
import time
from ai_assistant import settings_intent as si, media_intent as mi
texts=["音量を30%にして","この動画をmp4にして","Firefoxを開いて","履歴書を探して","画面全体のスクリーンショットを撮って","ダークモードにして"]
for t in texts:
    a=time.perf_counter(); si.parse_rules(t); mi.parse_rules(t); b=time.perf_counter()
    print("rules %r: %.3fms" % (t, (b-a)*1000))
