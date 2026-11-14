#!/usr/bin/env python3
"""Calamares(インストーラ)用の画像を生成する: ロゴ・ようこそ画像・スライド。自作の壁紙とロゴのみを使う。
使い方: python3 tools/gen-branding.py <壁紙ディレクトリ> <ロゴSVG> <出力ディレクトリ>   (要 Pillow, rsvg-convert)"""
import sys, os, subprocess
from PIL import Image, ImageDraw, ImageFont

wp, svg, out = sys.argv[1:4]
os.makedirs(out, exist_ok=True)
FONT = next((p for p in ("/usr/share/fonts/truetype/morisawa-bizud-gothic/BIZUDPGothic-Bold.ttf",
                         "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc") if os.path.exists(p)), None)


def logo(px):
    p = os.path.join(out, "_l.png")
    subprocess.run(["rsvg-convert", "-w", str(px), "-h", str(px), "-o", p, svg], check=True)
    im = Image.open(p).convert("RGBA"); os.remove(p); return im


def card(w, h, title, sub, name):
    bg = Image.open(os.path.join(wp, "light.jpg")).convert("RGB")
    bg = bg.resize((w, int(bg.height * w / bg.width))).crop((0, 0, w, h)) if bg.height * w / bg.width >= h else bg.resize((w, h))
    im = bg.convert("RGBA")
    lg = logo(int(h * 0.30)); im.alpha_composite(lg, ((w - lg.width) // 2, int(h * 0.20)))
    d = ImageDraw.Draw(im)
    f1 = ImageFont.truetype(FONT, int(h * 0.11)); f2 = ImageFont.truetype(FONT, int(h * 0.055))
    for text, f, y, col in ((title, f1, 0.55, (40, 44, 80)), (sub, f2, 0.75, (70, 76, 110))):
        tw = d.textlength(text, font=f); d.text(((w - tw) / 2, h * y), text, font=f, fill=col)
    im.save(os.path.join(out, name))


logo(256).save(os.path.join(out, "debian-logo.png"))      # 名前は設定が参照する(中身は AI Linux のロゴ)
card(457, 300, "AI Linux", "やさしい日本語のAI入りOS", "welcome.png")
card(800, 480, "AI Linux", "オフラインで動く、あなたのためのAI", "slide1.png")
