# AI Linux (仮称)

PCの中だけで動くローカルAI(Ollama)を最初から組み込んだ、自分用の Linux ディストリビューションです。
Debian 13 (trixie) をベースに `live-build` でハイブリッドISOを作ります。USBメモリから起動して試せ、そのままインストールもできます(Calamares)。

- 軽量デスクトップ: Xfce(メモリ 8GB 程度の古いPCを想定)
- 日本語: ロケール ja_JP.UTF-8、日本語入力は fcitx5 + Mozc、Noto CJK フォント
- ローカルAI: Ollama + 小さなCPU向けモデル `qwen2.5:3b`(オフラインで動作)
- AIアシスタント: **Super+Space** またはパネルの「AIアシスタント」アイコンで開閉
- AI入力支援: 任意のアプリで **Super+J**(変換・校正・敬語・続き。詳細は下記)
- アプリ: Flatpak を最初から導入(Flathub 登録済み、インストールはネット接続後)

> ベースを Ubuntu 24.04 ではなく Debian 13 にした理由: ビルド用ホストが Debian 13 で live-build が素直に動くため。
> `live/auto/config` の `--distribution` などを変えれば Ubuntu 系への移行も検討できます(未検証)。


## 使い方 (ユーザー向け)

1. ISO を USB に書き込む: `sudo dd if=out/ai-linux-amd64.hybrid.iso of=/dev/sdX bs=4M status=progress oflag=sync`(`/dev/sdX` は必ず確認)
2. USB から起動 → 自動でデスクトップが開く(ユーザー `user`、パスワードなし)
3. インストールするにはデスクトップの「Install Debian」(Calamares)を使う。ブートローダ用パッケージはイメージに同梱しており、オフラインでも完了する想定(v0.7。Calamares の画面クリック操作そのものは未検証。自動インストール経路で確認)
4. Windows が入っている PC では、Calamares の「Windows と並べてインストール」(パーティションの縮小)が使えます。ブートローダは `EFI/ai-linux` にだけ置き、`EFI/Microsoft` は書き換えません。Windows があるときは `EFI/BOOT` の予備ファイルも上書きしません。
   - 作業前に BitLocker(デバイスの暗号化)を解除し、回復キーを控え、高速スタートアップをオフにして、通常シャットダウンしてから USB で起動してください。**実機の BitLocker 付き Windows での動作は未検証です。**
   - 並列表記の解除は、インストール後のメニュー「AI入りLinuxを削除」(後述の削除ツール)を使います。Windows のファイルは自動では消しません。
5. **Super+Space** でAIアシスタントを開く。例:
   - 「PDF のファイルを探して」 → 自動で検索(読み取り専用)
   - 「メモリの空きを教えて」 → 自動で調べる
   - 「音量を30%にして」 → **確認ダイアログ**が出てから変更
   - 「vlc をインストールして」 → **確認ダイアログ**(管理者権限・パッケージ変更)が出てから実行
   - 「Downloads/映画.mov を mp4 にして」 → **確認ダイアログ**(変換コマンドと保存先)が出てから、元ファイルは残して隣に新しいファイルを作る
   - 「Firefoxを開いて」「履歴書を探して」「スクリーンショットを撮って」 → 規則で即実行(LLMを使わない)
   - 「Rustの所有権について調べておいて」 → バックグラウンドで無料のウェブ検索をし、日本語のメモを ~/調べ物 に保存して通知する(読み取り専用。状況は「調べ物の状況」)
6. 別のモデルを使うには: `ai-linux-model-pull qwen2.5:1.5b`(ネット接続が必要)。使うモデルは環境変数 `AI_ASSISTANT_MODEL` で切り替え

### AIにできること(ツール)
| 種類 | 例 | 確認 |
|---|---|---|
| ファイル | 検索 `find_files` / 一覧 / 読み取り / `open_file`(標準アプリで開く) | 不要(機密パス・実行ファイルは確認) |
| アプリ | 起動 `open_app`、Flathub 検索 `search_apps` | 不要 |
| アプリ追加 | `install_app`(Flatpak、ユーザー領域) | **必ず確認** |
| 設定の確認 | 音量・明るさ・Wi-Fi・テーマ・タイムゾーン・キーボード・ディスプレイ | 不要 |
| 設定の変更 | `set_setting`: 音量 / ミュート / 明るさ / Wi-Fi オンオフ / 解像度 / テーマ / タイムゾーン / キーボード | **必ず確認** |
| Wi-Fi一覧 / システム情報 | `wifi_list` / `system_info` | 不要 |
| その他のコマンド | `run_command` | 読み取り専用のみ自動、他は確認 |
| URL を開く | `open_url` | **必ず確認**(通信) |
| メディア変換 | `convert_media`: 動画を mp4 等へ / 音声を mp3・wav・ogg・flac・m4a へ / 音声抽出 / 切り取り | **必ず確認**(元ファイルは上書きしない) |
| よくある操作 | アプリ起動・ファイル検索・スクリーンショット・ウィンドウの最大/最小化 | 起動・検索・撮影は不要。ウィンドウを閉じるときだけ確認 |


## Windows との共存・削除

Windows が入っている PC に並べて入れた「AI入りLinux」だけを外して、Windows に戻すことができます。

