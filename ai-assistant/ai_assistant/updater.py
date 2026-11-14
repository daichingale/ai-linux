"""安全な更新(apt + Flatpak)とシステムのスナップショット/ロールバックの利用側。

更新の流れ: 確認ダイアログ → 更新前スナップショット(自動) → 健全性チェックを予約 → apt / Flatpak を更新 →
            再起動後に root のサービスが健全性チェック → 異常なら更新前のスナップショットへ自動で戻す(ブートメニューからも戻せる)。
更新・ロールバックは必ず確認ダイアログを経由する(自動更新はしない)。通信は apt / Flatpak の更新確認だけで、個人データは送らない。
"""
from __future__ import annotations

import json
import re
from typing import Callable, List, Optional

from . import audit, changelog, proc
from .request import Request

ROOT_HELPER = "/usr/lib/ai-linux/root-helper"
FLATPAK_RE = re.compile(r"^[A-Za-z0-9_]+(\.[A-Za-z0-9_-]+){2,}$")
PKG_RE = re.compile(r"^[a-z0-9][a-z0-9+.-]{1,60}$")


def _helper(args: List[str], runner=None, timeout=1800):
    argv = ["sudo", "-A", ROOT_HELPER] + args
    return runner(argv) if runner else proc.run(argv, timeout)


def snapshot(label: str, runner=None) -> Optional[str]:
    rc, out = _helper(["snapshot", "create", label], runner, timeout=300)
    if rc != 0:
        audit.log("error", tool="snapshot", error=out[-200:])
        return None
    try:
        sid = json.loads(out.strip().splitlines()[-1])["id"]
    except (ValueError, KeyError, IndexError):
        return None
    audit.log("snapshot", id=sid, label=label)
    return sid


def list_snapshots(runner=None) -> List[dict]:
    rc, out = _helper(["snapshot", "list"], runner, timeout=60)
    try:
        return json.loads(out.strip().splitlines()[-1]) if rc == 0 else []
    except (ValueError, IndexError):
        return []


def check_updates(runner=None) -> dict:
    """更新の有無(読み取りのみ)。apt は既存の索引で判定、Flatpak はネット接続が必要(失敗なら不明)。"""
    runner = runner or proc.run
    rc, o = runner(["apt", "list", "--upgradable"])
    apt = [l.split("/")[0] for l in o.splitlines() if "/" in l and "upgradable" in l] if rc == 0 else []
    rc2, o2 = runner(["flatpak", "remote-ls", "--updates", "--columns=application"])
    fp = [l.strip() for l in o2.splitlines() if FLATPAK_RE.match(l.strip())] if rc2 == 0 else None
    from . import evolution
    return {"apt": apt, "flatpak": fp, "skills": [s["file"] for s in evolution.installed()], "offline_flatpak": fp is None}


def format_check(c: dict) -> str:
    lines = [f"システムの更新: {len(c['apt'])}件" + (f"({', '.join(c['apt'][:6])}{' …' if len(c['apt']) > 6 else ''})" if c["apt"] else "")]
    lines.append("Flatpakの更新: " + ("確認できません(ネット未接続)" if c["flatpak"] is None else f"{len(c['flatpak'])}件"))
    lines.append(f"導入済みスキル: {len(c['skills'])}件")
    if c["apt"] or c["flatpak"]:
        lines.append("「更新して」と言うと、スナップショットを作ってから更新します。")
    return "\n".join(lines)


def run_update(confirm: Callable[[Request], bool], runner=None) -> str:
    c = check_updates(runner)
    if not c["apt"] and not c["flatpak"]:
        return "更新はありません。\n" + format_check(c)
    changes = []
    if c["apt"]:
        changes.append(("システムのパッケージ", "現在のバージョン", f"{len(c['apt'])}件を更新"))
    if c["flatpak"]:
        changes.append(("Flatpakアプリ", "現在のバージョン", f"{len(c['flatpak'])}件を更新"))
    changes.append(("安全策", "なし", "更新前にスナップショットを作成し、再起動後に異常があれば自動で元に戻す"))
    req = Request("update", f"apt-get update && apt-get dist-upgrade; flatpak update\n(前後で {ROOT_HELPER} snapshot / pending-set)",
                  ["システム更新(ネットワーク)", "管理者権限", "再起動が必要な場合があります"],
                  "更新の内容: " + ", ".join(c["apt"][:10]), changes=changes, title="システムを更新")
    ok = confirm(req)
    audit.log("confirm", tool="update", apt=len(c["apt"]), flatpak=len(c["flatpak"] or []), decision="approved" if ok else "denied")
    if not ok:
        return "【拒否】更新しませんでした。"
    sid = snapshot("更新前の自動保存", runner)
    if not sid:
        return "スナップショットを作れなかったため、安全のため更新を中止しました。"
    _helper(["pending-set", sid], runner, timeout=60)
    msgs = []
    fail = False
    if c["apt"]:
        _helper(["apt-update"], runner)
        rc, out = _helper(["apt-upgrade"], runner)
        fail |= rc != 0
        msgs.append("システム更新: " + ("成功" if rc == 0 else "失敗"))
    if c["flatpak"]:
        rc, out = _helper(["flatpak-update"], runner)
        msgs.append("Flatpak更新: " + ("成功" if rc == 0 else "失敗"))
    changelog.record("update", "update", "システム更新", "更新前", f"スナップショット {sid} あり", [], special={"ossnap": sid})
    audit.log("applied", tool="update", snapshot=sid, failed=fail)
    if fail:
        _helper(["pending-clear"], runner, timeout=60)
        return ("更新に失敗しました。システムの復元で更新前の状態(スナップショット " + sid + ")に戻せます。\n" + "\n".join(msgs))
    return ("更新しました。\n" + "\n".join(msgs) + f"\n更新前の状態をスナップショット {sid} に保存しました。"
            "再起動後にシステムの自己チェックを行い、異常があれば自動で元に戻します。")


