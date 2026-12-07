# v1.1 計画(セキュリティ・高速化・内部の手入れ)

作成: 2026-12-08 05:20 (Asia/Tokyo)。基準は v1.0-test(master 8ec84fd)。
守ること: 危険な操作は必ず確認、自己改変は拒否、v0.9 のデュアルブートの安全性、8GB 機が対象。
測定条件は v0.9/v1.0 と同じ(QEMU TCG qemu64 4GB/4CPU。ライブ = qemu-v08-measure.py、インストール済み = qemu-v10-installed-boot.py)。
ボックスが入れ替わったので、v1.0 の数値もこのホストで取り直して比べる。

## 監査で見つかったこと(要点)
- AI のコマンド実行(assistant-rs/src/safety.rs): 「確認なしで実行してよい」判定に抜け道がある。
  ファイル・ウェブ・検索索引に仕込まれた文章(プロンプトインジェクション)が AI に言わせたコマンドが、確認なしで動く可能性がある。
  - `sort --compress-program=sh …`(任意のプログラムを実行)、`uniq a b`(b を上書き)
  - `git log` / `git diff`(他人のリポジトリの .git/config にある core.pager・fsmonitor などで任意のコマンドが動く)
  - `systemctl stop X --failed`(--failed があれば何でも通る)、`ip link set … down` など
  - `nmcli … --show-secrets`(Wi-Fi のパスワードを読む)
  - ワイルドカード・バックスラッシュ・変数で機密パスの判定をすり抜ける(`cat ~/.ss*/id*`、`cat ~/.s\sh/id_rsa`)
  - 見た目を入れ替える制御文字(RLO など)で、確認画面のコマンドの見た目と中身を変えられる
  - sudo と相対パス(`cd /usr/lib && sudo cp x ai-linux/…`)で自己改変の拒否が「確認」に下がる
- 部品更新(rootops.py): 署名は確認しているが、古い署名済みの束に戻す攻撃(ロールバック)と期限切れの束を防いでいない。
  確認したファイルを後から差し替えられる(確認と適用の間に別ファイルを開き直す)。
- systemd: Ollama(127.0.0.1 のみで待ち受け、OK)や自前のサービスにサンドボックス設定がない。AppArmor が入っていない。
- sysctl: メモリ関係だけで、カーネル情報の秘匿・ptrace 制限・ネットワークの基本の守りがない。
- Firefox: テレメトリは止めているが、HTTPS のみモードなどは未設定。sudo の猶予は既定の 15 分。新しいホームが他人に読める(0755)。
- 速さ: インストール後も mozc_server(98MB)と blueman-applet(67MB)がアイドルで常駐。fstrim.timer がマスクされたままで SSD の TRIM が動かない。
  udisks2 を起動時に必ず立ち上げている(必要時起動できる)。メモリ不足のときの守り(earlyoom/oomd)がない。
- その他: インストール後もデスクトップに「PCにインストール」アイコンが残る。

## 優先順位つきの項目
各項目: なぜ / 危険(壊すもの) / 確かめ方

### P1 セキュリティ(必須)
1. **AI のコマンド判定の抜け道をふさぐ**(safety.rs)
   - なぜ: 確認なしで動くコマンドが、インジェクションで任意コード実行・上書き・秘密の読み取りに使える。
   - 危険: 今まで確認なしだった読み取りコマンドの一部が確認つきになる(git の閲覧など)。
   - 確かめ: tests/safety.rs に攻撃例を追加(すべて CONFIRM か DENY)。QEMU で「ファイルに仕込んだ指示」で確認なし実行が起きないこと。
2. **部品更新のロールバック防止と有効期限**(rootops.py、make-update-bundle.sh)
   - なぜ: 古い・脆弱な署名済み束に戻されるのを防ぐ。
   - 危険: manifest の書式を変える。v1.0 の更新画面が新しい束を受け付けるよう、追加の項目だけにする(互換)。
   - 確かめ: 単体テスト(同じ版・古い版・期限切れ・manifest 改ざん・差し替え → 拒否、新しい版 → 適用)、QEMU の適用→取り消し。
   - 束は root だけが読める一時フォルダへ複製してから確認・適用する(差し替え対策)。