- **Linux 側**: メニューの「AI入りLinuxを削除」、または `sudo ai-linux-uninstall --preview`。消える対象のプレビューを確認し、確認文「削除する」を入力したときだけ、`EFI/ai-linux`(と古い `EFI/AILinux`)と、その NVRAM 項目を外し、Windows ブート マネージャを先頭に戻します。`EFI/Microsoft` と Windows のディスク、Windows があるときの `EFI/BOOT` は触りません。動いている Linux の区画自体は自動では消しません。
- **Windows 側**: インストール済みシステムの `/usr/share/doc/ai-linux/windows/`(リポジトリでは `windows/`)にある `Remove-AILinuxBoot.ps1` を、管理者の PowerShell でまずプレビュー実行します。`-Apply` と確認文「削除する」でブート項目だけを外します。区画を消して C: を広げるには、同じフォルダの `README.txt` どおり **ディスクの管理**(`diskmgmt.msc`、または「設定」→「システム」→「記憶域」)で Linux 区画だけを削除し、C: を拡張してください。EFI システム区画・回復区画・C: は消さないでください。
- USB 書き込みツール(`AI-Linux-USB-Writer.exe`)に削除モードはありません。あのツールは USB メモリだけを対象にして内蔵ディスクを触らないためです。

実機の Windows や BitLocker 環境での削除は未検証です。作業前にバックアップと、BitLocker を使っている場合は回復キーの控えを取ってください。

## メディア(動画・音声)

最初から入っているアプリ(Debian 13 の公式パッケージ、日本語UIあり):

| 用途 | アプリ | 選んだ理由 |
|---|---|---|
| 変換の実体(AIもこれを使う) | ffmpeg | 軽量。許可リストの引数だけで動かす |
| 動画の変換(GUI) | HandBrake | GTK4、日本語UI。WinFFより新しく、依存も少ない |
| 音声の変換(GUI) | SoundConverter | 小さなGTKアプリ。形式の実体は GStreamer(libav/ugly を同梱) |
| 波形編集 | Audacity | 定番で比較的軽い |
| 動画編集 | Shotcut | kdenlive より依存が大幅に少ない(Qt6+MLT) |

- メニューの「メディア」(音声とビデオ)と、ドック(Shotcut / Audacity)からも起動できます。
- AIへの例:「この動画をmp4にして」「BGM.wav を mp3 に変換して」「映画.mp4 から音声を抽出して」「clip.mp4 の最初の30秒を切り取って」。確認ダイアログにコマンドと「変換元 → 変換先」が出ます。元ファイルは上書きしません。「元に戻して」は作ったファイルだけ消します。

## 速さ(8GB RAM向け)

ISO 内でのビルド機能は入れていません(重いため)。速さは起動・常駐・規則での即実行で確保します。

- インストール済みシステムの起動: initramfs は `MODULES=dep`(ライブISOはこれまでどおり `most`)、単一ユーザは自動ログインを既定オン、画面ロックは休止からの再開時。ブートローダは Secure Boot と Windows との共存のため GRUB(shim)のまま。独自カーネルは将来の検討(今はリスクが高いので入れない)。実機 SSD で 10 秒未満を目標にするが、この箱の QEMU TCG ではその速さにはならない。
- 起動(ライブ): 不要なタイマー/`NetworkManager-wait-online` を停止、Ollama はネットワーク待ち合わせをしない、initramfs は lz4、ジャーナルは小さく。画面は Plymouth のスプラッシュ(マークとスピナー)だけ。GRUB メニューは隠してすぐ起動(Shift/Esc で表示)。isolinux はメニューを隠し、timeout 0 だと黒画面で止まるため 1秒で進む。
- メモリ: zram(zstd、RAMの半分)、`swappiness=100` / `vfs_cache_pressure=50`(圧縮メモリへ寄せつつキャッシュも残す)。Ollama はモデルを30分保持(`keep_alive`)し、空きメモリが 512MB を下回ったときだけ下ろす。KVキャッシュは q8、Flash Attention あり。生成スレッドは物理コア数。既定の文脈は 2048(メモリを抑える。設定で変更可)。
- アシスタントはログイン時に常駐+モデル温め。よく使う操作(設定、アプリ起動、ファイル検索、スクショ、メディア変換)は**規則で即実行**し、LLMを経由しません。
- 実測(v0.2-test=最適化前 / v0.3-test=最適化後)は下表。測定は QEMU TCG、RAM 4GB、4CPU、同じ `-kernel`/`-initrd` 起動。この環境では KVM デバイスはあるが vCPU が動かないため TCG を使いました。実機の速さではなく、同じ方法での前後比較です。`systemd-analyze` が成功するまで待って graphical.target を記録しています。

| 項目 | 変更前(v0.2-test) | 変更後(v0.3-test) |
|---|---|---|
| 起動〜graphical.target | 42.467秒(kernel 9.557 + userspace 32.909) | 39.483秒(kernel 10.260 + userspace 29.222) |
| アイドルRAM(モデル前、graphical直後) | 使用 446MB / 空き 3474MB(41秒、llama 0) | 使用 473MB / 空き 3448MB(40秒、llama 0) |
| アイドルRAM(モデル読込後) | 使用 2923MB / 空き 997MB / llama 2069MB(192秒) | 使用 2744MB / 空き 1177MB / llama 1943MB(92秒、安定) |
| AIの最初のトークン(ウォーム後) | 未取得(TCGで180秒タイムアウト) | 未取得(TCGで400秒タイムアウト) |
| ホットキー〜ウィンドウ | 未取得 | 未取得(この環境で wmctrl/toggle が応答せず) |
| 設定・変換などの規則解析 | 中央値0.03ms | 同左 |
| ISOサイズ | 3,459,317,760 B | 3,472,883,712 B(+12.9MiB、lz4 initrd) |

