#!/usr/bin/env python3
"""Mozc の初期設定(config1.db)と追加辞書(user_dictionary.db)を生成する。

入力(cache/dict/ に置く。scripts/fetch-dicts.sh が取得):
  sudachidict.txt, place-names.txt   ... mozcdic-ut-* (Mozc辞書形式: 読み\\tlid\\trid\\tcost\\t表記)
  mozc/dictionary*.txt               ... Mozc本体のOSS辞書(重複除去用)
  config.proto, user_dictionary_storage.proto
出力: build/mozc/config1.db, build/mozc/user_dictionary.db
方針: Mozc 本体辞書に無い「新語」だけを、ユーザー辞書として入れる。ユーザー辞書は
変換候補の上位に出やすいので、ノイズの多い短い読みやコストの高い語は入れない。
"""
import glob
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
D = os.path.join(ROOT, "cache", "dict")
OUT = os.path.join(ROOT, "build", "mozc")
PB = os.path.join(ROOT, "build", "pb")
os.makedirs(OUT, exist_ok=True)
os.makedirs(PB, exist_ok=True)

for p in ("config.proto", "user_dictionary_storage.proto"):
    subprocess.check_call(["protoc", f"--proto_path={D}", f"--python_out={PB}", os.path.join(D, p)])
sys.path.insert(0, PB)
import config_pb2  # noqa: E402
import user_dictionary_storage_pb2 as ud  # noqa: E402

# ---------------- 設定 ----------------
cfg = config_pb2.Config()
cfg.session_keymap = config_pb2.Config.MSIME          # Windows の MS-IME 風キー操作
cfg.punctuation_method = config_pb2.Config.TOUTEN_KUTEN  # 、。
cfg.symbol_method = config_pb2.Config.CORNER_BRACKET_MIDDLE_DOT  # 「」・
cfg.space_character_form = config_pb2.Config.FUNDAMENTAL_INPUT_MODE  # スペースは入力モードに従う
cfg.history_learning_level = config_pb2.Config.DEFAULT_HISTORY    # 学習ON
cfg.use_history_suggest = True
cfg.use_dictionary_suggest = True
cfg.use_realtime_conversion = True
cfg.suggestions_size = 9                          # v1.0: 予測候補を多めに(既定 3)
cfg.use_date_conversion = True                    # 「きょう」→ 日付
cfg.use_number_conversion = True
cfg.use_symbol_conversion = True
cfg.use_calculator = True                         # 「1+2=」→ 3
cfg.use_t13n_conversion = True                    # カタカナ・英字への変換候補
cfg.use_typing_correction = True                      # タイプミス補正
cfg.use_spelling_correction = True
cfg.use_single_kanji_conversion = True
cfg.use_emoji_conversion = True
cfg.use_mode_indicator = False                        # 切替時のポップアップを出さない
cfg.use_cascading_window = False
cfg.shift_key_mode_switch = config_pb2.Config.OFF
with open(os.path.join(OUT, "config1.db"), "wb") as f:
    f.write(cfg.SerializeToString())

# ---------------- 辞書 ----------------
kana = re.compile(r"^[ぁ-ゖー]+$")
bad_surface = re.compile(r"[\s\u3000\"'\\<>{}\[\]|]|[!-/:-@\[-`{-~]{3,}")
moz = set()
for f in glob.glob(os.path.join(D, "mozc", "dictionary*.txt")):
    for l in open(f, encoding="utf8"):
        p = l.rstrip("\n").split("\t")
        if len(p) >= 5:
            moz.add((p[0], p[4]))
print("mozc entries", len(moz))

entries = {}


def add(src, pos, min_len, max_cost, limit):
    n = 0
    cand = []
    import random
    path = os.path.join(D, src + ".txt")
    if not os.path.exists(path):
        print("skip (missing)", src)
        return
    for l in open(path, encoding="utf8"):
        p = l.rstrip("\n").split("\t")
        if len(p) < 5:
            continue
        k, v, cost = p[0], p[4], int(p[3])
        if not kana.match(k) or not (min_len <= len(k) <= 14) or len(v) > 16 or k == v:
            continue
        if (k, v) in moz or (k, v) in entries or bad_surface.search(v) or cost > max_cost:
            continue
        if re.fullmatch(r"[A-Za-z0-9 ]+", v):  # 英数字だけの表記は入れない
            continue
        cand.append((k, v))
    random.Random(1).shuffle(cand)
    for kv in cand[:limit]:
        entries[kv] = pos
    n = min(len(cand), limit)
    print(src, "candidates", len(cand), "added", n)


add("sudachidict", ud.UserDictionary.PROPER_NOUN, 3, 8499, 80000)
add("place-names", ud.UserDictionary.PLACE_NAME, 5, 9000, 50000)
# v1.0: 日本語版 Wikipedia の見出し語(固有名詞・新語の予測を増やす。CC BY-SA 4.0)
add("jawiki", ud.UserDictionary.PROPER_NOUN, 3, 8000, 60000)

st = ud.UserDictionaryStorage()
d = st.dictionaries.add()
d.name = "AI Linux 追加語彙 (Sudachi/日本郵便)"
for (k, v), pos in sorted(entries.items()):
    e = d.entries.add()
    e.key, e.value, e.pos = k, v, pos
with open(os.path.join(OUT, "user_dictionary.db"), "wb") as f:
    f.write(st.SerializeToString())
print("total user-dictionary entries:", len(entries), "->", os.path.getsize(os.path.join(OUT, "user_dictionary.db")) // 1024, "KB")
