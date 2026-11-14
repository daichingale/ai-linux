"""変更履歴と「元に戻す」。設定変更・提案の採用などを1件ずつ記録する(プレーンなJSON。見て・消せる)。

~/.local/share/ai-assistant/changes.json
  各件: id, batch(同時に行った変更のまとまり), ts, kind(setting/evolution/update/...), key, label,
        before_text / after_text(画面表示用), undo(元に戻す argv のリスト), special(設定以外の取り消し情報), status
"""
from __future__ import annotations

import json
import os
import time
import uuid
from typing import List, Optional

DIR = os.environ.get("AI_ASSISTANT_DATA", os.path.join(os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share")), "ai-assistant"))
MAX_ENTRIES = 300


def _path(name="changes.json"):
    return os.path.join(DIR, name)


def load(name="changes.json") -> list:
    try:
        with open(_path(name), encoding="utf-8") as f:
            d = json.load(f)
            return d if isinstance(d, list) else []
    except (OSError, ValueError):
        return []


def save(items: list, name="changes.json") -> None:
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    tmp = _path(name) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(items[-MAX_ENTRIES:], f, ensure_ascii=False, indent=1)
    os.replace(tmp, _path(name))
    os.chmod(_path(name), 0o600)


def new_batch() -> str:
    return uuid.uuid4().hex[:8]


def record(kind: str, key: str, label: str, before_text: str, after_text: str, undo: Optional[list] = None,
           batch: Optional[str] = None, special: Optional[dict] = None) -> dict:
    items = load()
    e = {"id": uuid.uuid4().hex[:8], "batch": batch or new_batch(), "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
         "kind": kind, "key": key, "label": label, "before_text": before_text, "after_text": after_text,
         "undo": undo or [], "special": special or {}, "status": "applied"}
    items.append(e)
    save(items)
    return e


def last_batch() -> List[dict]:
    """まだ取り消していない直近のまとまり(新しい順)。"""
    items = [e for e in load() if e.get("status") == "applied" and (e.get("undo") or e.get("special"))]
    if not items:
        return []
    b = items[-1]["batch"]
    return [e for e in reversed(items) if e["batch"] == b]


def mark_undone(ids: List[str]) -> None:
    items = load()
    for e in items:
        if e["id"] in ids:
            e["status"] = "undone"
    save(items)


def recent(n: int = 15) -> List[dict]:
    return list(reversed(load()))[:n]
