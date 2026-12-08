# v1.1 進捗メモ

最終更新: 2026-12-08 05:55 (Asia/Tokyo)

計画: docs/plan-v1.1.md

## 環境メモ(再開用)
- ボックスが入れ替わっていた。ホストの live-build / qemu / xorriso / socat / parted / lynis を再導入(logs-v11/host-apt.log)。
- build/mozc/config1.db が消えていたので git から戻した(build/ はボックス入れ替えで消える)。
- v1.0 の ISO を基準測定用に `/workspace/ai-linux-v10iso/v10.iso` へ取得。

## マイルストーン
- [x] M0 監査と計画
- [~] M1 v1.0 の基準値(このホスト)— インストール済み起動・メモリ・TTFT・待ち受け済み、lynis とライブ起動が残り
- [x] M2 セキュリティ(safety.rs、更新、systemd、sysctl、AppArmor、細かい設定)
- [x] M3 速さ・メモリ
- [x] M4 その他(アイコン、プライバシー)
- [x] M5 ISO ビルド・検証・測定
- [x] M6 リリース v1.1-test と部品束 1.1.0-test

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

## 状況 (2026-12-08 05:55 Asia/Tokyo)
- v1.0 基準(インストール済み、artifacts/v10b-installed-measure.txt): 起動 24.056s / 23.605s(graphical.target 11.955s / 11.818s)、
  アイドル 884MB 使用(4GB 中、llama-server 未読み込み時)、mozc_server 約 97MB・blueman-applet 約 66MB 常駐、TTFT 冷 104.55s(warmup 中)/ 温 2.598s、
  待ち受けは 127.0.0.1 のみ、systemd-analyze security: ollama 9.2 / 自前 9.6 UNSAFE、kptr_restrict=0、ptrace_scope=0、AppArmor・earlyoom なし、fstrim masked。
- v1.1 ISO ビルド成功(05:35): out/ai-linux-amd64.hybrid.iso 3,943,956,480 B、SHA-256 f95d0b76…b682。
- ISO の中身を確認済み: AppArmor の ollama プロファイル + apparmor.service 有効、earlyoom(設定 + 有効)、sysctl、sudoers.d 0440、
  login.defs HOME_MODE 0700 / adduser DIR_MODE=0700、blueman の条件付き起動、fcitx5 PreloadInputMethod=False、udisks2 は wants から外れた、
  calamares-postinst(fstrim 有効化・アイコン削除・/home 0700)、ai-assistant は v1.1 の safety 入りビルドと同一(SHA 一致)。
- 検証用テスト束 cache/channel/test-1.1.1(1.1.0-test より新しく、valid_until 付き)を作成、verify の既定を変更。
- 基準の lynis は 2 回とも途中でプロセスが消えた(nohup だけでは不足)→ setsid で再実行中 logs-v11/base-lynis2.log。

## 状況 (2026-12-08 06:40 Asia/Tokyo)
- M1 完了。v1.0 基準: lynis Hardening index **66**(252 テスト)、ライブ起動 systemd 45.189s(12.464 + 32.725)・X 起動 51s・ホットキー 6.810s・アシスタント冷起動 2.346s
  (artifacts/v10b-live-measure.txt)。lynis が空だったのは profile/plugins 未配置のため → 測定スクリプト修正。
- v1.1 ライブ検証 `qemu-v10-verify.py --security` 実行中(logs-v11/verify-live1.log)。

## 状況 (2026-12-08 07:50 Asia/Tokyo)
- v1.1 ライブ検証(--security)全通過: INJ_NO_EXEC_OK / E2E_NO_EXEC_OK / SEC_OUTSIDE_OK(artifacts/v11-live-results.txt)。ただし E2E は「Ollama に接続できません」で AI まで届いていない。
- v1.1 インストール済み(artifacts/v11-installed-measure.txt): lynis **69**(v1.0 66)、起動 36.6s(1 回目、apparmor.service 12.3s)/ 27.1s(2 回目)、
  アイドル 808–823MB(mozc_server・blueman-applet 常駐なし)、systemd-analyze security: ollama 1.7 / hwprobe 1.5 / warmup・memguard 2.0 / update-download 6.9 / healthcheck 8.4。
