"""よくあるPC操作を規則だけで実行する(LLMを経由しない)。

  アプリ起動・ファイル検索・スクリーンショット・ウィンドウ操作。
  危険な操作(ウィンドウを閉じる等)は確認ダイアログを出す。
  音量・明るさなどの設定変更は settings_intent、メディア変換は media_intent が担う。
"""
from __future__ import annotations

import os
import re
import time
from typing import Callable, Optional

from . import audit, proc, tools
from .request import Request
from .settings_intent import norm

Confirm = Callable[[Request], bool]

# 日本語の通称 → 探す名前(desktop ファイルの検索に使う)
APP_ALIASES = [
    (r"firefox|ファイアフォックス|ファイヤーフォックス", "firefox"),
    (r"ブラウザ", "firefox-esr"),
    (r"ファイルマネージャー|ファイルマネージャ|thunar", "thunar"),
    (r"ターミナル|端末|コンソール", "xfce4-terminal"),
    (r"テキストエディタ|メモ帳|mousepad", "mousepad"),
    (r"設定(?:アプリ|画面)?", "xfce4-settings-manager"),
    (r"shotcut|ショットカット|動画編集", "shotcut"),
    (r"audacity|オーダシティ|オーデュシティ|波形編集", "audacity"),
    (r"handbrake|ハンドブレーキ", "handbrake"),
    (r"soundconverter|サウンドコンバーター|音声変換", "soundconverter"),
    (r"画像ビューア|ristretto", "ristretto"),
    (r"parole|パロール|動画プレイヤー|動画再生", "parole"),
    (r"blueman|ブルートゥース設定|bluetooth設定", "blueman-manager"),
    (r"プリンター設定|プリンタ設定|system-config-printer", "system-config-printer"),
    (r"スキャン|simple-scan|シンプルスキャン", "simple-scan"),
    (r"書庫|アーカイバ|xarchiver", "xarchiver"),
    (r"アシスタント", "ai-assistant"),
]

OPEN = re.compile(r"(?:を)?(?:開いて|開く|起動して|起動|立ち上げて|立ち上げ|スタートして|スタート)$|(?:を)?(?:開いて|起動して|立ち上げて)")
FIND = re.compile(r"(.+?)(?:の)?(?:ファイル|フォルダ)?を(?:探して|検索して|検索|探してくれ)")
FIND2 = re.compile(r"(?:ファイル|フォルダ)?(?:を)?(?:探して|検索して).*(?:「|\"|')(.+?)(?:」|\"|')")
SHOT = re.compile(r"スクリーンショット|スクショ|画面(?:を)?(?:撮|保存)|スクリーンを撮")
WIN = re.compile(r"ウィンドウ|ウインドウ|window")
INFO = re.compile(r"(?:メモリ|RAM|ディスク|空き容量|空き領域|PCの状態|システム情報|稼働時間|アップタイム)(?:を|の)?(?:教えて|見せて|確認|は\??)|メモリの空き|ディスクの空き")


def _app_name(text: str) -> Optional[str]:
    t = norm(text)
    # 「設定を開いて」はOK。「設定を変えて」「設定の履歴」は除外
    if re.search(r"設定の(?:履歴|変更)|設定を(?:変|し|オン|オフ)|設定変更", t):
        return None
    for pat, name in APP_ALIASES:
        if re.search(pat, t, re.I):
            return name
    # 「VLCを開いて」など、通称リストに無い名前
    m = re.search(r"^(.+?)(?:を|のアプリを)?(?:開いて|開く|起動して|立ち上げて)", t)
    if m:
        cand = m.group(1).strip()
        if cand and len(cand) <= 40 and not re.search(r"ファイル|フォルダ|設定|これ|それ|あの", cand):
            return cand
    return None


def _query_from(text: str) -> Optional[str]:
    t = norm(text)
    m = FIND2.search(t)
    if m:
        return m.group(1).strip()
    m = FIND.search(t)
    if m:
        q = m.group(1).strip()
        q = re.sub(r"^(?:ホームの|ダウンロードの|デスクトップの)", "", q)
        if q in ("ファイル", "フォルダ", "あれ", "これ", "何か"):
            return None
        if re.search(r"プリンター|プリンタ|Wi-?Fi|ワイファイ", q, re.I):
            return None
        return q
    return None


