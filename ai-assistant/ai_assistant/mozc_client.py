"""Mozc(かな漢字変換エンジン)を mozc_emacs_helper 経由で直接使う。

入力支援の「変換」は、LLM(小さなモデル)だけだと同音異義語を誤りやすいので、
文全体の変換は Mozc に任せ、LLM は文脈に合わせた補正に使う。
mozc_emacs_helper が無い環境では None を返し、呼び出し側が LLM にフォールバックする。
"""
from __future__ import annotations

import atexit
import re
import shutil
import subprocess
import threading
from typing import List, Optional, Tuple

_BASE = {"あ": "a", "い": "i", "う": "u", "え": "e", "お": "o", "か": "ka", "き": "ki", "く": "ku", "け": "ke", "こ": "ko",
         "さ": "sa", "し": "si", "す": "su", "せ": "se", "そ": "so", "た": "ta", "ち": "ti", "つ": "tu", "て": "te", "と": "to",
         "な": "na", "に": "ni", "ぬ": "nu", "ね": "ne", "の": "no", "は": "ha", "ひ": "hi", "ふ": "hu", "へ": "he", "ほ": "ho",
         "ま": "ma", "み": "mi", "む": "mu", "め": "me", "も": "mo", "や": "ya", "ゆ": "yu", "よ": "yo",
         "ら": "ra", "り": "ri", "る": "ru", "れ": "re", "ろ": "ro", "わ": "wa", "を": "wo", "ん": "nn",
         "が": "ga", "ぎ": "gi", "ぐ": "gu", "げ": "ge", "ご": "go", "ざ": "za", "じ": "zi", "ず": "zu", "ぜ": "ze", "ぞ": "zo",
         "だ": "da", "ぢ": "di", "づ": "du", "で": "de", "ど": "do", "ば": "ba", "び": "bi", "ぶ": "bu", "べ": "be", "ぼ": "bo",
         "ぱ": "pa", "ぴ": "pi", "ぷ": "pu", "ぺ": "pe", "ぽ": "po", "ー": "-", "、": ",", "。": ".",
         "ぁ": "xa", "ぃ": "xi", "ぅ": "xu", "ぇ": "xe", "ぉ": "xo", "ゔ": "vu"}
_SMALL = {"ゃ": "ya", "ゅ": "yu", "ょ": "yo"}
_YOON_BASE = set("きしちにひみりぎじぢびぴ")


def kana_to_romaji(k: str) -> str:
    """ひらがなを Mozc に打ち込めるローマ字にする(例: しゃ -> sya, っと -> tto)。"""
    out, i = [], 0
    while i < len(k):
        c = k[i]
        if c == "っ":
            nxt = kana_to_romaji(k[i + 1:i + 2])
            out.append(nxt[:1] if nxt and nxt[0] not in "aiueon-" else "xtu")
            i += 1
            continue
        r = _BASE.get(c, c)
        if i + 1 < len(k) and k[i + 1] in _SMALL and c in _YOON_BASE:
            r = r[:-1] + _SMALL[k[i + 1]]
            i += 1
        out.append(r)
        i += 1
    return "".join(out)


_KEY = {",": "comma", ".": "period", " ": "space", "-": "-"}


class Mozc:
    def __init__(self):
        exe = shutil.which("mozc_emacs_helper")
        if not exe:
            raise FileNotFoundError("mozc_emacs_helper")
        self.p = subprocess.Popen([exe], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
        self.p.stdout.readline()
        self.n = 0
        self.lock = threading.Lock()
        self.sid = re.search(r"emacs-session-id \. (\d+)", self._req("CreateSession")).group(1)

    def _req(self, body: str) -> str:
        self.p.stdin.write(f"({self.n} {body})\n")
        self.p.stdin.flush()
        self.n += 1
        return self.p.stdout.readline()

    def _key(self, k: str) -> str:
        return self._req(f"SendKey {self.sid} {k}")

    def convert(self, kana: str) -> Tuple[str, List[str]]:
        """ひらがな文 -> (文全体の第1候補, 先頭文節の他の候補)。"""
        with self.lock:
            for ch in kana_to_romaji(kana):
                if ch.isascii() and (ch.isalnum() or ch in _KEY):
                    self._key(_KEY.get(ch, ch))
            r = self._key("space")
            self._key("escape")
            self._key("escape")
        pre = r.split("(highlighted-position")[0]
        full = "".join(re.findall(r'\(value \. "([^"]*)"\)\(value-length', pre))
        alts = [v for v in re.findall(r'\(value \. "([^"]*)"\)\(num-segments', r)][:6]
        return full, alts

    def close(self):
        try:
            self.p.stdin.close()
            self.p.terminate()
        except Exception:  # noqa: BLE001
            pass


_inst: Optional[Mozc] = None


def get() -> Optional[Mozc]:
    global _inst
    if _inst is None:
        try:
            _inst = Mozc()
            atexit.register(_inst.close)
        except (OSError, AttributeError):
            return None
    return _inst


def convert(kana: str) -> Optional[str]:
    m = get()
    if not m:
        return None
    try:
        full, _ = m.convert(kana)
        return full or None
    except (OSError, ValueError):
        global _inst
        _inst = None
        return None
