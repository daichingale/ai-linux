# v1.0 進捗メモ

最終更新: 2026-12-03 16:55 (Asia/Tokyo)

目標: 毎日使うメインPC(「Macを超える」)。音声入力・基本ライブラリ同梱・アプリとアップデートのセンター・
日本語入力の予測・楽譜/波形編集/Office・利用者自作アプリの取り込み。

## 環境メモ(再開用)
- ボックスが入れ替わり、`out/` と host の live-build/qemu が消えていた。`logs-v10/host-apt.log` で再導入済み
  (live-build qemu-system-x86 ovmf xorriso cmake open-jtalk hts-voice(contrib を host の apt に追加))。
- whisper.cpp v1.8.2 を `third_party-src/whisper.cpp`(git 管理外)に取得、`wbuild/` で
  GGML_BACKEND_DL + CPU 全バリアント(sse42〜sapphirerapids)の共有ライブラリ構成でビルド済み。
- モデル: `cache/whisper/ggml-base-q5_1.bin`(ISO同梱予定)、small-q5_1 / large-v3-turbo-q5_0(ダウンロード用、ハッシュ確認用)。
- 利用者リポジトリの調査: `/workspace/ai-linux-survey/`(読み取り専用の浅いクローン)。

## 決定事項
(作業しながら追記)

## マイルストーン
- [x] M1 音声入力(ai-voice、Super+V 口述 / Super+Shift+V AIに話す、マイク表示、読み上げ)
- [x] M2 同梱ライブラリ(LibreOffice、MuseScore、python3-venv 等)・IME 調整
- [x] M3 アプリとアップデート(ai-appcenter、背景ダウンロード、スナップショット、apt 取り消し、部品チャネル、モデル)
- [x] M4 自作アプリの取り込み
- [x] M5 ISO ビルド、QEMU 測定、スクリーンショット
- [x] M6 リリース v1.0-test

## 状況 (2026-12-02 11:20 Asia/Tokyo)
- M1 済み(コミット済み): ai-voice、ask アクション、ai-linux-say、ショートカット、hwprobe の voice_model/upgrade_llm。
  精度は artifacts/v10-voice-accuracy.tsv。small は base より良くなかったので 8GB 級は base、14GB 以上は large-v3-turbo を勧める。
- M3 のうち root 側(rootops.py: updates-download/apply、apt-undo、whisper-pull、component-apply/rollback)と tests/test_v10.py は済み。
  署名鍵: 秘密鍵は /workspace/ai-linux-keys/gnupg(git 外・パスフレーズなし)、公開鍵は usr/share/keyrings/ai-linux-release.gpg。
- 次: ai-appcenter(GTK, workspace に追加)、更新タイマーと通知、パッケージ追加(LibreOffice、musescore3、python3-venv、git、libgomp1、open-jtalk 一式)、
  Mozc 調整、自作アプリの取り込み(調査結果は最終報告の表)、build.sh、ISO ビルド、QEMU 測定、リリース。

## 状況 (2026-12-02 11:45 Asia/Tokyo)
- M2: `live/config/package-lists/mainpc.list.chroot`(LibreOffice Writer/Calc/Impress + ja + gtk3、musescore3 + small 音源、python3-venv/pip、git、
  GStreamer good/bad、libgomp1、Open JTalk 一式、mozc-utils-gui、GL/EGL)。Mozc: 予測候補 9、日付/計算/変換候補、Wikipedia 見出し語 6 万語を追加、
  fcitx5 で 変換=日本語 / 無変換=英数。
- M3: `ai-appcenter`(アプリ / アップデート / モデル / AI入りLinux)、`data/catalog.json`、`「〇〇入れて」`(fast_cmds の catalog 経路)、
  タイマー `ai-linux-update-download.timer`(system, インストール後のみ)と `ai-linux-update-notify.timer`(user)、apt のキャッシュ保持。
  状態ファイルは `/var/cache/ai-linux/updates/status.json`(利用者も読める)。ダウンロードした音声モデルは `/var/lib/ai-linux-models/whisper`。
- 更新チャネル: `/etc/ai-linux/update-channel.conf` の URL=https://github.com/daichingale/ai-linux-updates/releases/latest/download。
  束は `scripts/make-update-bundle.sh <版> <出力先>`(署名は /workspace/ai-linux-keys/gnupg、git 外)。`cache/channel/1.0.0-test` に公開用一式を作成済み。
  公開リポジトリ ai-linux-updates の作成は利用者の承認待ち(未作成)。
- M4: `scripts/fetch-userapps.sh`(markdown-pocket 7.5MB, jinkei 11MB, wavestudio 212KB, frameforge 160KB を同梱)。ウェブ版の起動項目: スマブラ確定反撃(Vercel)、
  Kanade、ScoreForge OMR(読み取りサーバーが別に必要)、QRDrop(スマホが同じ URL を開くのでオンライン)。DrillForge はビルド成功(47MB, tar.gz 23MB)、
  カタログの kind=download(チャネルの apps リリースから取得、SHA-256 固定)。rogix-abyss / waiwai-call は見送り。
