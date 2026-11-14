"""AI入力支援のロジック(GUIなし。ユニットテスト可能)。

機能:
  convert  かな/ローマ字 -> 文脈に合う自然な漢字かな交じり文
  fix      誤字・脱字・同音異義語の誤変換・助詞の誤りの校正
  polite   丁寧語/敬語/ビジネス文への書き換え
  continue 文の続きの提案
すべてローカルの Ollama だけで動く。結果は候補として返すだけで、貼り付けは利用者が選んだときのみ。
"""
from __future__ import annotations

import difflib
import re
from typing import Callable, List, Optional

from . import ollama_client

MODES = {"convert": "変換", "fix": "校正", "polite": "敬語", "continue": "続き"}
MODE_ALIASES = {"変換": "convert", "校正": "fix", "敬語": "polite", "続き": "continue",
                "convert": "convert", "fix": "fix", "polite": "polite", "continue": "continue"}
MAX_INPUT = 400  # 長すぎる入力は遅くなるので末尾側だけ使う

PROMPTS = {
    "convert": ("あなたは日本語入力の変換エンジンです。入力されたひらがなを、文脈に合う正しい漢字かな交じり文に直します。"
                "同音異義語は文脈で選びます。変換した文だけを1行で出力し、説明や記号は書きません。"),
    "fix": ("あなたは日本語の校正者です。文の誤字・脱字・同音異義語の誤変換(例: 制度/精度、合う/会う、橋/箸)・助詞の誤りだけを直します。"
            "意味や文体は変えません。直した文だけを1行で出力し、説明は書きません。直す所が無ければ元の文をそのまま出力します。"),
    "polite": ("あなたは日本語の書き換え担当です。文を、意味を変えずに丁寧な言葉に書き直します。"
               "1行目は丁寧語、2行目はビジネス敬語、3行目はビジネスメール向け。書き直した文だけを3行で出力し、説明や番号は書きません。"),
    "continue": ("あなたは日本語の文章の続きを考えるアシスタントです。文の続きを自然に書きます。"
                 "続きの部分だけを、1行に1つ、3通り出力します。各1文で、元の文は繰り返しません。説明・番号は書きません。"),
}
# 小さなモデルは例を見せると精度が大きく上がる。例は固定なのでKVキャッシュも効く。
FEWSHOT = {
    "convert": [
        ("入力: あしたのかいぎはごごさんじからです", "明日の会議は午後3時からです"),
        ("文脈: 川のそばの散歩\n入力: はしをわたる", "橋を渡る"),
        ("文脈: 食事中\n入力: はしでたべる", "箸で食べる"),
        ("文脈: パソコンの話\n入力: にゅうりょくのせいどをあげたい", "入力の精度を上げたい"),
    ],
    "fix": [
        ("入力: そこで偶然友達に合いました。", "そこで偶然友達に会いました。"),
        ("入力: 日本語入力の制度を上げたい", "日本語入力の精度を上げたい"),
        ("入力: 資料を送付いたしますので、ご確認お願いします", "資料を送付いたしますので、ご確認をお願いします"),
        ("入力: 今日は天気が良いですね", "今日は天気が良いですね"),
    ],
    "polite": [
        ("入力: これ、やっといて", "これをお願いします。\nこちらをお願いできますでしょうか。\nお手数ですが、こちらのご対応をお願い申し上げます。"),
    ],
    "continue": [
        ("入力: 先日はありがとうございました。", "おかげさまで無事に終わりました。\n改めてお礼を申し上げます。\nまた近いうちにお会いできれば幸いです。"),
    ],
}
NUM_PREDICT = {"convert": 40, "fix": 40, "polite": 140, "continue": 110}
TEMPERATURE = {"convert": 0.2, "fix": 0.1, "polite": 0.4, "continue": 0.7}

