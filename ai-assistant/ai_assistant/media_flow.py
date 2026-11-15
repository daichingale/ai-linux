"""メディア変換の実行フロー: 計画 → 確認ダイアログ(変換元→変換先とコマンド) → 実行 → 履歴。

元ファイルは上書きしない。失敗したら不完全な出力を消す。undo は出力ファイルの削除。
ffmpeg は時間がかかるのでタイムアウトは30分。
"""
from __future__ import annotations

import os
from typing import Callable, List, Optional

from . import audit, changelog, media_actions as ma, proc
from .request import Request

Confirm = Callable[[Request], bool]
FFMPEG_TIMEOUT = 1800


def plan_all(items: List[dict]) -> tuple:
    plans, errs = [], []
    for it in items:
        try:
            path = (it.get("path") or "").strip()
            if not path:
                errs.append("対象のファイルが分かりません。ファイルの場所か名前を指定してください。例:「Downloads/映画.mov を mp4 にして」")
                continue
            plans.append(ma.make_plan(it["action"], path, it.get("format") or None,
                                      it.get("start") or None, it.get("duration") or None))
        except ma.MediaError as e:
            errs.append(str(e))
        except Exception as e:  # noqa: BLE001
            errs.append(str(e))
    return plans, errs


def build_request(plans: list, why: str = "") -> Request:
    cmd = "\n".join(p.display_cmds() for p in plans)
    return Request("convert_media", cmd, ["ファイルを新規作成(元のファイルは上書きしません)"], why,
                   changes=[(p.label, p.before_text, p.after_text) for p in plans])


def _run_plan(p: ma.MediaPlan, runner=None) -> Optional[str]:
    runner = runner or proc.run
    for c in p.cmds:
        # runner はテストの FakeSystem.run(argv, timeout=...) にも合わせる
        try:
            rc, out = runner(c, timeout=FFMPEG_TIMEOUT)
        except TypeError:
            rc, out = runner(c)
        if rc != 0:
            # 失敗した出力が残っていたら消す(元ファイルは触らない)
            if p.dest and os.path.isfile(p.dest) and os.path.realpath(p.dest) != os.path.realpath(p.src):
                try:
                    os.remove(p.dest)
                except OSError:
                    pass
            return f"{c[0]} が失敗しました: {(out or '')[:200]}"
    if not os.path.isfile(p.dest):
        return "出力ファイルが作られませんでした"
    return None


def convert(items: List[dict], confirm: Confirm, why: str = "", runner=None) -> str:
    plans, errs = plan_all(items)
    if not plans:
        return "変換できませんでした: " + " / ".join(errs)
    req = build_request(plans, why)
    ok = confirm(req)
    audit.log("confirm", tool="convert_media", command=req.command, reasons=req.reasons,
              changes=[list(c) for c in req.changes], decision="approved" if ok else "denied")
    if not ok:
        return "【拒否】ユーザーが実行を拒否したので、ファイルは何も作られていません。実行したとは言わず、実行されなかったと伝えてください。"
    batch = changelog.new_batch()
    done, failed = [], []
    for p in plans:
        err = _run_plan(p, runner)
        if err:
            failed.append(f"{p.label}: {err}")
            audit.log("error", tool="convert_media", key=p.key, error=err)
            continue
        changelog.record("media", p.key, p.label, p.before_text, p.after_text, p.undo, batch)
        done.append(f"{p.label}: {p.before_text} → {p.after_text}\n  保存先: {p.dest}")
    audit.log("applied", tool="convert_media", batch=batch, applied=done, failed=failed)
    msg = ("変換しました(「元に戻して」で、作ったファイルだけ削除します。元のファイルはそのままです)\n"
           + "\n".join("・" + d for d in done)) if done else ""
    if failed:
        msg += ("\n" if msg else "") + "失敗:\n" + "\n".join("・" + f for f in failed)
    if errs:
        msg += "\n対応できなかった項目:\n" + "\n".join("・" + e for e in errs)
    return msg.strip()
