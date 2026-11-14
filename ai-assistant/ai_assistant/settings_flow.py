"""設定変更の実行フロー: 計画 → 確認ダイアログ(before→after) → 実行 → 履歴に記録 / 元に戻す。"""
from __future__ import annotations

from typing import Callable, List, Optional, Tuple

from . import audit, changelog, learning_hook, settings_actions as sa
from .request import Request

Confirm = Callable[[Request], bool]


def plan_all(items: List[Tuple[str, str]]) -> Tuple[list, List[str]]:
    plans, errs = [], []
    for key, value in items:
        try:
            plans.append(sa.make_plan(key, value))
        except sa.SettingError as e:
            errs.append(f"{sa.REGISTRY[key].label if key in sa.REGISTRY else key}: {e}")
        except Exception as e:  # noqa: BLE001
            errs.append(f"{key}: {e}")
    return plans, errs


def build_request(plans: list, why: str = "") -> Request:
    cmd = "\n".join(p.display_cmds() for p in plans)
    reasons = ["設定変更(あとで元に戻せます)"] + (["管理者権限"] if any(p.root for p in plans) else [])
    return Request("change_settings", cmd, reasons, why,
                   changes=[(p.label, p.before_text, p.after_text) for p in plans])


def change(items: List[Tuple[str, str]], confirm: Confirm, why: str = "", runner=None) -> str:
    """設定を変更する。ユーザーが「実行する」を押したときだけ実行。戻り値は日本語の結果文。"""
    plans, errs = plan_all(items)
    if not plans:
        return "変更できませんでした: " + " / ".join(errs)
    # すでに目的の値なら何もしない
    todo = [p for p in plans if p.before != p.after or p.key in ("wifi_connect",)]
    same = [p for p in plans if p not in todo]
    if not todo:
        return "すでにその設定になっています: " + "、".join(f"{p.label}={p.after_text}" for p in same)
    req = build_request(todo, why)
    ok = confirm(req)
    audit.log("confirm", tool="change_settings", command=req.command, reasons=req.reasons,
              changes=[list(c) for c in req.changes], decision="approved" if ok else "denied")
    if not ok:
        return "【拒否】ユーザーが実行を拒否したので、設定は何も変更されていません。実行したとは言わず、実行されなかったと伝えてください。"
    batch = changelog.new_batch()
    done, failed, okitems = [], [], []
    for p in todo:
        err = sa.run_cmds(p.cmds, runner)
        if err:
            failed.append(f"{p.label}: {err}")
            sa.run_cmds(p.undo, runner)  # 途中まで変わっていたら戻す
            audit.log("error", tool="change_settings", key=p.key, error=err)
            continue
        changelog.record("setting", p.key, p.label, p.before_text, p.after_text, p.undo, batch)
        learning_hook.note_setting(p.key, p.after)
        done.append(f"{p.label}: {p.before_text} → {p.after_text}")
        okitems.append((p.key, p.after))
    if len(okitems) > 1:
        learning_hook.note_batch(okitems)
    audit.log("applied", tool="change_settings", batch=batch, applied=done, failed=failed)
    msg = ("変更しました(「元に戻して」で取り消せます)\n" + "\n".join("・" + d for d in done)) if done else ""
    if failed:
        msg += ("\n" if msg else "") + "失敗:\n" + "\n".join("・" + f for f in failed)
    if errs:
        msg += "\n対応できなかった項目:\n" + "\n".join("・" + e for e in errs)
    return msg.strip()


def undo_last(confirm: Confirm, runner=None) -> str:
    batch = changelog.last_batch()
    if not batch:
        return "元に戻せる変更はありません。"
    ents = [e for e in batch if e.get("undo")]
    special = [e for e in batch if e.get("special") and not e.get("undo")]
    msgs = []
    if ents:
        req = Request("undo", "\n".join(" ".join(c) for e in ents for c in e["undo"]),
                      ["設定を元に戻す"], "直前の変更を取り消します",
                      changes=[(e["label"], e["after_text"], e["before_text"]) for e in ents])
        ok = confirm(req)
        audit.log("confirm", tool="undo", changes=[list(c) for c in req.changes], decision="approved" if ok else "denied")
        if not ok:
            return "【拒否】元に戻しませんでした。設定はそのままです。"
        ids, failed = [], []
        for e in ents:  # batch は新しい順なので、後から行ったものから戻す
            err = sa.run_cmds(e["undo"], runner)
            (failed.append(f"{e['label']}: {err}") if err else ids.append(e["id"]))
        changelog.mark_undone(ids)
        audit.log("applied", tool="undo", undone=ids, failed=failed)
        msgs.append("元に戻しました:\n" + "\n".join(f"・{e['label']}: {e['after_text']} → {e['before_text']}" for e in ents if e["id"] in ids))
        if failed:
            msgs.append("失敗:\n" + "\n".join("・" + f for f in failed))
    for e in special:  # 設定以外(スキル・ショートカット・更新)は、それぞれの確認を経て戻す
        sp = e["special"]
        if "evo" in sp:
            from . import evolution
            r = evolution.revert(sp["evo"], confirm)
        elif "macro" in sp:
            from . import learning
            ok = confirm(Request("undo", "", ["ショートカットの削除"], "", changes=[(e["label"], e["after_text"], "削除")]))
            r = "ショートカットを削除しました" if ok and learning.remove_macro(sp["macro"]) else "【拒否】削除しませんでした"
        elif "ossnap" in sp:
            from . import updater
            r = updater.rollback_snapshot(sp["ossnap"], confirm, runner)
        else:
            r = "この変更は自動では戻せません: " + e["label"]
        if not r.startswith("【拒否】") and not r.startswith("復元に失敗") and not r.startswith("この変更は"):
            changelog.mark_undone([e["id"]])
        msgs.append(r)
    return "\n".join(msgs)
