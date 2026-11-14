"""自己チューニング: AIの応答速度を記録し、文脈サイズ/モデルの見直しを「提案」する。

適用は提案の採用(確認ダイアログ)のときだけ。~/.local/share/ai-assistant/perf.jsonl に直近の計測を残す。
"""
from __future__ import annotations

import json
import os
import statistics
import time
from typing import List, Optional

from . import changelog

MAX_LINES = 200
SMALLER = ["qwen2.5:1.5b", "llama3.2:1b", "qwen2.5:0.5b"]   # インストール済みなら、遅いときの候補


def _path():
    return os.path.join(changelog.DIR, "perf.jsonl")


def record(model: str, num_ctx: int, ttft: float, tps: float, total: float, prompt_tokens: int = 0) -> None:
    if os.environ.get("AI_ASSISTANT_NO_LEARNING") == "1":
        return
    try:
        os.makedirs(changelog.DIR, mode=0o700, exist_ok=True)
        lines = []
        if os.path.exists(_path()):
            lines = open(_path(), encoding="utf-8").read().splitlines()[-(MAX_LINES - 1):]
        lines.append(json.dumps({"ts": int(time.time()), "model": model, "num_ctx": num_ctx, "ttft": round(ttft, 2),
                                 "tps": round(tps, 1), "total": round(total, 2), "prompt_tokens": prompt_tokens}))
        with open(_path(), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    except OSError:
        pass


def load(n: int = 60) -> List[dict]:
    try:
        return [json.loads(l) for l in open(_path(), encoding="utf-8").read().splitlines()[-n:] if l.strip()]
    except (OSError, ValueError):
        return []


def summary(rows: Optional[List[dict]] = None) -> dict:
    rows = load() if rows is None else rows
    rows = [r for r in rows if r.get("tps", 0) > 0]
    if not rows:
        return {"n": 0}
    return {"n": len(rows), "tps": statistics.median(r["tps"] for r in rows), "ttft": statistics.median(r["ttft"] for r in rows),
            "total": statistics.median(r["total"] for r in rows), "model": rows[-1]["model"], "num_ctx": rows[-1]["num_ctx"]}


def recommend(s: dict, ram_gb: float, installed: List[str], cur_ctx: int, cur_model: str, min_samples: int = 5) -> List[dict]:
    """[{key, value, why}]。サンプルが少ないときは提案しない。"""
    out: List[dict] = []
    if s.get("n", 0) < min_samples:
        return out
    tps, ttft = s["tps"], s["ttft"]
    if tps < 6 and cur_ctx > 2048:
        out.append({"key": "ai_context", "value": "2048",
                    "why": f"応答が遅め(中央値 {tps:.1f}トークン/秒、最初の反応 {ttft:.1f}秒)。文脈サイズを {cur_ctx}→2048 にすると速く・省メモリになります。"})
    if tps < 3:
        alt = next((m for m in SMALLER if m in installed and m != cur_model), None)
        if alt:
            out.append({"key": "ai_model", "value": alt, "why": f"とても遅い(中央値 {tps:.1f}トークン/秒)ので、軽いモデル {alt} に切り替えられます。"})
    if tps >= 12 and cur_ctx < 4096 and ram_gb >= 8:
        out.append({"key": "ai_context", "value": "4096", "why": f"十分速い({tps:.0f}トークン/秒)ので、文脈サイズを {cur_ctx}→4096 に増やして長い会話に対応できます。"})
    return out


def propose(ram_gb: float, installed: List[str], cur_ctx: int, cur_model: str) -> List[str]:
    from . import proposals
    ids = []
    for r in recommend(summary(), ram_gb, installed, cur_ctx, cur_model):
        pid = proposals.add("tune", f"tune:{r['key']}={r['value']}", f"AIの設定を調整: {r['key']} → {r['value']}", r["why"],
                            {"actions": [[r["key"], r["value"]]]})
        if pid:
            ids.append(pid)
    return ids


def benchmark(model: Optional[str] = None) -> dict:
    """短い質問で速度を測る(約5〜15秒)。結果は perf に記録される。"""
    from . import ollama_client
    t = time.time()
    ollama_client.chat_stream([{"role": "user", "content": "日本の首都を一言で。"}], model=model, options={"num_predict": 24, "num_ctx": 1024})
    return {"total": time.time() - t, **summary(load(1))}