- userspace は約3.7秒短縮。主因は live-config が 22.9秒→19.0秒(ロケール等をイメージ側で済ませて再実行しない)、およびライブでは ldconfig / console-setup / ifupdown を動かさないこと。kernel は initrd が大きくなった分、このTCG測定では約0.7秒遅い。モデル読込後の空きRAMは約180MB増、llama-server は約126MB減(既定コンテキスト 4096→2048)。ウォームTTFTはこの箱の TCG では生成が終わらず未取得。実機では `perf.sh`(行バッファに修正済み、カーネル引数 `ai-linux.perf`)で測れます。
- v0.4-test は起動画面をスプラッシュだけにした版。同じ QEMU TCG 条件で graphical.target は 39.592秒(kernel 10.066 + userspace 29.525)。v0.3 から +0.11秒。ISO は 3,553,296,384 B(+76.7MiB。Plymouth と GPU ファームウェアが initrd に入るため)。
- v0.5-test は常駐アシスタントを Rust(GTK3 / gtk-rs 0.18)に置き換えた版。同じ QEMU TCG(-kernel/-initrd、4GB、4smp)での before/after は次の通り。ISO サイズは 3,553,296,384 B(変化なし)。画面: `artifacts/rust-assistant.png`、確認ダイアログ: `artifacts/rust-confirm.png`。
- v0.6-test は v0.5 の回帰を直し、背景の調べ物を入れた版。同じ QEMU TCG 条件。ISO サイズは 3,556,769,792 B(+3.3MiB)。画面: `artifacts/rust-assistant.png`、確認ダイアログ: `artifacts/rust-confirm.png`、調べ物: `artifacts/research-job.png`。

- v0.7-test は日常利用に必要な部品を足した版。オフラインでもインストールが完了するよう grub/shim/dosfstools などを同梱し、インストール後だけ apt のセキュリティ自動更新と ufw(入拒否・出許可)を有効にする。電源管理(xfce4-power-manager / tlp)、Bluetooth(bluez + blueman、起動時は無効で必要なときだけ)、印刷・スキャン(CUPS はソケット起動、simple-scan)、書庫(xarchiver / zip)、動画再生(parole)、NTFS/exFAT(ntfs-3g / exfatprogs)を追加。LibreOffice / NVIDIA ドライバ / Steam / Timeshift は同梱せず、アシスタントが確認のうえ提案できる。
- 同じ QEMU TCG 条件(`-kernel`/`-initrd`、4GB、4smp)での前後比較。ISO サイズは 3,616,800,768 B(+57.2MiB vs v0.6 3,556,769,792 B。フォールバック修正後もサイズは同じ)。画面: インストール後デスクトップ `artifacts/v07-installed-desktop.png`、BIOS インストール後 `artifacts/v07-installed-desktop-bios.png`、Secure Boot ライブ `artifacts/v07-secboot-live.png`、Secure Boot インストール後 `artifacts/v07-secboot-installed.png`。QEMU で UEFI と BIOS(SeaBIOS)の自動インストール後にデスクトップまで起動することを確認。ファイルの永続化・ufw・apt タイマーは UEFI インストール先で確認。Calamares の画面操作そのものは未検証。

| 項目 | v0.6(同一スクリプト再測) | v0.7 |
|---|---|---|
| graphical.target | 40.213s(kernel 10.825 + userspace 29.388) | 53.700s(kernel 11.881 + userspace 41.818) |
| 常駐デーモン RSS | 6,080 kB | 6,040 kB |
| ホットキー〜ウィンドウ | 2.799s ok=1(この回は GUI が既に起動していた) | 12.801s ok=1(初回 GUI 起動を含む) |
| コールドスタート(起動〜窓) | 3.632s ok=1 | 3.114s ok=1 |
| 規則による意図解析 | 0.234〜1.320ms | 0.273〜1.503ms |

  起動は約13.5秒遅い。主因は `cryptsetup-initramfs` で initrd が大きくなったことと、追加パッケージ、TCG のばらつき。常駐 RSS はほぼ同じ。再ビルドして数値を追い込むことはしていない。README 掲載の v0.6 以前値(37.139s)とは別ラン。

- v0.8-test は起動の遅れを戻しつつ、Windows 代替案内・文書の本文検索・文書バックアップ・機種に合わせたモデル選定を足した版。同じ QEMU TCG 条件。ISO サイズは 3,616,800,768 B(v0.7 と同サイズ。initrd は約1MiB減)。画面: 機能デモ `artifacts/v08-features.png`、インストール後 `artifacts/v08-installed-desktop.png`。

| 項目 | v0.6(同一スクリプト再測) | v0.7 | v0.8 |
|---|---|---|---|
| graphical.target | 40.213s(kernel 10.825 + userspace 29.388) | 53.700s(kernel 11.881 + userspace 41.818) | 46.723s(kernel 10.075 + userspace 36.647) |
| 常駐デーモン RSS | 6,080 kB | 6,040 kB | 6,188 kB |
| ホットキー〜ウィンドウ | 2.799s ok=1(この回は GUI が既に起動していた) | 12.801s ok=1(初回 GUI 起動を含む) | 11.181s ok=1(初回 GUI 起動を含む) |
| コールドスタート(起動〜窓) | 3.632s ok=1 | 3.114s ok=1 | 3.092s ok=1 |
| 規則による意図解析 | 0.234〜1.320ms | 0.273〜1.503ms | 0.198〜1.953ms |

  kernel は v0.6 と同じかやや速い(cryptsetup を initrd から外した)。全体では v0.7 から約7秒戻したが、v0.6 の約40秒には届いていない(userspace が約7秒遅い。日常パッケージ増が主因とみられる)。常駐 RSS は約100kB増(検索・バックアップ用のライブラリ)。目標の完全達成は未了。


