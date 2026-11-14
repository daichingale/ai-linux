#!/usr/bin/env python3
"""tools/mozc-testset.tsv (読み<TAB>期待) を現在の HOME の Mozc 設定で変換し、正解率を出す。"""
import importlib.util
import sys

spec = importlib.util.spec_from_file_location("me", __file__.replace("mozc-run-testset", "mozc-eval"))
me = importlib.util.module_from_spec(spec)
spec.loader.exec_module(me)

BASE = {"あ": "a", "い": "i", "う": "u", "え": "e", "お": "o", "か": "ka", "き": "ki", "く": "ku", "け": "ke", "こ": "ko",
        "さ": "sa", "し": "si", "す": "su", "せ": "se", "そ": "so", "た": "ta", "ち": "ti", "つ": "tu", "て": "te", "と": "to",
        "な": "na", "に": "ni", "ぬ": "nu", "ね": "ne", "の": "no", "は": "ha", "ひ": "hi", "ふ": "hu", "へ": "he", "ほ": "ho",
        "ま": "ma", "み": "mi", "む": "mu", "め": "me", "も": "mo", "や": "ya", "ゆ": "yu", "よ": "yo",
        "ら": "ra", "り": "ri", "る": "ru", "れ": "re", "ろ": "ro", "わ": "wa", "を": "wo", "ん": "nn",
        "が": "ga", "ぎ": "gi", "ぐ": "gu", "げ": "ge", "ご": "go", "ざ": "za", "じ": "zi", "ず": "zu", "ぜ": "ze", "ぞ": "zo",
        "だ": "da", "ぢ": "di", "づ": "du", "で": "de", "ど": "do", "ば": "ba", "び": "bi", "ぶ": "bu", "べ": "be", "ぼ": "bo",
        "ぱ": "pa", "ぴ": "pi", "ぷ": "pu", "ぺ": "pe", "ぽ": "po", "ー": "-", "ぁ": "xa", "ぃ": "xi", "ぅ": "xu", "ぇ": "xe", "ぉ": "xo"}
SMALL = {"ゃ": "ya", "ゅ": "yu", "ょ": "yo"}


def to_romaji(k):
    out, i = "", 0
    while i < len(k):
        c = k[i]
        if c == "っ" and i + 1 < len(k):
            nxt = to_romaji(k[i + 1])
            out += nxt[0]
            i += 1
            continue
        r = BASE.get(c, c)
        if i + 1 < len(k) and k[i + 1] in SMALL:
            r = r[:-1] + SMALL[k[i + 1]] if r[-1] in "aiueo" and len(r) >= 2 else r
            r = (r[:-2] if False else r)
            i += 1
        out += r
        i += 1
    return out


if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else "tools/mozc-testset.tsv"
    m = me.Mozc()
    ok = tot = 0
    for line in open(path, encoding="utf8"):
        if "\t" not in line:
            continue
        k, exp = line.rstrip("\n").split("\t")
        full, _ = m.full(to_romaji(k))
        good = full == exp
        ok += good
        tot += 1
        print("OK " if good else "NG ", k, "->", full, "" if good else f"(期待 {exp})")
    print(f"正解 {ok}/{tot}")
