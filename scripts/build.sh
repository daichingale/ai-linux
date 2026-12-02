#!/bin/bash
# ISOをビルドする。要 root(sudo) / Debian系ホスト / 空き20GB以上。
#   ./scripts/build.sh            モデル入り (約3GB)
#   NO_MODEL=1 ./scripts/build.sh モデルなし (初回に ai-linux-model-pull で取得)
# プロキシ経由でしか外に出られない環境: APT_PROXY=http://host:port HTTPS_PROXY=... を付ける
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
"$ROOT/scripts/fetch-assets.sh"
INC="$ROOT/live/config/includes.chroot_after_packages"
rm -rf "$INC/usr/local/lib/ollama" "$INC/usr/lib/ai-linux/ai_assistant" "$INC/usr/share/ai-linux"
mkdir -p "$INC/usr/local/lib" "$INC/usr/share/ai-linux" "$INC/usr/lib/ai-linux" "$INC/usr/local/bin"
# 常駐アシスタントは Rust (LTO/strip)。付属の進化・rootops・診断は Python のまま残す。
export PATH="${HOME}/.cargo/bin:/usr/local/cargo/bin:${PATH}"
if ! command -v cargo >/dev/null 2>&1; then
  echo "cargo が必要です (常駐アシスタントのリリースビルド)" >&2
  exit 1