- v0.9-test は Windows と並べて入れるときの安全なインストール、きれいな削除、見やすい起動メニュー、インストール後の起動高速化を入れた版。同じ QEMU TCG 条件。ISO サイズは 3,620,339,712 B(+3.4MiB vs v0.8)。画面: デュアルブートメニュー `artifacts/v09-dual-boot.png`、インストール後デスクトップ `artifacts/v09-installed-desktop.png`、削除プレビュー `artifacts/v09-uninstall-preview.png`、Secure Boot ライブ `artifacts/v09-secboot-live.png`。

| 項目 | v0.8 | v0.9 |
|---|---|---|
| ライブ graphical.target | 46.723s(kernel 10.075 + userspace 36.647) | 47.919s(kernel 9.925 + userspace 37.993) |
| インストール済み graphical.target | （この版では未計測） | 23.635s(kernel 10.061 + userspace 13.573。-kernel/-initrd、GRUB の 3 秒は含まない) |
| 常駐デーモン RSS | 6,188 kB | 6,168 kB |
| ホットキー〜ウィンドウ | 11.181s ok=1(初回 GUI 起動を含む) | 6.818s ok=1(初回 GUI 起動を含む) |
| コールドスタート(起動〜窓) | 3.092s ok=1 | 1.913s ok=1 |
| 規則による意図解析 | 0.198〜1.953ms | 0.224〜0.817ms |

  ライブ起動は v0.8 から約1.2秒遅い(TCG のばらつきの範囲にも見える)。インストール済みは MODULES=dep と自動ログインのため、同じ測り方で userspace が約12秒。デュアルブート時は 3 秒のメニュー(「AI入りLinux」「Windows」)。QEMU では GRUB テーマは出ずテキストメニューになった。EFI/Microsoft はインストールでも削除でもハッシュが変わらないことを確認。実 Windows / NTFS 縮小 / BitLocker / Calamares の画面操作 / 実 SSD は未検証。実機の 10 秒目標はこの箱の TCG では測れない。

| 項目 | v0.4(Python 常駐) | v0.5(Rust 常駐) | v0.6 |
|---|---|---|---|
| 常駐アイドル RSS | 14,612 kB(14.3MiB、`python3 -m ai_assistant --no-show`) | 39,328 kB(38.4MiB、`ai-assistant --no-show`。Python 常駐は 0) | 6,088 kB(5.9MiB、`ai-assistant-daemon`。GUI は初回ホットキーまで起動しない) |
| ホットキー〜ウィンドウ | 8.754s ok=1 | 4.588s ok=1(隠れ窓を事前作成) | 8.027s ok=1(初回は GUI プロセス起動を含む。以降は隠して再利用) |
| 規則による意図解析 | 0.622〜26.992ms | 85.642〜256.440ms(初回が遅い。ホストのリリース相当では数十ms) | 0.194〜0.933ms |
| コールドスタート(起動〜窓) | 0.357s ok=1 | 0.594s ok=1 | 2.443s ok=1 |
| graphical.target | 41.054s(kernel 10.939 + userspace 30.115) | 39.402s(kernel 10.189 + userspace 29.213) | 37.139s(kernel 10.051 + userspace 27.088) |

  進化サンドボックス・署名・rootops・定期診断は常駐しない付属の Python のまま。`python3-gi` はパッケージリストから外したが、他パッケージの依存でイメージには残る。調べ物ワーカーは読み取り専用で、ジョブは直列、低優先度。

## 日本語入力と「AI入力支援」

### 入力の精度(Mozc)
- fcitx5 + Mozc を初期状態で調整済み: 予測変換・学習ON、リアルタイム変換、句読点は「、。」、タイプミス補正、絵文字候補ON、キー操作は MS-IME 風。
- 追加辞書(新語・固有名詞・地名 約10.6万語)をユーザー辞書として同梱。ライセンスは [docs/DICTIONARIES.md](docs/DICTIONARIES.md)(Apache-2.0 / パブリックドメイン)。ISO内の `/usr/share/licenses/ai-linux/` にも入っています。
- 切り替え: **Ctrl+Space** または **半角/全角**。英数↔日本語の状態はアプリ間で共有、切り替え時のポップアップなし。
- キーボードは日本語106(既定)。英語配列にするには `ai-linux-keyboard us`(戻すには `jp`)。

### AI入力支援(Super+J)
どのアプリでも、文字を選択して **Super+J**(選択しなくても、ポップアップに直接入力できます)。

| キー | 機能 |
|---|---|
| F1 変換 | かな/ローマ字 → 漢字かな交じり。文全体は Mozc、AI が文脈で同音異義語を見直した案を2番目に出す |
| F2 校正 | 誤字・誤変換(制度/精度、合う/会う)・助詞の直し。変わった所は赤で表示 |
| F3 敬語 | 丁寧語 / ビジネス敬語 / メール向けの3案 |
| F4 続き | 文の続きを3案 |
| 1〜5 / Enter | 候補を選ぶ → 元のアプリの選択範囲を置き換えて貼り付け |
| Tab / Esc | 入力欄へ戻る / 閉じる |

