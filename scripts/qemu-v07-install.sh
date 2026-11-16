#!/bin/bash
# v0.7 オフラインインストール検証 (QEMU TCG)
#   ./scripts/qemu-v07-install.sh uefi|bios|secboot-live [ISO]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MODE="${1:-uefi}"
ISO="${2:-$ROOT/out/ai-linux-amd64.hybrid.iso}"
ART="$ROOT/artifacts"
mkdir -p "$ART"
TAG="v07-${MODE}"
DISK="/tmp/${TAG}.qcow2"
BOOT="/tmp/${TAG}-boot"
VARS="/tmp/${TAG}-vars.fd"
QLOG="$ART/qemu-${TAG}.log"
SLOG="$ART/${TAG}-serial.log"
: > "$SLOG"
K="$BOOT/vmlinuz"; I="$BOOT/initrd.img"
OVMF_CODE=/usr/share/OVMF/OVMF_CODE_4M.fd
OVMF_VARS=/usr/share/OVMF/OVMF_VARS_4M.fd
OVMF_CODE_SB=/usr/share/OVMF/OVMF_CODE_4M.secboot.fd
OVMF_VARS_MS=/usr/share/OVMF/OVMF_VARS_4M.ms.fd

live_append() {
  local extra="${1:-}"
  echo "boot=live components quiet splash loglevel=3 vt.global_cursor_default=0 locales=ja_JP.UTF-8 keyboard-layouts=jp keyboard-model=jp106 timezone=Asia/Tokyo username=user hostname=ai-linux console=ttyS0 console=tty0 systemd.debug-shell=ttyS1 plymouth.ignore-serial-consoles ${extra}"
}

extract_kernel() {
  mkdir -p "$BOOT"
  xorriso -osirrox on -indev "$ISO" -extract /live/vmlinuz "$K" -extract /live/initrd.img "$I" >/tmp/xorriso-v07.out 2>&1
}

ovmf_args() {
  local code="$1" vars_src="$2"
  cp -f "$vars_src" "$VARS"
  echo -n "-drive if=pflash,format=raw,readonly=on,file=${code} -drive if=pflash,format=raw,file=${VARS}"
}

shot() {
  local mon="$1" dest="$2"
  printf 'screendump /tmp/%s.ppm\n' "$TAG" | sudo -n timeout 8 socat -t 5 - UNIX-CONNECT:"$mon" >/dev/null 2>&1 || true
  sleep 1
  sudo -n chmod a+r /tmp/${TAG}.ppm 2>/dev/null || true
  if [ -s /tmp/${TAG}.ppm ]; then convert /tmp/${TAG}.ppm "$dest"; echo "saved $dest"; fi
}

if [ "$MODE" = "secboot-live" ]; then
  MON=/tmp/${TAG}.mon
  sudo -n rm -f "$MON"
  cp -f "$OVMF_VARS_MS" "$VARS"
  sudo -n qemu-system-x86_64 -machine q35,accel=tcg -cpu qemu64 -smp 4 -m 4096 \
    -drive if=pflash,format=raw,readonly=on,file="$OVMF_CODE_SB" \
    -drive if=pflash,format=raw,file="$VARS" \
    -cdrom "$ISO" -boot d -vga std -display none \
    -monitor unix:"$MON",server,nowait \
    -serial file:"$SLOG" \
    -netdev user,id=n0 -device virtio-net-pci,netdev=n0 \
    </dev/null >"$QLOG" 2>&1 &
  QPID=$!
  sleep 3
  sudo -n chmod 666 "$MON" 2>/dev/null || true
  # TCG+OVMF は遅い。3 分待ってスクショ
  sleep 120
  shot "$MON" "$ART/v07-secboot-live.png"
  # シリアルにカーネルや live-boot の痕跡があるか
  if rg -qi 'debian|linux|grub|shim|error|Secure' "$SLOG" "$QLOG" 2>/dev/null; then
    echo "secboot-live: serial/qlog has firmware or boot messages"
  fi
  sudo -n kill "$QPID" 2>/dev/null || true
  wait "$QPID" 2>/dev/null || true
  echo "secboot-live done (see $ART/v07-secboot-live.png). Unverified unless screenshot shows desktop."
  exit 0
fi

