#!/bin/sh
# EFI / Windows 検出の共通処理。
# このライブラリは Windows の領域(EFI/Microsoft、Windows の NTFS)へ書き込まない。
# 破壊的な操作は呼び出し側がプレビューと確認を行ったあとでのみ行うこと。

# 現行のブートローダ ID。ESP 上のディレクトリ名でもある。
AI_LINUX_EFI_ID="ai-linux"
# v0.8 以前の ID。自前の残骸としてだけ扱う(Windows ではない)。
AI_LINUX_EFI_ID_LEGACY="AILinux"

ai_linux_is_our_efi_id() {
  case "$1" in
    "$AI_LINUX_EFI_ID"|"$AI_LINUX_EFI_ID_LEGACY") return 0 ;;
    *) return 1 ;;
  esac
}

# $1 = ESP のマウントポイント。EFI/Microsoft または bootmgfw.efi があれば Windows あり。
ai_linux_windows_on_esp() {
  _mp="${1:-}"
  [ -n "$_mp" ] || return 1
  [ -d "$_mp/EFI/Microsoft" ] && return 0
  [ -f "$_mp/EFI/Microsoft/Boot/bootmgfw.efi" ] && return 0
  return 1
}

# インストール先または稼働中システムの ESP を探す。$1 は対象ルート(省略時は /)。
ai_linux_find_esp() {
  _root="${1:-}"
  _root="${_root%/}"
  for _d in ${_root}/boot/efi ${_root}/efi ${_root}/boot/EFI; do
    if [ -d "$_d/EFI" ] || mountpoint -q "$_d" 2>/dev/null; then
      printf '%s\n' "$_d"
      return 0
    fi
  done
  return 1
}

# ブロックデバイスが BitLocker らしいか(blkid の TYPE / 署名)。
# 0 = そう見える, 1 = そうは見えない。未確定でも疑わしければ 0 を返す側に倒す。
ai_linux_is_bitlocker_dev() {
  _dev="${1:-}"
  [ -n "$_dev" ] && [ -b "$_dev" ] || return 1
  _type=$(blkid -s TYPE -o value "$_dev" 2>/dev/null || true)
  case "$_type" in
    BitLocker|bitlocker|FVE-FS|fve-fs) return 0 ;;
  esac
  # 生データの先頭に "-FVE-FS-" があることがある
  if dd if="$_dev" bs=16 count=1 status=none 2>/dev/null | grep -q -- '-FVE-FS-'; then
    return 0
  fi
  return 1
}

# ディスク上に BitLocker らしい区画があるか。あれば 0。
ai_linux_disk_has_bitlocker() {
  _disk="${1:-}"
  [ -n "$_disk" ] || return 1
  for _p in "${_disk}"[0-9]* "${_disk}"p[0-9]*; do
    [ -b "$_p" ] || continue
    ai_linux_is_bitlocker_dev "$_p" && return 0
  done
  return 1
}

# NTFS を一時的に読んで hiberfil.sys があれば高速スタートアップの可能性。
# 0 = 検出, 1 = なし/不明。マウントできないときは 1(不明は呼び出し側で案内)。
ai_linux_ntfs_has_hiberfil() {
  _dev="${1:-}"
  [ -n "$_dev" ] && [ -b "$_dev" ] || return 1
  _mp=$(mktemp -d /tmp/ai-linux-ntfs.XXXXXX) || return 1
  if mount -t ntfs-3g -o ro,remove_hiberfile=0,norecover "$_dev" "$_mp" 2>/dev/null; then
    _found=1
    [ -f "$_mp/hiberfil.sys" ] && _found=0
    umount "$_mp" 2>/dev/null || true
    rmdir "$_mp" 2>/dev/null || true
    return $_found
  fi
  rmdir "$_mp" 2>/dev/null || true
  return 1
}