- 文脈欄(任意)に「川の話」「取引先へのメール」と書くと、変換・校正の精度が上がります。
- アシスタントのウィンドウでも `/変換 かな` `/校正 文` `/敬語 文` `/続き 文` が使え、`/1` `/2` で候補をクリップボードへコピーできます。
- **安全**: 処理はすべて端末内の Ollama(127.0.0.1)だけ。選ぶまで何も貼り付けません(自動置換なし)。貼り付けはクリップボード + xdotool(端末アプリは Ctrl+Shift+V)で、貼り付け後に元のクリップボードを戻します。入力した文章は記録せず、監査ログには機能名と文字数だけ残ります。
- 速さ: 常駐プロセス + モデルは起動時にウォームアップ済み + 短いプロンプト(例つき)+ 出力トークン上限。CPU 4スレッド・ウォーム状態での実測(ホスト): 変換 平均0.7秒(Mozc の第1候補は0.05秒以内)/ 校正 平均1.1秒 / 敬語 平均1.9秒 / 続き 平均1.5秒(最大2.7秒)。モデルが未ロードの最初の1回だけ約10秒かかります(ログイン時にウォームアップ済み)。

### 軽さ・速さの工夫
- アシスタントはログイン時に常駐起動(約70MB)し、起動直後にモデルを読み込み、システムプロンプトの計算結果も先に温めます。Super+Space は D-Bus で即座に開閉(`ai-assistant-toggle`)。
- モデルは 30分メモリに保持(`OLLAMA_KEEP_ALIVE`)。応答はストリーミング表示。コンテキストは既定 2048、KVキャッシュは q8。
- squashfs は zstd 圧縮(展開が速い)、zram スワップ(RAM の半分)、不要なタイマー/`NetworkManager-wait-online` は停止。
- 日本語入力: Ctrl+Space(または 半角/全角)で fcitx5-mozc に切り替え。

### 動作の目安
- 8GB RAM / 4コア程度の PC で qwen2.5:3b は数トークン/秒。初回の応答は読み込みで十数秒かかります。
- もっと古い/メモリが少ないPCでは `qwen2.5:1.5b` や `qwen2.5:0.5b` を使ってください。

## 自動設定・自己改善・OSの進化

「設定は話しかけるだけ」「困りごとはOSが先に気づく」「OSが自分で進化する。ただし**勝手には変えない**」が方針です。
すべて **確認ダイアログ → 実行 → 履歴に保存(「元に戻して」で復元)→ 監査ログ** を通り、データは一切PCの外に出ません。

### 1. 話しかけるだけの自動設定(Super+Space)
- 「画面を明るくして」「音量を30に」「ダークモードに」「Wi-Fiをオフ」「10分で画面を消して」「キーボードを日本語に」「文字を大きく」「目が疲れるから画面を暖かく」など。
  よくある言い回しは**ルールで即解析(約0.03ミリ秒)**、あいまいな言い方だけ3Bモデルで解析(約2〜7秒)。モデルの出力は許可リストの項目と値の範囲で検証し、範囲外は捨てます(任意のシェルは実行しません)。
- 対応項目(27): 明るさ / 音量 / ミュート / 出力デバイス / 解像度 / 拡大率(HiDPI) / ダークモード / テーマ / 文字サイズ / ナイトライト / Wi-Fi(一覧・接続・オンオフ) / Bluetooth(オンオフ) / キーボード配列 / 日本語入力(IME) / 画面オフ・スリープ・ロック / 既定のブラウザ・PDF・メール・ファイラ / 自動起動アプリ / タイムゾーン / zram / AIの文脈長・モデル。
- 変更前に **「項目 / 今 → 変更後」の表** を表示。適用すると変更前の値を履歴(`~/.local/share/ai-assistant/changes.json`)に保存し、「元に戻して」で**同じ確認つきで**戻せます(Wi-Fiパスワードは画面・ログ・履歴で伏せ字)。
- 「システムの更新」「プリンタを探して」「Wi-Fi一覧」なども同じ入口。

### 2. おまかせセットアップ
初回(またはデスクトップの「おまかせセットアップ」/「おまかせセットアップ」と入力)に、RAM・GPU・ノート/デスクトップ・HiDPI・バッテリーを調べ、**推奨設定をまとめて1回の確認**で適用します(RAM別のAI文脈長/zram、ノートは5分で画面オフ・15分でスリープ・ロック、HiDPIは拡大率)。まとめて元に戻せます。

### 3. 自己改善(すべて「提案」→採用/見送り)
| 仕組み | 内容 |
|---|---|
| 自己診断 | systemdユーザータイマー(起動5分後+30分ごと、Nice 19・アイドルIO・200MB上限)が、ディスク/失敗サービス/ジャーナルのエラー/メモリ・スワップ逼迫/起動の遅さ/Ollamaの状態を**読み取りだけ**で確認。直せるものは許可リスト内の修正を「直す…」として提案(実行は確認後) |
| 好みの学習 | 設定の依頼回数を `~/.local/share/ai-assistant/learned.json`(平文・パネルで閲覧/削除可)に数えるだけ。3回以上で「ショートカットにしますか?」と提案。`AI_ASSISTANT_NO_LEARNING=1` で無効 |
| 自己チューニング | 応答の速度(トークン/秒・初回応答)を `perf.jsonl` に記録し、遅ければ文脈長を下げる/小さいモデルに替える提案、余裕があれば上げる提案(5回以上の計測後) |
| 「提案」リスト | 上記と進化・更新の提案を一覧。「採用…」は必ず確認ダイアログを経由、「見送る」は二度と出ません。採用した変更は履歴から元に戻せます |

画面: Super+Space → 「提案・診断」ボタン、または `/提案` `/診断` `/履歴` `/おまかせ` `/更新` `/学習` `/チューニング` `/スキル`(英語: `proposals` `diagnose` `undo` `setup`)。