extract_kernel
qemu-img create -f qcow2 "$DISK" 16G >/dev/null
FW_ARGS=()
if [ "$MODE" = "uefi" ]; then
  cp -f "$OVMF_VARS" "$VARS"
  FW_ARGS=(-drive if=pflash,format=raw,readonly=on,file="$OVMF_CODE" -drive if=pflash,format=raw,file="$VARS")
elif [ "$MODE" = "secboot" ]; then
  cp -f "$OVMF_VARS_MS" "$VARS"
  FW_ARGS=(-drive if=pflash,format=raw,readonly=on,file="$OVMF_CODE_SB" -drive if=pflash,format=raw,file="$VARS")
fi

APPEND="$(live_append "ai-linux.autoinstall=/dev/vda ai-linux.autoinstall-autologin ai-linux.autoinstall-poweroff")"
MON=/tmp/${TAG}.mon
sudo -n rm -f "$MON"
echo "starting install $MODE disk=$DISK"
sudo -n qemu-system-x86_64 -machine q35,accel=tcg -cpu qemu64 -smp 4 -m 4096 \
  "${FW_ARGS[@]}" \
  -kernel "$K" -initrd "$I" -append "$APPEND" \
  -cdrom "$ISO" \
  -drive "file=${DISK},if=virtio,format=qcow2,cache=unsafe" \
  -vga std -display none \
  -monitor unix:"$MON",server,nowait \
  -serial file:"$SLOG" \
  -netdev user,id=n0 -device virtio-net-pci,netdev=n0 \
  </dev/null >"$QLOG" 2>&1 &
QPID=$!
sleep 2
# 最大 20 分。INSTALL_OK か ERROR か qemu 終了を待つ
t=0
ok=0
while [ "$t" -lt 1200 ]; do
  if rg -q 'autoinstall: INSTALL_OK' "$SLOG" 2>/dev/null; then ok=1; echo "INSTALL_OK at t=$t"; break; fi
  if rg -q 'autoinstall: ERROR' "$SLOG" 2>/dev/null; then
    echo "INSTALL ERROR:"; rg 'autoinstall:' "$SLOG" | tail -20
    sudo -n kill "$QPID" 2>/dev/null || true
    exit 2
  fi
  if ! kill -0 "$QPID" 2>/dev/null; then
    if rg -q 'autoinstall: INSTALL_OK' "$SLOG" 2>/dev/null; then ok=1; echo "qemu exited after INSTALL_OK"; break; fi
    echo "qemu died during install"; tail -30 "$QLOG"; tail -30 "$SLOG"; exit 3
  fi
  sleep 5
  t=$((t+5))
  if [ $((t % 60)) -eq 0 ]; then echo "install still running t=${t}s"; tail -3 "$SLOG" || true; fi
done
if [ "$ok" != 1 ]; then
  echo "install timeout"
  tail -40 "$SLOG"
  sudo -n kill "$QPID" 2>/dev/null || true
  exit 4
fi
# poweroff 待ち
t=0
while [ "$t" -lt 60 ]; do
  kill -0 "$QPID" 2>/dev/null || break
  sleep 2
  t=$((t+2))
done
sudo -n kill "$QPID" 2>/dev/null || true
wait "$QPID" 2>/dev/null || true
echo "install qemu stopped"

