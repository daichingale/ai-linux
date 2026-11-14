# AI Linux (仮称)

PCの中だけで動くローカルAI(Ollama)を最初から組み込んだ、自分用の Linux ディストリビューションです。
Debian 13 (trixie) をベースに `live-build` でハイブリッドISOを作ります。USBメモリから起動して試せ、そのままインストールもできます(Calamares)。

- 軽量デスクトップ: Xfce(メモリ 8GB 程度の古いPCを想定)
- 日本語: ロケール ja_JP.UTF-8、日本語入力は fcitx5 + Mozc、Noto CJK フォント
- ローカルAI: Ollama + 小さなCPU向けモデル `qwen2.5:3b`(オフラインで動作)
- AIアシスタント: **Super+Space** またはパネルの「AIアシスタント」アイコンで開閉
- アプリ: Flatpak を最初から導入(Flathub 登録済み、インストールはネット接続後)

> ベースを Ubuntu 24.04 ではなく Debian 13 にした理由: ビルド用ホストが Debian 13 で live-build が素直に動くため。
> `live/auto/config` の `--distribution` などを変えれば Ubuntu 系への移行も検討できます(未検証)。

## 使い方 (ユーザー向け)

1. ISO を USB に書き込む: `sudo dd if=out/ai-linux-amd64.hybrid.iso of=/dev/sdX bs=4M status=progress oflag=sync`(`/dev/sdX` は必ず確認)
2. USB から起動 → 自動でデスクトップが開く(ユーザー `user`、パスワードなし)
3. インストールするにはデスクトップの「Install Debian」(Calamares)を使う
4. **Super+Space** でAIアシスタントを開く。例:
   - 「PDF のファイルを探して」 → 自動で検索(読み取り専用)
   - 「メモリの空きを教えて」 → 自動で調べる
   - 「音量を30%にして」 → **確認ダイアログ**が出てから変更
   - 「vlc をインストールして」 → **確認ダイアログ**(管理者権限・パッケージ変更)が出てから実行
5. 別のモデルを使うには: `ai-linux-model-pull qwen2.5:1.5b`(ネット接続が必要)。使うモデルは環境変数 `AI_ASSISTANT_MODEL` で切り替え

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

### 軽さ・速さの工夫
- アシスタントはログイン時に常駐起動(約70MB)し、起動直後にモデルを読み込み、システムプロンプトの計算結果も先に温めます。Super+Space は D-Bus で即座に開閉(`ai-assistant-toggle`)。
- モデルは 30分メモリに保持(`OLLAMA_KEEP_ALIVE`)。応答はストリーミング表示。コンテキストは 4096、KVキャッシュは q8。
- squashfs は zstd 圧縮(展開が速い)、zram スワップ(RAM の半分)、不要なタイマー/`NetworkManager-wait-online` は停止。
- 日本語入力: Ctrl+Space(または 半角/全角)で fcitx5-mozc に切り替え。

### 動作の目安
- 8GB RAM / 4コア程度の PC で qwen2.5:3b は数トークン/秒。初回の応答は読み込みで十数秒かかります。
- もっと古い/メモリが少ないPCでは `qwen2.5:1.5b` や `qwen2.5:0.5b` を使ってください。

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
- `scripts/` … `fetch-assets.sh`(Ollama/モデル/Flathub定義の取得)、`build.sh`、`qemu-boot-test.sh`

環境メモ: DNS の SRV 問い合わせが偽応答を返す環境では apt が失敗するため、`Acquire::EnableSrvRecords "false"` を設定済みです(`live/auto/config`)。

## 既知の課題 / 次の一手
- 画面の端(ホットコーナー)からの呼び出しは未実装(Super+Space とパネルのアイコンのみ)。
- AIの音声入力、画面の内容を読む機能は未実装。
- Windows アプリ(Wine)・Android アプリ(Waydroid)の隔離実行は未導入。Flatpak のみ。
- Secure Boot 用の署名は未対応(Debian 標準の shim は使わず grub-efi のみ)。
- 実機USBでの起動確認は未実施(QEMU のみ)。
- 設計書にある「アプリごとの権限管理UI」「ポリシーファイル」は未実装。