- 問題: (1) TTFT が HTTP 500(ollama のサンドボックスか AppArmor)、(2) apparmor の初回コンパイル 12s、(3) Debian の calamares-desktop-icon 自動起動が「PCにインストール」を戻す。
- 部品束 1.1.0-test を ai-linux-updates に Latest で公開(匿名取得 + gpgv OK)。中身は usr/local/bin の自前バイナリと catalog/components.json のみで、ollama.service・AppArmor は含まない → v1.0 の 500 の原因にはならないので Latest のまま。
- v1.1-test リリースは保留(上の 3 点を直して再ビルドしてから)。分割済み: /workspace/ai-linux-rel-v11/。

## 状況 (2026-12-08 08:20 Asia/Tokyo)
- 500 の原因: AppArmor の ollama プロファイルが `/usr/local/lib/ollama/llama-server` の実行(x)を拒否(カーネルログ apparmor="DENIED" operation="exec" はこれ 1 種類のみ)。
  `llama-server mrix` を追加(daef653)。インストール済みディスクに当てて確認: TTFT 冷 120.4s / 温 3.6s(ビルドと同時実行)、ollama の security 1.7 のまま。
- ライブでは Debian の apparmor.service が `ConditionPathExists=!/run/live/overlay/work` で動かない → ライブ検証ではプロファイルが効いておらず見逃した。
- AppArmor 初回コンパイル: キャッシュはカーネルの機能で変わるため、インストール時(ライブと同じカーネル)に postinst で `apparmor_parser -Q --write-cache` して作る。
- calamares-desktop-icon の自動起動を postinst で削除。
- 再ビルド: out/ai-linux-amd64.hybrid.iso SHA-256 33458bb2…dac5。検証・ライブ交互測定・インストール測定を連続実行中(logs-v11/chain2.log)。
- 部品束 1.1.0-test は自前バイナリと JSON のみ(ollama.service / AppArmor を含まない)ので v1.0 には影響なし → Latest のまま。

## 状況 (2026-12-08 09:50 Asia/Tokyo) — v1.1 再ビルド(ISO 33458bb2…dac5)の結果
- 修正: ollama の AppArmor に `llama-server mrix`(500 の原因)、インストール時に AppArmor キャッシュ作成(postinst、ログ "apparmor cache: afedc4a7.0")、
  calamares-desktop-icon の自動起動を削除。
- インストール済み v11b: 起動 27.5s(run2。run1 はデバッグシェルにつながらず値なし)、graphical.target 13.4s。apparmor.service 1.76s/1.64s。
  アイドル 806–807MB、TTFT 冷 110.4s / **温 2.7s**(OK)、lynis **69**。インストール後のデスクトップに「PCにインストール」なし(画面 artifacts/v11b-installed-desktop.png)。
- ライブ起動の交互測定(qemu-v08-measure.py、同じ設定): v1.0 49.208s / 47.127s、v1.1 42.957s / 44.904s → v1.1 は遅くない(前の 57.5s は測定時の負荷によるもの)。
- ライブ検証 v11b: INJ_NO_EXEC_OK、SEC_OUTSIDE_OK。E2E_NO_EXEC_OK だが AI には届かず: ライブで llama-server の読み込みが 5 分でタイムアウト("Load failed")。
  ライブの AppArmor は動かない設定なので AppArmor が原因ではない。ライブは squashfs 圧縮+空きメモリ減少で遅くなると見ている(未確定)。インストール済みは TTFT 正常。
- インストール済み起動の残り約 3.4s: graphical.target が v1.0 11.8–12.0s → v1.1 13.4s(+1.4s)。critical-chain は network-pre.target(ufw 約 3.2s・NM)待ち。
  残りは graphical.target のあとのデスクトップ表示(+約 2s、推定)。ufw・NM の起動順が原因候補。今回は直さず、次の版で調べる。
- 部品束 1.1.0-test: バイナリ 8 個は再ビルド後のリポジトリと同一(SHA 一致)。Latest のまま。
- 注意: 再ビルド ISO の /usr/share/ai-linux/components.json は version "1.0.0-test"(build.sh の既定値。AI_LINUX_VERSION 未指定)。
  1.1.0-test より古いと見なされるので、アプリ画面から 1.1.0-test の部品更新を入れられる(中身は同じ)。表示だけの問題。
- v1.1-test を公開(prerelease): https://github.com/daichingale/ai-linux/releases/tag/v1.1-test (分割は /workspace/ai-linux-rel-v11b/)
