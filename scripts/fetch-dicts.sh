#!/bin/bash
# Mozc 追加辞書の元データを cache/dict/ に取得する(初回のみ。ビルド時に build.sh が呼ぶ)。
#   mozcdic-ut-sudachidict  (Apache-2.0, Works Applications の SudachiDict 由来)
#   mozcdic-ut-place-names  (日本郵便の郵便番号データ由来。著作権を主張しない = パブリックドメイン)
#   Mozc 本体の OSS 辞書(重複する語を入れないための照合用。ISOには入れない)
set -euo pipefail
D="$(cd "$(dirname "$0")/.." && pwd)/cache/dict"
mkdir -p "$D/mozc"
GH=https://raw.githubusercontent.com
get() { [ -s "$2" ] || { echo "取得: $1"; curl -fL --retry 3 -o "$2.part" "$1" && mv "$2.part" "$2"; }; }
for n in sudachidict place-names jawiki; do
  if [ ! -s "$D/$n.txt" ]; then
    get "$GH/utuhiro78/mozcdic-ut-$n/main/mozcdic-ut-$n.txt.bz2" "$D/$n.txt.bz2"
    bzip2 -dkf "$D/$n.txt.bz2" 2>/dev/null || bunzip2 -kf "$D/$n.txt.bz2"
    # bz2 から展開した名前は mozcdic-ut-*.txt のことがある
    [ -s "$D/$n.txt" ] || mv "$D/mozcdic-ut-$n.txt" "$D/$n.txt"
  fi
done
echo '[Apache License, Version 2.0](https://github.com/WorksApplications/SudachiDict/blob/develop/LEGAL)' > "$D/LICENSE-sudachidict"
echo '[CC BY-SA 4.0](https://github.com/utuhiro78/mozcdic-ut-jawiki) 日本語版ウィキペディアの見出し語から作成' > "$D/LICENSE-jawiki"
printf '[Public Domain](https://www.post.japanpost.jp/zipcode/dl/readme.html)\n\n> 郵便番号データに限っては日本郵便株式会社は著作権を主張しません。\n' > "$D/LICENSE-place-names"
for i in 00 01 02 03 04 05 06 07 08 09; do
  get "$GH/google/mozc/master/src/data/dictionary_oss/dictionary$i.txt" "$D/mozc/dictionary$i.txt"
done
get "$GH/google/mozc/master/src/protocol/config.proto" "$D/config.proto"
get "$GH/google/mozc/master/src/protocol/user_dictionary_storage.proto" "$D/user_dictionary_storage.proto"
echo "辞書データ: OK"
