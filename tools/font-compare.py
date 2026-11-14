#!/usr/bin/env python3
"""日本語フォント候補を GTK(Pango) で実際のUIと同じ描画で並べた比較画像を作る(ホスト用, Xvfb)。
使い方: python3 tools/font-compare.py <フォントを置いたディレクトリ> <出力png>
 fontconfig はそのディレクトリだけを見る(私的な設定で、システムのフォントには依存しない)。"""
import os, subprocess, sys, tempfile, textwrap

fontdir, out = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
tmp = tempfile.mkdtemp()
conf = os.path.join(tmp, "fonts.conf")
open(conf, "w").write(f"""<?xml version="1.0"?><!DOCTYPE fontconfig SYSTEM "fonts.dtd"><fontconfig>
<dir>{fontdir}</dir><cachedir>{tmp}/cache</cachedir>
<match target="font"><edit name="antialias" mode="assign"><bool>true</bool></edit><edit name="hinting" mode="assign"><bool>true</bool></edit>
<edit name="hintstyle" mode="assign"><const>hintslight</const></edit><edit name="rgba" mode="assign"><const>none</const></edit></match></fontconfig>""")
CAND = [  # (表示名, Pangoのfamily, 用途)
    ("Noto Sans CJK JP  [控え・選択肢]", "Noto Sans CJK JP", "UI"),
    ("★ BIZ UDPゴシック  [標準・採用]", "BIZ UDPGothic", "UI"),
    ("IPAexゴシック", "IPAexGothic", "UI"),
    ("VL Pゴシック", "VL PGothic", "UI"),
    ("Takao Pゴシック", "TakaoPGothic", "UI"),
    ("Noto Sans Mono CJK JP  [等幅の控え]", "Noto Sans Mono CJK JP", "等幅"),
    ("★ BIZ UDゴシック(等幅)  [端末・採用]", "BIZ UDGothic", "等幅"),
    ("VL ゴシック(等幅)", "VL Gothic", "等幅"),
    ("DejaVu Sans Mono(+Noto)", "DejaVu Sans Mono", "等幅"),
    ("★ Noto Serif CJK JP  [明朝・採用]", "Noto Serif CJK JP", "明朝"),
    ("BIZ UDP明朝  [候補: +26MB のため見送り]", "BIZ UDPMincho", "明朝"),
]
SAMPLE = ["日本語の文章を読みやすく表示します。漢字・ひらがな・カタカナ・ABC abc 012 [設定]",
          "直 骨 令 海 遥 辻 葛 刃 角 / 、。「」『』()—~…!?:;@#%&",
          "0O 1lI| ーー一 ロ口 カ力 エ工 タ夕 ニ二 ハ八 ヘへ ぺべ ｱｲｳ"]
code = f'''
import gi, sys
gi.require_version("Gtk","3.0")
from gi.repository import Gtk, GLib
w = Gtk.Window(title="font-compare"); w.set_default_size(1200, 1220); w.move(0, 0)
sw = Gtk.ScrolledWindow(); g = Gtk.Grid(column_spacing=14, row_spacing=2, margin=10); sw.add(g); w.add(sw)
CAND = {CAND!r}; SAMPLE = {SAMPLE!r}
r = 0
for name, fam, use in CAND:
    h = Gtk.Label(xalign=0); h.set_markup(f"<span font_family='Noto Sans CJK JP' size='9pt' foreground='#c01c28'><b>{{name}}</b> ({{use}}) </span>")
    g.attach(h, 0, r, 2, 1); r += 1
    for i, s in enumerate(SAMPLE):
        for c, sz in enumerate(("11pt", "15pt")):
            if i != 0 and c == 1: continue
            l = Gtk.Label(xalign=0); l.set_markup(f"<span font_family='{{fam}}' size='{{sz}}'>{{GLib.markup_escape_text(s)}}</span>")
            g.attach(l, c if i == 0 else 0, r, 1 if i == 0 else 2, 1)
        r += 1 if i else 0
        if i == 0: r += 1
    b = Gtk.Label(xalign=0); b.set_markup(f"<span font_family='{{fam}}' size='11pt' weight='bold'>太字 Bold: 設定を変更しますか? 0O1lI</span>")
    g.attach(b, 0, r, 2, 1); r += 1
w.connect("destroy", Gtk.main_quit); w.show_all(); Gtk.main()
'''
open(os.path.join(tmp, "ui.py"), "w").write(code)
sh = f"""Xvfb :81 -screen 0 1200x1230x24 >/dev/null 2>&1 &
sleep 1; python3 {tmp}/ui.py & sleep 4
import -window root {out}
kill %1 %2 2>/dev/null; exit 0"""
subprocess.run(["bash", "-c", sh], env=dict(os.environ, DISPLAY=":81", FONTCONFIG_FILE=conf, LANG="ja_JP.UTF-8", NO_AT_BRIDGE="1"), timeout=60, stdin=subprocess.DEVNULL)
print("saved", out)
