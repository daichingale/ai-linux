#!/usr/bin/env python3
"""オリジナルの壁紙(明るい/暗い)を生成する。他社の画像は一切使わない(数式の波とグラデーションのみ)。
使い方: python3 tools/gen-wallpaper.py <出力ディレクトリ>   (要 numpy, Pillow)"""
import sys, os
import numpy as np
from PIL import Image, ImageFilter

W, H = 2560, 1600
out = sys.argv[1] if len(sys.argv) > 1 else "."
os.makedirs(out, exist_ok=True)


def lerp(a, b, t):
    return a + (b - a) * t


def make(name, bg_top, bg_bot, bands, seed):
    rng = np.random.RandomState(seed)
    y, x = np.mgrid[0:H, 0:W].astype(np.float32)
    t = (y / H * 0.8 + x / W * 0.2)[..., None]
    img = lerp(np.array(bg_top, np.float32), np.array(bg_bot, np.float32), t)
    for i, (c1, c2, base, amp, alpha) in enumerate(bands):
        f1, f2 = rng.uniform(0.6, 1.4), rng.uniform(1.5, 2.6)
        p1, p2 = rng.uniform(0, 6.28), rng.uniform(0, 6.28)
        edge = base * H + amp * H * (np.sin(x / W * 6.28 * f1 + p1) * 0.65 + np.sin(x / W * 6.28 * f2 + p2) * 0.35)
        d = (y - edge)
        mask = 1 / (1 + np.exp(-d / 40.0))                     # なめらかな境界
        col = lerp(np.array(c1, np.float32), np.array(c2, np.float32), np.clip(d / (H * 0.5), 0, 1)[..., None])
        a = (mask * alpha)[..., None]
        img = img * (1 - a) + col * a
    noise = rng.normal(0, 1.2, (H, W, 1)).astype(np.float32)   # 帯の段差(バンディング)を消す
    im = Image.fromarray(np.clip(img + noise, 0, 255).astype(np.uint8))
    im = im.filter(ImageFilter.GaussianBlur(2))
    im.save(os.path.join(out, name), quality=88, optimize=True, progressive=True)


# 明るい: 桃色〜薄紫〜水色のやわらかい波
make("light.jpg", (255, 226, 214), (196, 214, 250), [
    ((255, 190, 170), (250, 170, 190), 0.38, 0.10, 0.85),
    ((242, 150, 190), (190, 150, 230), 0.52, 0.09, 0.80),
    ((150, 140, 230), (110, 160, 240), 0.66, 0.08, 0.85),
    ((90, 120, 220), (60, 90, 190), 0.80, 0.07, 0.90),
], 3)
# 暗い: 藍〜紫〜群青の夜の波
make("dark.jpg", (34, 28, 66), (14, 20, 48), [
    ((110, 62, 140), (70, 50, 120), 0.40, 0.10, 0.80),
    ((86, 60, 170), (50, 60, 160), 0.54, 0.09, 0.80),
    ((44, 80, 190), (28, 56, 150), 0.68, 0.08, 0.85),
    ((24, 40, 110), (12, 24, 78), 0.82, 0.07, 0.92),
], 7)