# ---- ローマ字 -> ひらがな ---------------------------------------------------
_R = {
    "a": "あ", "i": "い", "u": "う", "e": "え", "o": "お",
    "ka": "か", "ki": "き", "ku": "く", "ke": "け", "ko": "こ", "sa": "さ", "si": "し", "shi": "し", "su": "す", "se": "せ", "so": "そ",
    "ta": "た", "ti": "ち", "chi": "ち", "tu": "つ", "tsu": "つ", "te": "て", "to": "と", "na": "な", "ni": "に", "nu": "ぬ", "ne": "ね", "no": "の",
    "ha": "は", "hi": "ひ", "hu": "ふ", "fu": "ふ", "he": "へ", "ho": "ほ", "ma": "ま", "mi": "み", "mu": "む", "me": "め", "mo": "も",
    "ya": "や", "yu": "ゆ", "yo": "よ", "ra": "ら", "ri": "り", "ru": "る", "re": "れ", "ro": "ろ", "wa": "わ", "wi": "うぃ", "we": "うぇ", "wo": "を",
    "ga": "が", "gi": "ぎ", "gu": "ぐ", "ge": "げ", "go": "ご", "za": "ざ", "zi": "じ", "ji": "じ", "zu": "ず", "ze": "ぜ", "zo": "ぞ",
    "da": "だ", "di": "ぢ", "du": "づ", "de": "で", "do": "ど", "ba": "ば", "bi": "び", "bu": "ぶ", "be": "べ", "bo": "ぼ",
    "pa": "ぱ", "pi": "ぴ", "pu": "ぷ", "pe": "ぺ", "po": "ぽ",
    "kya": "きゃ", "kyu": "きゅ", "kyo": "きょ", "sya": "しゃ", "syu": "しゅ", "syo": "しょ", "sha": "しゃ", "shu": "しゅ", "sho": "しょ",
    "tya": "ちゃ", "tyu": "ちゅ", "tyo": "ちょ", "cha": "ちゃ", "chu": "ちゅ", "cho": "ちょ", "nya": "にゃ", "nyu": "にゅ", "nyo": "にょ",
    "hya": "ひゃ", "hyu": "ひゅ", "hyo": "ひょ", "mya": "みゃ", "myu": "みゅ", "myo": "みょ", "rya": "りゃ", "ryu": "りゅ", "ryo": "りょ",
    "gya": "ぎゃ", "gyu": "ぎゅ", "gyo": "ぎょ", "ja": "じゃ", "ju": "じゅ", "jo": "じょ", "zya": "じゃ", "zyu": "じゅ", "zyo": "じょ",
    "bya": "びゃ", "byu": "びゅ", "byo": "びょ", "pya": "ぴゃ", "pyu": "ぴゅ", "pyo": "ぴょ",
    "fa": "ふぁ", "fi": "ふぃ", "fe": "ふぇ", "fo": "ふぉ", "ti2": "てぃ", "thi": "てぃ", "dhi": "でぃ", "dyi": "でぃ",
    "la": "ぁ", "li": "ぃ", "lu": "ぅ", "le": "ぇ", "lo": "ぉ", "xa": "ぁ", "xi": "ぃ", "xu": "ぅ", "xe": "ぇ", "xo": "ぉ",
    "xya": "ゃ", "xyu": "ゅ", "xyo": "ょ", "lya": "ゃ", "lyu": "ゅ", "lyo": "ょ", "xtu": "っ", "ltu": "っ", "xtsu": "っ",
    "-": "ー", ",": "、", ".": "。", "?": "?", "!": "!",
}
_VOWELS = "aiueo"


def romaji_to_kana(s: str) -> str:
    """ローマ字をひらがなにする(訓令式/ヘボン式の両対応。英単語は想定しない)。"""
    s = s.lower()
    out, i = "", 0
    while i < len(s):
        c = s[i]
        if not c.isascii() or not (c.isalpha() or c in "-,.?!"):
            out += c
            i += 1
            continue
        # 促音: 同じ子音の連続 (n以外)
        if i + 1 < len(s) and c == s[i + 1] and c not in _VOWELS + "n":
            out += "っ"
            i += 1
            continue
        if c == "n":
            nxt = s[i + 1] if i + 1 < len(s) else ""
            if nxt == "n":
                after = s[i + 2] if i + 2 < len(s) else ""
                if after and (after in _VOWELS or after == "y"):
                    out += "ん"      # konnichi: ん + に (2つ目の n は次の音の子音)
                    i += 1
                else:
                    out += "ん"
                    i += 2
                continue
            if nxt == "'" or (nxt and nxt not in _VOWELS + "y"):
                out += "ん"
                i += 2 if nxt == "'" else 1
                continue
            if not nxt:
                out += "ん"
                i += 1
                continue
        for ln in (4, 3, 2, 1):
            chunk = s[i:i + ln]
            if chunk in _R:
                out += _R[chunk]
                i += ln
                break
        else:
            out += c
            i += 1
    return out


_ASCII_WORD = re.compile(r"^[A-Za-z' ,.\-?!]+$")


def looks_like_romaji(text: str) -> bool:
    t = text.strip()
    return bool(t) and bool(_ASCII_WORD.match(t)) and any(v in t.lower() for v in _VOWELS)


def default_mode(text: str) -> str:
    """選択テキストから既定の機能を決める: かな/ローマ字だけなら変換、それ以外は校正。"""
    t = text.strip()
    if not t:
        return "convert"
    if looks_like_romaji(t) or re.fullmatch(r"[ぁ-ゖーァ-ヶ、。 ・]+", t):
        return "convert"
    return "fix"


# ---- プロンプトと候補の整形 ---------------------------------------------------
def build_messages(mode: str, text: str, context: str = "") -> list:
    mode = MODE_ALIASES.get(mode, mode)
    text = text.strip()
    if mode == "convert" and looks_like_romaji(text):
        text = romaji_to_kana(text)
    text = text[-MAX_INPUT:]
    user = f"入力: {text}"
    if context.strip():
        user = f"文脈: {context.strip()[-200:]}\n" + user
    msgs = [{"role": "system", "content": PROMPTS[mode]}]
    for q, a in FEWSHOT.get(mode, []):
        msgs += [{"role": "user", "content": q}, {"role": "assistant", "content": a}]
    msgs.append({"role": "user", "content": user})
    return msgs


