# v1.1 進捗メモ

最終更新: 2026-12-08 05:20 (Asia/Tokyo)

計画: docs/plan-v1.1.md

## 環境メモ(再開用)
- ボックスが入れ替わっていた。ホストの live-build / qemu / xorriso / socat / parted / lynis を再導入(logs-v11/host-apt.log)。
- build/mozc/config1.db が消えていたので git から戻した(build/ はボックス入れ替えで消える)。
- v1.0 の ISO を基準測定用に `/workspace/ai-linux-v10iso/v10.iso` へ取得。

## マイルストーン
- [x] M0 監査と計画
- [ ] M1 v1.0 の基準値(このホスト)
- [ ] M2 セキュリティ(safety.rs、更新、systemd、sysctl、AppArmor、細かい設定)
- [ ] M3 速さ・メモリ
- [ ] M4 その他(アイコン、プライバシー)
- [ ] M5 ISO ビルド・検証・測定
- [ ] M6 リリース v1.1-test と部品束 1.1.0-test
