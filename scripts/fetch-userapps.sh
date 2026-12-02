#!/bin/bash
# 利用者(daichingale)の自作アプリのうち、Linux で軽く動くものを取得・ビルドして ISO に入れる(読み取りのみ、元のリポジトリは変更しない)。
#   markdown-pocket … Rust 製 Markdown エディター(バイナリ)
#   jinkei          … Rust 製マーチングドリル設計(バイナリ。`jinkei edit` がブラウザで GUI を開く)
#   wavestudio      … オフライン HTML 音声エディター(launch.py が ffmpeg 橋渡しつきで開く)
#   frameforge      … ブラウザ内動画エディター(静的ファイルを ai-linux-webapp が 127.0.0.1 で配信)
# 取得した版は cache/userapps/VERSIONS に残す。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/cache/userapps-src"
OUT="$ROOT/cache/userapps"
export PATH="${HOME}/.cargo/bin:${PATH}"
mkdir -p "$SRC"
rm -rf "$OUT"; mkdir -p "$OUT/bin" "$OUT/share"
: > "$OUT/VERSIONS"
for r in markdown-pocket jinkei wavestudio frameforge; do
  if [ ! -d "$SRC/$r/.git" ]; then git clone -q --depth 1 "https://github.com/daichingale/$r.git" "$SRC/$r"; fi
  echo "$r $(git -C "$SRC/$r" rev-parse HEAD)" >> "$OUT/VERSIONS"
done
( cd "$SRC/markdown-pocket" && cargo build --release -q )
( cd "$SRC/jinkei" && cargo build --release -q )
install -m 0755 "$SRC/markdown-pocket/target/release/markdown-pocket" "$OUT/bin/markdown-pocket"
install -m 0755 "$SRC/jinkei/target/release/jinkei" "$OUT/bin/jinkei"
strip "$OUT/bin/"* 2>/dev/null || true
mkdir -p "$OUT/share/wavestudio" "$OUT/share/frameforge"
( cd "$SRC/wavestudio" && cp -a index.html WaveStudio.html app.js engine.js collaboration.js recovery.js style.css launch.py README.md "$OUT/share/wavestudio/" )
( cd "$SRC/frameforge" && cp -a index.html src README.md "$OUT/share/frameforge/" )
du -sh "$OUT"/bin/* "$OUT"/share/*
