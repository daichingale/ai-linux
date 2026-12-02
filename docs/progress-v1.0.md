# v1.0 進捗メモ

最終更新: 2026-12-02 11:10 (Asia/Tokyo)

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
- [ ] M1 音声入力(ai-voice、Super+V 口述 / Super+Shift+V AIに話す、マイク表示、読み上げ)
- [ ] M2 同梱ライブラリ(LibreOffice、MuseScore、python3-venv 等)・IME 調整
- [ ] M3 アプリとアップデート(ai-appcenter、背景ダウンロード、スナップショット、apt 取り消し、部品チャネル、モデル)
- [ ] M4 自作アプリの取り込み
- [ ] M5 ISO ビルド、QEMU 測定、スクリーンショット
- [ ] M6 リリース v1.0-test