# Secure Boot 用の EFI/BOOT フォールバックを入れる。Windows がある ESP では何もしない。
# $1 = ESP マウントポイント。
ai_linux_maybe_install_fallback() {
  _esp="${1:-}"
  if [ -z "$_esp" ]; then
    printf 'esp-lib: ESP path is empty; Secure Boot fallback skipped\n' >&2
    return 1
  fi
  if ai_linux_windows_on_esp "$_esp"; then
    printf 'esp-lib: Windows EFI detected at %s/EFI/Microsoft; leaving EFI/BOOT and EFI/Microsoft untouched\n' "$_esp" >&2
    return 0
  fi

  _shim_src=""
  for _s in /usr/lib/shim/shimx64.efi.signed /usr/lib/shim/shimx64.efi \
            /usr/lib/shim/shimx64.efi.dualsigned; do
    [ -f "$_s" ] && { _shim_src="$_s"; break; }
  done
  _grub_src=""
  for _g in /usr/lib/grub/x86_64-efi-signed/grubx64.efi.signed \
            /usr/lib/grub/x86_64-efi-signed/grubx64.efi; do
    [ -f "$_g" ] && { _grub_src="$_g"; break; }
  done
  _mm_src=""
  for _m in /usr/lib/shim/mmx64.efi.signed /usr/lib/shim/mmx64.efi \
            /usr/lib/shim/fbx64.efi.signed; do
    [ -f "$_m" ] && { _mm_src="$_m"; break; }
  done

  mkdir -p "$_esp/EFI/BOOT" "$_esp/EFI/${AI_LINUX_EFI_ID}"

  if [ -z "$_shim_src" ]; then
    # テストや最小環境でも、既に自前ディレクトリへ入っていればそれを使う
    for _p in "$_esp/EFI/${AI_LINUX_EFI_ID}/shimx64.efi" \
              "$_esp/EFI/${AI_LINUX_EFI_ID_LEGACY}/shimx64.efi" \
              "$_esp"/EFI/*/shimx64.efi; do
      [ -f "$_p" ] && { _shim_src="$_p"; break; }
    done
  fi
  if [ -z "$_shim_src" ]; then
    printf 'esp-lib: warning: shim signed binary not found; Secure Boot fallback skipped\n' >&2
    return 0
  fi

  _installed_shim=""
  for _p in "$_esp/EFI/${AI_LINUX_EFI_ID}/shimx64.efi" \
            "$_esp/EFI/${AI_LINUX_EFI_ID_LEGACY}/shimx64.efi" \
            "$_esp"/EFI/*/shimx64.efi; do
    [ -f "$_p" ] || continue
    case "$_p" in */BOOT/shimx64.efi) continue ;; esac
    _installed_shim="$_p"
    break
  done
  cp -f "${_installed_shim:-$_shim_src}" "$_esp/EFI/BOOT/BOOTX64.EFI"

  if [ -n "$_grub_src" ] || [ -f "$_esp/EFI/${AI_LINUX_EFI_ID}/grubx64.efi" ]; then
    _installed_grub=""
    for _p in "$_esp/EFI/${AI_LINUX_EFI_ID}/grubx64.efi" \
              "$_esp/EFI/${AI_LINUX_EFI_ID_LEGACY}/grubx64.efi" \
              "$_esp"/EFI/*/grubx64.efi; do
      [ -f "$_p" ] || continue
      case "$_p" in */BOOT/grubx64.efi) continue ;; esac
      _installed_grub="$_p"
      break
    done
    if [ -n "${_installed_grub:-$_grub_src}" ] && [ -f "${_installed_grub:-$_grub_src}" ]; then
      cp -f "${_installed_grub:-$_grub_src}" "$_esp/EFI/BOOT/grubx64.efi"
    fi
  fi
  if [ -n "$_mm_src" ]; then
    cp -f "$_mm_src" "$_esp/EFI/BOOT/$(basename "${_mm_src%.signed}")"
  fi
  # NVRAM が無いときファームウェアは EFI/BOOT を使う。grub.cfg が無いと grub シェルで止まる。
  _cfg=""
  for _p in "$_esp/EFI/${AI_LINUX_EFI_ID}/grub.cfg" \
            "$_esp/EFI/${AI_LINUX_EFI_ID_LEGACY}/grub.cfg" \
            "$_esp"/EFI/*/grub.cfg; do
    [ -f "$_p" ] || continue
    case "$_p" in */BOOT/grub.cfg) continue ;; esac
    _cfg="$_p"
    break
  done
  if [ -n "$_cfg" ]; then
    cp -f "$_cfg" "$_esp/EFI/BOOT/grub.cfg"
  elif [ -f /boot/grub/grub.cfg ]; then
    cp -f /boot/grub/grub.cfg "$_esp/EFI/BOOT/grub.cfg"
  fi
  printf 'esp-lib: shim fallback installed at %s/EFI/BOOT/BOOTX64.EFI\n' "$_esp" >&2
  return 0
}

# parted -sm UNIT print free の出力から、最大の空き領域を読む。
# 標準入力: parted の機械可読出力。成功時は "SIZE_MIB START_MIB END_MIB" を1行出す。
# free 行の末尾には ';' が付き、番号が空のこともある。
ai_linux_largest_free_mib() {
  awk -F: '
    {
      for (i = 1; i <= NF; i++) gsub(/;/, "", $i)
      if ($5 == "free") {
        sz = $4; st = $2; en = $3
      } else if ($4 == "free") {
        sz = $3; st = $1; en = $2
      } else {
        next
      }
      gsub(/[Mm]i?[Bb]/, "", sz); gsub(/[Mm]i?[Bb]/, "", st); gsub(/[Mm]i?[Bb]/, "", en)
      split(sz, a, "."); sz = a[1] + 0
      split(st, b, "."); st = b[1] + 0
      split(en, c, "."); en = c[1] + 0
      if (sz > max) { max = sz; s = st; e = en }
    }
    END {
      if (max + 0 > 0) printf "%s %s %s\n", max, s, e
    }
  '
}
