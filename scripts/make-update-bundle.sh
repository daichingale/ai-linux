#!/bin/bash
# AI入りLinux 部品の更新束を作り、SHA256SUMS に署名する(公開チャネル daichingale/ai-linux-updates に置く物)。
#   ./scripts/make-update-bundle.sh <版> <出力先>     例: ./scripts/make-update-bundle.sh 1.0.0-test cache/channel/1.0.0-test
# 署名鍵はビルド機の GNUPGHOME(既定 /workspace/ai-linux-keys/gnupg)にだけあり、git には入れない。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VER="$1"; OUT="$2"
GNUPGHOME="${GNUPGHOME:-/workspace/ai-linux-keys/gnupg}"; export GNUPGHOME
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
mkdir -p "$T/usr/local/bin" "$T/usr/share/ai-linux" "$OUT"
R="$ROOT/assistant-rs/target/release"
for b in ai-assistant ai-assistant-daemon ai-researchd ai-filesearch ai-backup ai-hwprobe ai-voice ai-appcenter; do install -m 0755 "$R/$b" "$T/usr/local/bin/$b"; done
cp "$ROOT/data/catalog.json" "$T/usr/share/ai-linux/catalog.json"
printf '{"version": "%s", "commit": "%s"}\n' "$VER" "$(git -C "$ROOT" rev-parse --short HEAD)" > "$T/usr/share/ai-linux/components.json"
B="ai-linux-components-$VER.tar.gz"
tar -C "$T" --owner=0 --group=0 -czf "$OUT/$B" usr
# v1.1: 有効期限(既定 120 日)。v1.1 以降の root-helper は期限切れ・今より古い版を受け付けない
VALID_UNTIL="${VALID_UNTIL:-$(date -d '+120 days' +%F)}"
cat > "$OUT/manifest.json" <<J
{"version": "$VER", "bundle": "$B", "valid_until": "$VALID_UNTIL", "notes": "AI入りLinux $VER の部品(アシスタント・音声入力・アプリとアップデート・カタログ)。署名と SHA-256 を確認してから入れ替えます。"}
J
( cd "$OUT" && sha256sum "$B" manifest.json > SHA256SUMS && rm -f SHA256SUMS.sig && gpg --batch --yes --detach-sign -o SHA256SUMS.sig SHA256SUMS && gpgv --keyring "$ROOT/live/config/includes.chroot_after_packages/usr/share/keyrings/ai-linux-release.gpg" SHA256SUMS.sig SHA256SUMS )
ls -la "$OUT"