### 4. OSの進化(AIが新しい機能を「パッチ」として提案)
「会議モードを作って」と頼む(または提案パネルの入力欄)と、ローカルAIが**スキル**の案を作ります。
- **スキル(宣言的JSON)**: 既存の設定項目・許可リストのxfconf・パッケージ(apt/Flatpak)の組み合わせだけ。シェルや任意コードは書けません。
- **モジュール(Pythonプラグイン)**: 新しい設定項目を追加する小さなコード。AST検査(許可するimportは `re json math string` のみ、`open/eval/exec/getattr` など禁止)に通ったあと、**本体プロセスでは決してimportせず**、`bubblewrap`(ネットワーク・ホーム・/etc なし)の中だけで実行。出力できるコマンドも許可リストのみ。
- 提案はまず**サンドボックスでテスト**(自己テスト・値の範囲・コマンド検査)。**合格したものだけ**、差分(diff)・説明・テスト結果つきで表示。承認するとファイルを書き、sha256を承認リストに登録し、履歴+監査ログに記録。承認リストに無い/改ざんされたファイルは読み込まれません。「元に戻して」でスキル自体も戻ります。
- 署名つきバンドル(`.tar.gz` + `.sig`)を `gpgv` で検証して取り込む口あり(鍵束 `/usr/share/keyrings/ai-linux-modules.gpg` は**空**=署名鍵を入れるまで拒否)。取り込んでも適用されるのは確認後。
- 自己改変の禁止: アシスタント自身のコード・承認リスト・履歴・`/usr/lib/ai-linux`・`/etc/grub.d`・`/boot`・sudoers などを変更するコマンドは `safety.py` が**確認なしで拒否(DENY)**します。

### 5. スナップショット・安全な更新・自動ロールバック
- **スナップショット**: `/etc` と導入パッケージ一覧(dpkg/apt-mark/Flatpak)を `/var/lib/ai-linux/snapshots/<日時>/` に保存(直近6件を保持。更新後の確認待ちのものは常に保持)。ルートがbtrfsなら読み取り専用の btrfs スナップショットも併用。戻すときはパッケージ追加分を削除・削除分を再導入・可能ならバージョンを戻し、設定を復元(パスワード/fstab/ホスト名/NetworkManager接続などマシン固有のものは保護)。戻す直前の状態も自動保存するので**戻し直せます**。
- **更新**(「更新して」): 確認 → スナップショット → `apt` + Flatpak 更新 → 履歴に記録。更新後の最初の起動で `ai-linux-healthcheck.service` が lightdm・NetworkManager・ollama・Ollama応答・ディスク書き込みを確認し、**異常なら更新前へ自動ロールバックして再起動**(1回だけ。それでも異常なら止めて通知)。この自動ロールバックは更新の確認ダイアログで事前に承諾した内容として表示します。
- **ブートメニュー**(インストール後のシステム): GRUBに「前のスナップショットの状態で起動」(`/etc/grub.d/42_ai-linux-rollback`、カーネル引数 `ai-linux.rollback=last`)。起動の早い段階で直近の正常なスナップショットに戻して再起動します。
- 管理者権限の操作は `/usr/lib/ai-linux/root-helper` ひとつだけ(許可した動詞と検証済みの引数のみ)。

### 動作確認の結果(ホストのXvfbとQEMU/TCGで実施)
- 単体テスト 145件(設定の解析・変更・元に戻す、診断、おまかせ、学習、チューニング、サンドボックス、署名バンドル、スナップショット/ロールバック/自動ロールバック、更新、自己改変の拒否)。実行: `cd ai-assistant && python3 -m unittest discover -s tests`
- 設定解析の速さ: ルール解析 中央値0.03ms(最大約1.4ms)。LLM解析(qwen2.5:3b、CPU、ISOビルド中の負荷あり)は中央値約2.4秒(初回のモデル読み込み込みで最大約7秒)。スキル案の生成は約11〜15秒。
- アシスタント常駐のメモリ: 以前より +約12MB(RSS 73MB → 84MB)。
- 画面: `artifacts/vm-settings-*.png`(実ISO上: 確認→適用→元に戻す)、`artifacts/vm-diagnose.png`、`artifacts/host-*.png`(提案パネル、進化の差分ダイアログ、スキル実行)。
- `root-helper` はISOのchroot内の本物のdpkg環境でスナップショット作成→変更→復元まで実行して確認。

## 見た目(現代のmac風・軽量)

| 部品 | 内容 |
|---|---|
| ウィンドウ/アプリ | GTKテーマ + xfwm4テーマ「WhiteSur」(solid版=半透明を使わず軽い)。角丸、左上に信号機ボタン(閉じる/最小化/最大化)、タイトルは中央 |
| 上部メニューバー | Xfceパネル(高さ28)=左にメニュー(中立的な「AI Linux」ロゴ)、右に通知領域・音量・日時 |
| ドック | Plank(約10MB・常駐は軽い)。ファイル/ブラウザ/ターミナル/AIアシスタント/設定/Shotcut/Audacity、拡大は控えめ |
| アイコン・カーソル | WhiteSur アイコン(Appleの名前を含むものは除外)、Bibata-Modern-Classic |
| 壁紙 | 自作(`tools/gen-wallpaper.py`)。明るい/暗い2種 |
| ログイン画面 | LightDM greeter を同じテーマ・壁紙・書体(BIZ UDPゴシック)に |
| インストーラ | Calamares の表示名・ロゴ・画像を「AI Linux」に(`etc/calamares/branding/debian`) |
| アシスタント類 | Super+Space / Super+J のポップアップ・確認ダイアログ・提案パネルは共通CSS(`style.py`)で角丸・余白。コンポジタが動いていればごく薄く透ける |

