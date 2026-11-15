#!/bin/bash
# ISOをQEMUで(ヘッドレス)起動し、QEMUモニタ経由でスクリーンショットを撮る。
#   ./scripts/qemu-boot-test.sh [ISO] [起動待ち秒数=120] [RAM_MB=4096]
# KVM が使えれば自動で使う(なければ TCG で動くが遅い)。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ISO="${1:-$(ls -t "$ROOT"/out/*.iso | head -1)}"
WAIT="${2:-120}"; RAM="${3:-4096}"
ART="$ROOT/artifacts"; mkdir -p "$ART"
SOCK=/tmp/ai-linux-qemu-mon.sock; sudo rm -f "$SOCK" 2>/dev/null || rm -f "$SOCK"
ACCEL=tcg; SUDO=""
if [ -w /dev/kvm ]; then ACCEL=kvm; elif sudo -n test -w /dev/kvm 2>/dev/null; then ACCEL=kvm; SUDO="sudo -n"; fi
ACCEL="${ACCEL_OVERRIDE:-$ACCEL}"
echo "ISO=$ISO accel=$ACCEL ram=${RAM}MB"
$SUDO qemu-system-x86_64 -machine q35,accel=$ACCEL -cpu max -smp ${SMP:-4} -m "$RAM" \
  -cdrom "$ISO" -boot d -vga std -display none \
  -monitor unix:$SOCK,server,nowait -serial file:/tmp/ai-linux-serial.log \
  -netdev user,id=n0 -device virtio-net-pci,netdev=n0 \
  </dev/null >"$ART/qemu.log" 2>&1 &
sleep 2
# sudo 経由の socat がパスワード待ちで止まらないよう -n と timeout を付ける。
# コマンド送信後に stdin を閉じ、待ちは socat の外で行う。
mon() {
  printf '%s\n' "$1" | $SUDO timeout 8 socat -t 5 - UNIX-CONNECT:$SOCK >/dev/null 2>&1 || true
  sleep 0.3
}
shot() { mon "screendump /tmp/ai-linux-shot.ppm"; sleep 1; $SUDO chmod a+r /tmp/ai-linux-shot.ppm; convert /tmp/ai-linux-shot.ppm "$1"; echo "saved $1"; }
sleep 3
$SUDO chmod 666 "$SOCK" 2>/dev/null || true
if [ -n "${BOOT_PARAMS:-}" ]; then   # ブートメニューで Tab を押してカーネル引数を追加 (例: BOOT_PARAMS=ai-linux.memreport)
  mon "sendkey tab"; sleep 1; mon "sendkey spc"
  for ch in $(echo "$BOOT_PARAMS" | sed 's/./& /g'); do
    case "$ch" in -) ch=minus;; .) ch=dot;; esac
    mon "sendkey $ch"
  done
fi
mon "sendkey ret"   # ブートメニューは既定項目で進む
sleep "$WAIT"
shot "$ART/boot.png"
if [ -n "${PRESS_SUPER_SPACE:-}" ]; then
  mon "sendkey meta_l-spc"; sleep 15; shot "$ART/assistant.png"
fi
if [ -n "${IME_TEST_TEXT:-}" ]; then   # Super+J の入力支援ポップアップに(ローマ字で)打ち込んで候補を出す
  mon "sendkey meta_l-j"; sleep 10
  for ch in $(echo "$IME_TEST_TEXT" | sed 's/./& /g'); do mon "sendkey $ch"; done
  mon "sendkey ret"; sleep "${IME_WAIT:-45}"; shot "$ART/ime-assist.png"
fi
if [ -n "${VM_SCRIPT:-}" ]; then   # 操作シナリオ(; 区切り): t:英数字を入力してEnter / w:秒待つ / s:名前でスクリーンショット / ok:確認ダイアログで実行を選ぶ / no:やめる / k:キー
  keyname() { case "$1" in " ") echo spc;; "/") echo slash;; "-") echo minus;; ",") echo comma;; ".") echo dot;; ":") echo shift-semicolon;; "=") echo equal;; "_") echo shift-minus;; [A-Z]) echo "shift-$(echo $1 | tr A-Z a-z)";; *) echo "$1";; esac; }
  IFS=';' read -ra STEPS <<<"$VM_SCRIPT"
  for st in "${STEPS[@]}"; do
    arg="${st#*:}"
    case "$st" in
      t:*) for ((i=0;i<${#arg};i++)); do mon "sendkey $(keyname "${arg:$i:1}")"; done; mon "sendkey ret";;
      w:*) sleep "$arg";;
      s:*) shot "$ART/$arg.png";;
      ok) mon "sendkey tab"; mon "sendkey tab"; mon "sendkey tab"; mon "sendkey ret";;
      no) mon "sendkey ret";;
      k:*) mon "sendkey $arg";;
    esac
  done
fi
[ -n "${KEEP_RUNNING:-}" ] || { $SUDO pkill -f "qemu-system-x86_64.*ai-linux-qemu-mon"; echo "qemu stopped"; }
