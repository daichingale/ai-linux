#!/bin/bash
# v0.9 デュアルブート / 削除 / 隠しメニュー / Secure Boot / 起動時間の QEMU 検証。
export PATH="/usr/sbin:/sbin:/usr/bin:/bin:$PATH"
# 使い方: ./scripts/qemu-v09-verify.sh [ISO]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ISO="${1:-$ROOT/out/ai-linux-amd64.hybrid.iso}"
ART="$ROOT/artifacts"
mkdir -p "$ART"
BOOT=/tmp/v09-boot
WIN_DISK=/tmp/v09-win.img
LNX_DISK=/tmp/v09-linuxonly.img
WIN_VARS=/tmp/v09-win-vars.fd
LNX_VARS=/tmp/v09-lnx-vars.fd
OVMF_CODE=/usr/share/OVMF/OVMF_CODE_4M.fd
OVMF_VARS=/usr/share/OVMF/OVMF_VARS_4M.fd
OVMF_CODE_SB=/usr/share/OVMF/OVMF_CODE_4M.secboot.fd
OVMF_VARS_MS=/usr/share/OVMF/OVMF_VARS_4M.ms.fd
K="$BOOT/vmlinuz"
I="$BOOT/initrd.img"
REPORT="$ART/v09-verify.txt"
: > "$REPORT"
log() { printf '%s\n' "$*" | tee -a "$REPORT"; }

live_append() {
  echo "boot=live components quiet splash loglevel=3 vt.global_cursor_default=0 locales=ja_JP.UTF-8 keyboard-layouts=jp keyboard-model=jp106 timezone=Asia/Tokyo username=user hostname=ai-linux console=ttyS0 console=tty0 systemd.debug-shell=ttyS1 plymouth.ignore-serial-consoles ${1:-}"
}

extract_kernel() {
  mkdir -p "$BOOT"
  xorriso -osirrox on -indev "$ISO" -extract /live/vmlinuz "$K" -extract /live/initrd.img "$I" >/tmp/xorriso-v09.out 2>&1
}