def rollback_request(plan: dict) -> Request:
    ch = [("スナップショット", "現在", f"{plan['label']}({plan['ts']})")]
    if plan["packages_to_remove"]:
        ch.append(("取り除くパッケージ", ", ".join(plan["packages_to_remove"][:8]), "削除"))
    if plan["packages_to_install"]:
        ch.append(("戻すパッケージ", "なし", ", ".join(plan["packages_to_install"][:8])))
    if plan["packages_version_changed"]:
        ch.append(("バージョン", f"{len(plan['packages_version_changed'])}件が更新済み", "元のバージョンに戻す(キャッシュにあるもののみ)"))
    if plan["flatpak_to_remove"]:
        ch.append(("取り除くFlatpak", ", ".join(plan["flatpak_to_remove"]), "削除"))
    ch.append(("設定ファイル(/etc)", f"{plan['files']['remove']}件の追加ファイルあり", f"{plan['files']['restore']}件を復元"))
    return Request("rollback", f"{ROOT_HELPER} snapshot rollback {plan['id']}", ["システムを以前の状態に戻す", "管理者権限", "再起動が必要です"],
                   "戻す前に、いまの状態も自動でスナップショットします(戻し直せます)", changes=ch, title="システムの復元")


def rollback_snapshot(sid: str, confirm: Callable[[Request], bool], runner=None) -> str:
    rc, out = _helper(["snapshot", "plan", sid], runner, timeout=120)
    if rc != 0:
        return "スナップショットを読み取れませんでした: " + out[-150:]
    plan = json.loads(out.strip().splitlines()[-1])
    ok = confirm(rollback_request(plan))
    audit.log("confirm", tool="rollback", snapshot=sid, decision="approved" if ok else "denied")
    if not ok:
        return "【拒否】復元しませんでした。"
    rc, out = _helper(["snapshot", "rollback", sid], runner)
    audit.log("applied", tool="rollback", snapshot=sid, rc=rc)
    if rc != 0:
        return "復元に失敗しました: " + out[-200:]
    return "復元しました(" + "、".join(json.loads(out.strip().splitlines()[-1])["notes"]) + ")。再起動すると完全に元の状態になります。"


def install_package(manager: str, pid: str, confirm: Callable[[Request], bool], runner=None) -> str:
    """スキルが求めるパッケージのインストール。確認 → (aptなら事前スナップショット) → インストール。"""
    if manager == "flatpak" and FLATPAK_RE.match(pid):
        argv = ["flatpak", "install", "--user", "-y", "--noninteractive", "flathub", pid]
        root = False
    elif manager == "apt" and PKG_RE.match(pid):
        argv = ["sudo", "-A", ROOT_HELPER, "apt-install", pid]
        root = True
    else:
        return "不正なパッケージ指定です"
    req = Request("install_package", " ".join(argv), ["パッケージのインストール", "ネットワーク"] + (["管理者権限(事前にスナップショット)"] if root else []),
                  "", changes=[(f"{manager}パッケージ", "未導入", pid)], title=f"{pid} をインストール")
    ok = confirm(req)
    audit.log("confirm", tool="install_package", manager=manager, id=pid, decision="approved" if ok else "denied")
    if not ok:
        return f"【拒否】{pid} はインストールしませんでした。"
    sid = snapshot(f"{pid} 導入前", runner) if root else None
    if root and not sid:
        return "スナップショットを作れなかったため中止しました。"
    rc, out = (runner or proc.run)(argv)
    audit.log("applied", tool="install_package", id=pid, rc=rc)
    if rc != 0:
        return f"{pid} のインストールに失敗しました: {out[-150:]}"
    changelog.record("package", pid, f"{pid} を導入", "未導入", "導入済み", [] if root else [["flatpak", "uninstall", "--user", "-y", pid]],
                     special={"ossnap": sid} if sid else None)
    return f"{pid} をインストールしました。"
