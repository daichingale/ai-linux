#!/bin/bash
# 見た目(テーマ・アイコン)をISOに入れる形で cache/theme/ に用意する。 HTTPS_PROXY は引き継がれる。
#   GTK/xfwm4/Plankテーマ: WhiteSur-gtk-theme (ビルド済みリリース: Light/Dark の solid 版 = 半透明を使わず軽い)
#   アイコン: WhiteSur-icon-theme (install.sh で生成)。Apple 由来の名前のアイコン(folder-apple 等)は除く
# どちらも固定のコミットを使う(再現性のため)。ライセンス文は cache/theme/licenses/ に写す。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/cache/theme-src"; OUT="$ROOT/cache/theme"
GTK_REV=d5782652d412137e26fb8ff55b55a5572e4c6995
ICON_REV=73d8040da51a9ed74e47c7366e7e9ff437601a5c
[ -f "$OUT/.done-$GTK_REV-$ICON_REV" ] && { echo "theme ready: $OUT"; exit 0; }
mkdir -p "$SRC"
fetch() {  # name repo rev
  [ -d "$SRC/$1/.git" ] || git clone -q "https://github.com/vinceliuice/$1.git" "$SRC/$1"
  git -C "$SRC/$1" cat-file -e "$2" 2>/dev/null || git -C "$SRC/$1" fetch -q origin "$2"
  git -C "$SRC/$1" checkout -q "$2"
}
fetch WhiteSur-gtk-theme "$GTK_REV"; fetch WhiteSur-icon-theme "$ICON_REV"
rm -rf "$OUT"; mkdir -p "$OUT/usr/share/themes" "$OUT/usr/share/icons" "$OUT/usr/share/plank/themes" "$OUT/licenses"
for v in Light Dark; do
  tar -xf "$SRC/WhiteSur-gtk-theme/release/WhiteSur-$v-solid.tar.xz" -C "$OUT/usr/share/themes"
  mkdir -p "$OUT/usr/share/plank/themes/WhiteSur-$v"
  cp "$OUT/usr/share/themes/WhiteSur-$v-solid/plank/dock.theme" "$OUT/usr/share/plank/themes/WhiteSur-$v/"
  rm -rf "$OUT/usr/share/themes/WhiteSur-$v-solid"/{plank,gnome-shell,cinnamon,unity,gtk-4.0,metacity-1}   # Xfceでは使わない
done
( cd "$SRC/WhiteSur-icon-theme" && ./install.sh -d "$OUT/usr/share/icons" >/dev/null )
rm -rf "$OUT/usr/share/icons/WhiteSur-light"            # 使うのは WhiteSur(明) と WhiteSur-dark(暗)
for n in WhiteSur WhiteSur-dark; do
  sed -i 's/^Inherits=.*/Inherits=hicolor,Adwaita/' "$OUT/usr/share/icons/$n/index.theme"   # breeze は入れない
  find "$OUT/usr/share/icons/$n" \( -name '*apple*' -a ! -name '*applet*' -a ! -name '*pineapple*' \) -delete
  find "$OUT/usr/share/icons/$n" -xtype l -delete       # 消したファイルを指す壊れたリンク
  gtk-update-icon-cache -q -f "$OUT/usr/share/icons/$n" || true
done
cp "$SRC/WhiteSur-gtk-theme/COPYING" "$OUT/licenses/WhiteSur-gtk-theme.COPYING"
cp "$SRC/WhiteSur-icon-theme/COPYING" "$OUT/licenses/WhiteSur-icon-theme.COPYING"
touch "$OUT/.done-$GTK_REV-$ICON_REV"
echo "theme ready: $OUT ($(du -sh "$OUT" | cut -f1))"
