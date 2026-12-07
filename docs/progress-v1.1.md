# v1.1 進捗メモ

最終更新: 2026-12-08 05:50 (Asia/Tokyo)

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

## 状況 (2026-12-08 05:50 Asia/Tokyo)
- 済み(コミット済み、ISO 未反映):
  - safety.rs: sort --compress-program / uniq の上書き / git / systemctl の --failed 抜け / ip の書き換え / nmcli の秘密表示 /
    ワイルドカード・バックスラッシュ・変数・~user / 再帰 grep(ホーム全体・/・.)/ 見えない文字(RLO・ゼロ幅)= 拒否 /
    sudo + 自分の部品名(相対パス)= 拒否。tests/safety.rs に攻撃例 29 件・拒否 5 件・引き続き確認なしで通る 9 件(全部通過)。
  - rootops.py: 束を root 専用フォルダへ複製してから確認(差し替え対策)、manifest は署名済み SHA256SUMS に載っていること、
    版は今より新しいこと(巻き戻し拒否)、valid_until(1.1.0 以降必須)。Python テスト 35 件通過。make-update-bundle.sh は 120 日の期限を書く。
  - sysctl 強化(90-ai-linux-hardening.conf)、sudo 猶予 5 分・use_pty(フックで 0440 + visudo -c)、ホーム 0700、Firefox の HTTPS のみ等、
    ollama.service のサンドボックス + AppArmor プロファイル(強制)、自前サービスの drop-in、earlyoom。
  - 速さ: fcitx5 PreloadInputMethod=False(mozc_server を使うときだけ)、blueman-applet は Bluetooth 機器があるときだけ、udisks2 は必要時起動、
    fstrim.timer をインストール後に有効。インストール後の「PCにインストール」アイコンを消す。
  - 音声入力は「確認」ダイアログ・パスワード画面には入力しない。検証用 `ai-assistant --exec-tool`、qemu-v10-verify.py --security。
- 実行中: v1.0 の基準値(このホスト、クリーンなやり直し)`logs-v11/base-installed2.log` → `artifacts/v10b-installed-measure.txt`。
  1 回目: 24.056s(10.174 + 13.881)、graphical.target 11.955s。(最初の試行は Rust ビルドと重なったので破棄: v10b-installed-measure-try1.txt)
