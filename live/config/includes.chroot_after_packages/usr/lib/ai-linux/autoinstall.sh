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

die() { log "ERROR: $*"; exit 1; }

# 既にインストール済みのルートから呼ばれたら何もしない
if ! grep -qw boot=live /proc/cmdline 2>/dev/null; then
  log "not a live boot, skipping"
  exit 0
fi

DEV=""
AUTOLOGIN=0
for tok in $(cat /proc/cmdline); do
  case "$tok" in
    ai-linux.autoinstall=*) DEV="${tok#ai-linux.autoinstall=}" ;;
    ai-linux.autoinstall-autologin) AUTOLOGIN=1 ;;
  esac
done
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

# マウントを外す(自動マウントされていたら)
umount "${DEV}"* 2>/dev/null || true
wipefs -a "$DEV" || true

EFI=0
[ -d /sys/firmware/efi ] && EFI=1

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

# パーティション名(vda->vda1, nvme0n1->nvme0n1p1, sda->sda1)
p() {
  case "$DEV" in
    *nvme*n*|*mmcblk*|*loop*) echo "${DEV}p$1" ;;
    *) echo "${DEV}$1" ;;
  esac
}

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
  chroot /mnt/target /usr/lib/ai-linux/grub-install --target=x86_64-efi --efi-directory=/boot/efi --bootloader-id=AILinux --force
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
log "INSTALL_OK target=$DEV efi=$EFI"
# 自動テストが待っていられるよう、シャットダウン
if grep -qw ai-linux.autoinstall-poweroff /proc/cmdline; then
  log "poweroff requested"
  sleep 2
  poweroff -f || shutdown -h now
fi
exit 0
