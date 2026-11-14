"""フォントの選択肢(許可リスト)と、利用者用の fontconfig 設定(~/.config/fontconfig/conf.d)の生成。
システム全体の既定は /etc/fonts/conf.d/71-ai-linux-ja.conf。ここで作るのは、利用者が選んだ書体を
sans-serif / monospace の先頭に置く小さな上書きだけ(Flatpak のアプリも ~/.config/fontconfig を読む)。"""
from __future__ import annotations

import os
from typing import Dict, Optional

USER_CONF = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")), "fontconfig", "conf.d", "58-ai-linux-user-font.conf")

# UI(sans) の選択肢 → 対になる等幅
SANS: Dict[str, str] = {"BIZ UDPGothic": "BIZ UDGothic", "Noto Sans CJK JP": "Noto Sans Mono CJK JP"}
MONO = ["BIZ UDGothic", "Noto Sans Mono CJK JP", "DejaVu Sans Mono"]
DEFAULT_SANS = "BIZ UDPGothic"
DEFAULT_MONO = "BIZ UDGothic"
DEFAULT_SIZE = 11
# 日本語として表示できる共通の控え(欠けた字・字形はここへ落ちる。中国語字形のフォントは含めない)
FALLBACK_SANS = ["BIZ UDPGothic", "Noto Sans CJK JP"]
FALLBACK_MONO = ["BIZ UDGothic", "Noto Sans Mono CJK JP", "DejaVu Sans Mono"]
JA_NAMES = {  # 日本語での呼び名 → 正式名(AIの設定・ユーザー入力用)
    "biz": "BIZ UDPGothic", "biz udpgothic": "BIZ UDPGothic", "bizudpgothic": "BIZ UDPGothic", "biz udp": "BIZ UDPGothic", "biz ud": "BIZ UDPGothic",
    "noto": "Noto Sans CJK JP", "noto sans": "Noto Sans CJK JP", "noto sans cjk jp": "Noto Sans CJK JP", "notosanscjkjp": "Noto Sans CJK JP",
}
MONO_NAMES = {
    "biz": "BIZ UDGothic", "biz udgothic": "BIZ UDGothic", "bizudgothic": "BIZ UDGothic", "biz ud": "BIZ UDGothic",
    "noto": "Noto Sans Mono CJK JP", "noto sans mono cjk jp": "Noto Sans Mono CJK JP", "noto mono": "Noto Sans Mono CJK JP",
    "dejavu": "DejaVu Sans Mono", "dejavu sans mono": "DejaVu Sans Mono",
}
LABELS = {"BIZ UDPGothic": "BIZ UDPゴシック(読みやすさ重視)", "Noto Sans CJK JP": "Noto Sans CJK JP(標準的)",
          "BIZ UDGothic": "BIZ UDゴシック(等幅)", "Noto Sans Mono CJK JP": "Noto Sans Mono CJK JP(等幅)", "DejaVu Sans Mono": "DejaVu Sans Mono"}


def canon_sans(v: str) -> Optional[str]:
    return JA_NAMES.get(" ".join(str(v).lower().split()))


def canon_mono(v: str) -> Optional[str]:
    return MONO_NAMES.get(" ".join(str(v).lower().split()))


def split_font(spec: Optional[str]):
    """'BIZ UDPGothic 11' → ('BIZ UDPGothic', 11)。解析できなければ (None, None)。"""
    import re
    m = re.match(r"^(.*?)\s+(?:(?:Bold|Italic|Regular|Medium|Light)\s+)*(\d+(?:\.\d+)?)\s*$", spec or "")
    if not m:
        return (spec or None), None
    return m.group(1).strip(), int(float(m.group(2)))


def _alias(generic: str, prefer: list) -> str:
    fams = "".join(f"<family>{f}</family>" for f in prefer)
    return f'  <alias binding="same"><family>{generic}</family><prefer>{fams}</prefer></alias>\n'


def render(sans: str = DEFAULT_SANS, mono: str = DEFAULT_MONO) -> str:
    sans_list = [sans] + [f for f in FALLBACK_SANS if f != sans]
    mono_list = [mono] + [f for f in FALLBACK_MONO if f != mono]
    return ('<?xml version="1.0"?>\n<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">\n<fontconfig>\n'
            "  <!-- AI Linux: 利用者が選んだフォント(アシスタントの「フォントをNotoにして」などで書き換わります。消すと既定に戻ります) -->\n"
            + _alias("sans-serif", sans_list) + _alias("monospace", mono_list) + "</fontconfig>\n")


def write_user_conf(sans: str, mono: str, path: Optional[str] = None) -> str:
    path = path or USER_CONF
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        f.write(render(sans, mono))
    os.replace(path + ".tmp", path)
    return path
