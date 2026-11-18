# v0.9 進捗メモ

最終更新: 2026-11-18 23:36 (Asia/Tokyo)

対象はデュアルブートの優しさ・きれいな削除・見やすい起動メニュー・インストール後の起動高速化。
マイルストーン 1〜4 のソースはすでにコミット済み。ISO の再ビルドと QEMU 再検証が残っている。

## コミット済みマイルストーン

1. `c432d6e` ISO: Windows と並べて入れるとき EFI/Microsoft を触らない
   - ブートローダーは EFI/ai-linux のみ。Windows があるときは EFI/BOOT と EFI/Microsoft を書かない。
   - BitLocker / 高速スタートアップの警告（実機の BitLocker は未検証）。
2. `2320c82` ISO: AI入りLinux を消すときのプレビューと確認を入れる
   - インストール済み OS の「AI入りLinuxを削除」、Windows 側の手順書と PowerShell。
   - ドライラン、確認語「削除する」、Microsoft や Windows 区画は触らない。
   - USB-Writer に削除モードは付けない（USB 専用のまま）。
3. `d03a31d` ISO: デュアルブート時は大きく読みやすい起動メニューにする
   - Windows 検出時だけ 3 秒・テーマ・前回の選択を覚える。Linux だけなら隠しメニュー。
4. `b0bbe77` ISO: インストール後の起動を速くする(MODULES=dep と自動ログイン)
   - インストール済みだけ MODULES=dep。自動ログイン既定オン、再開時はロック。独自カーネルは見送り。

インストーラの追加修正:

- `7c8f08b` 並列表記の自動インストール前に Windows 区画のマウントを外す
- `2c85ba6` 空き領域の判定で parted の末尾セミコロンを無視する
- `b848cec` 空き領域の末尾 1MiB を残して GPT に食い込まないようにする

## 現行 ISO（v0.9d、上記までを含む）

- ファイル: `out/ai-linux-amd64.hybrid.iso`
- サイズ: 3,620,339,712 B
- SHA-256: `052026ad0fc32a46588dff64dbf5fa616fc60e7444b89a0705a876ce051f84b6`
- ビルド時刻: 2026-11-18 22:03 (Asia/Tokyo)
- GitHub リリース v0.9-test はまだ出していない

## QEMU 検証（v0.9d ISO、偽 Windows ディスク）

できたこと:

- 空き領域への alongside 自動インストールは成功（約 315 秒）。
- インストール後も EFI/Microsoft と EFI/BOOT のハッシュは変わっていない。
- EFI/ai-linux は入っている。
- Linux のみのインストールも成功。隠しメニュー設定と MODULES=dep を確認。
- Secure Boot のライブ起動は、TCG 上でグラフィカルデスクトップまでは出なかったが、テキストコンソールで自動ログインまで到達した（`artifacts/v09-secboot-live.png`、2026-11-18 22:29 Asia/Tokyo）。

まだ足りない / 失敗したこと:

- 生成された grub.cfg が `timeout=0` / `timeout_style=hidden` のまま。原因はファイル名の並びで、旧 `ai-linux-dualboot.cfg` が `ai-linux.cfg` より前に読まれ、3 秒メニューが上書きされていた（`-` は `.` より先）。テーマも効いていなかった。
- 30_os-prober は空。偽 Windows（ESP に bootmgfw.efi だけ、Windows フォルダなし）では os-prober が項目を出さない。
- 起動メニューとアンインストール確認のスクリーンショットは、当時の `shot()` と dirty ext4 の ro マウント失敗で取れなかった。
- そのため uninstall の適用は未実施（EFI/ai-linux が残っているのは想定どおり）。systemd-analyze も未計測。
- NTFS 縮小つき alongside、Calamares の GUI クリック操作、実 Windows、BitLocker は未検証。

## このあとに入れた修正（本メモと同時コミット）

- デュアルブート用設定を `zz-ai-linux-dualboot.cfg` に改名し、必ず `ai-linux.cfg` の後から当てる。旧名は削除する。
- `/etc/grub.d/25_ai-linux-windows` を追加。同じ ESP の EFI/Microsoft を見て「Windows」を出す（ファイルは読取のみ）。
- grub-mkconfig ラッパで主項目名から ` GNU/Linux` を外す。
- 検証スクリプト: ext4 は `ro,noload`、スクリーンショットは QEMU が書ける 0777 ディレクトリへ dump。

単体テスト `ai-assistant.tests.test_v09`（20 件）は通過。

## 追加修正（デスクトップが出ない）

v0.9e のライブ測定で LightDM が起動せず、`plymouth-quit-wait` だけが残った。
原因は `7c8f08b` が `ai-linux-autoinstall.service` に付けた `Conflicts=display-manager.service`。
このユニットは `multi-user.target` に常時 enable されているため、カーネル引数の条件が偽でも
systemd が lightdm を起動トランザクションから外していた。インストール済みでも同じ。

対応: `Conflicts=` を外し、順序は `Before=display-manager` のまま。条件に `boot=live` も足す。
単体テストは 21 件。ISO は再ビルドが必要（v0.9f）。

## 残り作業

1. ISO を再ビルド（v0.9f、`APT_PROXY=http://127.0.0.1:8766`）。
2. `scripts/qemu-v09-verify.sh` をやり直し、メニュー写真・アンインストールのプレビューと適用・Microsoft ハッシュ・systemd-analyze を取る。
3. ライブ起動時間を v0.8 と同じ手順で計測（`qemu-v08-measure.py`、`--shots` は使わない）。v0.9e は LightDM 不具合のため 46.7s と比較できる値が取れなかった。
4. GitHub リリース `v0.9-test`（part0 = 1,782,579,200 B、sha256 はファイル名のみ、USB-Writer.exe、`--target master`）。
5. 日本語の最終報告。未検証は明記。QEMU TCG では実 SSD の 10 秒目標には届かないので、値は正直に書く。
