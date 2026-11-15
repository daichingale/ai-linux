#!/usr/bin/env python3
"""AI Linux のロゴ(SVG/PNG)と起動スプラッシュ用画像を生成する。

マークは「円環 + 内側の十字」だが、任天堂 Super Smash Bros. の商標
(円を十字で四分割する形)とは明確に違う:

  * 円は途切れないリング(円環)で、十字はリングに届かない(隙間がある)
  * よって円は四分の扇に割れない
  * 縦棒と横棒で太さを変える
  * 十字の交差部に小さな隙間をあけ、一本の十字にはしない

白を暗い背景の上に置く。ワードマークと「起動中…」はスプラッシュ用 PNG に焼き込む
(initramfs にフォントを入れないため)。

使い方: python3 tools/gen-logo.py [出力ディレクトリ]
  既定の出力先は live/.../ のアイコン/テーマ置き場と artifacts/logo.png。
"""
from __future__ import annotations

import math
import os
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
DARK = (11, 13, 18, 255)
DARK_RGB = (11, 13, 18)
WHITE = (255, 255, 255, 255)
MUTED = (184, 190, 200, 255)
# アイコン用の盤面。明るい壁紙の上でも見えるよう暗い円を敷く
ICON_DISC = (22, 25, 33, 255)

FONT_BOLD = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
FONT_REG = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"


def _font(path: str, size: int, index: int = 0) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if os.path.exists(path):
        return ImageFont.truetype(path, size, index=index)
    return ImageFont.load_default()


def _mark_geometry(size: int):
    """リングと4本の腕の幾何。size はキャンバス一辺(px)。"""
    cx = cy = size / 2
    # リング: 太め。内側半径は十字の先端より十分外側
    ring_r = size * 0.36
    ring_w = size * 0.085  # リングは十字より太い
    inner = ring_r - ring_w / 2
    # 十字の先端はリング内側から明確な隙間を残す
    tip_gap = size * 0.055
    arm_len = inner - tip_gap
    v_w = size * 0.070  # 縦は太め
    h_w = size * 0.046  # 横は細め
    # 交差部の隙間(一本の十字にしない)
    hub = size * 0.032
    return cx, cy, ring_r, ring_w, arm_len, v_w, h_w, hub


def draw_mark(draw: ImageDraw.ImageDraw, size: int, color, width_scale: float = 1.0) -> None:
    cx, cy, ring_r, ring_w, arm_len, v_w, h_w, hub = _mark_geometry(size)
    ring_w *= width_scale
    v_w *= width_scale
    h_w *= width_scale
    # 途切れない円環
    bbox = [cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r]
    draw.ellipse(bbox, outline=color, width=max(1, int(round(ring_w))))
    # 4本の腕(中央で繋がらない)。端は丸くする
    def stadium(x0, y0, x1, y1, w):
        # 軸に沿った角丸長方形
        w = max(1.0, w)
        r = w / 2
        if abs(x1 - x0) >= abs(y1 - y0):
            # 水平
            y = (y0 + y1) / 2
            if x0 > x1:
                x0, x1 = x1, x0
            draw.rounded_rectangle([x0, y - r, x1, y + r], radius=r, fill=color)
        else:
            x = (x0 + x1) / 2
            if y0 > y1:
                y0, y1 = y1, y0
            draw.rounded_rectangle([x - r, y0, x + r, y1], radius=r, fill=color)

    stadium(cx, cy - arm_len, cx, cy - hub, v_w)  # 上
    stadium(cx, cy + hub, cx, cy + arm_len, v_w)  # 下
    stadium(cx - arm_len, cy, cx - hub, cy, h_w)  # 左
    stadium(cx + hub, cy, cx + arm_len, cy, h_w)  # 右


def render_mark(size: int, bg, on_disc: bool = False) -> Image.Image:
    im = Image.new("RGBA", (size, size), bg)
    d = ImageDraw.Draw(im)
    if on_disc:
        pad = size * 0.02
        d.ellipse([pad, pad, size - pad, size - pad], fill=ICON_DISC)
    draw_mark(d, size, WHITE)
    return im


def svg_mark() -> str:
    """アイコン用 SVG。暗い円盤の上に白いリングと4本の腕。"""
    # 128 viewBox、幾何は _mark_geometry(128) と揃える
    size = 128
    cx, cy, ring_r, ring_w, arm_len, v_w, h_w, hub = _mark_geometry(size)
    def hbar(x0, x1, y, w):
        if x0 > x1:
            x0, x1 = x1, x0
        r = w / 2
        return (f'<rect x="{x0:.2f}" y="{y - r:.2f}" width="{x1 - x0:.2f}" '
                f'height="{w:.2f}" rx="{r:.2f}" fill="#fff"/>')
    def vbar(y0, y1, x, w):
        if y0 > y1:
            y0, y1 = y1, y0
        r = w / 2
        return (f'<rect x="{x - r:.2f}" y="{y0:.2f}" width="{w:.2f}" '
                f'height="{y1 - y0:.2f}" rx="{r:.2f}" fill="#fff"/>')
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128" viewBox="0 0 128 128">
  <!-- 自作マーク。円環は途切れず、十字はリングに届かない。任天堂の商標ではない。 -->
  <circle cx="{cx:.2f}" cy="{cy:.2f}" r="{size/2 - 1:.2f}" fill="#161921"/>
  <circle cx="{cx:.2f}" cy="{cy:.2f}" r="{ring_r:.2f}" fill="none" stroke="#fff" stroke-width="{ring_w:.2f}"/>
  {vbar(cy - arm_len, cy - hub, cx, v_w)}
  {vbar(cy + hub, cy + arm_len, cx, v_w)}
  {hbar(cx - arm_len, cx - hub, cy, h_w)}
  {hbar(cx + hub, cx + arm_len, cy, h_w)}