- M5: ISO ビルド中(logs-v10/build3.log)。live/cache/bootstrap が壊れていた(空ディレクトリ欠落)ので消して作り直し。
  検証は `scripts/qemu-v10-verify.py --iso out/ai-linux-amd64.hybrid.iso --tag v10-live`。

## 状況 (2026-12-02 12:30 Asia/Tokyo) — 再開用メモ
- ISO 1.0.0-test ビルド成功(build3.log、3,942,645,760 B、v0.9 比 +322MB)。
- ライブ検証 `qemu-v10-verify.py` 実施(`artifacts/v10-live-results.txt`, `artifacts/v10-*.png`): アイドル 933MB/3921MB、音声 2 本とも正しく文字起こし(TCG で各 133s)、
  口述で Mousepad に入力、部品チャネル署名 OK・適用→ロールバック OK、IME「今日はいい天気です」、LibreOffice/MuseScore/Audacity/markdown-pocket/jinkei 起動 OK。
  修正(568cc90, ISO 未反映): コンポジタなしでマイク表示が重なる→不透明に、Firefox 初回ページ抑止 policies.json、検証スクリプト(ポート 18765、ANSI 除去、待ち時間)。
- 起動の後退: 同じホスト・同じ設定で v0.9 = 47.054s(kernel 10.547 + userspace 36.506)、v1.0(v10-verify の CPU 指定) = 65.547s(20.214 + 45.333)。
  v0.8 測定スクリプトで v1.0 を同条件測定中(`artifacts/v10-m08-*`)。v0.9 ISO は `/workspace/ai-linux-v09iso/v09.iso`(SHA 一致)。
- 残り: 後退の原因修正 → 再ビルド → 再検証 → `scripts/qemu-v10-installed.sh`(未実行、v0.9 23.6s と比較) → 分割・sha256・USB Writer → v1.0-test リリース。
  公開リポジトリ ai-linux-updates は作らない(利用者待ち)。

## 起動時間の調査 (2026-12-02 12:50 Asia/Tokyo)
- 65.5s は測定条件の違いだった。`qemu-v10-verify.py` は Whisper のために `-cpu qemu64,+ssse3,+sse4.1,+sse4.2,+popcnt` と intel-hda を付けており、
  TCG ではこれだけで kernel 10→20s 程度遅くなる。v0.8/v0.9 と同じ `qemu-v08-measure.py`(qemu64)では:
  - v0.9: 47.054s(10.547 + 36.506)、X_OK up=48、ASSISTANT_UP up=59
  - v1.0(ビルド build3): 47.671s(10.473 + 37.197)、X_OK up=49、ASSISTANT_UP up=59、常駐 RSS 6,188 kB
- blame / critical-chain(`scripts/qemu-blame.py`、`artifacts/v09b-blame.txt` / `v10b-blame.txt`): 同条件で v0.9 51.8s / v1.0 49.1s(ばらつき ±2s)。
  v1.0 で増えたサービスは起動経路に無い(更新タイマーは OnBootSec=15min/25min、ライブでは Condition で止まる)。
  重いのは live-config 約 21s(ライブ専用、v0.9 と同じ)と blueman-mechanism 約 8s(multi-user.target の直前)。
- 対策(build4): blueman-mechanism を常時起動から外す(D-Bus で必要時起動)、print-applet を自動起動しない、更新通知もライブでは動かさない。

## 状況 (2026-12-02 13:15 Asia/Tokyo)
- build4 成功(logs-v10/build4.log): blueman-mechanism 無効、print-applet 非表示、マイク表示修正、Firefox policies 入り。
  SHA-256 fe7694a9f426e6746f70f93894e185fbd42e260c3eb671ae9a5b6e697c7abb55
- 次: qemu-v08-measure(同条件の起動時間)→ qemu-v10-verify → qemu-v10-installed.sh → 分割・リリース。
- build4 の起動(同条件 qemu64): qemu-v08-measure 48.357s(13.622 + 34.735、X_OK up=54、ASSISTANT_UP up=66、常駐 6,092 kB、ホットキー 6.694s)、
  qemu-blame 45.251s(11.597 + 33.653、graphical.target 32.0s。build3 は 36.2s)。blueman-mechanism が経路から消え、
  userspace は v0.9 の 36.5s より 2〜3s 短い。kernel 部分(initrd の展開とライブ媒体の検出)は TCG のばらつきで 10〜14s。
  残りの大物は live-config 約 20s(ライブ専用。インストール後は無い)。`artifacts/v10c-blame.txt`。