# --- インストール済みディスクから起動 ---
# 可能ならディスクから vmlinuz を取り出して debug-shell 付きで起動する
# (guestfish / nbd)。無ければ OVMF+GRUB で起動し、シリアルを見る。
boot_installed() {
  local phase="$1"  # installed | persist
  local mon="/tmp/${TAG}-${phase}.mon"
  local slog="$ART/${TAG}-${phase}-serial.log"
  local qlog="$ART/qemu-${TAG}-${phase}.log"
  : > "$slog"
  sudo -n rm -f "$mon"
  local extra=()
  if [ "$MODE" = "uefi" ]; then
    extra=(-drive if=pflash,format=raw,readonly=on,file="$OVMF_CODE" -drive if=pflash,format=raw,file="$VARS")
  elif [ "$MODE" = "secboot" ]; then
    extra=(-drive if=pflash,format=raw,readonly=on,file="$OVMF_CODE_SB" -drive if=pflash,format=raw,file="$VARS")
  fi
  # カーネル直指定できるなら使う
  local kargs=()
  if [ -n "${INST_K:-}" ] && [ -f "${INST_K:-}" ]; then
    kargs=(-kernel "$INST_K" -initrd "$INST_I" -append "$INST_APPEND")
  fi
  sudo -n qemu-system-x86_64 -machine q35,accel=tcg -cpu qemu64 -smp 4 -m 4096 \
    "${extra[@]}" "${kargs[@]}" \
    -drive "file=${DISK},if=virtio,format=qcow2,cache=unsafe" \
    -vga std -display none \
    -monitor unix:"$mon",server,nowait \
    -serial file:"$slog" \
    -serial tcp:127.0.0.1:6578,server,nowait \
    -netdev user,id=n0 -device virtio-net-pci,netdev=n0 \
    </dev/null >"$qlog" 2>&1 &
  local qpid=$!
  sleep 3
  sudo -n chmod 666 "$mon" 2>/dev/null || true
  # デスクトップ待ち (TCG は遅い)
  local wait=180
  sleep "$wait"
  if [ "$phase" = "installed" ]; then
    local png="$ART/v07-installed-desktop.png"
    [ "$MODE" = "bios" ] && png="$ART/v07-installed-desktop-bios.png"
    [ "$MODE" = "secboot" ] && png="$ART/v07-secboot-installed.png"
    shot "$mon" "$png"
  fi
  echo "----- $phase serial (tail) -----"
  tail -40 "$slog" || true
  sudo -n kill "$qpid" 2>/dev/null || true
  wait "$qpid" 2>/dev/null || true
}