3. **systemd のサンドボックス**(ollama、自前のサービス)
   - なぜ: AI のエンジンなど外から入力を受けるものが乗っ取られても被害を小さくする。
   - 危険: 書き込みが必要な場所を塞ぐと動かなくなる。モデルの取得(ネット)は残す。
   - 確かめ: `systemd-analyze security` の点数、QEMU で AI 応答・モデル一覧・更新の検証が通る。
4. **sysctl の強化**: kptr_restrict=2、dmesg_restrict=1、unprivileged_bpf_disabled=1、bpf_jit_harden=2、ptrace_scope=1、
   protected_fifos/regular=2、rp_filter=1(lose 2 ではなく strict は避け 2)、syncookies、ICMP リダイレクト無視、kexec 無効、sysrq 制限。
   - 危険: ptrace_scope=1 で同じユーザーのデバッガ接続に sudo が要る(普通の利用には影響なし)。
   - 確かめ: QEMU で sysctl -a の値、lynis。
5. **AppArmor を入れて Ollama にプロファイル**(enforce)
   - 危険: プロファイルの穴で Ollama が動かない → QEMU で応答を確認。だめなら complain に下げる。
   - 確かめ: aa-status、AI の応答。
6. **細かい設定**: sudo の猶予 5 分と use_pty、新しいホームは 0700(HOME_MODE)、Firefox の HTTPS のみ・Pocket/研究/スポンサー無効、
   ufw の既定(入は拒否)と待ち受けの確認(ss -tulpn)、自動のセキュリティ更新が有効か。
7. **lynis** をインストール済みの QEMU で v1.0 と v1.1 の両方で走らせて点数を比べる。

### P2 速さ・メモリ
8. mozc_server をアイドルで起動しない(使うときだけ)/ blueman-applet は Bluetooth があるときだけ。目標: アイドル −100〜160MB。
9. udisks2 を起動時の必須から外す(D-Bus で必要時起動)、fstrim.timer をインストール後に有効(週 1 回、起動時ではない)。
10. earlyoom を入れる(8GB 機でメモリが尽きたとき画面が固まらないように、Ollama を先に止める)。
11. journald はライブでは揮発(RAM のみ)。
12. 測定: ライブ/インストール後の起動、アイドル RAM、AI の最初のトークンまでの時間(perf.sh の ttft)、音声の文字起こし時間。
    Rust のリリース設定(LTO、codegen-units=1、panic=abort、strip)は v0.6 から済み。Ollama は flash-attn・KV q8・keep-alive 済み。

### P3 その他
13. インストール後の「PCにインストール」アイコンを消す(calamares-postinst で /etc/skel と各ホームから外す)。
14. プライバシー: popularity-contest なし、テレメトリなしを確認(Firefox は policies)。

### 見送り(理由)
- **LUKS 全体暗号化をインストーラーで選べるようにする**: v0.8 で起動を速くするため cryptsetup-initramfs を外した。選んだときだけ入れる仕組みと、
  実機でのパスフレーズ入力(Plymouth)の確認が必要なので v1.2 で。
- **lockdown=integrity**: Secure Boot のときは Debian のカーネルが自動で lockdown する。Secure Boot なしで強制すると NVIDIA など後から入れる
  ドライバが読めなくなるので付けない。init_on_alloc は Debian の既定で有効。
- **署名鍵のパスフレーズ化/オフライン化**: 鍵を作り直すと v1.0 の ISO が更新を受け取れなくなる。今の鍵は git 外・0700 のまま使い、
  失効証明書を別に保管する手順を docs に書く。
- **initramfs を zstd に**: lz4 のほうが展開が速いので変えない。

## 進め方
1. この計画と progress を commit/push。
2. v1.0 の基準値をこのホストで取り直す(ライブ・インストール後・lynis・ttft)。
3. P1 → P2 → P3 を実装、テスト(cargo test、python のテスト)。
4. ISO を再ビルド、qemu-v10-verify.py と新しいセキュリティテスト、測定。
5. 分割・リリース v1.1-test、部品束 1.1.0-test を ai-linux-updates の最新に。
