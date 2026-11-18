#!/bin/sh
# カーネル引数 ai-linux.autoinstall=/dev/vdX で、ライブからそのディスクへ無人インストールする。
# Calamares と同じ展開元(squashfs)・同じ bootloader-config / grub-install ラッパ / postinst を使う。
# GUI の Calamares をクリックする代わりの検証・自動構築用。
set -eu

log() {
  printf 'autoinstall: %s\n' "$*"
  printf 'autoinstall: %s\n' "$*" >> /dev/ttyS0 2>/dev/null || true
  printf 'autoinstall: %s\n' "$*" >> /run/ai-linux-autoinstall.log 2>/dev/null || true
}

die() { trap - EXIT; log "ERROR: $*"; exit 1; }
# parted などが set -e で落ちてもシリアルに残す
trap 'rc=$?; trap - EXIT; [ "$rc" -eq 0 ] || { log "ERROR: autoinstall aborted (exit $rc)"; exit "$rc"; }' EXIT

# 既にインストール済みのルートから呼ばれたら何もしない
if ! grep -qw boot=live /proc/cmdline 2>/dev/null; then
  log "not a live boot, skipping"
  exit 0
fi

DEV=""
AUTOLOGIN=1  # 既定オン。ai-linux.autoinstall-no-autologin でオフ
MODE="erase"  # erase=ディスク全体を使い切る(従来)。alongside=既存 Windows を残して空きへ入れる
ALLOW_SHRINK=0
for tok in $(cat /proc/cmdline); do
  case "$tok" in
    ai-linux.autoinstall=*) DEV="${tok#ai-linux.autoinstall=}" ;;
    ai-linux.autoinstall-autologin) AUTOLOGIN=1 ;;
    ai-linux.autoinstall-mode=*) MODE="${tok#ai-linux.autoinstall-mode=}" ;;
    ai-linux.autoinstall-shrink) ALLOW_SHRINK=1 ;;
  esac
done
case "$MODE" in
  erase|alongside) ;;
  *) die "invalid autoinstall mode: $MODE" ;;
