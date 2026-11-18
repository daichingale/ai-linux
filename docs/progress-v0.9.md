# v0.9 進捗メモ

最終更新: 2026-11-19 00:22 (Asia/Tokyo)

対象はデュアルブートの優しさ・きれいな削除・見やすい起動メニュー・インストール後の起動高速化。
v0.9f ISO をビルドし、QEMU 検証とライブ測定を終えた。GitHub リリース作業は本メモと同時に進める。

## コミット済みマイルストーン

1. `c432d6e` ISO: Windows と並べて入れるとき EFI/Microsoft を触らない
2. `2320c82` ISO: AI入りLinux を消すときのプレビューと確認を入れる
3. `d03a31d` ISO: デュアルブート時は大きく読みやすい起動メニューにする
4. `b0bbe77` ISO: インストール後の起動を速くする(MODULES=dep と自動ログイン)
5. インストーラ修正: `7c8f08b` `2c85ba6` `b848cec`
6. `cc75341` ISO: デュアルブートの GRUB メニューが隠れたままになるのを直す
   (`zz-ai-linux-dualboot.cfg` に改名、`25_ai-linux-windows`、grub-mkconfig の項目名)
7. `1b1d96c` ISO: 無人インストールの Conflicts で画面が出なくなるのを直す
   `ai-linux-autoinstall.service` の `Conflicts=display-manager` が、条件が偽でも
   lightdm を起動トランザクションから外していた。ライブでもインストール後でも画面が出なかった。

## 現行 ISO（v0.9f、`1b1d96c` までを含む）

- ファイル: `out/ai-linux-amd64.hybrid.iso`
- サイズ: 3,620,339,712 B
- SHA-256: `183baf72f28175f28bd6fcca36d8821325762837eadbd492d689071de95250d9`
- ビルド時刻: 2026-11-18 23:41 (Asia/Tokyo)（`BUILD_OK`。ファイルの mtime はライブビルド由来で 23:36）

## QEMU 検証（v0.9f、偽 Windows ディスク）

できたこと:

- 空き領域への alongside 自動インストールは成功。インストール後も EFI/Microsoft と EFI/BOOT のハッシュは変わっていない。EFI/ai-linux は入っている。
  - bootmgfw.efi `8b3274a0efc2c82e3dd703ba1f7bb3b8f2f493f335fbde9fd411bca0523e2cce`
  - marker.bin `ef6e97d02479b6ca4874ffbf4a99812dac8d6c6b88017f4ad3b3f52d5ac0bc05`
  - BOOTX64.EFI `bb10ea64bef3e7936e138f6986bfdfd0eb09ab047034b519c3a705fd64ece856`
- 起動メニュー: `timeout=3` / `timeout_style=menu`、項目は「AI入りLinux」「Windows」「詳細」。設定ファイル `zz-ai-linux-dualboot.cfg` と生成された grub.cfg で確認。画面は `artifacts/v09-dual-boot.png`。
  QEMU TCG+OVMF ではカスタムテーマは出ず、標準のテキストメニューになった。既定フォントでは「入り」が表示されない。
- メニューの 3 秒後に日本語デスクトップが出る（`artifacts/v09-dual-boot-last.png`、`artifacts/v09-installed-desktop.png`）。自動ログインは動作。
- 公式の `qemu-v09-verify.sh` は debug shell 待ちに失敗し、プレビュー/適用とその場の systemd-analyze は取れなかった。追試（debug shell を Python で保持）で実施:
  - プレビューは自前の EFI/ai-linux と NVRAM だけを列挙し、Microsoft / BOOT / NTFS は触らない（`artifacts/v09-uninstall-preview.png`）。
  - 確認文「削除する」付きの `--apply` で EFI/ai-linux を削除し、NVRAM の ai-linux 項目だけ外した。Microsoft / BOOT のハッシュは適用後も同じ（`artifacts/v09-uninstall-apply.png`、`artifacts/v09-esp-after-uninstall-followup.txt`）。
  - インストール済み `systemd-analyze`（同じ -kernel/-initrd、GRUB の 3 秒は含まない）:
    `10.061s (kernel) + 13.573s (userspace) = 23.635s`、graphical.target は userspace 12.000s。
    `artifacts/v09-systemd-analyze.txt`。
- Linux のみのインストール: 隠しメニュー（`GRUB_TIMEOUT=0`）、`MODULES=dep`。スプラッシュ `artifacts/v09-linuxonly-splash.png`。GRUB メニューは出さずファームウェアから起動（`artifacts/v09-linuxonly-boot.png`）。
- Secure Boot ライブ起動で日本語デスクトップまで到達（`artifacts/v09-secboot-live.png`、2026-11-19 00:15 Asia/Tokyo）。

未検証:

- 実 Windows、NTFS 縮小つき alongside、BitLocker、Calamares の GUI クリック操作、実 SSD。
- 偽 Windows ディスクには NVRAM 上の Windows Boot Manager が無い。削除ツールは「見つからないので自前の項目だけ外す」と表示し、そのとおり動いた。実機のブート順復元は未確認。
- GRUB カスタムテーマの実機表示。

## ライブ起動時間（v0.8 と同じ `qemu-v08-measure.py`、-kernel/-initrd、QEMU TCG 4GB/4CPU）

- v0.8: 46.723s（kernel 10.075 + userspace 36.647）、常駐 RSS 6,188 kB
- v0.9f: 47.919s（kernel 9.925 + userspace 37.993）、常駐 RSS 6,168 kB
  - X_OK up=49、ASSISTANT_UP up=59
  - ホットキー 6.818s ok=1、コールドスタート 1.913s ok=1
  - 規則解析 0.224〜0.817ms
- v0.8 から約 1.2 秒遅い。QEMU TCG のばらつきの範囲にも見える。実 SSD の 10 秒目標には、この測り方では届かない。

v0.9e では LightDM が出ず比較できる値が取れなかった。`1b1d96c` の修正後に測り直した。

## GitHub リリース

`v0.9-test` を公開した: https://github.com/daichingale/ai-linux/releases/tag/v0.9-test

`--target master`（`ede2414`）。part0=1,782,579,200 B、part1、part2、ファイル名のみの sha256、`AI-Linux-USB-Writer.exe`。
結合ハッシュは ISO と一致する（`183baf72f28175f28bd6fcca36d8821325762837eadbd492d689071de95250d9`）。
