#!/bin/bash
# v1.0 インストール済みの起動時間とアイドルメモリ(v0.9 と同じ条件: QEMU TCG qemu64 4GB/4CPU、OVMF、
# インストール済みの kernel/initrd を -kernel で渡す。GRUB の 3 秒は含まない)。
# 使い方: ./scripts/qemu-v10-installed.sh [ISO]   (--boot-only でインストールを飛ばす)
export PATH="/usr/sbin:/sbin:/usr/bin:/bin:$PATH"
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ISO="${ISO:-$ROOT/out/ai-linux-amd64.hybrid.iso}"
ART="$ROOT/artifacts"; mkdir -p "$ART"
TAG="${TAG:-v10}"; B="${B:-/tmp/$TAG-inst}"; mkdir -p "$B"
DISK=$B/disk.img VARS=$B/vars.fd
OVMF_CODE=/usr/share/OVMF/OVMF_CODE_4M.fd OVMF_VARS=/usr/share/OVMF/OVMF_VARS_4M.fd
REPORT="$ART/$TAG-installed.txt"
log() { printf '%s\n' "$*" | tee -a "$REPORT"; }
APPEND_LIVE="boot=live components quiet splash loglevel=3 locales=ja_JP.UTF-8 keyboard-layouts=jp keyboard-model=jp106 timezone=Asia/Tokyo username=user hostname=ai-linux console=ttyS0 console=tty0 ai-linux.autoinstall=/dev/vda ai-linux.autoinstall-poweroff"
stopq() { sudo -n kill "$1" 2>/dev/null; for _ in $(seq 20); do kill -0 "$1" 2>/dev/null || break; sleep 1; done; sudo -n kill -9 "$1" 2>/dev/null; wait "$1" 2>/dev/null; }

if [ "${1:-}" != "--boot-only" ]; then
  : > "$REPORT"
  xorriso -osirrox on -indev "$ISO" -extract /live/vmlinuz $B/vmlinuz -extract /live/initrd.img $B/initrd.img >/dev/null 2>&1
  rm -f "$DISK"; qemu-img create -f raw "$DISK" 20G >/dev/null; cp -f "$OVMF_VARS" "$VARS"
  slog="$ART/$TAG-install-serial.log"; : > "$slog"
  log "install start $(date '+%F %T %Z')"
  sudo -n qemu-system-x86_64 -machine q35,accel=tcg -cpu qemu64 -smp 4 -m 4096 \
    -drive if=pflash,format=raw,readonly=on,file=$OVMF_CODE -drive if=pflash,format=raw,file=$VARS \
    -kernel $B/vmlinuz -initrd $B/initrd.img -append "$APPEND_LIVE" -cdrom "$ISO" \
    -drive file=$DISK,if=virtio,format=raw,cache=unsafe -vga std -display none -serial file:$slog \
    -netdev user,id=n0 -device virtio-net-pci,netdev=n0 </dev/null >$B/qemu-install.log 2>&1 &
  q=$!; t=0; ok=0
  while [ $t -lt 3000 ]; do
    rg -q 'autoinstall: INSTALL_OK' $slog && { ok=1; break; }
    rg -q 'autoinstall: ERROR' $slog && break
    kill -0 $q 2>/dev/null || break
    sleep 10; t=$((t+10))
  done
  for _ in $(seq 30); do kill -0 $q 2>/dev/null || break; sleep 2; done; stopq $q
  log "install ok=$ok t=${t}s"; rg 'autoinstall:' $slog | tail -5 | tee -a "$REPORT"
  [ $ok = 1 ] || exit 1
  [ -n "${INSTALL_ONLY:-}" ] && exit 0
fi

# ルートから kernel/initrd を取り出す
off=$(parted -sm $DISK unit B print | awk -F: '$5=="ext4"{gsub(/B/,"",$2); gsub(/B/,"",$3); print $2" "$3; exit}')
st=${off% *}; en=${off#* }; mp=$(mktemp -d)
sudo -n mount -o loop,ro,noload,offset=$st,sizelimit=$((en-st+1)) $DISK $mp || exit 1
kv=$(sudo -n ls $mp/boot/vmlinuz-* | sort -V | tail -1); ver=${kv##*/vmlinuz-}
sudo -n cp $kv $mp/boot/initrd.img-$ver $B/; sudo -n chmod a+r $B/*-$ver
uuid=$(sudo -n awk '$2=="/"{print $1}' $mp/etc/fstab | sed 's/UUID=//' | head -1)
sudo -n du -sh $mp 2>/dev/null | tee -a "$REPORT"
sudo -n umount $mp; rmdir $mp
for run in 1 2; do
  slog="$ART/v10-installed-boot$run-serial.log"; : > "$slog"
  sudo -n qemu-system-x86_64 -machine q35,accel=tcg -cpu qemu64 -smp 4 -m 4096 \
    -drive if=pflash,format=raw,readonly=on,file=$OVMF_CODE -drive if=pflash,format=raw,file=$VARS \
    -kernel $B/vmlinuz-$ver -initrd $B/initrd.img-$ver -append "root=UUID=$uuid ro console=ttyS0 console=tty0 systemd.debug-shell=ttyS1 quiet splash" \
    -drive file=$DISK,if=virtio,format=raw,cache=unsafe -vga std -display none -serial file:$slog -serial tcp:127.0.0.1:6589,server,nowait \
    -qmp unix:$B/qmp.sock,server,nowait -netdev user,id=n0 -device virtio-net-pci,netdev=n0 </dev/null >$B/qemu-boot.log 2>&1 &
  q=$!; sleep 3; t=0
  while [ $t -lt 300 ]; do { echo; sleep 1; echo 'echo DSH_$((40+2))'; sleep 4; } | timeout 8 socat - TCP:127.0.0.1:6589 2>/dev/null | grep -q DSH_42 && break; sleep 5; t=$((t+5)); done
  out=$({ printf '%s\n' 'while systemctl is-system-running 2>/dev/null | grep -q starting; do sleep 2; done; systemd-analyze; systemd-analyze blame | head -8; sleep 60; echo IDLE; free -m; ps -eo rss=,comm= --sort=-rss | head -12; echo DONE_$((1+1))_MARK'; sleep 240; } | timeout 240 socat - TCP:127.0.0.1:6589 2>&1 | sed 's/\x1b\[[0-9;?]*[a-zA-Z]//g' | sed -n '/^Startup finished/,/^DONE_2_MARK/p' | sed '/DONE_2_MARK/q')
  log "---- installed boot run $run ----"; log "$out"
  if [ $run = 1 ]; then
    sudo -n chmod 666 $B/qmp.sock
    printf '{"execute":"qmp_capabilities"}\n{"execute":"screendump","arguments":{"filename":"%s"}}\n' $B/desk.ppm | timeout 5 socat - UNIX-CONNECT:$B/qmp.sock >/dev/null
    sleep 1; sudo -n chmod a+r $B/desk.ppm; convert $B/desk.ppm "$ART/v10-installed-desktop.png" 2>/dev/null && log "shot v10-installed-desktop.png"
  fi
  stopq $q
done