</svg>
'''


def make_spinner_frame(size: int, angle_deg: float, bg=(0, 0, 0, 0)) -> Image.Image:
    """細い円弧のスピナー1コマ。"""
    im = Image.new("RGBA", (size, size), bg)
    d = ImageDraw.Draw(im)
    pad = size * 0.12
    box = [pad, pad, size - pad, size - pad]
    # 約 110° の弧。白、リングより細い
    w = max(2, int(size * 0.09))
    start = angle_deg
    d.arc(box, start=start, end=start + 110, fill=WHITE, width=w)
    # わずかにぼかしてなめらかに
    return im.filter(ImageFilter.GaussianBlur(radius=0.6))


def compose_splash(mark: Image.Image) -> Image.Image:
    """マーク + AI Linux + 起動中…。背景は透過(Plymouth が #0b0d12 を塗る)。"""
    w, h = 800, 800
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    # マーク
    ms = 340
    m = mark.resize((ms, ms), Image.Resampling.LANCZOS)
    im.alpha_composite(m, ((w - ms) // 2, 90))
    d = ImageDraw.Draw(im)
    fb = _font(FONT_BOLD, 56, 0)
    fr = _font(FONT_REG, 28, 0)
    title = "AI Linux"
    status = "起動中…"
    tw = d.textlength(title, font=fb)
    d.text(((w - tw) / 2, 90 + ms + 28), title, font=fb, fill=WHITE)
    sw = d.textlength(status, font=fr)
    d.text(((w - sw) / 2, 90 + ms + 28 + 72), status, font=fr, fill=MUTED)
    return im


def write_all(out_icon: Path, out_theme: Path, artifacts: Path) -> None:
    artifacts.mkdir(parents=True, exist_ok=True)
    out_icon.mkdir(parents=True, exist_ok=True)
    out_theme.mkdir(parents=True, exist_ok=True)

    svg = svg_mark()
    icon_svg = out_icon / "ai-linux-logo.svg"
    icon_svg.write_text(svg, encoding="utf-8")

    # ドキュメント/成果物: 暗い背景に白いマーク
    logo = render_mark(1024, DARK, on_disc=False)
    logo.save(artifacts / "logo.png")
    # テーマ用の透過マーク(背景はスクリプト側で塗る)と、アイコン PNG
    mark_clear = render_mark(1024, (0, 0, 0, 0), on_disc=False)
    mark_clear.save(out_theme / "mark.png")
    icon_on_disc = render_mark(512, (0, 0, 0, 0), on_disc=True)
    icon_on_disc.save(out_theme / "icon.png")

    splash = compose_splash(mark_clear)
    splash.save(out_theme / "splash.png")

    # isolinux(640x480) と GRUB(800x600) の背景。Debian のヘルメット画像を上書きする
    boot_dir = ROOT / "live/branding"
    boot_dir.mkdir(parents=True, exist_ok=True)
    for name, size in (("isolinux-splash.png", (640, 480)), ("grub-splash.png", (800, 600))):
        bw, bh = size
        boot = Image.new("RGBA", (bw, bh), DARK)
        ms = min(bw, bh) * 2 // 5
        m = mark_clear.resize((ms, ms), Image.Resampling.LANCZOS)
        boot.alpha_composite(m, ((bw - ms) // 2, (bh - ms) // 2))
        boot.save(boot_dir / name)

    # スピナー 24 コマ
    for i in range(24):
        fr = make_spinner_frame(160, i * (360 / 24))
        fr.save(out_theme / f"spinner-{i:02d}.png")

    print(f"wrote {icon_svg}")
    print(f"wrote {artifacts / 'logo.png'}")
    print(f"wrote theme images in {out_theme}")


def main() -> None:
    dest = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if dest:
        artifacts = dest
        out_icon = dest
        out_theme = dest / "plymouth" if dest.name != "ai-linux" else dest
        # when given a dir, dump everything there (preview)
        write_all(dest, dest, dest)
        return
    write_all(
        ROOT / "live/config/includes.chroot_after_packages/usr/share/icons/hicolor/scalable/apps",
        ROOT / "live/config/includes.chroot_after_packages/usr/share/plymouth/themes/ai-linux",
        ROOT / "artifacts",
    )


if __name__ == "__main__":
    main()