- **ライト/ダーク**: 「ダークモードにして」で GTK・アイコン・ウィンドウ枠・壁紙・ドックを**まとめて**切替(確認ダイアログ付き、「元に戻して」で全部戻る)。
- **軽くする**: 「ウィンドウの影を消して」(`compositor` off)で xfwm4 のコンポジタを止める。古いPCや仮想マシンで重いとき用。ドックは不透明になるだけで動く。
- 素材とライセンス: `docs/THEME.md`。取得は `scripts/fetch-theme.sh`(固定コミット)。Appleのロゴ・商標・フォントは使っていません。

## フォント(日本語を見やすく揃える)

| 用途 | 採用 | 控え | 理由 |
|---|---|---|---|
| 画面・アプリ・ブラウザ・ログイン画面・アシスタント/IMEのポップアップ(sans-serif) | **BIZ UDPゴシック**(11pt) | Noto Sans CJK JP | UD(ユニバーサルデザイン)書体で `0O` `1lI` `ー一` が見分けやすく、画面の小さい文字でも潰れにくい。日本の字形。パッケージ `fonts-morisawa-bizud-gothic`(SIL OFL, インストール約18MB) |
| 端末・コード(monospace) | **BIZ UDゴシック**(11pt) | Noto Sans Mono CJK JP → DejaVu Sans Mono | 半角:全角=1:2できれいに揃い、`0O` `1lI` の区別が明確 |
| 明朝(serif) | **Noto Serif CJK JP** | — | すでにNoto CJK(必須の控え)に含まれるため追加容量ゼロ。BIZ UDP明朝は+約26MBなので見送り |
| 絵文字 | Noto Color Emoji | — | すべての総称名の控えに必ず残す |

- 比較画像: `artifacts/fonts-compare.png`(Noto / BIZ UD / IPAex / VL / Takao / DejaVu を同じ文で並べたもの。`tools/font-compare.py` で再生成)。
- 設定の場所: `/etc/fonts/conf.d/71-ai-linux-ja.conf`(システム全体。60-latin など Debian 標準の後に読み込まれるので、日本語の優先順位が確実に効く)。中国語・韓国語字形のフォントは優先リストに入れず、`Droid Sans Fallback` は使わない。Meiryo/Yu Gothic/MS ゴシック/MS 明朝/ヒラギノなど他OSのフォント名は同じ系統の総称名に置き換えます。描画はアンチエイリアス + 軽いヒンティング(hintslight)+ LCD(RGB)。
- 既定の文字サイズは 10pt → **11pt**(GTK/Xft/ターミナル/ウィンドウタイトル/fcitx5/ログイン画面で統一)。
- Qtアプリ(Calamares など)は `qt5/qt6-gtk-platformtheme` でGTKの設定(フォント・ダークモード)に従います。Firefox は総称名を fontconfig に任せます(`/etc/firefox-esr/firefox-esr.js`)。Flatpak アプリは `~/.config/fontconfig` を読めるようにしています(`flatpak override --system --filesystem=xdg-config/fontconfig:ro`)。
- **AIで変更**: 「フォントをNotoにして」「フォントをBIZ UDにして」「ターミナルのフォントをDejaVuにして」(許可リストのみ。確認ダイアログで 今→変更後 を表示し、「元に戻して」で復元)。画面フォントを変えると等幅も対になる書体に変わり、`~/.config/fontconfig/conf.d/58-ai-linux-user-font.conf` が書き換わります(このファイルを消せば既定に戻ります)。文字サイズは従来どおり「文字を大きく」。
- LibreOffice は ISO に含みません(入れた場合も上の fontconfig の置き換えが効きます)。ブートメニュー(syslinux/GRUB)は英語表示のまま、仮想コンソール(Ctrl+Alt+F2)は日本語を表示できません(どちらも既知の制約)。

## 安全設計

AI は直接PCを操作できません。必ず `ai-assistant/ai_assistant/tools.py` のツール経由で、`safety.py` の判定を通ります。

| 判定 | 対象 | 動作 |
|---|---|---|
| SAFE | 読み取り専用の許可リスト(`ls` `df` `free` `find`、ファイル検索、システム情報、設定の読み取り など) | 自動実行(監査ログに記録) |
| CONFIRM | 削除/上書き、`sudo`、パッケージのインストール/削除、設定変更、通信(`curl` `ssh` など)、機密ファイル(`~/.ssh` 等)の読み取り、パイプ/リダイレクトを含むコマンド、**許可リストにないすべてのコマンド** | **実行されるコマンドそのものを表示する確認ダイアログ**。「実行しない」が初期選択 |
| DENY | `rm -rf /` や `~`、`mkfs`、ディスクへの `dd`、フォーク爆弾、`curl … \| sh` など | 確認なしで拒否 |

- 許可リスト方式: 未知のコマンドは「危険」側に倒します。
- 設定変更ツール(`set_setting`)は音量/テーマ/タイムゾーン/キーボードなど固定の項目だけで、値を検証し、必ず確認を出します。
- `sudo` は `sudo -A` に書き換えて(表示も同じ文字列)、GUI のパスワード入力を使います。
- すべての操作は `~/.local/share/ai-assistant/audit.log`(JSON Lines)に記録されます(自動実行/承認/拒否/エラー)。
- Ollama は `127.0.0.1` のみで待ち受け、外部へのクラウド機能は無効(`OLLAMA_NO_CLOUD=1`)。
- 限界: モデルが誤ったコマンドを提案することはあります。確認ダイアログの内容を読んでから「実行する」を押してください。