## 状況 (2026-12-02 14:15 Asia/Tokyo)
- build4(SHA-256 fe7694a9…abb55、3,942,645,760 B)で `qemu-v10-verify.py` 再実行(logs-v10/verify-live2.log、artifacts/v10-live-results.txt):
  - 起動(verify の CPU 指定) 42.063s(9.586 + 32.476)、graphical.target 30.5s、X_OK up=48、ASSISTANT_UP up=59、常駐 6,136 kB、アイドル 923MB/3921MB。
  - 音声: tts1/tts2 とも正しく文字起こし(TCG で 136s / 123s)。スクリプトの待ち 400s が足りず VOICET が timeout 扱い→口述の確認がずれたが、
    後の `v10-appcenter.png` で Mousepad に口述文が入っているのを確認。待ちを 900s に変更。
  - マイク表示は不透明で読める(`v10-voice-dictated.png`)。部品チャネル署名 OK・適用→ロールバック OK、IME「今日はいい天気です」(`v10-ime.png`)、
    LibreOffice Writer/Calc 2s、MuseScore3 6s、Audacity 6s、markdown-pocket 5s、jinkei 33s、wavestudio 9s、frameforge 7s すべて起動。
- 起動の後退の結論: 65.5s は測定条件(Whisper 用 CPU 指定 + intel-hda)による差。同条件(qemu-v08-measure)では v0.9 47.1s / build4 48.4s(kernel のばらつき)、
  userspace は 36.5s → 34.7s、blame では 45.3s。
- 分割: `/workspace/ai-linux-release-v10/`(part0/part1 1,782,579,200 B + part2 377,487,360 B、.sha256、v0.9-test の AI-Linux-USB-Writer.exe)。結合 SHA 一致。
- 実行中: `scripts/qemu-v10-installed.sh`(logs-v10/installed.log、artifacts/v10-installed.txt)。

## インストール済みの起動 (2026-12-02 14:55 Asia/Tokyo)
- `qemu-v10-installed.sh`: 無人インストール OK(290s、mode=erase、EFI)。ルート使用量 6.4G。ホストに parted が無くなっていたので再導入。
- 同スクリプトのシリアル(デバッグシェル)の読み取りが socat の早期切断で空になったため、後半を `scripts/qemu-v10-installed-boot.py`(socket 版)で測定
  (`artifacts/v10-installed-boot.txt`、同条件 qemu64 4GB/4CPU、-kernel 渡し、GRUB の 3 秒は含まない。2 回目・3 回目の起動):
  - run1: 20.294s(9.026 + 11.268)、graphical.target 9.861s
  - run2: 19.479s(8.679 + 10.800)、graphical.target 9.453s
  - v0.9 は 23.635s(10.061 + 13.573)、graphical.target 12.000s → 約 3.5〜4s 短い。
  - アイドル(起動 60 秒後): used 898〜899MB / 3915MB(available 3016MB)。上位 Xorg 107MB、mozc_server 98MB、xfce4-session 83MB、blueman-applet 67MB。
- 既知: インストール後もデスクトップに「PCにインストール」アイコンが残る(v0.9 から同じ)。

## リリース (2026-12-02 15:05 Asia/Tokyo)
- [x] M5 / [x] M6: GitHub リリース v1.0-test(プレリリース) https://github.com/daichingale/ai-linux/releases/tag/v1.0-test
  part0/part1/part2、.sha256、AI-Linux-USB-Writer.exe(v0.9 と同じ)、画面 3 枚。公開リポジトリ ai-linux-updates は未作成(利用者の承認待ち)。

## 公開更新チャネル (2026-12-03 16:55 Asia/Tokyo)
- 利用者の承認(t38u)を受けて、公開リポジトリ https://github.com/daichingale/ai-linux-updates を作成した(README のみ。ソースは置かない。visibility=PUBLIC)。
- リリース:
  - 最新(Latest): https://github.com/daichingale/ai-linux-updates/releases/tag/1.0.0-test
    (`manifest.json`、`SHA256SUMS`、`SHA256SUMS.sig`、`ai-linux-components-1.0.0-test.tar.gz`)
  - タグ `apps`(プレリリース。`/releases/latest` にはならない): https://github.com/daichingale/ai-linux-updates/releases/tag/apps
    (`drillforge-linux-x86_64.tar.gz`)
- 秘密鍵はアップロードしていない(`/workspace/ai-linux-keys/gnupg` のまま、git 外)。
- 更新 URL はもともとこのリポジトリを指していたため変更なし。ISO の再ビルドは不要。
  - 部品: `/etc/ai-linux/update-channel.conf` と appcenter の既定値
    `https://github.com/daichingale/ai-linux-updates/releases/latest/download`
  - DrillForge: `data/catalog.json` の
    `https://github.com/daichingale/ai-linux-updates/releases/download/apps/drillforge-linux-x86_64.tar.gz`
    (SHA-256 `51d36005d97ddcfb4b95876005a22a9f1912dd209043e02ab038f8139f14edff`)
- 匿名(トークンなしの curl -L)で取得して、ISO 同梱の公開鍵(`/usr/share/keyrings/ai-linux-release.gpg`、指紋 6A9477ABDF09118DBCAC83D37793BBA3A70A6217)で確認:
  - `/releases/latest/download/` は 1.0.0-test にリダイレクト
  - `gpgv`: Good signature from "AI-Linux Release Signing <release@ai-linux.invalid>"
  - `sha256sum -c SHA256SUMS`: manifest と部品束ともに OK
  - DrillForge の SHA-256 はカタログと一致。取得したファイルはローカル原本と同一。
