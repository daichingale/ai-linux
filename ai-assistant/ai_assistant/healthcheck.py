"""更新後の起動で「ちゃんと動いているか」を調べる(root のサービスから呼ばれる)。

必須: デスクトップ(lightdm)・ネットワーク管理・AIエンジン(Ollama)が起動していて、Ollama が応答すること。
失敗した必須項目があれば ok=False → 更新前のスナップショットへ自動で戻す。
起動直後は遅れて立ち上がるサービスがあるので、最大 wait 秒まで待ち直す。
"""
from __future__ import annotations

import time
from typing import Callable, Dict, Optional

CRITICAL = ["lightdm", "NetworkManager", "ollama"]


def _active(unit: str) -> bool:
    from . import proc
    rc, o = proc.run(["systemctl", "is-active", unit], timeout=10)
    return rc == 0 and o.strip() == "active"


def _ollama_ok() -> bool:
    try:
        import urllib.request
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=5) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001
        return False


def _failed_units() -> int:
    from . import proc
    rc, o = proc.run(["systemctl", "--failed", "--no-legend", "--plain"], timeout=10)
    return len([l for l in o.splitlines() if l.strip()]) if rc == 0 else 0


def _disk_writable() -> bool:
    import os
    try:
        p = "/var/lib/ai-linux/.health-write"
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w").write("1")
        os.remove(p)
        return True
    except OSError:
        return False


def default_probes() -> Dict[str, Callable[[], bool]]:
    pr: Dict[str, Callable[[], bool]] = {f"service:{u}": (lambda u=u: _active(u)) for u in CRITICAL}
    pr["ollama:responds"] = _ollama_ok
    pr["disk:writable"] = _disk_writable
    return pr


def run_all(probes: Optional[Dict[str, Callable[[], bool]]] = None, wait: float = 120, interval: float = 5,
            sleep: Callable[[float], None] = time.sleep) -> dict:
    probes = probes if probes is not None else default_probes()
    deadline = time.time() + wait
    results: Dict[str, bool] = {}
    while True:
        results = {}
        for name, fn in probes.items():
            try:
                results[name] = bool(fn())
            except Exception:  # noqa: BLE001
                results[name] = False
        if all(results.values()) or time.time() >= deadline:
            break
        sleep(interval)
    failed = sorted(k for k, v in results.items() if not v)
    return {"ok": not failed, "failed": failed, "results": results}