_BULLET = re.compile(r"^\s*(?:[0-9０-９]+[.)．、)）:：]|[-*•・●○]|[①-⑩]|候補[0-9０-９]*[:：]?|[0-9０-９]+\s)\s*")
_QUOTES = "「」『』\"'`"


def clean_line(line: str) -> str:
    line = _BULLET.sub("", line.strip())
    line = re.sub(r"^(?:入力|変換結果|結果|修正|続き|出力|丁寧語|ビジネス敬語|ビジネスメール(?:向け)?)\s*[:：]\s*", "", line)
    if len(line) >= 2 and line[0] in _QUOTES and line[-1] in _QUOTES:
        line = line[1:-1]
    return line.strip()


def parse_candidates(raw: str, mode: str, original: str, limit: int = 3) -> List[str]:
    """モデル出力を候補リストにする(重複・説明文・極端に長い行を除く)。"""
    mode = MODE_ALIASES.get(mode, mode)
    cands: List[str] = []
    olen = max(len(original.strip()), 1)
    for line in raw.splitlines():
        c = clean_line(line)
        if not c or c in cands:
            continue
        if re.match(r"^(以下|上記|なお|注|説明|※)", c):
            continue
        if mode in ("convert", "fix") and len(c) > olen * 3 + 20:
            continue
        cands.append(c)
        if len(cands) >= limit:
            break
    return cands


def to_replacement(mode: str, original: str, candidate: str) -> str:
    """貼り付ける文字列。続きは元の文の後ろに連結する。"""
    if MODE_ALIASES.get(mode, mode) == "continue":
        return original.rstrip() + candidate
    return candidate


def is_minimal_edit(orig: str, new: str, max_changed: int = 4) -> bool:
    """同音異義語の直しのように、ごく一部の文字だけが変わった候補か。
    文体の変更(です→でした)・句読点の追加・文の欠落などは弾く。"""
    if orig == new or not new:
        return False
    sm = difflib.SequenceMatcher(None, orig, new, autojunk=False)
    changed = 0
    for tag, a0, a1, b0, b1 in sm.get_opcodes():
        if tag == "equal":
            continue
        a, b = orig[a0:a1], new[b0:b1]
        if tag != "replace" or len(a) != len(b):
            return False  # 挿入/削除/長さの変わる変更は同音異義語の直しではない(行く→行きます等)
        if re.search(r"[。、,.!?!?]", a + b):
            return False
        changed += max(len(a), len(b))
    return changed <= max_changed


def diff_spans(orig: str, new: str) -> List[tuple]:
    """new を (文字列, 変更あり?) に分割する。GUIで変更箇所を強調するため。"""
    sm = difflib.SequenceMatcher(None, orig, new, autojunk=False)
    return [(new[b0:b1], tag != "equal") for tag, a0, a1, b0, b1 in sm.get_opcodes() if b1 > b0]


def _llm(mode, text, context, on_update, model, shown_prefix=None):
    msgs = build_messages(mode, text, context)
    shown: List[str] = []
    buf = {"s": ""}

    def on_token(t):
        buf["s"] += t
        if on_update and "\n" in buf["s"]:
            done = buf["s"].rsplit("\n", 1)[0]  # 改行で確定した行だけ
            c = parse_candidates(done, mode, text)
            if c != shown:
                shown[:] = c
                on_update((shown_prefix or []) + c)

    opts = {"num_predict": min(NUM_PREDICT[mode] + len(text), 260), "temperature": TEMPERATURE[mode], "num_ctx": 1536}
    content, _ = ollama_client.chat_stream(msgs, tools=None, model=model, on_token=on_token, options=opts)
    return parse_candidates(content, mode, text)


def suggest(mode: str, text: str, context: str = "", on_update: Optional[Callable[[List[str]], None]] = None,
            model: Optional[str] = None) -> List[str]:
    """候補を返す。on_update には途中経過(確定済みの候補)を渡す。

    変換: 文全体の変換は Mozc(速く正確)。その結果を LLM が文脈で見直し、同音異義語の
          ごく小さな直しだけを2番目の候補にする。最後に元のひらがな。Mozc が無ければ LLM のみ。
    校正: LLM の直し案。変更の無い場合は空。
    敬語/続き: LLM が3通り。
    """
    mode = MODE_ALIASES.get(mode, mode)
    if not text.strip():
        return []
    if mode == "convert":
        from . import mozc_client
        kana = romaji_to_kana(text) if looks_like_romaji(text) else text
        base = mozc_client.convert(kana) if re.fullmatch(r"[ぁ-ゖー、。\s]+", kana) else None
        if base:
            cands = [base]
            if on_update:
                on_update(list(cands))
            for c in _llm("fix", base, context, None, model):
                if is_minimal_edit(base, c) and c not in cands:
                    cands.append(c)
            if kana not in cands:
                cands.append(kana)
            return cands
    return _llm(mode, text, context, on_update, model)
