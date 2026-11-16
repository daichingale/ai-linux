"""アシスタントの自然文コマンド(設定変更・診断・提案・更新・進化・元に戻す)の窓口。

Agent.ask の最初に呼ばれ、扱える依頼なら結果の文章を返す(LLMのツールループは使わないので速い)。
扱えなければ None を返し、通常のAI応答に進む。実行を伴うものは必ず confirm(確認ダイアログ)を経由する。
"""
from __future__ import annotations

import os
import re
from typing import Callable, Optional

from . import (audit, autosetup, changelog, diagnose, evolution, fast_cmds, learning, media_flow, media_intent, proc, proposals, selftune,
               settings_actions as sa, settings_flow, settings_intent, updater)
from .request import Request

Confirm = Callable[[Request], bool]


def _detect_printers() -> str:
    lines = []
    o = proc.out(["lpstat", "-p", "-d"])
    if o is not None:
        lines.append("登録済みのプリンター:\n" + (o or "(なし)"))
    usb = [l for l in (proc.out(["lsusb"]) or "").splitlines() if re.search(r"printer|canon|epson|brother|hp inc|ricoh|kyocera|xerox", l, re.I)]
    if usb:
        lines.append("USBで見つかったプリンター候補:\n" + "\n".join(usb))
    net = proc.out(["avahi-browse", "-rtp", "_ipp._tcp"]) if proc.out(["which", "avahi-browse"]) else None
    if net:
        lines.append("ネットワーク上のプリンター(IPP)が見つかりました")
    if not lines:
        lines.append("プリンターは見つかりませんでした(USB接続・電源を確認してください)。")
    lines.append("プリンターの追加・設定は「プリンター設定」から行えます(CUPS は最初から入っています)。")
    return "\n".join(lines)


def _history() -> str:
    rec = changelog.recent(12)
    if not rec:
        return "変更の履歴はまだありません。"
    return "最近の変更(新しい順):\n" + "\n".join(
        f"・{e['ts']} {e['label']}: {e['before_text']} → {e['after_text']}" + ("  (取り消し済み)" if e["status"] == "undone" else "") for e in rec)


def _pending_text() -> str:
    ps = proposals.pending()
    if not ps:
        return "いま提案はありません。"
    return f"提案が{len(ps)}件あります:\n" + "\n".join(f"{i+1}. [{p['kind']}] {p['title']}" for i, p in enumerate(ps[:10]))


_LLM_ONLY = "実行したとは言わず、実行されなかったと伝えてください。"


def handle(text: str, confirm: Confirm, ui: Optional[Callable[..., None]] = None, use_llm: bool = True) -> Optional[str]:
    """扱える依頼なら結果の文章。ui(name, *args) は GUI のパネル/ダイアログを開く(無ければ文章だけ返す)。"""
    r = _handle(text, confirm, ui, use_llm)
    return r.replace(_LLM_ONLY, "").strip() if r else r  # LLM向けの注意書きは利用者に見せない


def _handle(text: str, confirm: Confirm, ui: Optional[Callable[..., None]] = None, use_llm: bool = True) -> Optional[str]:
    ui = ui or (lambda *a, **k: None)
    t = settings_intent.norm(text)
    # スラッシュコマンド(/help 等)だけ無視。ファイルパス(/home/... )は扱う
    if not t or re.fullmatch(r"/[A-Za-z][\w-]*", t):
        return None
    m = learning.find_macro(t)
    if m:
        from . import learning as L
        mc = L.macros()[m]
        if mc.get("actions"):
            return f"ショートカット「{m}」を実行します。\n" + settings_flow.change([tuple(a) for a in mc["actions"]], confirm, why=f"ショートカット「{m}」")
        return "このショートカットはコマンド用です。アシスタントに同じ内容をもう一度頼んでください(実行前に確認が出ます)。"
    sk = evolution.match_skill(t)
    if sk:
        return f"スキル「{sk['title']}」を実行します。\n" + evolution.run_skill(sk, confirm)
    intents, how = settings_intent.parse(t, use_llm=use_llm)
    media, mhow = media_intent.parse(t, use_llm=use_llm and not intents) if not (intents and intents[0][0].startswith("@")) else ([], "none")
    if not intents and not media:
        r = fast_cmds.handle(t, confirm)
        return r
    if intents:
        audit.log("intent", method=how, intents=[[k, ("●●●●" if k == "wifi_connect" else v)] for k, v in intents])
        k0, v0 = intents[0]
    else:
        k0, v0 = "", ""
    if k0 == "@undo":
        return settings_flow.undo_last(confirm)
    if k0 == "@history":
        return _history()
    if k0 == "@setup":
        return autosetup.run_setup(confirm)
    if k0 == "@diagnose":
        fs = diagnose.run_and_record()
        ui("panel", "diagnose")
        return diagnose.format_report([f.__dict__ for f in fs]) + ("\n\n直せる項目は「提案・診断」パネルの「直す」から(実行前に確認が出ます)。" if any(f.fix for f in fs) else "")
    if k0 == "@proposals":
        ui("panel", "proposals")
        return _pending_text()
    if k0 == "@update":
        if re.search(r"確認|チェック|ある|あります|check|最新", t) and not re.search(r"して$|してください", t.replace("確認して", "")):
            return updater.format_check(updater.check_updates())
        return updater.run_update(confirm)
    if k0 == "@printers":
        return _detect_printers()
    if k0 == "@wifilist":
        return proc.out(["nmcli", "-t", "-f", "SSID,SIGNAL,SECURITY", "device", "wifi", "list"]) or "Wi-Fiの一覧を取得できませんでした(無線LANが無効かもしれません)"
    if k0 == "@learned":
        return learning.summary()
    if k0 == "@tune":
        b = selftune.benchmark()
        ram = autosetup.detect()["ram_gb"]
        from . import ollama_client
        ids = selftune.propose(ram, ollama_client.list_models(), ollama_client.num_ctx(), ollama_client.default_model())
        s = selftune.summary()
        msg = f"AIの速度: 約{s.get('tps', 0):.1f}トークン/秒、最初の反応 {s.get('ttft', 0):.1f}秒(文脈 {ollama_client.num_ctx()})"
        return msg + ("\n調整の提案を追加しました。「提案」で確認できます。" if ids else "\n今の設定のままで問題ありません。")
    if k0 == "@evolve":
        r = evolution.propose_skill_from_text(v0)
        if "error" in r:
            return r["error"]
        if r["status"] != "proposed":
            return "AIが作ったスキルはサンドボックスのテストに通らなかったので、提示しません:\n" + "\n".join(r["test"]["log"])
        return evolution.apply(r["id"], confirm)
    msgs = []
    if intents and not k0.startswith("@"):
        msgs.append(settings_flow.change(intents, confirm, why=t[:80]))
    if media:
        audit.log("intent", method=mhow, tool="convert_media",
                  intents=[[m.get("action"), m.get("format"), os.path.basename(m.get("path") or "")] for m in media])
        msgs.append(media_flow.convert(media, confirm, why=t[:80]))
    if msgs:
        return "\n".join(msgs)
    return None
