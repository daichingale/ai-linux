# Remove-AILinuxBoot.ps1
# AI入りLinux の EFI ディレクトリとファームウェア起動項目だけを外す。
# 既定はプレビュー。-Apply でも確認文「削除する」が必要。
# EFI\Microsoft と、Windows があるときの EFI\Boot は触らない。

[CmdletBinding()]
param(
    [switch]$Apply,
    [switch]$Help
)

$ErrorActionPreference = "Stop"
$ConfirmWord = "削除する"
$OurIds = @("ai-linux", "AILinux")

function Write-Info($msg) { Write-Host $msg }

if ($Help) {
    Write-Host "使い方:"
    Write-Host "  .\Remove-AILinuxBoot.ps1            # プレビュー(変更なし)"
    Write-Host "  .\Remove-AILinuxBoot.ps1 -Apply     # 確認文『削除する』のあとで実行"
    exit 0
}

$isAdmin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    Write-Error "管理者の PowerShell で実行してください(スタートメニュー → Windows PowerShell → 管理者として実行)。"
}

# ESP を空きドライブ文字へマウント
function Get-FreeLetter {
    $used = (Get-PSDrive -PSProvider FileSystem | ForEach-Object { $_.Name.ToUpper() })
    foreach ($c in ([char[]](67..90))) {  # C-Z だが C は普通使われている
        $L = [string]$c
        if ($used -notcontains $L) { return $L }
    }
    throw "空きドライブ文字がありません"
}

$letter = $null
$mountedHere = $false
# 既にマウントされている EFI を探す
$existing = Get-Volume -ErrorAction SilentlyContinue | Where-Object { $_.FileSystemType -eq "FAT32" -and $_.FileSystemLabel -match "SYSTEM|EFI" }
# 確実のため mountvol /S を使う
$letter = Get-FreeLetter
$dest = "${letter}:"
& mountvol.exe $dest /S
if ($LASTEXITCODE -ne 0) {
    throw "EFI システム区画をマウントできませんでした(mountvol ${dest} /S)。ファームウェア起動の PC かどうか確認してください。"
}
$mountedHere = $true

function Dismount-Esp {
    if ($mountedHere -and $letter) {
        & mountvol.exe "${letter}:" /D | Out-Null
    }
}

