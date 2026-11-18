AI入りLinux を消して Windows だけに戻す手順
==========================================

この手順は、並列表記した「AI入りLinux」のブート項目と、そのための
パーティションだけを外すためのものです。Windows のファイルや
C: ドライブ、EFI\Microsoft は消さないでください。

作業の前に、大切なデータは別の場所へコピーしてください。
BitLocker を使っている場合は、回復キーを控えてから進めてください。
(実機の BitLocker 環境での削除は未検証です)

------------------------------------------------
A. Linux 側から先にブート項目を外す(推奨)
------------------------------------------------
1. AI入りLinux で起動する。
2. メニューの「AI入りLinuxを削除」を開く(または端末で
   sudo ai-linux-uninstall --preview)。
3. プレビューで、消えるのが EFI/ai-linux(と古い EFI/AILinux)と
   その NVRAM 項目だけであることを確認する。
4. 「削除する」と入力して実行する。
5. 再起動すると、通常は Windows が先に起動します。

Linux がもう起動できないときは、次の B を Windows から行います。

------------------------------------------------
B. Windows 側でブート項目を外す
------------------------------------------------
管理者の PowerShell で、同じフォルダにある Remove-AILinuxBoot.ps1 を使います。

  1. スタートメニューで「powershell」と検索し、
     「管理者として実行」する。
  2. このファイルがある場所へ移動する。例:
       cd $env:USERPROFILE\Downloads
  3. まずプレビューだけ:
       powershell -ExecutionPolicy Bypass -File .\Remove-AILinuxBoot.ps1
     (既定はプレビュー。何も消しません)
  4. 内容を確認してから:
       powershell -ExecutionPolicy Bypass -File .\Remove-AILinuxBoot.ps1 -Apply
     確認文として「削除する」と入力する。

スクリプトは EFI\ai-linux と EFI\AILinux だけを消し、
Windows ブート マネージャを先頭に戻します。
EFI\Microsoft と、Windows があるときの EFI\Boot は触りません。

手動で行う場合:
  1. 管理者のコマンド プロンプトで、空いているドライブ文字を使って
     EFI システム区画を乗せる:
       mountvol S: /S
  2. エクスプローラーまたはコマンドで S:\EFI\ai-linux と
     S:\EFI\AILinux だけを削除する。
     S:\EFI\Microsoft は開いても中身を消さない。
  3. ファームウェアの起動順を確認する:
       bcdedit /enum firmware
     「Windows Boot Manager」の identifier を先頭にする:
       bcdedit /set {fwbootmgr} displayorder {その identifier} /addfirst
     AI入りLinux / ai-linux / AILinux の項目だけを削除する:
       bcdedit /delete {その identifier}
  4. マウントを外す:
       mountvol S: /D

「設定」→「システム」→「回復」→「スタートアップ設定」や、
PC メーカーのファームウェア画面(起動時の F2 / F10 など)でも、
Windows ブート マネージャを先頭にできます。

USB 書き込みツール(AI-Linux-USB-Writer.exe)に削除モードはありません。
あのツールは USB メモリだけを対象にするよう作ってあり、内蔵ディスクの
EFI を触らないためです。削除は本手順か、Linux 側の「AI入りLinuxを削除」を使ってください。

------------------------------------------------
C. Linux の区画を消して C: を広げる(任意)
------------------------------------------------
ブート項目を外したあとで、ディスクの空きを Windows に戻します。

  1. Windows にサインインする。
  2. スタートメニューで「diskmgmt.msc」と入力して「ディスクの管理」を開く。
     (「設定」→「システム」→「記憶域」→「ディスクの管理」からも開けます)
  3. 「AI-LINUX」や、ドライブ文字が無くファイル システムが不明 / ext4 /
     Linux と表示される区画だけを選ぶ。
     - EFI システム区画、回復区画、C: (NTFS の Windows)は選ばない。
  4. その Linux 区画を右クリック → 「ボリュームの削除」。
     複数ある場合は、それぞれ確認してから削除する。
  5. C: を右クリック → 「ボリュームの拡張」→ 空いた領域を取り込む。
     C: の右隣が空きになっていないと拡張できないことがあります。
     そのときは、空いた領域の位置を確認し、分からなければ作業を止めてください。

この C の手順は、Windows 側で自分の目で区画を確認してから行ってください。
Linux の削除ツールは、動いている自分自身の区画を自動では消しません。