## ビルド方法 (開発者向け)

必要: Debian 系ホスト、root(sudo)、空き 20GB 以上、`live-build debootstrap xorriso squashfs-tools syslinux-utils isolinux grub-efi-amd64-bin grub-pc-bin mtools zstd curl`

```sh
./scripts/build.sh                 # Ollama・qwen2.5:3b を取得し、モデル入りISO(約3GB)を out/ に作る
NO_MODEL=1 ./scripts/build.sh      # モデルなし(ISOが約1.5GB小さい)。初回に ai-linux-model-pull で取得
./scripts/qemu-boot-test.sh        # QEMUで起動し artifacts/boot.png にスクリーンショットを保存
cd ai-assistant && python3 -m unittest discover -s tests   # 安全判定とツールのテスト
```

構成:
- `live/` … live-build の設定(`auto/config`、`config/package-lists/*`、`config/includes.chroot_after_packages/*`、`config/hooks/live/*`)
- `ai-assistant/` … AIアシスタント本体(Python + GTK3、依存は標準ライブラリと PyGObject のみ)
- `scripts/` … `fetch-assets.sh`(Ollama/モデル/Flathub定義の取得)、`fetch-dicts.sh`(Mozc追加辞書の取得)、`build.sh`、`qemu-boot-test.sh`
- `tools/` … `gen-mozc-data.py`(Mozc設定+辞書の生成)、`mozc-run-testset.py`(変換精度テスト)、`e2e-ime-xvfb.py`(Super+J の通しテスト。Xvfb)

環境メモ: DNS の SRV 問い合わせが偽応答を返す環境では apt が失敗するため、`Acquire::EnableSrvRecords "false"` を設定済みです(`live/auto/config`)。

## 既知の課題 / 次の一手
- (自動設定・進化) 実機での確認が未了のもの: btrfs スナップショットの実際の巻き戻し、GRUB の「前のスナップショットで起動」エントリ(スクリプトは同梱、QEMUのライブ環境では GRUB を使わないため未検証)、ブート時の自動ロールバック(ロジックは偽のランナーでの単体テストのみ)、`sudo -A` を使う管理者操作の実機通し(ルート操作は一時ディレクトリでの単体テストで検証)。
- ライブUSBでは設定・履歴・スナップショットは再起動で消えます(永続化は未実装。インストール後のシステムで有効)。
- 既定の initrd には cryptsetup を入れていません。LUKS 暗号化インストールはこのISOでは未対応(後から cryptsetup-initramfs を入れて initrd を作り直す必要があります)。実機での起動時間・GPU オフロード・1.5b の取得は未検証。文書バックアップは保存先(外付けUSB等)を決めるまで定期実行しません。Calamares の画面操作そのものは未検証。

- 署名鍵束 `/usr/share/keyrings/ai-linux-modules.gpg` は空(上流のモジュール配布チャネルは未用意)。署名つきバンドルの検証ロジックは一時鍵でテスト済み。
- ナイトライトは xrandr のガンマ調整で、ログアウトで戻ります。画面ロックは light-locker 前提。Bluetooth は Blueman(デーモンは起動時無効、必要なときだけ)。印刷は CUPS(ソケット起動)と system-config-printer、スキャンは simple-scan。実機のプリンタ/スキャナ/Bluetooth 動作は未検証。
- 3Bモデルが作るスキル案は粗いことがあります(例: 頼んでいない項目の追加、音量の値の不一致)。だから必ず差分を見せて確認してから適用します。
- 入力支援の「変換」「校正」は3Bモデルの限界で、文脈のない同音異義語を取りこぼすことがあります(候補の2番目に出る/出ない)。7Bクラスはメモリ8GBでは重いため未採用。
- ゲームなど一部のアプリは xdotool の貼り付けを受け付けない場合があります(その場合は候補がクリップボードに入っているので Ctrl+V)。
- Wayland セッションは未対応(X11 前提)。
- 画面の端(ホットコーナー)からの呼び出しは未実装(Super+Space とパネルのアイコンのみ)。
- AIの音声入力、画面の内容を読む機能は未実装。
- Windows アプリ(Wine)・Android アプリ(Waydroid)の隔離実行は未導入。Flatpak のみ。
- Secure Boot: ライブISOは Debian 署名の shim で、OVMF の MS 鍵付きファームウェアからデスクトップまで起動することを確認(`artifacts/v07-secboot-live.png`)。インストール後は grub-install --uefi-secure-boot と EFI/BOOT への shim+grub.cfg フォールバックを入れる。修正前は NVRAM が空だと grub シェルで止まっていた。修正後の ISO で入れたディスクは、MS 鍵・空の NVRAM でもフォールバック経由でデスクトップまで起動した(`artifacts/v07-secboot-installed.png`)。起動中に grub が “prohibited by secure boot policy” を2回出したが、カーネルは読み込まれた。独自の SB 署名はしていない。実機の Secure Boot は未検証。
- 実機USBでの起動確認は未実施(QEMU のみ)。
- 設計書にある「アプリごとの権限管理UI」「ポリシーファイル」は未実装。

## USBメモリへの書き込み(Windows)
`usb-writer/` に専用の書き込みツール(単体exe・日本語UI・書き込み後に読み戻して検証)があります。使い方と安全の仕組みは [usb-writer/README.md](usb-writer/README.md)。`./usb-writer/build.sh` で `out/AI-Linux-USB-Writer.exe` を作ります。