try {
    $efiRoot = Join-Path "${letter}:" "EFI"
    if (-not (Test-Path $efiRoot)) {
        throw "EFI ディレクトリが見つかりません: $efiRoot"
    }

    $microsoft = Join-Path $efiRoot "Microsoft"
    $windowsPresent = Test-Path $microsoft
    $bootDir = Join-Path $efiRoot "Boot"
    $ourDirs = @()
    foreach ($id in $OurIds) {
        $p = Join-Path $efiRoot $id
        if (Test-Path $p) { $ourDirs += (Resolve-Path $p).Path }
    }

    Write-Info "==== AI入りLinux 削除のプレビュー(まだ何も変更していません) ===="
    Write-Info ""
    Write-Info "ESP: ${letter}:\"
    if ($windowsPresent) {
        Write-Info "Windows の EFI: 検出 (EFI\Microsoft あり)"
    } else {
        Write-Info "Windows の EFI: なし"
    }
    Write-Info ""
    Write-Info "【削除する予定】(自前のブートローダだけ)"
    if ($ourDirs.Count -gt 0) {
        foreach ($d in $ourDirs) {
            Write-Info "  ディレクトリ: $d"
            Get-ChildItem -Force $d | ForEach-Object { Write-Info ("    " + $_.FullName) }
        }
    } else {
        Write-Info "  (ESP 上の EFI\ai-linux および EFI\AILinux はありません)"
    }

    Write-Info ""
    Write-Info "【触らないもの】"
    Write-Info "  $microsoft"
    Write-Info "  Windows のディスク (C: など)"
    if ($windowsPresent) {
        Write-Info "  $bootDir   … Windows があるため予備領域も触らない"
    } else {
        Write-Info "  $bootDir   … 自動では消しません"
    }

    # ファームウェア BCD
    $fw = & bcdedit.exe /enum firmware 2>&1 | Out-String
    Write-Info ""
    Write-Info "【ファームウェアの起動項目】(bcdedit /enum firmware)"
    if ($fw) {
        # 長すぎる場合でも全体を出す(確認のため)
        Write-Info $fw.TrimEnd()
    }

    Write-Info ""
    Write-Info "適用する場合は、次を実行して確認文『削除する』を入力してください:"
    Write-Info "  .\Remove-AILinuxBoot.ps1 -Apply"
    Write-Info "Linux の区画削除と C: の拡張は、このスクリプトでは行いません。"
    Write-Info "README.txt の『C. Linux の区画を消して C: を広げる』を見てください。"

    if (-not $Apply) {
        exit 0
    }

    Write-Host ""
    $ans = Read-Host "実行するには『削除する』と入力してください(それ以外は中止します)"
    if ($ans -ne $ConfirmWord) {
        Write-Info "確認文が一致しないため、何も変更せずに中止しました。"
        exit 1
    }

    # パスの最終確認: 許可リスト以外は拒否
    $allowed = @()
    foreach ($id in $OurIds) {
        $allowed += (Join-Path $efiRoot $id)
    }
    foreach ($d in $ourDirs) {
        $ok = $false
        foreach ($a in $allowed) {
            if ($d -ieq $a) { $ok = $true }
        }
        if (-not $ok) { throw "内部エラー: 許可されていないパス $d を拒否しました" }
        if ($d -match '\\EFI\\Microsoft($|\\)' -or $d -match '\\EFI\\Boot($|\\)') {
            throw "内部エラー: Windows 経路が削除リストに入っています: $d"
        }
    }

    # Windows Boot Manager を先頭に
    if ($fw) {
        $blocks = $fw -split "----+"
        $winId = $null
        $ourIdsFw = @()
        # 行ベースで identifier / description / path を拾う
        $curId = $null
        $curDesc = $null
        $curPath = $null
        function Flush-Entry {
            param($id, $desc, $path)
            if (-not $id) { return }
            $d = "$desc $path"
            if ($d -match 'Windows Boot Manager' -or $path -match '\\EFI\\Microsoft\\') {
                if (-not $script:winId) { $script:winId = $id }
            } elseif ($path -match '\\EFI\\ai-linux\\' -or $path -match '\\EFI\\AILinux\\' -or $desc -match '^(ai-linux|AILinux|AI Linux|AI入りLinux)$') {
                $script:ourIdsFw += $id
            }
        }
        $script:winId = $null
        $script:ourIdsFw = @()
        foreach ($line in ($fw -split "`r?`n")) {
            if ($line -match '^\s*identifier\s+(.*)\s*$') { $curId = $Matches[1].Trim() }
            elseif ($line -match '^\s*description\s+(.*)\s*$') { $curDesc = $Matches[1].Trim() }
            elseif ($line -match '^\s*path\s+(.*)\s*$') { $curPath = $Matches[1].Trim() }
            elseif ($line -match '^\s*$') {
                Flush-Entry $curId $curDesc $curPath
                $curId = $null; $curDesc = $null; $curPath = $null
            }
        }
        Flush-Entry $curId $curDesc $curPath

        if ($script:winId) {
            Write-Info "Windows Boot Manager を先頭にします: $($script:winId)"
            & bcdedit.exe /set "{fwbootmgr}" displayorder $script:winId /addfirst
            if ($LASTEXITCODE -ne 0) {
                Write-Warning "bcdedit の displayorder 変更に失敗しました。手動で確認してください。"
            }
        } else {
            Write-Info "Windows Boot Manager の identifier が見つかりませんでした。起動順の自動変更はしません。"
        }
        foreach ($id in $script:ourIdsFw) {
            Write-Info "ファームウェア項目を削除します: $id"
            & bcdedit.exe /delete $id
            if ($LASTEXITCODE -ne 0) {
                Write-Warning "bcdedit /delete $id に失敗しました。"
            }
        }
    }

    foreach ($d in $ourDirs) {
        Write-Info "ディレクトリを削除します: $d"
        Remove-Item -LiteralPath $d -Recurse -Force
    }

    Write-Info "完了しました。Windows のファイルは変更していません。"
    Write-Info "区画の削除と C: の拡張は README.txt の手順 C を見てください。"
    exit 0
}
finally {
    Dismount-Esp
}