def _shot_dest() -> str:
    home = os.path.expanduser("~")
    for sub in ("Pictures", "画像", "Desktop", "デスクトップ"):
        d = os.path.join(home, sub)
        if os.path.isdir(d):
            break
    else:
        d = home
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, time.strftime("screenshot-%Y%m%d-%H%M%S.png"))


def handle(text: str, confirm: Confirm) -> Optional[str]:
    """扱える依頼なら結果の文章。でなければ None。"""
    t = norm(text)
    if not t:
        return None

    if INFO.search(t) and not re.search(r"変換|切り", t):
        audit.log("auto", tool="system_info", method="rules")
        return tools.system_info()

    if SHOT.search(t):
        dest = _shot_dest()
        if re.search(r"範囲|選択|一部", t):
            cmd = ["xfce4-screenshooter", "-r", "-s", dest]
            kind = "範囲を選んで"
        elif re.search(r"ウィンドウ|ウインドウ|active", t, re.I):
            cmd = ["xfce4-screenshooter", "-w", "-s", dest]
            kind = "今のウィンドウを"
        else:
            cmd = ["xfce4-screenshooter", "-f", "-s", dest]
            kind = "画面全体を"
        # 撮影自体は破壊的でないので確認なし(保存先は Pictures)
        audit.log("auto", tool="screenshot", command=" ".join(cmd))
        rc, out = proc.run(cmd, timeout=60)
        if rc != 0:
            return f"スクリーンショットに失敗しました: {out[:200]}"
        return f"{kind}撮って {dest} に保存しました"

    if WIN.search(t) or re.search(r"最大化|最小化|全画面|最小化して", t):
        if re.search(r"閉じ|終了|kill", t):
            cmd = ["wmctrl", "-c", ":ACTIVE:"]
            req = Request("window", " ".join(cmd), ["ウィンドウを閉じる(保存していない内容は失われることがあります)"], t)
            ok = confirm(req)
            audit.log("confirm", tool="window", command=req.command, decision="approved" if ok else "denied")
            if not ok:
                return "【拒否】ウィンドウは閉じませんでした。"
            rc, out = proc.run(cmd)
            return "ウィンドウを閉じました" if rc == 0 else f"閉じられませんでした: {out[:200]}"
        if re.search(r"最大化|maximize", t, re.I):
            cmd = ["wmctrl", "-r", ":ACTIVE:", "-b", "add,maximized_vert,maximized_horz"]
            audit.log("auto", tool="window", command=" ".join(cmd))
            rc, out = proc.run(cmd)
            return "ウィンドウを最大化しました" if rc == 0 else f"最大化できませんでした: {out[:200]}"
        if re.search(r"最小化|minimize", t, re.I):
            cmd = ["wmctrl", "-r", ":ACTIVE:", "-b", "add,hidden"]
            audit.log("auto", tool="window", command=" ".join(cmd))
            rc, out = proc.run(cmd)
            return "ウィンドウを最小化しました" if rc == 0 else f"最小化できませんでした: {out[:200]}"
        if re.search(r"全画面|フルスクリーン|fullscreen", t, re.I):
            cmd = ["wmctrl", "-r", ":ACTIVE:", "-b", "toggle,fullscreen"]
            audit.log("auto", tool="window", command=" ".join(cmd))
            rc, out = proc.run(cmd)
            return "全画面を切り替えました" if rc == 0 else f"切り替えできませんでした: {out[:200]}"

    q = _query_from(t)
    if q:
        audit.log("auto", tool="find_files", method="rules", query=q)
        return tools.find_files(q, "~")

    if OPEN.search(t) or (re.search(r"起動して|開いて", t) and _app_name(t)):
        name = _app_name(t)
        if not name:
            return None
        # 実行ファイルを開くわけではないが、アプリ起動は軽いので確認なし(既存 open_app と同じ)
        audit.log("auto", tool="open_app", method="rules", command=name)
        return tools.open_app(name)

    return None