# raw イメージの区画をオフセットでマウントする (max_part=0 のため losetup -P は使えない)
# $1=disk $2=mountpoint $3=filter (vfat|ext4|ntfs) $4=ro|rw
mount_part() {
  local disk="$1" mp="$2" typ="$3" mode="${4:-ro}"
  mkdir -p "$mp"
  local line start end
  line=$(parted -sm "$disk" unit B print | awk -F: -v t="$typ" '
    $5==t || (t=="vfat" && ($5=="fat32" || $5=="vfat")) { print $2, $3; exit }
    t=="ext4" && $5=="ext4" { print $2, $3; exit }
    t=="ntfs" && $5=="ntfs" { print $2, $3; exit }
  ')
  [ -n "$line" ] || return 1
  start=$(echo "$line" | awk '{gsub(/B/,"",$1); print $1}')
  end=$(echo "$line" | awk '{gsub(/B/,"",$2); print $2}')
  local size=$((end - start + 1))
  local opts="loop,offset=${start},sizelimit=${size}"
  [ "$mode" = "ro" ] && opts="${opts},ro"
  # 異常終了したゲストの ext4 は journal が dirty で ro が拒まれることがある
  if [ "$typ" = "ext4" ] && [ "$mode" = "ro" ]; then
    opts="${opts},noload"
  fi
  sudo -n mount -o "$opts" "$disk" "$mp"
}

umount_ok() { sudo -n umount "$1" 2>/dev/null || true; }

hash_tree() {
  local dir="$1"
  ( cd "$dir" && sudo -n find . -type f -print0 | sort -z | xargs -0 sudo -n sha256sum )
}

shot() {
  local mon="$1" dest="$2"
  local dir ppm
  dir=$(mktemp -d /tmp/v09-shotdir-XXXXXX)
  chmod 777 "$dir"
  # QEMU は root で動き、box 所有の空ファイルへは書けない。自分で作らせる。
  ppm="$dir/screen.ppm"
  printf 'screendump %s\n' "$ppm" | sudo -n timeout 8 socat -t 5 - UNIX-CONNECT:"$mon" >/dev/null 2>&1 || true
  sleep 1
  sudo -n chmod a+r "$ppm" 2>/dev/null || true
  if [ -s "$ppm" ]; then
    convert "$ppm" "$dest"
    echo "saved $dest"
  fi
  rm -rf "$dir"
}

# ---- 1. 偽 Windows ディスク ----
esp_offset_of() {
  # GPT 1番区画(ESP)の開始バイト
  parted -sm "$1" unit B print | awk -F: '$1==1 { gsub(/B/,"",$2); print $2; exit }'
}

make_windows_disk() {
  local disk="$1"
  rm -f "$disk"
  # 16GiB スパース。末尾 1MiB は GPT バックアップ用に残す。ホストに vfat カーネルが無いので ESP は mtools で書く。
  truncate -s 16G "$disk"
  parted -s "$disk" mklabel gpt
  parted -s "$disk" mkpart ESP fat32 1MiB 513MiB
  parted -s "$disk" set 1 esp on
  # -1MiB はオプションと誤認されるので -- を付ける
  # 6GiB の NTFS を置き、残りは空き(縮小せず alongside できる)。末尾 1MiB は GPT 用。
  parted -s "$disk" mkpart Windows ntfs 513MiB 6656MiB
  local esp_img
  esp_img=$(mktemp /tmp/v09-esp-XXXX.fat)
  truncate -s 512M "$esp_img"
  mkfs.vfat -F32 -n EFI "$esp_img"
  export MTOOLS_SKIP_CHECK=1
  mmd -i "$esp_img" ::EFI
  mmd -i "$esp_img" ::EFI/Microsoft
  mmd -i "$esp_img" ::EFI/Microsoft/Boot
  mmd -i "$esp_img" ::EFI/BOOT
  printf 'FAKE-WINDOWS-BOOTMGFW-v09\n' > /tmp/v09-bootmgfw.efi
  printf 'unique-microsoft-marker-v09\n' > /tmp/v09-marker.bin
  printf 'WINDOWS-FALLBACK-BOOTX64-v09\n' > /tmp/v09-BOOTX64.EFI
  mcopy -i "$esp_img" /tmp/v09-bootmgfw.efi ::EFI/Microsoft/Boot/bootmgfw.efi
  mcopy -i "$esp_img" /tmp/v09-marker.bin ::EFI/Microsoft/Boot/marker.bin
  mcopy -i "$esp_img" /tmp/v09-BOOTX64.EFI ::EFI/BOOT/BOOTX64.EFI
  dd if="$esp_img" of="$disk" bs=1M seek=1 conv=notrunc status=none
  rm -f "$esp_img"
  local ntfs_off=$((513*1024*1024))
  local ntfs_end=$((6656*1024*1024))
  local ntfs_sz=$((ntfs_end - ntfs_off))
  local l
  l=$(sudo -n losetup -f --show --offset "$ntfs_off" --sizelimit "$ntfs_sz" "$disk")
  sudo -n mkfs.ntfs -F -L Windows -Q "$l"
  sudo -n losetup -d "$l"
  log "created fake Windows disk $disk"
}

snapshot_esp() {
  local disk="$1" tag="$2"
  local out="$ART/v09-esp-${tag}.txt"
  local off tmpd
  off=$(esp_offset_of "$disk")
  [ -n "$off" ] || { log "ESP offset unknown for $tag"; return 1; }
  export MTOOLS_SKIP_CHECK=1
  tmpd=$(mktemp -d /tmp/v09-esphash.XXXX)
  {
    echo "==== ESP $tag (offset=$off) ===="
    mdir -i "${disk}@@${off}" -/ || true
    echo "---- hashes ----"
    if mcopy -i "${disk}@@${off}" ::EFI/Microsoft/Boot/bootmgfw.efi "$tmpd/bootmgfw.efi" 2>/dev/null; then
      sha256sum "$tmpd/bootmgfw.efi" | awk '{print $1 "  bootmgfw.efi"}'
    else
      echo "missing bootmgfw.efi"
    fi
    if mcopy -i "${disk}@@${off}" ::EFI/Microsoft/Boot/marker.bin "$tmpd/marker.bin" 2>/dev/null; then
      sha256sum "$tmpd/marker.bin" | awk '{print $1 "  marker.bin"}'
    else
      echo "missing marker.bin"
    fi
    echo "---- BOOT hash ----"
    if mcopy -i "${disk}@@${off}" ::EFI/BOOT/BOOTX64.EFI "$tmpd/BOOTX64.EFI" 2>/dev/null; then
      sha256sum "$tmpd/BOOTX64.EFI" | awk '{print $1 "  BOOTX64.EFI"}'
    else
      echo "(no EFI/BOOT/BOOTX64.EFI)"
    fi
    echo "---- ai-linux ----"
    if mdir -i "${disk}@@${off}" ::EFI/ai-linux 2>/dev/null; then
      echo "EFI/ai-linux present"
      mdir -i "${disk}@@${off}" -/ ::EFI/ai-linux || true
    else
      echo "(no EFI/ai-linux)"
    fi
    if mdir -i "${disk}@@${off}" ::EFI/AILinux 2>/dev/null; then
      echo "EFI/AILinux present"
    else
      echo "(no EFI/AILinux)"
    fi
  } | tee "$out"
  rm -rf "$tmpd"
}

wait_qemu_log() {
  local pid="$1" slog="$2" pat="$3" timeout="$4"
  local t=0
  while [ "$t" -lt "$timeout" ]; do
    if rg -q "$pat" "$slog" 2>/dev/null; then
      echo "matched '$pat' at t=${t}s"
      return 0
    fi
    if rg -q 'autoinstall: ERROR' "$slog" 2>/dev/null; then
      echo "INSTALL ERROR"
      rg 'autoinstall:' "$slog" | tail -30
      return 2
    fi
    if ! kill -0 "$pid" 2>/dev/null; then
      if rg -q "$pat" "$slog" 2>/dev/null; then return 0; fi
      echo "qemu died before match"
      return 3
    fi
    sleep 5
    t=$((t+5))
    if [ $((t % 60)) -eq 0 ]; then echo "waiting $pat t=${t}s"; tail -3 "$slog" || true; fi
  done
  echo "timeout waiting for $pat"
  tail -40 "$slog"
  return 4
}

stop_qemu() {
  local pid="${1:-}"
  [ -n "$pid" ] || return 0
  sudo -n kill "$pid" 2>/dev/null || true
  local t=0
  while [ "$t" -lt 20 ] && kill -0 "$pid" 2>/dev/null; do
    sleep 1; t=$((t+1))
  done
  sudo -n kill -9 "$pid" 2>/dev/null || true
  wait "$pid" 2>/dev/null || true
}

# ---- alongside install ----
run_alongside_install() {
  extract_kernel
  cp -f "$OVMF_VARS" "$WIN_VARS"
  local slog="$ART/v09-alongside-serial.log"
  local qlog="$ART/qemu-v09-alongside.log"
  local mon=/tmp/v09-alongside.mon
  : > "$slog"
  sudo -n rm -f "$mon"
  local append
  append="$(live_append "ai-linux.autoinstall=/dev/vda ai-linux.autoinstall-mode=alongside ai-linux.autoinstall-poweroff")"
  log "starting alongside install"
  sudo -n qemu-system-x86_64 -machine q35,accel=tcg -cpu qemu64 -smp 4 -m 4096 \
    -drive if=pflash,format=raw,readonly=on,file="$OVMF_CODE" \
    -drive if=pflash,format=raw,file="$WIN_VARS" \
    -kernel "$K" -initrd "$I" -append "$append" \
    -cdrom "$ISO" \
    -drive "file=${WIN_DISK},if=virtio,format=raw,cache=unsafe" \
    -vga std -display none \
    -monitor unix:"$mon",server,nowait \
    -serial file:"$slog" \
    -netdev user,id=n0 -device virtio-net-pci,netdev=n0 \
    </dev/null >"$qlog" 2>&1 &
  local qpid=$!
  if ! wait_qemu_log "$qpid" "$slog" 'autoinstall: INSTALL_OK' 1500; then
    stop_qemu "$qpid"
    return 1
  fi
  local t=0
  while [ "$t" -lt 60 ] && kill -0 "$qpid" 2>/dev/null; do sleep 2; t=$((t+2)); done
  stop_qemu "$qpid"
  log "alongside install finished"
}

# ---- Linux 専用インストール ----
run_linuxonly_install() {
  extract_kernel
  rm -f "$LNX_DISK"
  qemu-img create -f raw "$LNX_DISK" 12G >/dev/null
  cp -f "$OVMF_VARS" "$LNX_VARS"
  local slog="$ART/v09-linuxonly-serial.log"
  local qlog="$ART/qemu-v09-linuxonly.log"
  local mon=/tmp/v09-linuxonly.mon
  : > "$slog"
  sudo -n rm -f "$mon"
  local append
  append="$(live_append "ai-linux.autoinstall=/dev/vda ai-linux.autoinstall-poweroff")"
  log "starting linux-only install"
  sudo -n qemu-system-x86_64 -machine q35,accel=tcg -cpu qemu64 -smp 4 -m 4096 \
    -drive if=pflash,format=raw,readonly=on,file="$OVMF_CODE" \
    -drive if=pflash,format=raw,file="$LNX_VARS" \
    -kernel "$K" -initrd "$I" -append "$append" \
    -cdrom "$ISO" \
    -drive "file=${LNX_DISK},if=virtio,format=raw,cache=unsafe" \
    -vga std -display none \
    -monitor unix:"$mon",server,nowait \
    -serial file:"$slog" \
    -netdev user,id=n0 -device virtio-net-pci,netdev=n0 \
    </dev/null >"$qlog" 2>&1 &
  local qpid=$!
  if ! wait_qemu_log "$qpid" "$slog" 'autoinstall: INSTALL_OK' 1500; then
    stop_qemu "$qpid"
    return 1
  fi
  local t=0
  while [ "$t" -lt 60 ] && kill -0 "$qpid" 2>/dev/null; do sleep 2; t=$((t+2)); done
  stop_qemu "$qpid"
  log "linux-only install finished"
}

# GRUB または隠しメニューの画面を連続撮影
shoot_boot_menu() {
  local disk="$1" vars="$2" prefix="$3" wait_s="${4:-90}"
  local slog="$ART/${prefix}-boot-serial.log"
  local qlog="$ART/qemu-${prefix}-boot.log"
  local mon=/tmp/${prefix}-boot.mon
  : > "$slog"
  sudo -n rm -f "$mon"
  sudo -n qemu-system-x86_64 -machine q35,accel=tcg -cpu qemu64 -smp 4 -m 4096 \
    -drive if=pflash,format=raw,readonly=on,file="$OVMF_CODE" \
    -drive if=pflash,format=raw,file="$vars" \
    -drive "file=${disk},if=virtio,format=raw,cache=unsafe" \
    -vga std -display none \
    -monitor unix:"$mon",server,nowait \
    -serial file:"$slog" \
    -netdev user,id=n0 -device virtio-net-pci,netdev=n0 \
    </dev/null >"$qlog" 2>&1 &
  local qpid=$!
  sleep 3
  sudo -n chmod 666 "$mon" 2>/dev/null || true
  local t=0 n=0
  mkdir -p "$ART/${prefix}-bootshots"
  while [ "$t" -lt "$wait_s" ]; do
    n=$((n+1))
    shot "$mon" "$ART/${prefix}-bootshots/shot-$(printf '%02d' $n).png" || true
    sleep 1
    t=$((t+1))
  done
  # 最後の1枚を代表にコピー(後で目視でメニューらしいものを選ぶ)
  local last
  last=$(ls -1 "$ART/${prefix}-bootshots"/shot-*.png 2>/dev/null | tail -1 || true)
  if [ -n "$last" ]; then cp -f "$last" "$ART/${prefix}-boot-last.png"; fi
  stop_qemu "$qpid"
}

# インストール済みを serial debug で起動し、コマンドを流す
run_on_installed() {
  local disk="$1" vars="$2" guest_sh="$3" slog="$4" outpng="${5:-}"
  # ルートから kernel をオフセット mount で取り出し、-kernel で debug-shell 起動
  local mp
  mp=$(mktemp -d /tmp/v09-root.XXXX)
  if ! mount_part "$disk" "$mp" ext4 ro; then
    log "cannot mount ext4 root for $disk"
    rmdir "$mp" || true
    return 1
  fi
  local kv ver
  kv=$(sudo -n ls "$mp"/boot/vmlinuz-* 2>/dev/null | sort -V | tail -1 || true)
  if [ -z "$kv" ]; then
    umount_ok "$mp"; rmdir "$mp" || true
    log "no vmlinuz on installed root"
    return 1
  fi
  ver=${kv##*/vmlinuz-}
  mkdir -p "$BOOT/installed"
  sudo -n cp -a "$kv" "$mp/boot/initrd.img-$ver" "$BOOT/installed/"
  sudo -n chmod a+r "$BOOT/installed/"*
  local uuid
  # UUID from fstab
  uuid=$(sudo -n awk '/[[:space:]]\/[[:space:]]/ {print $1}' "$mp/etc/fstab" | sed 's/UUID=//' | head -1)
  umount_ok "$mp"
  rmdir "$mp" || true
  local append="root=UUID=$uuid ro console=ttyS0 console=tty0 systemd.debug-shell=ttyS1 quiet splash"
  local mon=/tmp/v09-inst.mon
  local qlog="$ART/qemu-v09-instcmd.log"
  : > "$slog"
  sudo -n rm -f "$mon"
  sudo -n qemu-system-x86_64 -machine q35,accel=tcg -cpu qemu64 -smp 4 -m 4096 \
    -drive if=pflash,format=raw,readonly=on,file="$OVMF_CODE" \
    -drive if=pflash,format=raw,file="$vars" \
    -kernel "$BOOT/installed/vmlinuz-$ver" -initrd "$BOOT/installed/initrd.img-$ver" -append "$append" \
    -drive "file=${disk},if=virtio,format=raw,cache=unsafe" \
    -vga std -display none \
    -monitor unix:"$mon",server,nowait \
    -serial file:"$slog" \
    -serial tcp:127.0.0.1:6579,server,nowait \
    -netdev user,id=n0 -device virtio-net-pci,netdev=n0 \
    </dev/null >"$qlog" 2>&1 &
  local qpid=$!
  sleep 3
  sudo -n chmod 666 "$mon" 2>/dev/null || true
  # debug shell 待ち
  local t=0 ready=0
  while [ "$t" -lt 300 ]; do
    if echo 'echo DEBUG_SHELL_OK' | timeout 3 socat - TCP:127.0.0.1:6579 2>/dev/null | grep -q DEBUG_SHELL_OK; then
      ready=1; break
    fi
    sleep 5
    t=$((t+5))
  done
  if [ "$ready" != 1 ]; then
    log "debug shell not ready"
    tail -30 "$slog" | tee -a "$REPORT"
    if [ -n "$outpng" ]; then shot "$mon" "$outpng" || true; fi
    stop_qemu "$qpid"
    return 1
  fi
  log "debug shell ready at t=${t}s"
  # コマンド実行
  timeout 90 socat - TCP:127.0.0.1:6579 < "$guest_sh" >> "$slog" 2>&1 || true
  sleep 2
  if [ -n "$outpng" ]; then shot "$mon" "$outpng" || true; fi
  stop_qemu "$qpid"
  return 0
}

# ---- main ----
[ -f "$ISO" ] || { echo "ISO not found: $ISO"; exit 1; }
log "ISO=$ISO"
extract_kernel
make_windows_disk "$WIN_DISK"
snapshot_esp "$WIN_DISK" before
cp -f "$ART/v09-esp-before.txt" /tmp/v09-before-saved.txt
# hash だけ抜く
BEFORE_MS=$(awk '/^---- hashes ----/{p=1;next} /^---- /{p=0} p' "$ART/v09-esp-before.txt")
BEFORE_BOOT=$(awk '/^---- BOOT hash ----/{p=1;next} /^---- /{p=0} p' "$ART/v09-esp-before.txt")

run_alongside_install
snapshot_esp "$WIN_DISK" after-install
AFTER_MS=$(awk '/^---- hashes ----/{p=1;next} /^---- /{p=0} p' "$ART/v09-esp-after-install.txt")
AFTER_BOOT=$(awk '/^---- BOOT hash ----/{p=1;next} /^---- /{p=0} p' "$ART/v09-esp-after-install.txt")
if [ "$BEFORE_MS" = "$AFTER_MS" ] && [ -n "$BEFORE_MS" ]; then
  log "PASS: EFI/Microsoft hash unchanged after alongside install"
else
  log "FAIL: EFI/Microsoft hash changed or empty"
  log "BEFORE_MS=$BEFORE_MS"
  log "AFTER_MS=$AFTER_MS"
fi
if [ "$BEFORE_BOOT" = "$AFTER_BOOT" ] && [ -n "$BEFORE_BOOT" ]; then
  log "PASS: EFI/BOOT hash unchanged after alongside install (Windows present)"
else
  log "FAIL: EFI/BOOT hash changed or empty"
fi
if rg -q 'ai-linux' "$ART/v09-esp-after-install.txt"; then
  log "PASS: EFI/ai-linux present after install"
else
  log "FAIL: EFI/ai-linux missing after install"
fi

# ルートと NTFS が共存しているか
{
  echo "==== partitions after alongside ===="
  parted -sm "$WIN_DISK" print
} | tee -a "$REPORT"

log "capturing dual-boot GRUB menu (OVMF+GRUB, up to 90s of shots)"
shoot_boot_menu "$WIN_DISK" "$WIN_VARS" v09-dual 90

# インストール済みで analyze + uninstall preview
cat > /tmp/v09-guest-preview.sh << 'G'
export TERM=dumb
echo MARK_ANALYZE_BEGIN
systemd-analyze || true
systemd-analyze blame | head -25 || true
echo MARK_ANALYZE_END
echo MARK_PREVIEW_BEGIN
ai-linux-uninstall --preview || /usr/lib/ai-linux/uninstall --preview || true
echo MARK_PREVIEW_END
echo MARK_MENU
rg -n "menuentry|submenu|timeout|theme" /boot/grub/grub.cfg | head -40 || true
echo MARK_GRUBD
cat /etc/default/grub.d/zz-ai-linux-dualboot.cfg 2>/dev/null || echo NO_DUAL_CFG
echo MARK_INITRAMFS
cat /etc/initramfs-tools/conf.d/zz-ai-linux-installed.conf 2>/dev/null || echo NO_DEP_CONF
echo GUEST_DONE
G
run_on_installed "$WIN_DISK" "$WIN_VARS" /tmp/v09-guest-preview.sh "$ART/v09-installed-preview-serial.log" "$ART/v09-installed-desktop.png" || log "WARN: installed preview run failed"

# プレビュー本文を画像に
if rg -q 'まだ何も変更していません' "$ART/v09-installed-preview-serial.log"; then
  awk '/MARK_PREVIEW_BEGIN/,/MARK_PREVIEW_END/' "$ART/v09-installed-preview-serial.log" > "$ART/v09-uninstall-preview.txt"
  convert -background '#161921' -fill white -font /usr/share/fonts/truetype/bizud-gothic/BIZUDPGothic-Regular.ttf \
    -pointsize 16 -size 1100x label:@$ART/v09-uninstall-preview.txt "$ART/v09-uninstall-preview.png" || true
  log "PASS: uninstall preview captured"
else
  log "FAIL or untested: uninstall preview text not found in serial"
fi

# analyze を記録
if rg -q 'MARK_ANALYZE_BEGIN' "$ART/v09-installed-preview-serial.log"; then
  awk '/MARK_ANALYZE_BEGIN/,/MARK_ANALYZE_END/' "$ART/v09-installed-preview-serial.log" | tee -a "$REPORT" "$ART/v09-systemd-analyze.txt"
fi

# 削除を実行
cat > /tmp/v09-guest-uninstall.sh << 'G'
export TERM=dumb
AI_LINUX_UNINSTALL_CONFIRM=削除する /usr/lib/ai-linux/uninstall --apply --i-understand
echo MARK_UNINSTALL_DONE
G
run_on_installed "$WIN_DISK" "$WIN_VARS" /tmp/v09-guest-uninstall.sh "$ART/v09-uninstall-apply-serial.log" || log "WARN: uninstall apply run failed"
snapshot_esp "$WIN_DISK" after-uninstall
UN_MS=$(awk '/^---- hashes ----/{p=1;next} /^---- /{p=0} p' "$ART/v09-esp-after-uninstall.txt")
UN_BOOT=$(awk '/^---- BOOT hash ----/{p=1;next} /^---- /{p=0} p' "$ART/v09-esp-after-uninstall.txt")
if [ "$BEFORE_MS" = "$UN_MS" ] && [ -n "$BEFORE_MS" ]; then
  log "PASS: EFI/Microsoft hash unchanged after uninstall"
else
  log "FAIL: EFI/Microsoft hash changed after uninstall"
fi
if [ "$BEFORE_BOOT" = "$UN_BOOT" ] && [ -n "$BEFORE_BOOT" ]; then
  log "PASS: EFI/BOOT hash unchanged after uninstall"
else
  log "FAIL: EFI/BOOT hash changed after uninstall"
fi
if rg -q '(no EFI/ai-linux)' "$ART/v09-esp-after-uninstall.txt"; then
  log "PASS: EFI/ai-linux removed by uninstall"
else
  log "FAIL: EFI/ai-linux still present after uninstall"
fi

# Linux 専用
run_linuxonly_install
snapshot_esp "$LNX_DISK" linuxonly
if rg -q 'BOOTX64|BOOT/grub.cfg|ai-linux' "$ART/v09-esp-linuxonly.txt"; then
  log "linux-only ESP contents recorded (fallback expected)"
fi
# hidden menu: /etc/default/grub.d should NOT have dualboot
mp=$(mktemp -d /tmp/v09-root.XXXX)
if mount_part "$LNX_DISK" "$mp" ext4 ro; then
  if sudo -n test -f "$mp/etc/default/grub.d/zz-ai-linux-dualboot.cfg"; then
    log "FAIL: linux-only has dualboot cfg"
  else
    log "PASS: linux-only has no dualboot cfg (hidden menu)"
  fi
  if sudo -n grep -q 'GRUB_TIMEOUT=0' "$mp/etc/default/grub.d/ai-linux.cfg"; then
    log "PASS: linux-only keeps GRUB_TIMEOUT=0"
  fi
  if sudo -n grep -q 'MODULES=dep' "$mp/etc/initramfs-tools/conf.d/zz-ai-linux-installed.conf"; then
    log "PASS: installed MODULES=dep written"
  else
    log "FAIL: MODULES=dep missing on installed system"
  fi
  umount_ok "$mp"
fi
rmdir "$mp" || true
log "capturing linux-only boot (hidden menu)"
shoot_boot_menu "$LNX_DISK" "$LNX_VARS" v09-linuxonly 75

# Secure Boot live (MS keys) — 起動できるかの経路確認
log "Secure Boot live boot (screenshot only; desktop may or may not appear under TCG)"
slog="$ART/v09-secboot-live-serial.log"
qlog="$ART/qemu-v09-secboot-live.log"
mon=/tmp/v09-secboot.mon
SB_VARS=/tmp/v09-sb-vars.fd
: > "$slog"
cp -f "$OVMF_VARS_MS" "$SB_VARS"
sudo -n rm -f "$mon"
sudo -n qemu-system-x86_64 -machine q35,accel=tcg -cpu qemu64 -smp 4 -m 4096 \
  -drive if=pflash,format=raw,readonly=on,file="$OVMF_CODE_SB" \
  -drive if=pflash,format=raw,file="$SB_VARS" \
  -cdrom "$ISO" -boot d -vga std -display none \
  -monitor unix:"$mon",server,nowait \
  -serial file:"$slog" \
  -netdev user,id=n0 -device virtio-net-pci,netdev=n0 \
  </dev/null >"$qlog" 2>&1 &
qpid=$!
sleep 3
sudo -n chmod 666 "$mon" 2>/dev/null || true
sleep 120
shot "$mon" "$ART/v09-secboot-live.png" || true
stop_qemu "$qpid"
log "secboot-live screenshot: $ART/v09-secboot-live.png"

log "verification script done. see $REPORT"