esac
[ -n "$DEV" ] || die "ai-linux.autoinstall=DEVICE is required"
# 安全: ループやライブメディア自身は拒否
case "$DEV" in
  /dev/loop*|/dev/sr*|/dev/cdrom*|/dev/mapper/*) die "refusing device $DEV" ;;
esac
# 指定が UUID や パーティションなら落とす
echo "$DEV" | grep -qE '^/dev/[a-zA-Z0-9]+$' || die "invalid device $DEV"

# ライブ中のルートデバイスと一致したら拒否
live_src=$(findmnt -n -o SOURCE / 2>/dev/null || true)
echo "$live_src" | grep -q "^${DEV}" && die "device $DEV is the live root"

i=0
while [ "$i" -lt 60 ]; do
  [ -b "$DEV" ] && break
  i=$((i+1)); sleep 1
done
[ -b "$DEV" ] || die "device $DEV not found"

SQUASH=""
for s in /run/live/medium/live/filesystem.squashfs \
         /lib/live/mount/medium/live/filesystem.squashfs \
         /run/initramfs/live/live/filesystem.squashfs; do
  [ -f "$s" ] && { SQUASH="$s"; break; }
done
[ -n "$SQUASH" ] || die "filesystem.squashfs not found"

log "installing to $DEV from $SQUASH (efi=$( [ -d /sys/firmware/efi ] && echo yes || echo no ))"

# パーティション名(vda->vda1, nvme0n1->nvme0n1p1, sda->sda1)
p() {
  case "$DEV" in
    *nvme*n*|*mmcblk*|*loop*) echo "${DEV}p$1" ;;
    *) echo "${DEV}$1" ;;
  esac
}


# 対象ディスク上のマウントを外す。ライブのデスクトップが NTFS を再マウントすると shrink が止まる。
umount_target_disk() {
  systemctl stop udisks2.service 2>/dev/null || true
  n=0
  while [ "$n" -lt 8 ]; do
    if command -v findmnt >/dev/null 2>&1; then
      findmnt -nro TARGET,SOURCE 2>/dev/null | while read -r tgt src; do
        case "$src" in
          "$DEV"|"$DEV"*) umount "$tgt" 2>/dev/null || umount -l "$tgt" 2>/dev/null || true ;;
        esac
      done
    fi
    umount ${DEV}* 2>/dev/null || true
    if command -v findmnt >/dev/null 2>&1 && findmnt -nro SOURCE 2>/dev/null | grep -q "^${DEV}"; then
      n=$((n+1))
      sleep 1
      continue
    fi
    return 0
  done
  log "warning: some mounts on $DEV may still be present"
}

umount_target_disk

EFI=0
[ -d /sys/firmware/efi ] && EFI=1

# shellcheck source=esp-lib.sh
. /usr/lib/ai-linux/esp-lib.sh

if [ "$MODE" = "alongside" ]; then
  [ "$EFI" = 1 ] || die "alongside mode requires UEFI"
  if ai_linux_disk_has_bitlocker "$DEV"; then
    die "BitLocker-like partition detected on $DEV; refuse to shrink or install alongside (decrypt in Windows first)"
  fi
  # 既存の GPT / ESP / Windows を残し、空き領域へ root を作る。ESP はフォーマットしない。
  partprobe "$DEV" || true
  sleep 1
  # 既存 ESP を探す(esp フラグ、または FAT で EFI/Microsoft があるもの)
  ESP=""
  for cand in "$(p 1)" "$(p 2)" "$(p 3)" "$(p 4)" "$(p 5)" "$(p 6)"; do
    [ -b "$cand" ] || continue
    typ=$(blkid -s TYPE -o value "$cand" 2>/dev/null || true)
    ptype=$(lsblk -no PARTTYPE "$cand" 2>/dev/null || true)
    # EFI System Partition GUID
    case "$ptype" in
      c12a7328-f81f-11d2-ba4b-00a0c93ec93b|C12A7328-F81F-11D2-BA4B-00A0C93EC93B)
        ESP="$cand"
        break
        ;;
    esac
    if [ "$typ" = "vfat" ]; then
      mp=$(mktemp -d /tmp/ai-esp.XXXXXX)
      if mount -o ro "$cand" "$mp" 2>/dev/null; then
        if [ -d "$mp/EFI/Microsoft" ] || [ -d "$mp/EFI" ]; then
          ESP="$cand"
        fi
        umount "$mp" 2>/dev/null || true
      fi
      rmdir "$mp" 2>/dev/null || true
      [ -n "$ESP" ] && break
    fi
  done
  [ -n "$ESP" ] || die "alongside: EFI System Partition not found on $DEV"

  MIN_LINUX_MIB=8192
  MIN_NTFS_REMAIN_MIB=4096
  # parted 機械可読(MiB)から最大の free 領域を探す。
  # free 行は "free;" のように末尾にセミコロンが付くので、esp-lib のパーサを使う。
  parted_free=$(parted -sm "$DEV" unit MiB print free || true)
  log "alongside: parted free map: $(printf '%s' "$parted_free" | tr '\n' ' ')"
  free_start=""
  free_end=""
  free_size=0
  free_parsed=$(printf '%s\n' "$parted_free" | ai_linux_largest_free_mib || true)
  if [ -n "$free_parsed" ]; then
    # shellcheck disable=SC2086
    set -- $free_parsed
    free_size=$1
    free_start=$2
    free_end=$3
  fi
  log "alongside: largest free ${free_size}MiB (${free_start}-${free_end})"

  if [ "$free_size" -lt "$MIN_LINUX_MIB" ]; then
    [ "$ALLOW_SHRINK" = 1 ] || die "alongside: not enough free space (${free_size}MiB < ${MIN_LINUX_MIB}MiB). Add ai-linux.autoinstall-shrink to shrink NTFS, or shrink in Windows first"
    # 最大の NTFS を縮小して末尾に空きを作る(BitLocker は既に拒否済み)
    ntfs_dev=""
    ntfs_num=""
    ntfs_start=""
    ntfs_end=""
    ntfs_size=0
    while IFS=: read -r num start end size fs rest; do
      case "$num" in
        [0-9]*) ;;
        *) continue ;;
      esac
      [ "$fs" = "ntfs" ] || continue
      z=${size%MiB}; z=${z%.*}
      if [ -n "$z" ] && [ "$z" -gt "$ntfs_size" ]; then
        ntfs_size=$z
        ntfs_num=$num
        ntfs_start=${start%MiB}; ntfs_start=${ntfs_start%.*}
        ntfs_end=${end%MiB}; ntfs_end=${ntfs_end%.*}
        ntfs_dev="$(p "$num")"
      fi
    done <<PARTNTFS
$(parted -sm "$DEV" unit MiB print)
PARTNTFS
    [ -n "$ntfs_dev" ] && [ -b "$ntfs_dev" ] || die "alongside: no NTFS partition to shrink"
    ai_linux_is_bitlocker_dev "$ntfs_dev" && die "alongside: refusing to shrink BitLocker volume $ntfs_dev"
    # ディスク終端
    disk_end=$(parted -sm "$DEV" unit MiB print | awk -F: 'NR==2 { gsub(/MiB/,"",$2); split($2,a,"."); print a[1]; }')
    [ -n "$disk_end" ] || die "alongside: cannot read disk size"
    # NTFS の後ろがディスク末尾に近いときだけ、末尾から MIN_LINUX_MIB を削る
    need_end=$((disk_end - MIN_LINUX_MIB))
    [ "$need_end" -gt "$ntfs_start" ] || die "alongside: disk too small to shrink NTFS and leave ${MIN_LINUX_MIB}MiB"
    new_ntfs_mib=$((need_end - ntfs_start))
    [ "$new_ntfs_mib" -ge "$MIN_NTFS_REMAIN_MIB" ] || die "alongside: NTFS would shrink below ${MIN_NTFS_REMAIN_MIB}MiB"
    umount_target_disk
    log "alongside: shrinking NTFS $ntfs_dev from ${ntfs_size}MiB to ${new_ntfs_mib}MiB (preview: start=${ntfs_start}MiB new_end=${need_end}MiB)"
    ntfsresize --check "$ntfs_dev" || die "alongside: ntfsresize --check failed (dirty or Fast Startup?). Shut down Windows fully and try again"
    # --no-action で足りるか確認してから本実行
    ntfsresize --no-action --size "${new_ntfs_mib}M" "$ntfs_dev" || die "alongside: ntfsresize dry-run failed (not enough free clusters?)"
    ntfsresize --force --no-progress-bar --size "${new_ntfs_mib}M" "$ntfs_dev" || die "alongside: ntfsresize failed"
    parted -s "$DEV" unit MiB resizepart "$ntfs_num" "$need_end"
    partprobe "$DEV" || true
    sleep 1
    parted_free=$(parted -sm "$DEV" unit MiB print free || true)
    log "alongside: parted free map after shrink: $(printf '%s' "$parted_free" | tr '\n' ' ')"
    free_start=""
    free_end=""
    free_size=0
    free_parsed=$(printf '%s\n' "$parted_free" | ai_linux_largest_free_mib || true)
    if [ -n "$free_parsed" ]; then
      # shellcheck disable=SC2086
      set -- $free_parsed
      free_size=$1
      free_start=$2
      free_end=$3
    fi
    log "alongside: largest free after shrink ${free_size}MiB (${free_start}-${free_end})"
    [ "$free_size" -ge "$MIN_LINUX_MIB" ] || die "alongside: still not enough free space after shrink (${free_size}MiB)"
  fi

  # 空きの先頭を少しずらして整列(1MiB)。末尾は GPT バックアップに食い込まないよう 1MiB 控える。
  rs=$free_start
  re=$free_end
  [ "$rs" -ge 1 ] || rs=1
  if [ -n "$re" ] && [ "$re" -gt 1 ]; then
    re=$((re - 1))
  fi
  [ -n "$rs" ] && [ -n "$re" ] && [ "$re" -gt "$rs" ] || die "alongside: invalid free range ${rs}-${re}"
  avail=$((re - rs))
  [ "$avail" -ge "$MIN_LINUX_MIB" ] || die "alongside: free range after GPT reserve is too small (${avail}MiB)"
  umount_target_disk
  log "alongside: creating root in free space ${rs}MiB-${re}MiB on $DEV (ESP=$ESP left untouched)"
  parted -s "$DEV" unit MiB mkpart AI-LINUX ext4 "$rs" "$re" || die "alongside: parted mkpart failed (${rs}-${re}MiB)"
  partprobe "$DEV" || true
  sleep 2
  # 新しくできた ext4 未フォーマットの区画を探す(ラベルなし、TYPE なし)
  ROOTP=""
  for cand in "$(p 1)" "$(p 2)" "$(p 3)" "$(p 4)" "$(p 5)" "$(p 6)" "$(p 7)"; do
    [ -b "$cand" ] || continue
    [ "$cand" = "$ESP" ] && continue
    typ=$(blkid -s TYPE -o value "$cand" 2>/dev/null || true)
    # 既にある NTFS / vfat / 既存 ext4 は使わない
    case "$typ" in
      ntfs|vfat|BitLocker|bitlocker|swap) continue ;;
    esac
    # 空、または今作ったばかり
    if [ -z "$typ" ]; then
      ROOTP="$cand"
      break
    fi
  done
  [ -n "$ROOTP" ] || die "alongside: failed to find the new root partition"
  mkfs.ext4 -F -L AI-LINUX "$ROOTP"

  mkdir -p /mnt/target
  mount "$ROOTP" /mnt/target
  mkdir -p /mnt/target/boot/efi
  mount "$ESP" /mnt/target/boot/efi
  # 安全確認: Windows のブートファイルが見えるなら触らず進む
  if [ -d /mnt/target/boot/efi/EFI/Microsoft ]; then
    log "alongside: EFI/Microsoft present and will be left untouched"
  fi
else
  # 従来: ディスク全体を消して入れる
  wipefs -a "$DEV" || true

  if [ "$EFI" = 1 ]; then
    parted -s "$DEV" mklabel gpt
    parted -s "$DEV" mkpart ESP fat32 1MiB 513MiB
    parted -s "$DEV" set 1 esp on
    parted -s "$DEV" mkpart root ext4 513MiB 100%
  else
    parted -s "$DEV" mklabel msdos
    parted -s "$DEV" mkpart primary ext4 1MiB 100%
    parted -s "$DEV" set 1 boot on
  fi
  partprobe "$DEV" || true
  sleep 2

  if [ "$EFI" = 1 ]; then
    ESP="$(p 1)"; ROOTP="$(p 2)"
    mkfs.vfat -F32 -n EFI "$ESP"
    mkfs.ext4 -F -L AI-LINUX "$ROOTP"
  else
    ESP=""; ROOTP="$(p 1)"
    mkfs.ext4 -F -L AI-LINUX "$ROOTP"
  fi

  mkdir -p /mnt/target
  mount "$ROOTP" /mnt/target
  if [ "$EFI" = 1 ]; then
    mkdir -p /mnt/target/boot/efi
    mount "$ESP" /mnt/target/boot/efi
  fi
fi

mkdir -p /mnt/squash
mount -t squashfs -o ro "$SQUASH" /mnt/squash
log "copying filesystem..."
rsync -aAX --info=progress2 \
  --exclude=/proc --exclude=/sys --exclude=/dev --exclude=/run --exclude=/tmp \
  --exclude=/mnt --exclude=/media \
  /mnt/squash/ /mnt/target/
# 空のマウントポイントを作る
mkdir -p /mnt/target/proc /mnt/target/sys /mnt/target/dev /mnt/target/run /mnt/target/tmp /mnt/target/mnt /mnt/target/media
chmod 1777 /mnt/target/tmp
umount /mnt/squash

RUUID=$(blkid -s UUID -o value "$ROOTP")
{ echo "UUID=$RUUID / ext4 defaults,noatime 0 1"
  if [ "$EFI" = 1 ]; then
    EUUID=$(blkid -s UUID -o value "$ESP")
    echo "UUID=$EUUID /boot/efi vfat umask=0077 0 1"
  fi
} > /mnt/target/etc/fstab

# ライブ用ホスト名はそのまま。machine-id は作り直す
rm -f /mnt/target/etc/machine-id /mnt/target/var/lib/dbus/machine-id
chroot /mnt/target systemd-machine-id-setup || systemd-machine-id-setup --root=/mnt/target || true

# ライブ設定の痕跡(毎回実行フラグなど)は残してよいが、ライブ用 ifup は触らない
# インストール済みユーザを作る(squashfs には通常 user がいない。live-config が起動時に作る)
if ! chroot /mnt/target id user >/dev/null 2>&1; then
  chroot /mnt/target useradd -m -s /bin/bash -G sudo,audio,video,plugdev,netdev,lpadmin,scanner,bluetooth,users,cdrom user || \
    chroot /mnt/target useradd -m -s /bin/bash -G sudo,audio,video,users user
fi
echo 'user:user' | chroot /mnt/target chpasswd
# sudo はパスワードあり(インストール後の通常形態)。テストで自動ログインするときだけパスワードなしにしない。

if [ "$AUTOLOGIN" = 1 ]; then
  mkdir -p /mnt/target/etc/lightdm/lightdm.conf.d
  printf '[Seat:*]\nautologin-user=user\nautologin-user-timeout=0\nuser-session=xfce\n' \
    > /mnt/target/etc/lightdm/lightdm.conf.d/70-ai-linux-installed-autologin.conf
  # 自動テスト用: シリアルとデバッグシェル(このフラグのときだけ)
  mkdir -p /mnt/target/etc/default/grub.d
  cat > /mnt/target/etc/default/grub.d/99-ai-linux-autoinstall-serial.cfg << 'GRUBTEST'
GRUB_CMDLINE_LINUX_DEFAULT="${GRUB_CMDLINE_LINUX_DEFAULT} console=ttyS0 console=tty0 systemd.debug-shell=ttyS1"
GRUB_TERMINAL_OUTPUT="console serial"
GRUB_SERIAL_COMMAND="serial --unit=0 --speed=115200"
GRUBTEST
fi

# バインドして chroot でブートローダと postinst
mount --bind /proc /mnt/target/proc
mount --bind /sys /mnt/target/sys
mount --bind /dev /mnt/target/dev
mount --bind /dev/pts /mnt/target/dev/pts
mkdir -p /mnt/target/run
mount -t tmpfs tmpfs /mnt/target/run
if [ -d /sys/firmware/efi/efivars ]; then
  mkdir -p /mnt/target/sys/firmware/efi/efivars
  mount --bind /sys/firmware/efi/efivars /mnt/target/sys/firmware/efi/efivars || true
fi

# bootloader-config は Calamares の CHROOT 検出に依存するので、同等の確認だけここで行う
if [ "$EFI" = 1 ]; then
  for p in grub2-common grub-efi-amd64-bin grub-efi-amd64-signed shim-signed efibootmgr dosfstools; do
    chroot /mnt/target dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep -q 'install ok installed' \
      || die "missing package in target: $p"
  done
  # os-prober
  if [ -f /mnt/target/etc/default/grub ]; then
    sed -i "s/#GRUB_DISABLE_OS_PROBER=false/# OS_PROBER re-enabled by AI Linux autoinstall:\nGRUB_DISABLE_OS_PROBER=false/g" /mnt/target/etc/default/grub
  fi
  chroot /mnt/target /usr/lib/ai-linux/grub-install --target=x86_64-efi --efi-directory=/boot/efi --bootloader-id=ai-linux --force
else
  for p in grub2-common grub-pc-bin; do
    chroot /mnt/target dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep -q 'install ok installed' \
      || die "missing package in target: $p"
  done
  chroot /mnt/target /usr/lib/ai-linux/grub-install --target=i386-pc --recheck --force "$DEV"
fi
chroot /mnt/target grub-mkconfig -o /boot/grub/grub.cfg
# postinst (unmask, ufw, shim fallback)
chroot /mnt/target /usr/lib/ai-linux/calamares-postinst

# ライブ用パッケージは残っていても起動はできるが、live-boot が先に走らないよう
# /etc/fstab がある通常起動になる。initramfs を更新。
chroot /mnt/target update-initramfs -u || true

sync
umount /mnt/target/sys/firmware/efi/efivars 2>/dev/null || true
umount /mnt/target/dev/pts /mnt/target/dev /mnt/target/sys /mnt/target/proc /mnt/target/run 2>/dev/null || true
umount /mnt/target/boot/efi 2>/dev/null || true
umount /mnt/target
trap - EXIT
log "INSTALL_OK target=$DEV efi=$EFI mode=$MODE"
# 自動テストが待っていられるよう、シャットダウン
if grep -qw ai-linux.autoinstall-poweroff /proc/cmdline; then
  log "poweroff requested"
  sleep 2
  poweroff -f || shutdown -h now
fi
exit 0
