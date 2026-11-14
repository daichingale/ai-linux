"""「提案」リスト: OSが改善案を出し、利用者が採用/見送りを選ぶ。

~/.local/share/ai-assistant/proposals.json(プレーンなJSON)
kind: macro(ショートカット) / autosetup(おまかせ設定) / tune(AIの速度調整) / diag(診断の修復) / evolution(新スキル) / update(更新)
採用 = 確認ダイアログを経て実行し、変更履歴に記録する(あとで元に戻せる)。AIが黙って適用することはない。
"""
from __future__ import annotations

import time
import uuid
from typing import Callable, List, Optional

from . import audit, changelog
from .request import Request

Confirm = Callable[[Request], bool]


def load() -> list:
    return changelog.load("proposals.json")


def save(items: list) -> None:
    changelog.save(items, "proposals.json")


def add(kind: str, key: str, title: str, detail: str = "", payload: Optional[dict] = None) -> Optional[str]:
    items = load()
    for p in items:
        if p["key"] == key and p["status"] in ("new", "accepted", "rejected", "applied"):
            return None  # 同じ提案を繰り返さない(見送ったものは再提案しない)
    p = {"id": uuid.uuid4().hex[:8], "kind": kind, "key": key, "title": title, "detail": detail,
         "payload": payload or {}, "status": "new", "ts": time.strftime("%Y-%m-%d %H:%M")}
    items.append(p)
    save(items)
    audit.log("proposal_added", kind=kind, key=key)
    return p["id"]


def pending(kind: Optional[str] = None) -> List[dict]:
    return [p for p in load() if p["status"] == "new" and (kind is None or p["kind"] == kind)]


def get(pid: str) -> Optional[dict]:
    return next((p for p in load() if p["id"] == pid), None)


def set_status(pid: str, status: str, note: str = "") -> None:
    items = load()
    for p in items:
        if p["id"] == pid:
            p["status"] = status
            p["resolved"] = time.strftime("%Y-%m-%d %H:%M")
            if note:
                p["note"] = note
    save(items)


def reject(pid: str) -> None:
    set_status(pid, "rejected")
    audit.log("proposal_rejected", id=pid)


def sync_findings(keys_present: set) -> None:
    """診断で見つからなくなった項目の提案は自動で閉じる。"""
    items = load()
    ch = False
    for p in items:
        if p["kind"] == "diag" and p["status"] == "new" and p["key"] not in keys_present:
            p["status"] = "resolved"
            ch = True
    if ch:
        save(items)


def accept(pid: str, confirm: Confirm, runner=None) -> str:
    """提案を採用する。確認ダイアログで「実行する」を押したときだけ変更される。"""
    p = get(pid)
    if not p:
        return "その提案はありません"
    k, pl = p["kind"], p.get("payload", {})
    audit.log("proposal_accept_start", id=pid, kind=k)
    if k in ("autosetup", "tune"):
        from . import settings_flow
        items = [tuple(x) for x in pl.get("actions", [])]
        res = settings_flow.change(items, confirm, why=p["detail"] or p["title"], runner=runner)
        ok = res.startswith("変更しました") or res.startswith("すでに")
    elif k == "macro":
        from . import learning
        req = Request("accept_proposal", "", ["ショートカットの登録"], p["detail"],
                      changes=[("ショートカット", "なし", pl.get("name", ""))], title=p["title"])
        ok = confirm(req)
        res = "ショートカットを登録しました。「" + pl.get("name", "") + "」と入力すると実行できます。" if ok else "【拒否】登録しませんでした。"
        if ok:
            name = learning.add_macro(pl.get("name", "macro"), pl.get("actions"), pl.get("command"), pl.get("item", ""))
            changelog.record("macro", name, f"ショートカット {name}", "なし", name, [], special={"macro": name})
    elif k == "diag":
        from . import diagnose
        res = diagnose.apply_fix(p, confirm, runner)
        ok = res.startswith("実行しました")
    elif k == "evolution":
        from . import evolution
        res = evolution.apply(pl.get("evo_id", ""), confirm, runner)
        ok = res.startswith("適用しました")
    elif k == "update":
        from . import updater
        res = updater.run_update(confirm, runner=runner)
        ok = res.startswith("更新しました") or res.startswith("更新を適用")
    else:
        return "未対応の提案です"
    set_status(pid, "applied" if ok else "new")
    return res