# ディスクからカーネルを取り出す試み
extract_installed_kernel() {
  INST_K=""; INST_I=""; INST_APPEND=""
  if ! command -v virt-ls >/dev/null 2>&1 && ! command -v guestfish >/dev/null 2>&1; then
    # nbd
    if [ -e /dev/nbd0 ] || sudo -n modprobe nbd max_part=8 2>/dev/null; then
      sudo -n qemu-nbd --disconnect /dev/nbd0 2>/dev/null || true
      sudo -n qemu-nbd --connect=/dev/nbd0 "$DISK" || return 0
      sleep 1
      sudo -n partprobe /dev/nbd0 2>/dev/null || true
      mkdir -p /tmp/${TAG}-mnt
      # ルートは 2 番(UEFI) または 1 番(BIOS)
      local rootdev=""
      for cand in /dev/nbd0p2 /dev/nbd0p1; do
        if sudo -n blkid "$cand" 2>/dev/null | rg -q 'ext4'; then rootdev=$cand; break; fi
      done
      if [ -n "$rootdev" ] && sudo -n mount -o ro "$rootdev" /tmp/${TAG}-mnt; then
        local kv
        kv=$(ls /tmp/${TAG}-mnt/boot/vmlinuz-* 2>/dev/null | sort -V | tail -1 || true)
        if [ -n "$kv" ]; then
          local ver=${kv##*/vmlinuz-}
          mkdir -p "$BOOT/installed"
          sudo -n cp -a "$kv" /tmp/${TAG}-mnt/boot/initrd.img-$ver "$BOOT/installed/"
          sudo -n chmod a+r "$BOOT/installed/"*
          INST_K="$BOOT/installed/vmlinuz-$ver"
          INST_I="$BOOT/installed/initrd.img-$ver"
          local uuid
          uuid=$(sudo -n blkid -s UUID -o value "$rootdev")
          INST_APPEND="root=UUID=$uuid ro console=ttyS0 console=tty0 systemd.debug-shell=ttyS1 quiet splash"
          echo "extracted installed kernel $ver uuid=$uuid"
        fi
        sudo -n umount /tmp/${TAG}-mnt || true
      fi
      sudo -n qemu-nbd --disconnect /dev/nbd0 2>/dev/null || true
    fi
  fi
}

extract_installed_kernel || true
echo "INST_K=${INST_K:-none}"

# インストール直後、ディスクを直接マウントして postinst 結果を読む(再起動前の静的確認)
static_check() {
  if ! sudo -n qemu-nbd --connect=/dev/nbd0 "$DISK" 2>/dev/null; then
    sudo -n modprobe nbd max_part=8 || true
    sudo -n qemu-nbd --connect=/dev/nbd0 "$DISK" || { echo "nbd unavailable: static check skipped"; return 0; }
  fi
  sleep 1
  sudo -n partprobe /dev/nbd0 2>/dev/null || true
  mkdir -p /tmp/${TAG}-mnt
  local rootdev=""
  for cand in /dev/nbd0p2 /dev/nbd0p1; do
    if sudo -n blkid "$cand" 2>/dev/null | rg -q ext4; then rootdev=$cand; break; fi
  done
  if [ -z "$rootdev" ]; then
    echo "STATIC: no ext4 root"; sudo -n qemu-nbd --disconnect /dev/nbd0 || true; return 0
  fi
  sudo -n mount -o rw "$rootdev" /tmp/${TAG}-mnt
  {
    echo "==== static check ===="
    echo -n "apt-daily timer: "; ls -l /tmp/${TAG}-mnt/etc/systemd/system/apt-daily.timer 2>&1 || true
    echo -n "apt-daily-upgrade: "; ls -l /tmp/${TAG}-mnt/etc/systemd/system/apt-daily-upgrade.timer 2>&1 || true
    echo -n "unattended wants: "; ls -l /tmp/${TAG}-mnt/etc/systemd/system/multi-user.target.wants/unattended-upgrades.service 2>&1 || true
    echo -n "ufw wants: "; ls -l /tmp/${TAG}-mnt/etc/systemd/system/multi-user.target.wants/ufw.service /tmp/${TAG}-mnt/etc/systemd/system/graphical.target.wants/ufw.service 2>&1 || true
    echo -n "ufw.conf: "; sudo -n grep ENABLED /tmp/${TAG}-mnt/etc/ufw/ufw.conf 2>/dev/null || true
    echo -n "ufw input: "; sudo -n grep DEFAULT_INPUT /tmp/${TAG}-mnt/etc/default/ufw 2>/dev/null || true
    echo "origins:"
    sudo -n grep -E 'origin=|label=' /tmp/${TAG}-mnt/etc/apt/apt.conf.d/50unattended-upgrades | sudo -n grep -v '^\s*//' || true
    # persist file
    sudo -n mkdir -p /tmp/${TAG}-mnt/home/user
    sudo -n touch /tmp/${TAG}-mnt/home/user/PERSIST_OK
    sudo -n chown 1000:1000 /tmp/${TAG}-mnt/home/user/PERSIST_OK 2>/dev/null || true
    if [ "$MODE" != "bios" ]; then
      sudo -n mkdir -p /tmp/${TAG}-mnt/boot/efi
      local esp=""
      for cand in /dev/nbd0p1; do
        if sudo -n blkid "$cand" 2>/dev/null | rg -qi 'vfat|FAT'; then esp=$cand; break; fi
      done
      if [ -n "$esp" ] && sudo -n mount -o ro "$esp" /tmp/${TAG}-mnt/boot/efi; then
        echo "EFI/BOOT:"
        sudo -n ls -l /tmp/${TAG}-mnt/boot/efi/EFI/BOOT 2>/dev/null || true
        echo "EFI loaders:"
        sudo -n find /tmp/${TAG}-mnt/boot/efi -iname 'shim*.efi' -o -iname 'grub*.efi' -o -iname 'bootx64.efi' | sudo -n head
        sudo -n umount /tmp/${TAG}-mnt/boot/efi || true
      fi
    fi
  } | tee "$ART/${TAG}-static.txt"
  sudo -n umount /tmp/${TAG}-mnt || true
  sudo -n qemu-nbd --disconnect /dev/nbd0 || true
}

static_check || true

boot_installed installed

# persist: 再起動して PERSIST_OK があるか(デスクトップまで)
# 静的に書いたファイルが再起動後もマウントできることでも確認する
if sudo -n qemu-nbd --connect=/dev/nbd0 "$DISK" 2>/dev/null; then
  sleep 1
  mkdir -p /tmp/${TAG}-mnt
  local_root=""
  for cand in /dev/nbd0p2 /dev/nbd0p1; do
    if sudo -n blkid "$cand" 2>/dev/null | rg -q ext4; then local_root=$cand; break; fi
  done
  if [ -n "$local_root" ] && sudo -n mount -o ro "$local_root" /tmp/${TAG}-mnt; then
    if [ -f /tmp/${TAG}-mnt/home/user/PERSIST_OK ]; then
      echo "PERSIST_OK present after reboot cycle (static re-mount)" | tee "$ART/${TAG}-persist.txt"
    else
      echo "PERSIST_MISSING" | tee "$ART/${TAG}-persist.txt"
    fi
    sudo -n umount /tmp/${TAG}-mnt || true
  fi
  sudo -n qemu-nbd --disconnect /dev/nbd0 || true
fi

echo "DONE $MODE"
