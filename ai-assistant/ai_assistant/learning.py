"""端末内だけの学習: よく使う設定・コマンドを数えて、ショートカット(マクロ)を提案する。

~/.local/share/ai-assistant/learned.json  (回数と最近の好み。プレーンなJSON)
~/.local/share/ai-assistant/macros.json   (採用したショートカット)
どちらも見て・消せる。学習内容は端末の外へ出ない。環境変数 AI_ASSISTANT_NO_LEARNING=1 で無効。
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Dict, List, Optional

from . import changelog

THRESHOLD = 3
NAMES = {"dark_mode=on": "ダークモード", "dark_mode=off": "ライトモード", "night_light=medium": "ナイトライト",
         "night_light=off": "ナイトライト解除", "mute=on": "ミュート", "wifi=off": "Wi-Fiオフ", "wifi=on": "Wi-Fiオン",
         "bluetooth=off": "Bluetoothオフ", "bluetooth=on": "Bluetoothオン"}


def _p(name):
    return os.path.join(changelog.DIR, name)


def _load(name, default):
    try:
        with open(_p(name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save(name, data):
    os.makedirs(changelog.DIR, mode=0o700, exist_ok=True)
    with open(_p(name) + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(_p(name) + ".tmp", _p(name))
    os.chmod(_p(name), 0o600)


def enabled() -> bool:
    return os.environ.get("AI_ASSISTANT_NO_LEARNING") != "1"


def label_for(item: str) -> str:
    if item in NAMES:
        return NAMES[item]
    from . import settings_actions as sa
    parts = []
    for it in item.split("|"):
        k, _, v = it.partition("=")
        a = sa.REGISTRY.get(k)
        parts.append(f"{a.label if a else k} {a.fmt(v) if a else v}" if v else it)
    return " + ".join(parts)


def note(kind: str, item: str) -> Optional[str]:
    """利用を1回記録。しきい値に達したら提案を作り、その提案IDを返す。"""
    if not enabled() or not item:
        return None
    d = _load("learned.json", {"counts": {}, "recent": {}})
    key = f"{kind}:{item}"
    d["counts"][key] = d["counts"].get(key, 0) + 1
    d["recent"][key] = time.strftime("%Y-%m-%d %H:%M")
    if kind == "setting":
        k, _, v = item.partition("=")
        d.setdefault("preferences", {})[k] = v   # 最近の好み(設定キーごとの最後の値)
    _save("learned.json", d)
    if d["counts"][key] >= THRESHOLD and not macro_exists(item):
        from . import proposals
        if kind == "setting":
            acts = [item.split("=", 1)]
            title = f"「{label_for(item)}」をワンクリックのショートカットにしますか?"
        elif kind == "combo":
            acts = [x.split("=", 1) for x in item.split("|")]
            title = f"「{label_for(item)}」の組み合わせをショートカットにしますか?"
        else:
            acts = None
            title = f"よく使うコマンド「{item[:60]}」をショートカットにしますか?"
        detail = f"この操作を{d['counts'][key]}回行いました。ショートカットにしても、実行のたびに確認が出ます。"
        payload = {"name": label_for(item) if kind != "command" else item[:30], "actions": acts, "command": item if kind == "command" else None, "item": item}
        return proposals.add("macro", f"macro:{item}", title, detail, payload)
    return None


def note_batch(items: List[tuple]) -> Optional[str]:
    if len(items) < 2:
        return None
    return note("combo", "|".join(sorted(f"{k}={v}" for k, v in items)))


# ---- マクロ -----------------------------------------------------------------
def macros() -> Dict[str, dict]:
    return _load("macros.json", {})


def macro_exists(item: str) -> bool:
    return any(m.get("item") == item for m in macros().values())


def add_macro(name: str, actions, command: Optional[str], item: str) -> str:
    m = macros()
    base, i = name, 2
    while name in m and m[name].get("item") != item:
        name = f"{base}{i}"
        i += 1
    m[name] = {"actions": actions, "command": command, "item": item, "created": time.strftime("%Y-%m-%d %H:%M")}
    _save("macros.json", m)
    return name


def remove_macro(name: str) -> bool:
    m = macros()
    if name in m:
        del m[name]
        _save("macros.json", m)
        return True
    return False


def find_macro(text: str) -> Optional[str]:
    t = re.sub(r"\s+", "", text)
    for name in macros():
        if re.sub(r"\s+", "", name) == t or re.sub(r"\s+", "", name) + "にして" == t or t == f"/{name}":
            return name
    return None


def summary() -> str:
    d = _load("learned.json", {"counts": {}})
    lines = [f"学習の保存場所: {_p('learned.json')} / {_p('macros.json')}(消すと忘れます。端末の外には出ません)"]
    top = sorted(d.get("counts", {}).items(), key=lambda kv: -kv[1])[:8]
    if top:
        lines.append("よく使う操作:")
        lines += [f"・{label_for(k.split(':', 1)[1])}({k.split(':', 1)[0]}) {n}回" for k, n in top]
    pref = d.get("preferences", {})
    if pref:
        lines.append("最近の好み: " + "、".join(f"{k}={v}" for k, v in list(pref.items())[:8]))
    ms = macros()
    if ms:
        lines.append("ショートカット: " + "、".join(ms))
    return "\n".join(lines) if len(lines) > 1 else lines[0] + "\nまだ何も学習していません。"


def forget() -> None:
    for n in ("learned.json", "macros.json"):
        try:
            os.remove(_p(n))
        except OSError:
            pass