fi
( cd "$ROOT/assistant-rs" && cargo build --release --locked --workspace )
install -m 0755 "$ROOT/assistant-rs/target/release/ai-assistant" "$INC/usr/local/bin/ai-assistant"
install -m 0755 "$ROOT/assistant-rs/target/release/ai-assistant-daemon" "$INC/usr/local/bin/ai-assistant-daemon"
install -m 0755 "$ROOT/assistant-rs/target/release/ai-researchd" "$INC/usr/local/bin/ai-researchd"
install -m 0755 "$ROOT/assistant-rs/target/release/ai-filesearch" "$INC/usr/local/bin/ai-filesearch"
install -m 0755 "$ROOT/assistant-rs/target/release/ai-backup" "$INC/usr/local/bin/ai-backup"
install -m 0755 "$ROOT/assistant-rs/target/release/ai-hwprobe" "$INC/usr/local/bin/ai-hwprobe"
# --- v1.0: 音声入力(whisper.cpp + 同梱 base モデル)・アプリとアップデート・カタログ・自作アプリ ---
install -m 0755 "$ROOT/assistant-rs/target/release/ai-voice" "$INC/usr/local/bin/ai-voice"
install -m 0755 "$ROOT/assistant-rs/target/release/ai-appcenter" "$INC/usr/local/bin/ai-appcenter"
"$ROOT/scripts/fetch-whisper.sh"
rm -rf "$INC/usr/lib/ai-linux/whisper" "$INC/usr/lib/ai-linux/userapps"
mkdir -p "$INC/usr/lib/ai-linux/whisper" "$INC/usr/share/ai-linux/whisper" "$INC/usr/lib/ai-linux/userapps"
cp -a "$ROOT/cache/whisper-bin/." "$INC/usr/lib/ai-linux/whisper/"
cp "$ROOT/cache/whisper/ggml-base-q5_1.bin" "$INC/usr/share/ai-linux/whisper/"
cp "$ROOT/data/catalog.json" "$INC/usr/share/ai-linux/catalog.json"
printf '{"version": "%s", "commit": "%s"}\n' "${AI_LINUX_VERSION:-1.0.0-test}" "$(git -C "$ROOT" rev-parse --short HEAD)" > "$INC/usr/share/ai-linux/components.json"
"$ROOT/scripts/fetch-userapps.sh"
install -m 0755 "$ROOT/cache/userapps/bin/"* "$INC/usr/local/bin/"
cp -a "$ROOT/cache/userapps/share/." "$INC/usr/lib/ai-linux/userapps/"
cp "$ROOT/cache/userapps/VERSIONS" "$INC/usr/lib/ai-linux/userapps/VERSIONS"
cp -a "$ROOT/cache/ollama-x/bin/ollama" "$INC/usr/local/bin/ollama"
cp -a "$ROOT/cache/ollama-x/lib/ollama" "$INC/usr/local/lib/ollama"
cp -a "$ROOT/ai-assistant/ai_assistant" "$INC/usr/lib/ai-linux/ai_assistant"
find "$INC/usr/lib/ai-linux/ai_assistant" -name __pycache__ -prune -exec rm -rf {} +
# --- Mozc の初期設定と追加辞書 (日本語入力の精度向上) ---
"$ROOT/scripts/fetch-dicts.sh"
[ -s "$ROOT/build/mozc/user_dictionary.db" ] || python3 "$ROOT/tools/gen-mozc-data.py"
rm -rf "$INC/etc/skel/.config/mozc" "$INC/usr/share/licenses/ai-linux"
mkdir -p "$INC/etc/skel/.config/mozc" "$INC/usr/share/licenses/ai-linux"
cp "$ROOT/build/mozc/config1.db" "$ROOT/build/mozc/user_dictionary.db" "$INC/etc/skel/.config/mozc/"
chmod 700 "$INC/etc/skel/.config/mozc"; chmod 600 "$INC/etc/skel/.config/mozc"/*
cp "$ROOT/cache/dict/LICENSE-sudachidict" "$ROOT/cache/dict/LICENSE-place-names" "$ROOT/cache/dict/LICENSE-jawiki" "$ROOT/docs/DICTIONARIES.md" "$INC/usr/share/licenses/ai-linux/"
# --- 見た目(WhiteSurテーマ・アイコン・Plankテーマ)。取得は fetch-theme.sh、壁紙/ロゴ類は includes に入っている ---
"$ROOT/scripts/fetch-theme.sh"
# ロゴ・スプラッシュ画像を生成(ソースは tools/gen-logo.py)
python3 "$ROOT/tools/gen-logo.py"
python3 "$ROOT/tools/gen-branding.py" \
  "$INC/usr/share/backgrounds/ai-linux" \
  "$INC/usr/share/icons/hicolor/scalable/apps/ai-linux-logo.svg" \
  "$INC/etc/calamares/branding/debian"
rm -rf "$INC/usr/share/themes" "$INC/usr/share/plank" "$INC/usr/share/icons/WhiteSur" "$INC/usr/share/icons/WhiteSur-dark"
mkdir -p "$INC/usr/share/themes" "$INC/usr/share/plank" "$INC/usr/share/icons"
cp -a "$ROOT/cache/theme/usr/share/themes/." "$INC/usr/share/themes/"
cp -a "$ROOT/cache/theme/usr/share/plank/." "$INC/usr/share/plank/"
cp -a "$ROOT/cache/theme/usr/share/icons/." "$INC/usr/share/icons/"
cp "$ROOT/cache/theme/licenses/"* "$ROOT/docs/THEME.md" "$INC/usr/share/licenses/ai-linux/"
cp "$ROOT/cache/flathub.flatpakrepo" "$INC/usr/share/ai-linux/"
if [ -z "${NO_MODEL:-}" ]; then rsync -a --exclude="*.box-store-snap-*" --link-dest="$ROOT/cache/models" "$ROOT/cache/models/" "$INC/usr/share/ai-linux/ollama-models/"; fi

cd "$ROOT/live"
sudo -E env APT_PROXY="${APT_PROXY:-}" lb clean >/dev/null 2>&1 || true
sudo -E env APT_PROXY="${APT_PROXY:-}" lb config
sudo -E env APT_PROXY="${APT_PROXY:-}" lb build
mkdir -p "$ROOT/out"
# (一部の環境ではスナップショット用の複製ファイルが live/ に混入するので除く)
if ls "$ROOT"/live/binary/live/*.box-store-snap-* >/dev/null 2>&1; then
  ISO="$(ls "$ROOT"/live/*.iso | head -1)"
  sudo xorriso -indev "$ISO" -outdev "$ISO.clean" -rm '/live/*.box-store-snap-*' -- -boot_image any replay
  sudo mv -f "$ISO.clean" "$ISO"
fi
sudo mv -f "$ROOT"/live/*.iso "$ROOT/out/" 
ls -lh "$ROOT/out"/*.iso
